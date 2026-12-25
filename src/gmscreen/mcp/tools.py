"""What Claude can read and do in a GM's Screen project. Each tool does what the matching GM's Screen button does,
through the same code (gmscreen.core.store for tracking, gms_core for files, publish, Blender and Unreal), and
writes the same activity entries, so GM's Screen shows Claude's changes like anyone else's.

Long work (building a Blender file, a Painter bake, publishing, Unreal imports) runs as a background job: the tool
waits up to JOB_WAIT_S for it, then answers with a job id that job_status reports on.
"""
import itertools
import json
import os
import threading
import time
import traceback

from gms_core import apps, concept, images, layout, publish, skeletal, ue_paths, unreal
from gms_core import model as pc
from gms_core import project as gp
from gms_core.util import open_path

from ..core import jobs as bg
from ..core.settings import Settings
from ..core.store import (ISSUE_PRIORITIES, ISSUE_STATUSES, ISSUE_TYPES, Store)

JOB_WAIT_S = 25          # a tool call waits this long for its job before answering with the job id
LOG_TAIL = 15            # log lines returned with a job
SHUTDOWN_WAIT_S = 600    # Claude closed the server: running jobs get this long to finish

STATUS_IDS = pc.STATUS_IDS
ISSUE_STATUS_IDS = [s[0] for s in ISSUE_STATUSES]
ISSUE_TYPE_IDS = [s[0] for s in ISSUE_TYPES]
ISSUE_PRIORITY_IDS = [s[0] for s in ISSUE_PRIORITIES]
ALL_TASKS = pc.TASK_ORDER


class ToolError(Exception):
    """A problem Claude should tell the person about (bad name, missing app, ...)."""


SKILL_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "skill", "gm-screen", "SKILL.md")


def skill_text(path=SKILL_FILE):
    """The gm-screen skill without its front matter: the pipeline, its rules and how to use these tools."""
    try:
        with open(path, "r", encoding="utf-8") as f:
            text = f.read()
    except OSError:
        return ""
    if text.startswith("---"):
        end = text.find("\n---", 3)
        text = text[end + 4:] if end > 0 else text
    return text.strip()


INSTRUCTIONS = skill_text() or f"""GM's Screen is a game-art pipeline and tracker (Unreal Engine 5, Blender, Substance 3D Painter).
Every tool takes an optional "project" (folder path or name); without it, the project last opened in GM's Screen is
used. Items are assets and environments, named by name or key. Asset tasks: {", ".join(pc.ASSET_TASKS)}.
Environment tasks: {", ".join(pc.ENV_ALL_TASKS)}. Task statuses: {", ".join(STATUS_IDS)}."""


# ---------------------------------------------------------------------------
# Tool definitions (JSON Schema)
# ---------------------------------------------------------------------------
def _s(desc, **kw):
    return dict({"type": "string", "description": desc}, **kw)


PROJECT = _s("Project folder path or name. Optional: the project last opened in GM's Screen.")
ITEM = _s("Asset or environment: its name or key (folder path in the project).")
TASK = _s("Task id (e.g. MDL, TEX, BLOCKOUT) or its label (Modeling, Texturing, Blockout).")
USER = _s('Team member name or id, "me" for this PC\'s user, or "" for nobody.')


def _tool(name, title, desc, props=None, required=(), read_only=False, destructive=False, open_world=False):
    schema = {"type": "object", "properties": dict({"project": PROJECT}, **(props or {}))}
    if required:
        schema["required"] = list(required)
    return {"name": name, "title": title, "description": desc, "inputSchema": schema,
            "annotations": {"title": title, "readOnlyHint": read_only, "destructiveHint": destructive,
                            "idempotentHint": read_only, "openWorldHint": open_world}}


