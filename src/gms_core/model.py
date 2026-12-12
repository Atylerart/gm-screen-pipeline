"""Assets, environments and their tasks: categories, statuses, folders, work files and the json files.

asset.json (one per asset folder):
    {"schema": 1, "type": "asset", "name", "category", "kind": "library" | "unique", "environment",
     "mesh_type": "static" | "skeletal", "engine_name": "SM_<Name>", "texture_size", "texel_density_target",
     "description", "tags", "thumbnail", "created", "created_by", "updated",
     "tasks": {TASK: {"status", "assignee", "file", "updated"}},
     "exports": {...}, "publish": {TASK: {...}}, "ue": {"mesh", "dir", "skeleton", "anim_dir", "anims"}}
environment.json:
    {"schema": 1, "type": "environment", "name", "description", "created", "created_by", "updated",
     "tasks": {BLOCKOUT, LAYOUT, DRESSING, LIGHTING, POLISH}, "ue_level": "" (= <content root>/Maps/<Env>),
     "publish": {...}}
Work files: one per task, no version number (<Asset>_MDL.blend, <Asset>.spp, <Env>_Blockout.blend).
"""
import os
import re

from . import layout
from .util import now_iso, os_user, read_json, rel, update_json, write_json

SCHEMA_VERSION = 1
ASSET_JSON = "asset.json"
ENV_JSON = "environment.json"
THUMBNAIL_FILE = "thumbnail.png"

# ---------------------------------------------------------------------------
# Tasks
# ---------------------------------------------------------------------------
ASSET_TASKS = ["MDL", "TEX", "RIG", "ANIM"]
# Environment tasks in pipeline order: (id, label, short code, app). Blockout and Layout are Blender files; Set
# Dressing, Lighting and Polish happen in the environment's Unreal level.
ENV_TASKS = [
    ("BLOCKOUT", "Blockout",     "BLK", "blender"),
    ("LAYOUT",   "Layout",       "LAY", "blender"),
    ("DRESSING", "Set Dressing", "DRS", "unreal"),
    ("LIGHTING", "Lighting",     "LGT", "unreal"),
    ("POLISH",   "Polish",       "POL", "unreal"),
]
ENV_TASK_IDS = [t[0] for t in ENV_TASKS]
ENV_BLENDER_TASKS = [t[0] for t in ENV_TASKS if t[3] == "blender"]
ENV_UNREAL_TASKS = [t[0] for t in ENV_TASKS if t[3] == "unreal"]
TASK_ORDER = ASSET_TASKS + ENV_TASK_IDS
TASK_LABELS = {"MDL": "Modeling", "TEX": "Texturing", "RIG": "Rigging", "ANIM": "Animation"}
TASK_LABELS.update({t[0]: t[1] for t in ENV_TASKS})
TASK_CODES = {"MDL": "MDL", "TEX": "TEX", "RIG": "RIG", "ANIM": "ANM"}
TASK_CODES.update({t[0]: t[2] for t in ENV_TASKS})
TASK_APPS = {"MDL": "blender", "TEX": "painter", "RIG": "blender", "ANIM": "blender"}
TASK_APPS.update({t[0]: t[3] for t in ENV_TASKS})
PUBLISHED_TASKS = ("MDL", "RIG", "ANIM", "TEX", "BLOCKOUT", "LAYOUT")
UE_TASKS = ("MDL", "RIG", "ANIM", "TEX")       # tasks whose publish updates Unreal assets

# ---------------------------------------------------------------------------
# Categories: (id, label, default mesh type, tasks, has a model file)
# ---------------------------------------------------------------------------
CATEGORIES = [
    ("Character",    "Character",    "SKELETAL", ["MDL", "TEX", "RIG", "ANIM"], True),
    ("Weapon",       "Weapon",       "STATIC",   ["MDL", "TEX"],               True),
    ("Vehicle",      "Vehicle",      "STATIC",   ["MDL", "TEX"],               True),
    ("Prop",         "Prop",         "STATIC",   ["MDL", "TEX"],               True),
    ("Foliage",      "Foliage",      "STATIC",   ["MDL", "TEX"],               True),
    ("Rock",         "Rock",         "STATIC",   ["MDL", "TEX"],               True),
    ("Architecture", "Architecture", "STATIC",   ["MDL", "TEX"],               True),
    ("ModularKit",   "Modular Kit",  "STATIC",   ["MDL", "TEX"],               True),
    ("Terrain",      "Terrain",      "STATIC",   ["MDL", "TEX"],               True),
    ("Decal",        "Decal",        "STATIC",   ["TEX"],                      False),
    ("Material",     "Material",     "STATIC",   ["TEX"],                      False),
    ("VFXMesh",      "VFX Mesh",     "STATIC",   ["MDL", "TEX"],               True),
    ("Lighting",     "Lighting",     "STATIC",   [],                           False),
]
CATEGORY_IDS = [c[0] for c in CATEGORIES]
CATEGORY_LABEL = {c[0]: c[1] for c in CATEGORIES}
TEXTURE_SIZES = [512, 1024, 2048, 4096]
TEXEL_DENSITY_TARGET = 512

# ---------------------------------------------------------------------------
# Statuses: ShotGrid's set plus Kitsu's Retake. (id, label, short code, colour)
# ---------------------------------------------------------------------------
STATUSES = [
    ("not_started", "Not Started", "wtg", "#6b7280"),
    ("ready",       "Ready",       "rdy", "#14b8a6"),
    ("wip",         "In Progress", "ip",  "#3b82f6"),
    ("review",      "Review",      "rev", "#f59e0b"),
    ("retake",      "Retake",      "ret", "#ef4444"),
    ("approved",    "Approved",    "apr", "#22c55e"),
    ("on_hold",     "On Hold",     "hld", "#a855f7"),
    ("omitted",     "Omitted",     "omt", "#52525b"),
]
STATUS_IDS = [s[0] for s in STATUSES]
STATUS_LABEL = {s[0]: s[1] for s in STATUSES}
STATUS_CODE = {s[0]: s[2] for s in STATUSES}
STATUS_COLOR = {s[0]: s[3] for s in STATUSES}
STATUS_HELP = {
    "not_started": "Nobody has started this task yet. Waiting to be picked up.",
    "ready": "Everything this task needs is in place. An artist can start now.",
    "wip": "Someone is working on it right now.",
    "review": "Done for now and waiting for a lead to look at it.",
    "retake": "Reviewed and needs changes. Read the latest note, then fix it.",
    "approved": "Signed off. Only change it if a lead asks.",
    "on_hold": "Paused on purpose. Don't work on it until it is set back.",
    "omitted": "Cut from the project. Kept only for the record.",
}

NAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]*$")
TEX_FILE_RE = re.compile(r"^T_(?P<set>.+)_(?P<map>BC|N|ORM|E)\.(png|tga|tif|tiff|jpg|jpeg|exr)$", re.IGNORECASE)
IMAGE_EXT = (".png", ".jpg", ".jpeg", ".tga", ".tif", ".tiff", ".bmp", ".webp", ".exr")


def category(cat_id):
    for c in CATEGORIES:
        if c[0] == cat_id:
            return c
    return CATEGORIES[3]


def validate_name(name):
    """"" if the name is valid, else the reason."""
    if not name:
        return "The name is empty."
    if not NAME_RE.match(name):
        return "Start with a letter, then use only letters, digits and _."
    return ""


def engine_asset_name(name, mesh_type):
    return ("SK_" if str(mesh_type).upper() == "SKELETAL" else "SM_") + name


def tasks_for(cat_id, mesh_type):
    tasks = list(category(cat_id)[3])
    if str(mesh_type).upper() == "SKELETAL":
        tasks += [t for t in ("RIG", "ANIM") if t not in tasks]
    return tasks


def env_task(task_id):
    for t in ENV_TASKS:
        if t[0] == task_id:
            return t
    return (task_id, task_id.title(), task_id[:3], "blender")


def rollup_status(statuses):
    """Asset status from its task statuses (ShotGrid style). Omitted tasks are ignored."""
    active = [s for s in statuses if s != "omitted"]
    if not statuses:
        return "not_started"
    if not active:
        return "omitted"
    if all(s == "approved" for s in active):
        return "approved"
    for s in ("retake", "review"):
        if s in active:
            return s
    if "wip" in active or "approved" in active:
        return "wip"
    if all(s == "on_hold" for s in active):
        return "on_hold"
    if "ready" in active:
        return "ready"
    if "on_hold" in active:
        return "on_hold"
    return "not_started"