TOOLS = [
    _tool("list_projects", "List projects",
          "The GM's Screen projects on this PC (recently opened first) and which one tools use by default.",
          read_only=True),
    _tool("project_summary", "Project summary",
          "A project's name, folder, Unreal project, team, item counts by status, open Dev Tracker issues and how "
          "many tasks have unpublished changes.", read_only=True),
    _tool("list_items", "List assets and environments",
          "Assets and environments with their status, task statuses, assignees, priority and milestone. "
          "Filters are optional and combine.",
          {"kind": _s("asset, environment or all (default).", enum=["asset", "environment", "all"]),
           "status": _s("Only items with this rolled-up status.", enum=STATUS_IDS),
           "task_status": _s("Only items with at least one task in this status.", enum=STATUS_IDS),
           "assignee": USER,
           "category": _s("Only assets of this category.", enum=pc.CATEGORY_IDS),
           "environment": _s("Only this environment and the assets inside it."),
           "search": _s("Text to find in the name, key, description or tags.")}, read_only=True),
    _tool("get_item", "Get an asset or environment",
          "Everything about one asset or environment: fields, each task (status, assignee, app, work file, "
          "publish state), its folders, its Unreal folder, recent notes and activity.",
          {"item": ITEM}, ["item"], read_only=True),
    _tool("get_notes", "Get notes", "All notes on an item, oldest first, optionally only one task's.",
          {"item": ITEM, "task": TASK}, ["item"], read_only=True),
    _tool("list_activity", "List activity",
          "Recent activity (status changes, publishes, notes, opens, edits), newest first.",
          {"item": _s("Only this item (name or key). Optional."),
           "limit": {"type": "integer", "description": "Most entries to return (default 30).", "minimum": 1,
                     "maximum": 500}}, read_only=True),
    _tool("set_task_status", "Set task status", "Change one task's status (logged in Activity).",
          {"item": ITEM, "task": TASK, "status": _s("New status.", enum=STATUS_IDS)},
          ["item", "task", "status"]),
    _tool("assign_task", "Assign task", "Set who a task is assigned to.",
          {"item": ITEM, "task": TASK, "user": USER}, ["item", "task", "user"]),
    _tool("update_item", "Update item fields",
          "Change an item's description, tags, priority or milestone. Only the fields given change.",
          {"item": ITEM, "description": _s("New description."),
           "tags": {"type": "array", "items": {"type": "string"}, "description": "Replaces the tags."},
           "priority": _s('low, medium, high, urgent, or "" for none.', enum=pc.PRIORITIES + [""]),
           "milestone": _s('Milestone name, or "" for none.')}, ["item"]),
    _tool("change_to_skeletal", "Change asset to skeletal mesh",
          "Make a static mesh asset a skeletal mesh so it can be rigged and animated: mesh_type skeletal, Unreal "
          "name SM_<Asset> -> SK_<Asset>, the Rigging and Animation tasks added, and its Blender files renamed to "
          "match in a background Blender (the model's EXPORT_SK_ collection and SK_ mesh names; the Texturing file "
          "keeps its materials). Unreal is not changed: the SM_ mesh stays, so everything that uses it keeps "
          "working; publishing the Rigging file imports SK_<Asset> next to it as a separate asset. Ask the person "
          "first, and have them save and close the asset's Blender files.",
          {"item": ITEM}, ["item"], open_world=True),
    _tool("add_note", "Add note", "Add a note to an item (optionally about one task). Notes are shared with the team.",
          {"item": ITEM, "text": _s("The note."), "task": TASK}, ["item", "text"]),
    _tool("create_asset", "Create asset",
          "Create an asset: its folders and asset.json, like New Asset in GM's Screen. By default also builds "
          "its first Blender file (<Asset>.blend with Blockout / High / Low / Collision collections) in a "
          "background Blender when the category has a model. Category UI (2D / UI) is for finished images, "
          "such as an icon set or a card's layers: no Blender. Put the images (png, tga, jpg, bmp, tif) directly in "
          "the images_folder this returns, then publish task IMAGES.",
          {"name": _s("Asset name: letters, digits and _, starting with a letter (e.g. WoodenCrate)."),
           "category": _s("Category.", enum=pc.CATEGORY_IDS),
           "mesh_type": _s("STATIC or SKELETAL (default: the category's).", enum=["STATIC", "SKELETAL"]),
           "environment": _s("Make it an environment's own asset (inside that environment's folder). Optional."),
           "texture_size": {"type": "integer", "enum": pc.TEXTURE_SIZES, "description": "Default 2048."},
           "description": _s("Description."),
           "assign_to_me": {"type": "boolean", "description": "Assign every task to this PC's user (default false)."},
           "build_blender_file": {"type": "boolean", "description": "Build <Asset>.blend now (default true)."},
           "approx_height": {"type": "number", "description": "Rough height in metres for the scale reference "
                                                              "(default 1)."}},
          ["name", "category"]),
    _tool("create_environment", "Create environment",
          "Create an environment (folders and environment.json). By default also builds its Blockout Blender "
          "file in a background Blender.",
          {"name": _s("Environment name: letters, digits and _, starting with a letter."),
           "description": _s("Description."),
           "assign_to_me": {"type": "boolean", "description": "Assign every task to this PC's user (default false)."},
           "build_blender_file": {"type": "boolean", "description": "Build the Blockout .blend now (default true)."}},
          ["name"]),
    _tool("open_task", "Open task",
          "Open a task in its app on this PC, like double-clicking it in GM's Screen: the Blender file "
          "(Modeling, Rigging, Animation, Texturing, environment steps), Painter or Designer (Texturing with app), "
          "Unreal (Implementation, or an environment step's sublevel with app=unreal), the Images folder of a 2D / UI "
          "asset, or Concept: a painting "
          "(.psd) in Photoshop or Moko, the <Name>_Concept.blend in Blender, or the Ref folder (app=folder); "
          "without app, Concept opens in the user's own choice (Settings > Applications > Concept opens in). "
          "A task without a file yet is created only with create_if_missing=true. A Not Started / Ready task "
          "becomes In Progress when that GM's Screen setting is on.",
          {"item": ITEM, "task": TASK,
           "app": _s("painter or designer for Texturing; unreal for an environment step's level; photoshop, moko, "
                     "blender or folder for Concept. Optional.",
                     enum=["blender", "painter", "designer", "unreal", "photoshop", "moko", "folder"]),
           "painting": _s("Concept in Photoshop / Moko: the painting's file name (get_item lists them), or new for a "
                          "blank one. Needed when the item has several paintings."),
           "create_if_missing": {"type": "boolean",
                                 "description": "Create the task's file when it doesn't exist yet (default false)."},
           "blender": _s("When Blender is already open: running (open it there; Blender asks to save its current "
                         "file first) or new (start another Blender). Default running.", enum=["running", "new"])},
          ["item", "task"], open_world=True),
    _tool("list_unpublished", "List unpublished changes",
          "Asset tasks whose work file was saved after its last publish (the orange dot in GM's Screen).",
          read_only=True),
    _tool("publish", "Publish",
          "Publish asset tasks: check and export each saved work file into the asset's Export folder, then import "
          "it into Unreal. Concept (assets and environments) instead writes its paintings' flattened images into "
          "the Ref folder (nothing goes to Unreal). Images (2D / UI assets) imports every image in the asset's "
          "Images folder as a texture named T_<Asset>_<image file name>; publishing again updates the same "
          "textures. Several run one after the other. Give items, or item + task "
          "for one.",
          {"items": {"type": "array", "description": "Tasks to publish.",
                     "items": {"type": "object", "properties": {"item": ITEM, "task": TASK},
                               "required": ["item", "task"]}},
           "item": ITEM, "task": TASK,
           "paintings": {"type": "array", "items": {"type": "string"},
                         "description": "Concept only: file names of the paintings to publish (default: every one "
                                        "saved after its last publish or never published)."},
           "comment": _s("What changed (shown in Activity). Optional.")}, open_world=True),
    _tool("push_to_unreal", "Push to Unreal",
          "Import a task's last publish (the files already in the asset's Export folder) into Unreal again, "
          "without publishing.", {"item": ITEM, "task": TASK}, ["item", "task"], open_world=True),
    _tool("open_level_in_unreal", "Open level in Unreal",
          "Open an environment's level in Unreal with all its step sublevels (made when missing; a new level "
          "starts empty), with the task's sublevel current.",
          {"environment": _s("Environment name or key."), "task": TASK,
           "start_another_editor": {"type": "boolean", "description": "When an Unreal Editor is open but can't be "
                                    "reached, start another one (default false)."}},
          ["environment"], open_world=True),
    _tool("list_issues", "List Dev Tracker issues",
          "Dev Tracker issues with all their fields. By default only open ones (not done or canceled).",
          {"status": _s("Only this status.", enum=ISSUE_STATUS_IDS),
           "type": _s("Only this type.", enum=ISSUE_TYPE_IDS),
           "priority": _s("Only this priority.", enum=ISSUE_PRIORITY_IDS),
           "assignee": USER, "milestone": _s("Only this milestone."), "label": _s("Only issues with this label."),
           "search": _s("Text to find in the key, title or description."),
           "include_closed": {"type": "boolean", "description": "Include done and canceled issues."}},
          read_only=True),
    _tool("create_issue", "Create Dev Tracker issue", "Create a Dev Tracker issue.",
          {"title": _s("Title."), "type": _s("Default task.", enum=ISSUE_TYPE_IDS),
           "status": _s("Default backlog.", enum=ISSUE_STATUS_IDS),
           "priority": _s("Default none.", enum=ISSUE_PRIORITY_IDS),
           "description": _s("Description."), "assignee": USER, "milestone": _s("Milestone."),
           "labels": {"type": "array", "items": {"type": "string"}},
           "assets": {"type": "array", "items": {"type": "string"}, "description": "Related items (names or keys)."}},
          ["title"]),
    _tool("update_issue", "Update Dev Tracker issue", "Change a Dev Tracker issue. Only the fields given change.",
          {"key": _s("Issue key, e.g. GMS-12."), "title": _s("Title."), "type": _s("Type.", enum=ISSUE_TYPE_IDS),
           "status": _s("Status.", enum=ISSUE_STATUS_IDS), "priority": _s("Priority.", enum=ISSUE_PRIORITY_IDS),
           "description": _s("Description."), "assignee": USER, "milestone": _s("Milestone."),
           "labels": {"type": "array", "items": {"type": "string"}, "description": "Replaces the labels."},
           "assets": {"type": "array", "items": {"type": "string"},
                      "description": "Replaces the related items (names or keys)."}},
          ["key"]),
    _tool("job_status", "Job status",
          "How a background job (publish, Blender file build, Painter bake, Unreal import) is going: its state, "
          "last log lines and result. Without job_id: every job since Claude started this server.",
          {"job_id": _s("The job id a tool returned.")}, read_only=True),
]
TOOL_NAMES = [t["name"] for t in TOOLS]


# ---------------------------------------------------------------------------
# Background jobs
# ---------------------------------------------------------------------------
class Job:
    _ids = itertools.count(1)

    def __init__(self, title, fn):
        self.id = f"job-{next(self._ids)}"
        self.title = title
        self.state = "running"
        self.lines = []
        self.result = None
        self.started = time.time()
        self.finished = None
        self.thread = threading.Thread(target=self._run, args=(fn,), daemon=True, name=self.id)

    def log(self, msg):
        for line in str(msg).splitlines() or [""]:
            self.lines.append(line)
            print(f"[{self.id}] {line}", flush=True)
        del self.lines[:-500]

    def _run(self, fn):
        try:
            self.result = fn(self.log)
            ok = not (isinstance(self.result, dict) and self.result.get("ok") is False)
            self.state = "done" if ok else "failed"
        except Exception as e:  # noqa: BLE001
            self.log(traceback.format_exc())
            self.result = {"ok": False, "error": f"{type(e).__name__}: {e}"}
            self.state = "failed"
        self.finished = time.time()

    def report(self):
        out = {"job_id": self.id, "title": self.title, "state": self.state,
               "seconds": round((self.finished or time.time()) - self.started, 1), "log": self.lines[-LOG_TAIL:]}
        if self.state == "running":
            out["note"] = "Still running. Call job_status with this job_id to see when it finishes."
        else:
            out["result"] = self.result
        return out