# ---------------------------------------------------------------------------
# Finding things
# ---------------------------------------------------------------------------
def entity_json_path(entity_dir):
    """asset.json or environment.json of a folder, or ""."""
    for n in (ASSET_JSON, ENV_JSON):
        p = os.path.join(entity_dir, n)
        if os.path.isfile(p):
            return p
    return ""


def entity_kind(entity_dir):
    """"asset", "environment" or ""."""
    p = entity_json_path(entity_dir)
    return "" if not p else ("environment" if os.path.basename(p) == ENV_JSON else "asset")


def entity_data(entity_dir):
    return read_json(entity_json_path(entity_dir), {}) or {} if entity_dir else {}


def entity_name(entity_dir, data=None):
    data = data if data is not None else entity_data(entity_dir)
    return data.get("name") or os.path.basename(os.path.normpath(entity_dir))


def find_entity_dir(path, stop_at=""):
    """Nearest folder at or above path with an asset.json or environment.json, or ""."""
    if not path:
        return ""
    d = path if os.path.isdir(path) else os.path.dirname(path)
    d = os.path.normpath(os.path.abspath(d))
    for _ in range(12):
        if entity_json_path(d):
            return d
        if stop_at and os.path.normcase(d) == os.path.normcase(os.path.normpath(stop_at)):
            break
        parent = os.path.dirname(d)
        if parent == d:
            break
        d = parent
    return ""


def find_asset_dir(path):
    d = find_entity_dir(path)
    return d if d and entity_kind(d) == "asset" else ""


def find_env_dir(path):
    d = find_entity_dir(path)
    return d if d and entity_kind(d) == "environment" else ""


def task_of_path(path):
    """(entity_dir, task) of a work file, from the folder it is in; ("", "") outside a task folder and inside
    Publish / .local."""
    ed = find_entity_dir(path)
    if not ed:
        return "", ""
    lay = layout.for_path(ed)
    parts = rel(path, ed).split("/")
    if len(parts) < 2 or parts[0] in (lay.publish, layout.LOCAL_DIR) or parts[0].startswith(".gms_"):
        return ed, ""
    task = lay.task_of_folder(parts[0])
    kind = entity_kind(ed)
    if (kind == "asset" and task not in ASSET_TASKS) or (kind == "environment" and task not in ENV_BLENDER_TASKS):
        task = ""
    return ed, task


def asset_dir_for(root, name, cat_id, env=""):
    lay = layout.load(root)
    if env:
        return os.path.join(root, lay.environments, env, lay.env_assets, name)
    return os.path.join(root, lay.assets, cat_id, name)


def env_dir_for(root, env):
    return os.path.join(root, layout.load(root).environments, env)


def iter_assets(root):
    """Every asset folder of a project: shared assets and environment assets."""
    lay = layout.load(root)
    bases = [os.path.join(root, lay.assets)]
    for env_dir in iter_envs(root):
        bases.append(os.path.join(env_dir, lay.env_assets))
    for base in bases:
        if not os.path.isdir(base):
            continue
        for dirpath, dirnames, filenames in os.walk(base):
            if ASSET_JSON in filenames:
                yield dirpath
                dirnames[:] = []
            else:
                dirnames[:] = sorted(d for d in dirnames if not d.startswith("."))


def iter_envs(root):
    base = os.path.join(root, layout.load(root).environments)
    if not os.path.isdir(base):
        return
    for n in sorted(os.listdir(base)):
        d = os.path.join(base, n)
        if os.path.isfile(os.path.join(d, ENV_JSON)):
            yield d


# ---------------------------------------------------------------------------
# Folders and work files of one asset / environment
# ---------------------------------------------------------------------------
def task_dir(entity_dir, task):
    return layout.for_path(entity_dir).task_dir(entity_dir, task)


def ref_dir(entity_dir):
    return os.path.join(entity_dir, layout.for_path(entity_dir).ref)


def local_dir(entity_dir, *sub):
    """<entity>/.local/...: this person's own output, never shared."""
    return os.path.join(entity_dir, layout.LOCAL_DIR, *sub)


def export_dir(asset_dir):
    """Mesh / animation exports for Live update UE (per person)."""
    return local_dir(asset_dir, layout.EXPORT_SUBDIR)


def tex_export_dir(asset_dir):
    """Painter's T_<Set>_<Map> exports (per person)."""
    return local_dir(asset_dir, layout.TEXTURES_SUBDIR)