# ---------------------------------------------------------------------------
# The tools
# ---------------------------------------------------------------------------
class Toolbox:
    instructions = INSTRUCTIONS

    def __init__(self, job_wait=JOB_WAIT_S):
        self.job_wait = job_wait
        self.jobs = {}
        self._stores = {}
        self._lock = threading.RLock()

    def definitions(self):
        return TOOLS

    def shutdown(self):
        end = time.time() + SHUTDOWN_WAIT_S
        for j in list(self.jobs.values()):
            j.thread.join(max(0.0, end - time.time()))

    def call(self, name, args):
        """(text, structured result, is_error)."""
        fn = getattr(self, "t_" + name, None)
        if fn is None:
            return f"Unknown tool {name}", None, True
        try:
            if name == "job_status":
                out = fn(**args)
            else:
                with self._lock:
                    out = fn(**args)
            out = self._wait_jobs(out)           # outside the lock: other tools answer while a job runs
        except ToolError as e:
            return str(e), None, True
        except TypeError as e:
            return f"Bad arguments for {name}: {e}", None, True
        except (OSError, ValueError, RuntimeError) as e:
            return f"{type(e).__name__}: {e}", None, True
        return json.dumps(out, indent=1, ensure_ascii=False, default=str), out, False

    # --- helpers
    @staticmethod
    def settings():
        return Settings(os.environ.get("GMS_SETTINGS") or None)

    def _projects(self, s=None):
        s = s or self.settings()
        seen, out = set(), []
        for r in [s["last_project"]] + list(s["recent_projects"] or []):
            if r and os.path.normcase(os.path.normpath(r)) not in seen:
                seen.add(os.path.normcase(os.path.normpath(r)))
                out.append(os.path.normpath(r))
        return out

    def _root(self, project):
        s = self.settings()
        known = self._projects(s)
        if project:
            p = os.path.expanduser(project)
            if os.path.isdir(p):
                if not os.path.isdir(os.path.join(p, layout.GMS_DIR)):
                    raise ToolError(f"{p} is not a GM's Screen project (no {layout.GMS_DIR} folder). Open it in "
                                    "GM's Screen first.")
                return os.path.normpath(os.path.abspath(p))
            hits = [r for r in known if os.path.basename(r).lower() == project.lower()
                    or self._name_of(r).lower() == project.lower()]
            if len(hits) == 1:
                return hits[0]
            raise ToolError(f"No project {project!r}. Known projects: " + (", ".join(known) or "none"))
        for r in known:
            if os.path.isdir(os.path.join(r, layout.GMS_DIR)):
                return r
        raise ToolError("No GM's Screen project on this PC yet: open one in GM's Screen, or pass its folder path.")

    @staticmethod
    def _name_of(root):
        try:
            return gp.name(root)
        except (OSError, ValueError, AttributeError):
            return os.path.basename(root)

    def _store(self, project):
        """The project read now (fresh on every call: other people and GM's Screen change it too)."""
        root = self._root(project)
        st = self._stores.get(root)
        if st is None:
            s = self.settings()
            st = Store(root, s.project(root).get("user_id"))
            uid = st.ensure_current_user()
            if s.project(root).get("user_id") != uid:
                s.set_project(root, "user_id", uid)
            self._stores[root] = st
        st.config = gp.config(root)
        st.users = {u["id"]: u for u in gp.users(root)}
        st.scan()
        return st

    @staticmethod
    def _entity(st, item, kind=None):
        if not item:
            raise ToolError("Which item? Give its name or key.")
        pool = dict(st.assets) if kind != "environment" else {}
        if kind != "asset":
            pool.update(st.envs)
        norm = item.replace("\\", "/").strip("/")
        if norm in pool:
            return pool[norm]
        hits = [e for e in pool.values() if e.name.lower() == norm.lower() or e.key.lower() == norm.lower()]
        if len(hits) == 1:
            return hits[0]
        if hits:
            raise ToolError(f"Several items are called {item}: " + ", ".join(e.key for e in hits) + ". Use the key.")
        what = {"asset": "asset", "environment": "environment"}.get(kind, "asset or environment")
        raise ToolError(f"No {what} {item!r} in {st.name}.")

    @staticmethod
    def _task(e, task):
        if not task:
            raise ToolError("Which task?")
        t = task.strip()
        for k, _ in e.tasks():
            if t.upper() in (k, e.task_code(k)) or t.lower() == e.task_label(k).lower():
                return k
        if t.upper() in ("RIG", "ANIM", "RIGGING", "ANIMATION") and e.type == "asset" and \
                not skeletal.problem(e.dir, e.data):
            raise ToolError(f"{e.name} is a static mesh, so it has no Rigging or Animation task. Ask the person "
                            "whether to change it to a skeletal mesh (change_to_skeletal), then open the task.")
        raise ToolError(f"{e.name} has no task {task!r}. Its tasks: "
                        + ", ".join(f"{k} ({e.task_label(k)})" for k, _ in e.tasks()))

    @staticmethod
    def _user(st, who):
        if who is None or who == "":
            return ""
        if who.lower() == "me":
            return st.user_id
        if who in st.users:
            return who
        hits = [uid for uid, u in st.users.items() if u.get("name", "").lower() == who.lower()]
        if len(hits) == 1:
            return hits[0]
        raise ToolError(f"No team member {who!r}. Team: "
                        + ", ".join(f"{u.get('name')} ({uid})" for uid, u in st.users.items()))

    def _row(self, st, e):
        return {"item": e.key, "name": e.name, "type": e.type_label(), "category": e.category,
                "environment": e.environment if e.type == "asset" else "",
                "status": e.status(), "tasks": {k: t.get("status", "not_started") for k, t in e.tasks()},
                "assignees": [st.user_name(u) for u in e.assignees()], "priority": e.priority,
                "milestone": e.milestone, "updated": e.updated}

    def _activity_row(self, st, a):
        out = {k: a[k] for k in ("time", "action", "entity", "task", "from", "to", "text") if a.get(k)}
        out["user"] = st.user_name(a.get("user", ""))
        return out

    @staticmethod
    def _need_app(key, label):
        exe = Toolbox.settings()[key]
        if not exe:
            raise ToolError(f"{label} isn't set up on this PC: set its path in GM's Screen > Settings > Applications.")
        return exe

    @staticmethod
    def _need_uproject(root):
        up = ue_paths.uproject_for_root(root)
        if not up:
            raise ToolError("This project isn't linked to an Unreal project (.uproject) yet: set it in GM's Screen > "
                            "Settings > Project.")
        return up

    def _started(self, st, e, task, what):
        """Like GM's Screen after opening a task: activity, and Not Started / Ready -> In Progress."""
        st.log("open", e.key, task=task or "", text=os.path.basename(what))
        if task and self.settings()["auto_wip_on_open"]:
            t = e.task(task) or {}
            if t.get("status", "not_started") in ("not_started", "ready"):
                st.set_task_status(e.key, task, "wip")

    def _job(self, title, fn):
        """Run fn(log) in the background. The tool returns the Job (also as a value of its result dict); call()
        then waits up to job_wait for it and puts in its report: the result, or the running job's id."""
        j = Job(title, fn)
        self.jobs[j.id] = j
        j.thread.start()
        return j

    def _wait_jobs(self, out):
        if isinstance(out, Job):
            out.thread.join(self.job_wait)
            return out.report()
        if isinstance(out, dict) and any(isinstance(v, Job) for v in out.values()):
            return {k: self._wait_jobs(v) for k, v in out.items()}
        return out

    # --- reading
    def t_list_projects(self):
        s = self.settings()
        rows = []
        for r in self._projects(s):
            ok = os.path.isdir(os.path.join(r, layout.GMS_DIR))
            rows.append({"name": self._name_of(r) if ok else os.path.basename(r), "path": r,
                         "found": ok})
        default = next((r["path"] for r in rows if r["found"]), "")
        return {"default": default, "projects": rows}

    def t_project_summary(self, project=""):
        st = self._store(project)
        counts = {}
        for kind, pool in (("assets", st.assets), ("environments", st.envs)):
            c = {}
            for e in pool.values():
                c[e.status()] = c.get(e.status(), 0) + 1
            counts[kind] = {"total": len(pool), "by_status": c}
        issues = st.issues()
        open_issues = [i for i in issues if i.get("status") not in ("done", "canceled")]
        unpublished = sum(1 for e in st.assets.values() for k, _ in e.tasks() if e.publish_status(k) == "changed")
        return {"name": st.name, "path": st.root, "unreal_project": ue_paths.uproject_for_root(st.root),
                "unreal_content_root": ue_paths.content_root(st.root),
                "me": {"id": st.user_id, "name": st.user_name(st.user_id)},
                "team": [{"id": uid, "name": u.get("name"), "role": u.get("role", ""),
                          "active": u.get("active", True)} for uid, u in sorted(st.users.items())],
                **counts, "issues": {"total": len(issues), "open": len(open_issues)},
                "unpublished_tasks": unpublished,
                "milestones": st.milestones()}

    def t_list_items(self, project="", kind="all", status="", task_status="", assignee="", category="",
                     environment="", search=""):
        st = self._store(project)
        pool = []
        if kind in ("all", "asset", "", None):
            pool += list(st.assets.values())
        if kind in ("all", "environment", "", None):
            pool += list(st.envs.values())
        uid = self._user(st, assignee) if assignee else ""
        env = self._entity(st, environment, "environment").name if environment else ""
        q = (search or "").lower()
        out = []
        for e in sorted(pool, key=lambda x: (x.type != "environment", x.key.lower())):
            if status and e.status() != status:
                continue
            if task_status and not any(t.get("status", "not_started") == task_status for _, t in e.tasks()):
                continue
            if assignee and uid not in e.assignees():
                continue
            if category and e.category != category:
                continue
            if env and e.environment != env:
                continue
            if q and q not in " ".join([e.name, e.key, e.description] + list(e.tags)).lower():
                continue
            out.append(self._row(st, e))
        return {"project": st.name, "count": len(out), "items": out}

    def t_get_item(self, item, project=""):
        st = self._store(project)
        e = self._entity(st, item)
        tasks = []
        for k, t in e.tasks():
            row = {"task": k, "label": e.task_label(k), "app": e.task_app(k),
                   "status": t.get("status", "not_started"), "assignee": st.user_name(t.get("assignee", "")),
                   "updated": t.get("updated", "")}
            f = e.work_file(k) if e.task_app(k) == "blender" else ""
            if e.task_app(k) == "blender":
                row["work_file"] = f or ""
                row["work_file_exists"] = bool(f)
                if not f:
                    row["work_file_to_create"] = pc.work_file(e.dir, k)
            if e.type == "asset" and publish.part_of(k):
                row["publish"] = e.publish_status(k) or "none"
            if e.type == "environment" and k in pc.ENV_TASK_IDS:
                row["unreal_sublevel"] = ue_paths.env_sublevel(st.root, e.dir, k)
            if k == "IMAGES":
                row["images_folder"] = pc.images_dir(e.dir)
                row["images"] = [{"file": os.path.basename(p), "unreal_texture": images.texture_name(e.name, p)}
                                 for p in e.images()]
            if k == "CONCEPT":
                row["paintings"] = [{"file": os.path.basename(p), "publish": concept.painting_state(e.dir, p, e.data)}
                                    for p in concept.paintings(e.dir)]
                row["publish"] = e.publish_status(k) or "none"
                row["blender_file"] = e.work_file(k) or ""
                row["opens_in"] = apps.concept_app(self.settings().data)
            tasks.append(row)
        if e.type == "asset" and "TEX" in dict(e.tasks()):
            tasks[[r["task"] for r in tasks].index("TEX")]["painter_project"] = pc.painter_project(e.dir)
        notes = st.notes(e.key)
        out = self._row(st, e)
        out["task_statuses"] = out.pop("tasks")
        out.update(description=e.description, tags=e.tags, folder=e.dir, mesh_type=e.mesh_type if e.type == "asset"
                   else "", tasks=tasks, references_folder=pc.ref_dir(e.dir), export_folder=pc.export_dir(e.dir),
                   unreal_folder=ue_paths.ue_dir_for(st.root, e.dir), created=e.data.get("created", ""),
                   created_by=st.user_name(e.data.get("created_by", "")),
                   notes_total=len(notes), latest_notes=[self._note(st, n) for n in notes[-5:]],
                   recent_activity=[self._activity_row(st, a) for a in st.activity(10, e.key)])
        if e.type == "environment":
            out["unreal_level"] = ue_paths.env_level(st.root, e.dir)
            out["assets"] = sorted(a.key for a in st.assets.values() if a.environment == e.name)
        return out

    @staticmethod
    def _note(st, n):
        return {"time": n.get("time", ""), "author": st.user_name(n.get("author", "")), "task": n.get("task", ""),
                "text": n.get("text", "")}

    def t_get_notes(self, item, project="", task=""):
        st = self._store(project)
        e = self._entity(st, item)
        k = self._task(e, task) if task else ""
        notes = [self._note(st, n) for n in st.notes(e.key) if not k or n.get("task") in ("", None, k)]
        return {"item": e.key, "notes": notes}

    def t_list_activity(self, project="", item="", limit=30):
        st = self._store(project)
        key = self._entity(st, item).key if item else None
        return {"activity": [self._activity_row(st, a) for a in st.activity(int(limit or 30), key)]}

    # --- tracking
    def t_set_task_status(self, item, task, status, project=""):
        st = self._store(project)
        e = self._entity(st, item)
        k = self._task(e, task)
        if status not in STATUS_IDS:
            raise ToolError(f"Unknown status {status!r}: use one of {', '.join(STATUS_IDS)}.")
        old = (e.task(k) or {}).get("status", "not_started")
        e = st.set_task_status(e.key, k, status)
        return {"item": e.key, "task": k, "from": old, "to": status, "item_status": e.status()}

    def t_assign_task(self, item, task, user, project=""):
        st = self._store(project)
        e = self._entity(st, item)
        k = self._task(e, task)
        uid = self._user(st, user)
        st.set_task_assignee(e.key, k, uid)
        return {"item": e.key, "task": k, "assignee": st.user_name(uid)}

    def t_update_item(self, item, project="", description=None, tags=None, priority=None, milestone=None):
        st = self._store(project)
        e = self._entity(st, item)
        fields = {}
        if description is not None:
            fields["description"] = description
        if tags is not None:
            fields["tags"] = [str(t) for t in tags]
        if priority is not None:
            if priority and priority not in pc.PRIORITIES:
                raise ToolError(f"Unknown priority {priority!r}.")
            fields["priority"] = priority or None
        if milestone is not None:
            fields["milestone"] = milestone or None
        if not fields:
            raise ToolError("Nothing to change: give description, tags, priority or milestone.")
        e = st.set_fields(e.key, **fields)
        return self._row(st, e) | {"description": e.description, "tags": e.tags}

    def t_change_to_skeletal(self, item, project=""):
        st = self._store(project)
        e = self._entity(st, item, "asset")
        why = skeletal.problem(e.dir, e.data)
        if why:
            raise ToolError(why)
        info = st.change_to_skeletal(e.key)
        out = {"item": e.key, "engine_name_before": info["engine_before"], "engine_name": info["engine_name"],
               "tasks_added": info["tasks_added"], "unreal": skeletal.unreal_note(info)}
        files = skeletal.blender_files(e.dir)
        if not files:
            out["blender_files"] = "No Blender files yet."
        elif not self.settings()["blender_exe"]:
            out["blender_files"] = ("Not renamed: Blender isn't set up in GM's Screen > Settings > Applications. "
                                    "Opening and saving the model file, then the Texturing file, renames them.")
        else:
            root, edir = st.root, e.dir

            def work(log):
                res = skeletal.update_blender_files(root, edir, log)
                if not res.get("ok"):
                    raise ToolError(res.get("message"))
                return res
            out["blender_files"] = self._job(f"Renaming {e.name}'s mesh to {info['engine_name']} in Blender", work)
        return out

    def t_add_note(self, item, text, project="", task=""):
        st = self._store(project)
        e = self._entity(st, item)
        k = self._task(e, task) if task else ""
        if not text.strip():
            raise ToolError("The note is empty.")
        return {"item": e.key, "note": self._note(st, st.add_note(e.key, text.strip(), k))}

    # --- creating
    def t_create_asset(self, name, category, project="", mesh_type="", environment="", texture_size=2048,
                       description="", assign_to_me=False, build_blender_file=True, approx_height=1.0):
        st = self._store(project)
        cat = next((c for c in pc.CATEGORY_IDS if c.lower() == str(category).lower()
                    or pc.CATEGORY_LABEL[c].lower() == str(category).lower()), None)
        if not cat:
            raise ToolError(f"Unknown category {category!r}: use one of {', '.join(pc.CATEGORY_IDS)}.")
        mesh = (mesh_type if mesh_type and pc.category(cat)[4] else pc.category(cat)[2]).upper()
        env = self._entity(st, environment, "environment").name if environment else ""
        e = st.create_asset(name, cat, mesh, env, int(texture_size or 2048), description or "",
                            assignee=st.user_id if assign_to_me else "")
        out = {"created": self._row(st, e), "folder": e.dir}
        if e.task("IMAGES"):
            out["images_folder"] = pc.images_dir(e.dir)
        if build_blender_file and e.has_model():
            if not self.settings()["blender_exe"]:
                out["blender_file"] = "Not built: Blender isn't set up in GM's Screen > Settings > Applications."
            else:
                edir = e.dir
                out["blender_file"] = self._job(f"Creating {os.path.basename(pc.asset_file(edir))}",
                                                lambda log: bg.build_asset_scene(edir, float(approx_height or 1.0),
                                                                                 log))
        return out

    def t_create_environment(self, name, project="", description="", assign_to_me=False, build_blender_file=True):
        st = self._store(project)
        e = st.create_env(name, description or "", assignee=st.user_id if assign_to_me else "")
        out = {"created": self._row(st, e), "folder": e.dir}
        if build_blender_file:
            if not self.settings()["blender_exe"]:
                out["blender_file"] = "Not built: Blender isn't set up in GM's Screen > Settings > Applications."
            else:
                edir = e.dir
                out["blender_file"] = self._job(f"Creating {os.path.basename(pc.env_file(edir, 'BLOCKOUT'))}",
                                                lambda log: bg.build_env_scene(edir, "BLOCKOUT", log))
        return out

    # --- opening
    def t_open_task(self, item, task, project="", app="", create_if_missing=False, blender="running", painting=""):
        st = self._store(project)
        e = self._entity(st, item)
        k = self._task(e, task)
        kind = e.task_app(k)
        if k == "CONCEPT":
            app = app or apps.concept_app(self.settings().data)
            if app in apps.PAINT_APPS:
                return self._open_painting(st, e, app, painting, create_if_missing)
            kind = "files" if app == "folder" else "blender"
        if app == "unreal" and e.type == "environment" and k in pc.ENV_TASK_IDS:
            return self._open_level(st, e, k, False)
        if k == "TEX" and app in ("painter", "designer"):
            return self._open_tex(st, e, app, create_if_missing)
        if kind == "files":
            d = pc.files_dir(e.dir, k)
            os.makedirs(d, exist_ok=True)
            open_path(d)
            self._started(st, e, k, d)
            return {"opened": d, "how": f"the {os.path.basename(d)} folder in the file browser"}
        if kind == "unreal":
            return self._open_in_unreal(st, e, k)
        f = e.work_file(k)
        choose = (lambda: "new") if blender == "new" else (lambda: "this")
        if f:
            self._need_app("blender_exe", "Blender")
            how = apps.blender_do({"op": "open_file", "path": f}, f, choose=choose)
            self._started(st, e, k, f)
            return {"opened": f, "how": how}
        self._need_app("blender_exe", "Blender")
        out = pc.work_file(e.dir, k)
        if not create_if_missing:
            raise ToolError(f"{e.name} has no {e.task_label(k)} file yet ({os.path.basename(out)}). Call open_task "
                            "again with create_if_missing=true to create it and open it in Blender.")
        if k == "MDL":
            edir, key = e.dir, e.key

            def work(log):
                res = bg.build_asset_scene(edir, 1.0, log)
                if os.path.isfile(out):
                    log(f"Opening {os.path.basename(out)}: " + apps.blender_do({"op": "open_file", "path": out}, out,
                                                                                choose=choose))
                return res
            res = self._job(f"Creating {os.path.basename(out)}", work)
            self._started(st, st.entity(key) or e, k, out)
            return res
        src = ""
        if k == "RIG":
            src = e.work_file("MDL")
            if not src:
                raise ToolError(f"{e.name} has no Blender file yet: create {os.path.basename(pc.asset_file(e.dir))} "
                                "first (open_task MDL); the rig file starts from its Low mesh.")
        elif k == "ANIM":
            src = e.work_file("RIG")
            if not src:
                raise ToolError(f"{e.name} has no rig yet: create {os.path.basename(pc.rig_file(e.dir))} first "
                                "(open_task RIG); the animation file links the rig from it.")
        elif k == "TEX":
            src = e.work_file("MDL")
            if not src and pc.category(e.category)[4]:
                raise ToolError(f"{e.name} has no Blender file yet: create {os.path.basename(pc.asset_file(e.dir))} "
                                "first (open_task MDL); the Texturing file links the model.")
        key = "env_dir" if e.type == "environment" else "asset_dir"
        how = apps.blender_do({"op": "open_asset", "root": st.root, key: e.dir, "task": k, "create": True}, src,
                              choose=choose)
        self._started(st, e, k, out)
        return {"creating": out, "how": how}

    def _open_painting(self, st, e, app, painting, create_if_missing):
        label = apps.app_label(app)
        self._need_app(apps.PAINT_APPS[app]["setting"], label)
        have = concept.paintings(e.dir)
        if painting and painting.lower() != "new":
            hit = [p for p in have if os.path.basename(p).lower() == painting.lower()
                   or concept.painting_label(e.dir, p).lower() == painting.lower()]
            if not hit:
                raise ToolError(f"{e.name} has no painting {painting!r}. Its paintings: "
                                + (", ".join(os.path.basename(p) for p in have) or "none") + ".")
            path = hit[0]
        elif not painting and len(have) == 1:
            path = have[0]
        elif not painting and have:
            raise ToolError(f"{e.name} has {len(have)} paintings: " + ", ".join(os.path.basename(p) for p in have)
                            + ". Give painting (a file name, or new for a blank one).")
        else:
            path = concept.next_painting(e.dir)
            if not create_if_missing and painting.lower() != "new":
                raise ToolError(f"{e.name} has no concept painting yet. Call open_task again with "
                                f"create_if_missing=true to make a blank {os.path.basename(path)} and open it in "
                                f"{label}.")
            concept.write_blank_psd(path)
        how = apps.open_painting(app, path)
        self._started(st, e, "CONCEPT", path)
        return {"opened": path, "how": how}

    def _open_tex(self, st, e, app, create_if_missing):
        if app == "designer":
            self._need_app("designer_exe", "Substance 3D Designer")
            sbs = e.designer_graph()
            apps.designer_open(sbs or "")
            self._started(st, e, "TEX", sbs or "Designer")
            return {"opened": sbs or "Designer", "how": "starting Designer"}
        self._need_app("painter_exe", "Substance 3D Painter")
        spp = pc.painter_project(e.dir)
        if os.path.isfile(spp):
            how = apps.painter_run_job(apps.write_painter_job(st.root, e.dir, "open"))
            self._started(st, e, "TEX", spp)
            return {"opened": spp, "how": how}
        mdl = e.work_file("MDL")
        if not (e.has_model() and mdl):
            apps.launch_painter()
            self._started(st, e, "TEX", "Painter")
            return {"opened": "Painter", "how": "starting Painter (no model to bake from)"}
        self._need_app("blender_exe", "Blender")
        if not create_if_missing:
            raise ToolError(f"{e.name} has no Painter project yet. With create_if_missing=true, GM's Screen exports "
                            f"the low and high meshes from {os.path.basename(mdl)}, makes {os.path.basename(spp)}, "
                            "bakes it and opens it in Painter (a minute or two, in the background).")
        root, edir = st.root, e.dir

        def work(log):
            return apps.prepare_painter(root, edir, mdl, log=log)
        res = self._job(f"Preparing {e.name} for Painter (export + bake)", work)
        self._started(st, e, "TEX", spp)
        return res

    def _open_in_unreal(self, st, e, task):
        root = st.root
        up = self._need_uproject(root)
        folder = ue_paths.ue_dir_for(root, e.dir)
        if unreal.editor_running():
            res = unreal.bridge_call("browse_to", {"path": folder}, root)
            if not (isinstance(res, dict) and res.get("ok")):
                raise ToolError(f"Unreal could not show {folder}: "
                                + (res.get("error", "no answer") if isinstance(res, dict) else "no answer"))
            self._started(st, e, task, f"Unreal: {folder}")
            return {"opened": folder, "how": "shown in the open Unreal Editor's Content Browser"}
        self._need_app("ue_editor_exe", "Unreal Editor")
        unreal.launch_editor(up)
        self._started(st, e, task, f"Unreal: {folder}")
        return {"opened": folder, "how": "Unreal is starting; the asset is in " + folder}

    def _open_level(self, st, e, task, allow_second):
        self._need_app("ue_editor_exe", "Unreal Editor")
        up = self._need_uproject(st.root)
        level = ue_paths.env_level(st.root, e.dir)
        template = None if unreal.level_exists(up, level) else "empty"     # new levels start empty
        root, edir, key = st.root, e.dir, e.key

        def work(log):
            res = unreal.open_level(root, edir, template, log, allow_second=allow_second, task=task or "")
            if isinstance(res, dict) and res.get("running") and not allow_second:
                res["ok"] = False
                res["error"] = (res.get("error", "") + " Call again with start_another_editor=true to start "
                                "another Unreal Editor.")
            if isinstance(res, dict) and res.get("ok"):
                with self._lock:
                    self._started(st, st.reload_entity(key) or e, task, f"Unreal: {res.get('level', level)}")
            return res
        return self._job(f"Opening {e.name} in Unreal", work)

    def t_open_level_in_unreal(self, environment, project="", task="", start_another_editor=False):
        st = self._store(project)
        e = self._entity(st, environment, "environment")
        k = self._task(e, task) if task else ""
        return self._open_level(st, e, k, bool(start_another_editor))

    # --- publish and Unreal
    def t_list_unpublished(self, project=""):
        st = self._store(project)
        out = []
        items = list(st.assets.values()) + list(st.envs.values())
        for e in sorted(items, key=lambda a: a.name.lower()):
            for k, _t in e.tasks():
                if e.publish_status(k) == "changed":
                    out.append({"item": e.key, "name": e.name, "task": k, "label": e.task_label(k),
                                "work_file": e.work_file(k) or ""})
        return {"project": st.name, "count": len(out), "tasks": out}

    def t_publish(self, project="", items=None, item="", task="", comment="", paintings=None):
        st = self._store(project)
        want = list(items or [])
        if item or task:
            want.append({"item": item, "task": task})
        if not want:
            raise ToolError("Nothing to publish: give items, or item and task. list_unpublished shows what changed.")
        todo, problems = [], []
        for w in want:
            try:
                e = self._entity(st, w.get("item", ""))
                k = self._task(e, w.get("task", ""))
                if k == "CONCEPT":
                    have = concept.paintings(e.dir)
                    if not have:
                        raise ToolError(f"{e.name} has no concept paintings to publish.")
                    if paintings:
                        names = {os.path.basename(p).lower(): p for p in have}
                        missing = [n for n in paintings if n.lower() not in names]
                        if missing:
                            raise ToolError(f"{e.name} has no painting " + ", ".join(missing) + ".")
                        files = [names[n.lower()] for n in paintings]
                    else:
                        files = None
                    todo.append((e.key, e.name, e.dir, k, e.task_label(k), files))
                    continue
                if e.type != "asset":
                    raise ToolError(f"{e.name} is an environment: its steps are synced as levels, not published.")
                if not publish.part_of(k):
                    raise ToolError(f"{e.name} {e.task_label(k)} has nothing to publish (it is done in Unreal or "
                                    "synced as a level).")
                if k == "IMAGES" and not e.images():
                    raise ToolError(f"{e.name} has no images to publish: put them in {pc.images_dir(e.dir)}.")
                if publish.needs_blender(e.dir, k):
                    self._need_app("blender_exe", "Blender")
                    if not e.work_file(k):
                        raise ToolError(f"{e.name} {e.task_label(k)} has no work file to publish yet.")
                todo.append((e.key, e.name, e.dir, k, e.task_label(k), None))
            except ToolError as ex:
                problems.append(str(ex))
        if problems:
            raise ToolError("Nothing was published. " + " ".join(problems))
        root, user, note = st.root, st.user_name(st.user_id), (comment or "").strip()

        def work(log):
            results, ok_all = [], True
            for i, (key, name, edir, k, label, files) in enumerate(todo, 1):
                log(f"--- {i}/{len(todo)}: {name} {label}")
                try:
                    res = publish.publish_task(root, edir, k, comment=note, user=user, log=log, files=files)
                except Exception as ex:  # noqa: BLE001  (one failure must not stop the others)
                    res = {"ok": False, "message": str(ex)}
                ok_all = ok_all and bool(res.get("ok"))
                results.append({"item": key, "task": k, "ok": bool(res.get("ok")), "message": res.get("message"),
                                "unreal": res.get("unreal", ""), "unreal_ok": res.get("unreal_ok"),
                                "warnings": res.get("warnings") or [],
                                "errors": res.get("errors") or []})
            unreal_failed = sum(1 for r in results if r["ok"] and r["unreal_ok"] is False)
            return {"ok": ok_all, "published": sum(r["ok"] for r in results), "of": len(results),
                    "unreal_failed": unreal_failed, "results": results}
        title = (f"Publishing {todo[0][1]} {todo[0][4]}" if len(todo) == 1 else f"Publishing {len(todo)} files")
        return self._job(title, work)

    def t_push_to_unreal(self, item, task, project=""):
        st = self._store(project)
        e = self._entity(st, item, "asset")
        k = self._task(e, task)
        part = publish.part_of(k)
        if not part:
            raise ToolError(f"{e.name} {e.task_label(k)} has no publish to import.")
        self._need_uproject(st.root)
        root, edir = st.root, e.dir
        return self._job(f"Importing into Unreal: {e.name}",
                         lambda log: publish.update_unreal(root, edir, part, log=log))

    # --- Dev Tracker
    def _issue_row(self, st, i):
        out = {k: v for k, v in i.items() if not k.startswith("_")}
        out["assignee"] = st.user_name(i.get("assignee", ""))
        out["created_by"] = st.user_name(i.get("created_by", ""))
        return out

    def t_list_issues(self, project="", status="", type="", priority="", assignee="", milestone="", label="",
                      search="", include_closed=False):  # noqa: A002  (the issue field is called type)
        st = self._store(project)
        uid = self._user(st, assignee) if assignee else None
        q = (search or "").lower()
        out = []
        for i in st.issues():
            if status and i.get("status") != status:
                continue
            if not status and not include_closed and i.get("status") in ("done", "canceled"):
                continue
            if type and i.get("type") != type:
                continue
            if priority and i.get("priority") != priority:
                continue
            if uid is not None and i.get("assignee", "") != uid:
                continue
            if milestone and i.get("milestone") != milestone:
                continue
            if label and label not in (i.get("labels") or []):
                continue
            if q and q not in " ".join([i.get("key", ""), i.get("title", ""), i.get("description", "")]).lower():
                continue
            out.append(self._issue_row(st, i))
        return {"project": st.name, "count": len(out), "issues": out}

    def _issue_fields(self, st, a):
        f = {}
        for k, allowed in (("type", ISSUE_TYPE_IDS), ("status", ISSUE_STATUS_IDS), ("priority", ISSUE_PRIORITY_IDS)):
            if a.get(k) is not None:
                if a[k] not in allowed:
                    raise ToolError(f"Unknown {k} {a[k]!r}: use one of {', '.join(allowed)}.")
                f[k] = a[k]
        for k in ("title", "description", "milestone"):
            if a.get(k) is not None:
                f[k] = str(a[k])
        if a.get("assignee") is not None:
            f["assignee"] = self._user(st, a["assignee"])
        if a.get("labels") is not None:
            f["labels"] = [str(x) for x in a["labels"]]
        if a.get("assets") is not None:
            f["assets"] = [self._entity(st, x).key for x in a["assets"]]
        return f

    def t_create_issue(self, title, project="", **fields):
        st = self._store(project)
        if not title.strip():
            raise ToolError("The issue needs a title.")
        f = self._issue_fields(st, dict(fields, title=title.strip()))
        return self._issue_row(st, st.new_issue(**f))

    def t_update_issue(self, key, project="", **fields):
        st = self._store(project)
        issue = next((i for i in st.issues() if i.get("key", "").lower() == key.strip().lower()), None)
        if issue is None:
            raise ToolError(f"No issue {key} in {st.name}.")
        f = self._issue_fields(st, fields)
        if not f:
            raise ToolError("Nothing to change.")
        changed = [k for k, v in f.items() if issue.get(k) != v]
        issue.update(f)
        st.save_issue(issue, ", ".join(changed))
        return self._issue_row(st, issue)

    # --- jobs
    def t_job_status(self, job_id=""):
        if job_id:
            j = self.jobs.get(job_id)
            if j is None:
                raise ToolError(f"No job {job_id} (jobs are kept only while Claude keeps this server running).")
            return j.report()
        return {"jobs": [j.report() for j in self.jobs.values()]}