def task_file(asset_dir, task, name=None, ext="blend"):
    """Work file of an asset task: <Task>/<Asset>_<Task>.<ext>."""
    name = name or entity_name(asset_dir)
    lay = layout.for_path(asset_dir)
    return os.path.join(lay.task_dir(asset_dir, task), f"{lay.asset_file(name, task)}.{ext}")


def env_task_file(env_dir, task, name=None):
    """Blender work file of an environment task: <Env>/<Blockout|Layout>/<Env>_<Task>.blend."""
    name = name or entity_name(env_dir)
    lay = layout.for_path(env_dir)
    return os.path.join(lay.task_dir(env_dir, task), f"{lay.env_file(name, env_task(task)[1])}.blend")


def work_file(entity_dir, task):
    """Work file of any Blender / Painter task (it may not exist yet)."""
    if entity_kind(entity_dir) == "environment":
        return env_task_file(entity_dir, task) if task in ENV_BLENDER_TASKS else ""
    if task == "TEX":
        return painter_project(entity_dir)
    return task_file(entity_dir, task)


def existing_work_file(entity_dir, task):
    f = work_file(entity_dir, task)
    return f if f and os.path.isfile(f) else ""


def painter_project(asset_dir, name=None):
    name = name or entity_name(asset_dir)
    lay = layout.for_path(asset_dir)
    return os.path.join(lay.task_dir(asset_dir, "TEX"), lay.painter_file(name) + ".spp")


def designer_dir(asset_dir):
    return os.path.join(task_dir(asset_dir, "TEX"), layout.TEX_DESIGNER_DIR)


def latest_sbs(asset_dir):
    d = designer_dir(asset_dir)
    try:
        files = [os.path.join(d, f) for f in os.listdir(d) if f.lower().endswith(".sbs")]
    except OSError:
        return ""
    return max(files, key=os.path.getmtime) if files else ""


def painter_job_path(asset_dir):
    return os.path.join(task_dir(asset_dir, "TEX"), layout.PIPELINE_DIR, "painter_job.json")


def asset_folders(asset_dir_or_root, cat_id, mesh_type):
    """Folders inside a new asset, relative to it."""
    lay = layout.for_path(asset_dir_or_root)
    tasks = tasks_for(cat_id, mesh_type)
    folders = [lay.ref] + [lay.task_folder(t) for t in tasks]
    if "TEX" in tasks:
        tex = lay.task_folder("TEX")
        folders += [f"{tex}/{layout.TEX_BAKE_DIR}", f"{tex}/{layout.PIPELINE_DIR}"]
        if cat_id == "Material":
            folders.append(f"{tex}/{layout.TEX_DESIGNER_DIR}")
    return folders


def texture_sets(asset_dir, folder=None):
    """{set: {map: path}} of the T_<Set>_<Map> files in a folder (default: this person's Painter exports)."""
    d = folder or tex_export_dir(asset_dir)
    sets = {}
    try:
        names = sorted(os.listdir(d))
    except OSError:
        return sets
    for f in names:
        m = TEX_FILE_RE.match(f)
        if m:
            sets.setdefault(m.group("set"), {})[m.group("map").upper()] = os.path.join(d, f)
    return sets


# ---------------------------------------------------------------------------
# Creating
# ---------------------------------------------------------------------------
def new_task_entry(status="not_started", assignee=""):
    return {"status": status, "assignee": assignee, "file": "", "updated": ""}


def new_asset_json(name, cat_id, mesh_type, env="", tex_size=2048, user=None, description="", assignee=""):
    t = now_iso()
    return {
        "schema": SCHEMA_VERSION, "type": "asset", "name": name, "category": cat_id,
        "kind": "unique" if env else "library", "environment": env or "",
        "mesh_type": str(mesh_type).lower(),
        "engine_name": engine_asset_name(name, mesh_type) if category(cat_id)[4] else "",
        "texture_size": int(tex_size), "texel_density_target": TEXEL_DENSITY_TARGET,
        "description": description, "tags": [], "created": t, "created_by": user or os_user(), "updated": t,
        "tasks": {k: new_task_entry(assignee=assignee) for k in tasks_for(cat_id, mesh_type)},
        "exports": {},
    }


def new_env_json(name, user=None, description="", assignee=""):
    t = now_iso()
    return {
        "schema": SCHEMA_VERSION, "type": "environment", "name": name, "description": description,
        "created": t, "created_by": user or os_user(), "updated": t,
        "tasks": {k: new_task_entry(assignee=assignee) for k in ENV_TASK_IDS},
        "ue_level": "",
    }


def create_asset(root, name, cat_id, mesh_type, env="", tex_size=2048, user=None, description="", assignee=""):
    """Folders + asset.json. Returns the asset folder. Raises ValueError / FileExistsError / OSError."""
    err = validate_name(name)
    if err:
        raise ValueError(err)
    if cat_id not in CATEGORY_IDS:
        raise ValueError(f"Unknown category {cat_id}")
    if env and not os.path.isfile(os.path.join(env_dir_for(root, env), ENV_JSON)):
        raise ValueError(f"The environment {env} does not exist.")
    d = asset_dir_for(root, name, cat_id, env)
    if os.path.exists(d):
        raise FileExistsError(d)
    for f in asset_folders(root, cat_id, mesh_type):
        os.makedirs(os.path.join(d, *f.split("/")), exist_ok=True)
    write_json(os.path.join(d, ASSET_JSON),
               new_asset_json(name, cat_id, mesh_type, env, tex_size, user, description, assignee))
    return d


def create_env(root, name, user=None, description="", assignee=""):
    """Folders + environment.json. Returns the environment folder."""
    err = validate_name(name)
    if err:
        raise ValueError(err)
    d = env_dir_for(root, name)
    if os.path.exists(d):
        raise FileExistsError(d)
    lay = layout.load(root)
    for sub in (lay.task_folder("BLOCKOUT"), lay.task_folder("LAYOUT"), lay.env_assets, lay.ref):
        os.makedirs(os.path.join(d, sub), exist_ok=True)
    write_json(os.path.join(d, ENV_JSON), new_env_json(name, user, description, assignee))
    return d


# ---------------------------------------------------------------------------
# Changing
# ---------------------------------------------------------------------------
def update_entity(entity_dir, fn):
    path = entity_json_path(entity_dir)
    if not path:
        raise OSError(f"No asset.json or environment.json in {entity_dir}")
    return update_json(path, fn)


def set_task(entity_dir, task, status=None, file_path=None, assignee=None):
    """Change one task. Returns a copy of the task as it was."""
    before = {}

    def fn(data):
        t = data.setdefault("tasks", {}).setdefault(task, new_task_entry())
        before.update(t)
        if status is not None:
            t["status"] = status
        if assignee is not None:
            t["assignee"] = assignee
        if file_path:
            t["file"] = rel(file_path, entity_dir)
        t["updated"] = now_iso()

    update_entity(entity_dir, fn)
    return before


def record_export(asset_dir, key, value):
    return update_entity(asset_dir, lambda d: d.setdefault("exports", {}).__setitem__(key, value))


# ---------------------------------------------------------------------------
# What the team knows about a task (Blender panel)
# ---------------------------------------------------------------------------
def note_key(root, entity_dir):
    """Folder name of an item's notes in .gmscreen/notes."""
    return re.sub(r"[^A-Za-z0-9_.-]", "__", rel(entity_dir, root))


def task_info(root, entity_dir, task=""):
    """{"status", "assignee" (name), "note": {"author", "time", "text"} | None} for the Blender panel."""
    from . import project
    out = {"status": "", "assignee": "", "note": None}
    try:
        data = entity_data(entity_dir)
        t = (data.get("tasks") or {}).get(task) or {}
        team = project.users(root)
        out["status"] = t.get("status", "")
        out["assignee"] = project.user_name(root, t.get("assignee", ""), team)
        nd = os.path.join(root, layout.GMS_DIR, "notes", note_key(root, entity_dir))
        best = None
        for fn in (os.listdir(nd) if os.path.isdir(nd) else []):
            if not fn.lower().endswith(".json"):
                continue
            n = read_json(os.path.join(nd, fn))
            if not isinstance(n, dict) or (task and n.get("task") not in ("", None, task)):
                continue
            if best is None or n.get("time", "") > best.get("time", ""):
                best = n
        if best:
            out["note"] = {"author": project.user_name(root, best.get("author", ""), team),
                           "time": best.get("time", ""), "text": best.get("text", "")}
    except (OSError, ValueError, AttributeError):
        pass
    return out
