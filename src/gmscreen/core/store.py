"""The project in memory. Everything the window reads or writes goes through Store.

Files (shared with the team through the project folder):
    asset.json / environment.json   written by GM's Screen and the Blender / Painter plugins (gms_core.model)
    .gmscreen/project.json, users.json
    .gmscreen/issues/<KEY>.json, notes/<item>/<time>_<user>.json, activity/<user>.jsonl
One file per item or per writer, so merges rarely conflict.

Reading never blocks the window (shared and cloud drives can take seconds per folder):
- build_snapshot() reads the whole project on the scan thread: one listing per folder, several folders at a time,
  json files only when their date or size changed.
- apply_snapshot() swaps the result in on the UI thread. Views only read memory.
- scan_signature() is the cheap change check for polling (folder listings only).
Writes happen on the UI thread; each write bumps a counter so a snapshot read before it is not applied over it.
"""
import glob
import json
import os
import re
import shutil
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed

from gms_core import layout, model, project, publish
from gms_core.util import now_iso, os_user, read_json, rel, write_json

from .listing import Listing, file_stamp, list_dir, read_json_entry

ISSUES_DIR, NOTES_DIR, ACTIVITY_DIR = "issues", "notes", project.ACTIVITY_DIR
USER_COLORS = ["#3b82f6", "#22c55e", "#f59e0b", "#ef4444", "#a855f7", "#14b8a6", "#ec4899", "#84cc16"]
SCAN_THREADS = 8

# Dev tracker (Jira / Linear conventions)
ISSUE_TYPES = [("bug", "Bug", "#ef4444"), ("feature", "Feature", "#8b5cf6"),
               ("task", "Task", "#3b82f6"), ("chore", "Chore", "#6b7280")]
ISSUE_STATUSES = [("backlog", "Backlog", "#52525b"), ("todo", "Todo", "#a1a1aa"),
                  ("in_progress", "In Progress", "#3b82f6"), ("in_review", "In Review", "#f59e0b"),
                  ("done", "Done", "#22c55e"), ("canceled", "Canceled", "#3f3f46")]
ISSUE_PRIORITIES = [("urgent", "Urgent", "#ef4444"), ("high", "High", "#f97316"),
                    ("medium", "Medium", "#eab308"), ("low", "Low", "#3b82f6"),
                    ("none", "No priority", "#6b7280")]
ISSUE_TYPE_LABEL = {k: v for k, v, _ in ISSUE_TYPES}
ISSUE_STATUS_LABEL = {k: v for k, v, _ in ISSUE_STATUSES}
ISSUE_PRIORITY_LABEL = {k: v for k, v, _ in ISSUE_PRIORITIES}
ISSUE_COLORS = {k: c for k, _, c in ISSUE_TYPES + ISSUE_STATUSES + ISSUE_PRIORITIES}


class ScanCancelled(Exception):
    pass


def listing_key(entries):
    return None if entries is None else tuple(sorted(entries.values()))


class Recorder:
    """list_dir for one scan: keeps every listing (for the change signature and fingerprint) and stops the scan
    when cancelled() turns true. Thread safe."""

    def __init__(self, cancelled=None):
        self.cancelled = cancelled
        self.listings = {}
        self._lock = threading.Lock()
        self.count = 0

    def __call__(self, path):
        if self.cancelled is not None and self.cancelled():
            raise ScanCancelled()
        ents = list_dir(path)
        with self._lock:
            self.listings[path] = ents
            self.count += 1
        return ents

    def get(self, path):
        return self.listings[path] if path in self.listings else self(path)

    def fingerprint(self):
        return hash(tuple(sorted((p, listing_key(e)) for p, e in self.listings.items())))


# ---------------------------------------------------------------------------
# Entity: an asset or an environment
# ---------------------------------------------------------------------------
class Entity:
    def __init__(self, root, folder, data, kind, mtime=None):
        self.root = root
        self.dir = folder
        self.data = data
        self.type = kind                       # "asset" | "environment"
        self.key = rel(folder, root)           # e.g. Props/Prop/Crate
        self.name = data.get("name") or os.path.basename(folder)
        self.json_path = os.path.join(folder, model.ASSET_JSON if kind == "asset" else model.ENV_JSON)
        if mtime is None:
            st = file_stamp(self.json_path)
            mtime = st[0] if st else 0
        self.mtime = mtime
        self.scanned = False                   # True: the file lists come from scan_files()
        self._work = {}                        # task -> work file path (existing only)
        self._files = {}                       # path -> (mtime, size)
        self._custom_thumb = None
        self._ref_image = None
        self._tex_sets = None
        self._thumbs = None
        self._pub = None                       # part -> publish status ("" -> the whole asset)

    def reload_json(self):
        data = read_json(self.json_path)
        if isinstance(data, dict):
            self.data = data
            self.name = data.get("name") or os.path.basename(self.dir)
            self._thumbs = None
            self._pub = None
        return self

    def mark_new(self):
        self.scanned = True
        self._tex_sets = {}
        self._thumbs = None
        self._pub = {}

    # --- fields
    @property
    def category(self):
        return self.data.get("category", "") if self.type == "asset" else "Environment"

    @property
    def environment(self):
        return self.data.get("environment", "") if self.type == "asset" else self.name

    @property
    def mesh_type(self):
        return self.data.get("mesh_type", "static")

    @property
    def description(self):
        return self.data.get("description", "")

    @property
    def tags(self):
        return self.data.get("tags", [])

    @property
    def updated(self):
        return self.data.get("updated", "")

    def tasks(self):
        """Ordered [(task_id, dict)]."""
        t = self.data.get("tasks", {})
        known = model.ENV_TASK_IDS if self.type == "environment" else model.ASSET_TASKS
        order = [k for k in known if k in t] + [k for k in t if k not in known]
        return [(k, t[k]) for k in order]

    def task(self, task_id):
        return dict(self.tasks()).get(task_id)

    def status(self):
        return model.rollup_status([t.get("status", "not_started") for _, t in self.tasks()])

    def assignees(self):
        return sorted({t.get("assignee") for _, t in self.tasks() if t.get("assignee")})

    def has_model(self):
        return self.type == "asset" and model.category(self.category)[4]

    def type_label(self):
        return "Environment" if self.type != "asset" else model.category(self.category)[1]

    def task_label(self, task_id):
        if self.type == "environment":
            return model.env_task(task_id)[1]
        return model.TASK_LABELS.get(task_id, task_id)

    def task_code(self, task_id):
        if self.type == "environment":
            return model.env_task(task_id)[2]
        return model.TASK_CODES.get(task_id, task_id)

    def task_app(self, task_id):
        """blender | painter | unreal."""
        if self.type == "environment":
            return model.env_task(task_id)[3]
        return model.TASK_APPS.get(task_id, "blender")

    def publish_status(self, task_id=""):
        """none | placeholder | current | changed for a task's part (task_id) or the whole asset ("" for
        environments and Unreal tasks). Read on the scan thread (it may hash the source file)."""
        if self.type != "asset":
            return ""
        if self._pub is None:
            self._read_publish()
        if not task_id:
            return self._pub.get("", "")
        return self._pub.get(publish.part_of(task_id), "")

    def publish_tip(self, task_id):
        part = publish.part_of(task_id)
        return publish.status_tip(self.dir, part, self.data) if part and self.type == "asset" else ""

    def _read_publish(self):
        pub = {}
        if self.type == "asset":
            for t, _ in self.tasks():
                part = publish.part_of(t)
                if part and part not in pub:
                    pub[part] = publish.status(self.dir, part, self.data)
            pub[""] = publish.combine(list(pub.values()))
        self._pub = pub

    # --- files
    def work_file(self, task_id):
        """The task's work file if it exists, else ""."""
        if self.scanned:
            return self._work.get(task_id, "")
        return model.existing_work_file(self.dir, task_id)

    def designer_graph(self):
        return model.latest_sbs(self.dir) if self.type == "asset" else ""

    def file_info(self, path):
        info = self._files.get(path)
        if info is None and not self.scanned:
            info = file_stamp(path)
        return info

    def texture_sets(self):
        """{set: {map: path}}: this person's Painter exports."""
        if self._tex_sets is None:
            return model.texture_sets(self.dir) if self.type == "asset" else {}
        return self._tex_sets

    def _first_ref_image(self):
        if self.scanned:
            return self._ref_image
        ref = model.ref_dir(self.dir)
        if os.path.isdir(ref):
            for f in sorted(os.listdir(ref)):
                if f.lower().endswith(model.IMAGE_EXT) and not f.lower().endswith(".exr"):
                    path = os.path.join(ref, f)
                    return path, file_stamp(path)
        return None

    def _custom(self):
        if self.scanned:
            return self._custom_thumb
        t = os.path.join(self.dir, model.THUMBNAIL_FILE)
        st = file_stamp(t)
        return (t, st) if st else None

    def _src(self, kind, path):
        st = self.file_info(path)
        return (kind, path, st) if st else None

    def thumbnail_sources(self):
        """Candidate images, best first, as (kind, path, (mtime, size)): thumbnail.png, the work file's preview,
        the BC texture, the first reference image."""
        if self._thumbs is not None:
            return self._thumbs
        out = []
        c = self._custom()
        if c:
            out.append(("image",) + c)
        for task in (("MDL", "RIG", "ANIM") if self.type == "asset" else ("LAYOUT", "BLOCKOUT")):
            f = self.work_file(task)
            if f:
                out.append(self._src("blend", f))
                break
        for s in self.texture_sets().values():
            if "BC" in s:
                out.append(self._src("image", s["BC"]))
                break
        r = self._first_ref_image()
        if r and r[1]:
            out.append(("image",) + r)
        out = [x for x in out if x]
        if self.scanned:
            self._thumbs = out
        return out

    def scan_files(self, lister=list_dir, entries=None):
        """Work files, textures, refs and the thumbnail, one listing per folder (scan thread)."""
        entries = entries if entries is not None else (lister(self.dir) or Listing())
        self._work, self._files = {}, {}
        lay = layout.for_path(self.dir)
        t = entries.file(model.THUMBNAIL_FILE)
        self._custom_thumb = (os.path.join(self.dir, t.name), (t.mtime, t.size)) if t else None
        listed = {}

        def sub(*names):
            path, ents = self.dir, entries
            for n in names:
                en = ents.folder(n) if ents else None
                if en is None:
                    return os.path.join(self.dir, *names), None
                path = os.path.join(path, en.name)
                if path not in listed:
                    listed[path] = lister(path)
                ents = listed[path]
            return path, ents

        def files(folder, ents, test):
            out = []
            for en in (ents or {}).values():
                if not en.is_dir and test(en.name):
                    p = os.path.join(folder, en.name)
                    self._files[p] = (en.mtime, en.size)
                    out.append((en.name, p))
            return out

        tasks = model.ENV_BLENDER_TASKS if self.type == "environment" else model.ASSET_TASKS
        for task in tasks:
            target = model.work_file(self.dir, task)
            if not target:
                continue
            folder, ents = sub(*rel(os.path.dirname(target), self.dir).split("/"))
            hit = ents.file(os.path.basename(target)) if ents else None
            if hit:
                p = os.path.join(folder, hit.name)
                self._files[p] = (hit.mtime, hit.size)
                self._work[task] = p
        if self.type == "asset":
            efolder, eents = sub(layout.LOCAL_DIR, layout.TEXTURES_SUBDIR) if entries.folder(layout.LOCAL_DIR) \
                else (None, None)
            sets = {}
            for name, p in sorted(files(efolder, eents, lambda n: bool(model.TEX_FILE_RE.match(n)))):
                m = model.TEX_FILE_RE.match(name)
                sets.setdefault(m.group("set"), {})[m.group("map").upper()] = p
            self._tex_sets = sets
        else:
            self._tex_sets = {}
        rfolder, rents = sub(lay.ref)
        refs = sorted(files(rfolder, rents, lambda n: n.lower().endswith(model.IMAGE_EXT)
                            and not n.lower().endswith(".exr")))
        self._ref_image = (refs[0][1], self._files[refs[0][1]]) if refs else None
        self._read_publish()
        self.scanned = True
        self._thumbs = None
        self.thumbnail_sources()
        return self


class Snapshot:
    """What build_snapshot() read; apply_snapshot() swaps it in on the UI thread."""

    def __init__(self, gen):
        self.gen = gen
        self.assets, self.envs = {}, {}
        self.activity = None
        self.notes = None
        self.issues = None
        self.sig = None
        self.fingerprint = None
        self.complete = False
        self.done = self.total = 0
        self.folders = 0
        self.seconds = 0.0

    def partial_copy(self):
        s = Snapshot(self.gen)
        s.assets, s.envs = dict(self.assets), dict(self.envs)
        s.activity, s.notes, s.issues = self.activity, self.notes, self.issues
        s.done, s.total = self.done, self.total
        return s


# ---------------------------------------------------------------------------
# Store
# ---------------------------------------------------------------------------
class Store:
    def __init__(self, root, user_id=None):
        self.root = os.path.normpath(os.path.abspath(root))
        self.gms = os.path.join(self.root, layout.GMS_DIR)
        if not os.path.isfile(project.config_path(self.root)):
            project.create(self.root, os.path.basename(self.root))
        project.ensure_folders(self.root)
        self.config = project.config(self.root)
        self.users = {u["id"]: u for u in project.users(self.root)}
        self.user_id = user_id if user_id in self.users else None
        self.assets, self.envs = {}, {}
        self.loaded = False
        self.read_on_demand = True   # False in the app: before the first snapshot, notes / activity are empty
        self.sig = None
        self.fingerprint = None
        self._gen = 0
        self._activity = None
        self._notes = None
        self._issues = None
        self._json_cache = {}
        self._jsonl_cache = {}

    # --- config
    @property
    def name(self):
        return self.config.get("name", os.path.basename(self.root))

    @property
    def layout(self):
        return layout.load(self.root)

    def save_config(self):
        project.save_config(self.root, self.config)

    # --- users
    def save_users(self):
        project.save_users(self.root, sorted(self.users.values(), key=lambda u: u["id"]))

    def add_user(self, name, role="", user_id=None):
        uid = user_id or re.sub(r"[^a-z0-9_]", "", name.lower().replace(" ", "_")) or "user"
        base, n = uid, 2
        while uid in self.users:
            uid, n = f"{base}{n}", n + 1
        initials = "".join(w[0] for w in name.split()[:2]).upper() or uid[:2].upper()
        self.users[uid] = {"id": uid, "name": name, "initials": initials, "role": role,
                           "color": USER_COLORS[len(self.users) % len(USER_COLORS)], "active": True}
        self.save_users()
        return uid

    def ensure_current_user(self):
        """Pick or create this computer's user (OS login name)."""
        if self.user_id in self.users:
            return self.user_id
        login = os_user().lower()
        for uid, u in self.users.items():
            if uid == login or u.get("os_login", "").lower() == login:
                self.user_id = uid
                return uid
        self.user_id = self.add_user(os_user(), user_id=re.sub(r"[^a-z0-9_]", "", login) or "user")
        self.users[self.user_id]["os_login"] = login
        self.save_users()
        return self.user_id

    def user_name(self, uid):
        u = self.users.get(uid)
        return u["name"] if u else (uid or "")

    # --- reading (scan thread)
    def _entity_folders(self, lister):
        lay = self.layout

        def subdirs(path):
            ents = lister(path)
            return [os.path.join(path, e.name) for e in sorted((ents or {}).values())
                    if e.is_dir and not e.name.startswith(".")]

        out = []
        for c in subdirs(os.path.join(self.root, lay["props"])):
            out += [("asset", a) for a in subdirs(c)]
        for role in ("characters", "materials"):
            out += [("asset", a) for a in subdirs(os.path.join(self.root, lay[role]))]
        out += [("environment", e) for e in subdirs(os.path.join(self.root, lay.environments))]
        return out

    def _scan_entity_folder(self, kind, folder, lister):
        """[Entity] in one folder; an environment folder also yields its own assets."""
        ents = lister(folder)
        if ents is None:
            return []
        out = []
        j = ents.file(model.ENV_JSON if kind == "environment" else model.ASSET_JSON)
        if j:
            data = read_json_entry(os.path.join(folder, j.name), j, self._json_cache)
            if isinstance(data, dict):
                out.append(Entity(self.root, folder, data, kind, mtime=j.mtime).scan_files(lister, ents))
        if kind == "environment":            # the environment's own assets: its sub-folders with an asset.json
            skip = self.layout.reserved()
            for x in sorted(ents.values()):
                if x.is_dir and not x.name.startswith(".") and x.name.lower() not in skip:
                    out += self._scan_entity_folder("asset", os.path.join(folder, x.name), lister)
        return out

    def _read_activity(self, lister):
        d = os.path.join(self.gms, ACTIVITY_DIR)
        out = []
        for en in sorted((lister(d) or {}).values()):
            if en.is_dir or not en.name.lower().endswith(".jsonl"):
                continue
            path = os.path.join(d, en.name)
            hit = self._jsonl_cache.get(path)
            if hit and hit[0] == en.mtime and hit[1] == en.size:
                out += hit[2]
                continue
            rows = []
            try:
                with open(path, "r", encoding="utf-8") as f:
                    for line in f:
                        try:
                            e = json.loads(line)
                        except ValueError:
                            continue
                        if isinstance(e, dict):
                            rows.append(e)
            except OSError:
                continue
            self._jsonl_cache[path] = (en.mtime, en.size, rows)
            out += rows
        out.sort(key=lambda e: e.get("time", ""), reverse=True)
        return out

    def _read_note_folder(self, sub, lister):
        sd = os.path.join(self.gms, NOTES_DIR, sub)
        notes = []
        for en in sorted((lister(sd) or {}).values()):
            if en.is_dir or not en.name.lower().endswith(".json"):
                continue
            path = os.path.join(sd, en.name)
            n = read_json_entry(path, en, self._json_cache)
            if isinstance(n, dict) and n:
                n["_path"] = path
                notes.append(n)
        return sorted(notes, key=lambda n: n.get("time", ""))

    def _read_issues(self, lister):
        d = os.path.join(self.gms, ISSUES_DIR)
        out = []
        for en in (lister(d) or {}).values():
            if en.is_dir or not en.name.lower().endswith(".json"):
                continue
            i = read_json_entry(os.path.join(d, en.name), en, self._json_cache)
            if isinstance(i, dict) and i.get("key"):
                out.append(i)
        return sorted(out, key=lambda i: self._issue_num(i["key"]))

    def build_snapshot(self, progress=None, partial=None, cancelled=None, threads=SCAN_THREADS):
        """Read the whole project (scan thread). progress(done, total) after each item; partial(snapshot) about
        once a second (first load of a big project). Raises ScanCancelled when cancelled() turns true."""
        t0 = time.monotonic()
        snap = Snapshot(self._gen)
        rec = Recorder(cancelled)
        last = [time.monotonic()]

        def run(pool, jobs, take):
            futures = {pool.submit(fn, *args): tag for tag, fn, args in jobs}
            try:
                for f in as_completed(futures):
                    take(futures[f], f.result())
            except BaseException:
                for f in futures:
                    f.cancel()
                raise

        with ThreadPoolExecutor(max_workers=max(1, threads), thread_name_prefix="gms-scan") as pool:
            gms = rec(self.gms) or Listing()
            snap.activity = self._read_activity(rec)
            snap.issues = self._read_issues(rec)
            notes = {}
            if gms.folder(NOTES_DIR):
                subs = [e.name for e in sorted((rec(os.path.join(self.gms, NOTES_DIR)) or {}).values()) if e.is_dir]
                run(pool, [(s, self._read_note_folder, (s, rec)) for s in subs],
                    lambda sub, res: notes.__setitem__(sub, res))
            snap.notes = notes
            jobs = [((kind, folder), self._scan_entity_folder, (kind, folder, rec))
                    for kind, folder in self._entity_folders(rec)]
            snap.total = len(jobs)

            def take(_tag, res):
                for ent in res:
                    (snap.envs if ent.type == "environment" else snap.assets)[ent.key] = ent
                snap.done += 1
                if progress is not None:
                    progress(snap.done, snap.total)
                if partial is not None and time.monotonic() - last[0] > 1.0:
                    last[0] = time.monotonic()
                    partial(snap.partial_copy())

            run(pool, jobs, take)

        snap.assets = dict(sorted(snap.assets.items()))
        snap.envs = dict(sorted(snap.envs.items()))
        snap.sig = self._signature(rec.get, threads=1)
        snap.fingerprint = rec.fingerprint()
        snap.folders = rec.count
        snap.seconds = time.monotonic() - t0
        snap.complete = True
        return snap

    def apply_snapshot(self, snap):
        """UI thread. False when a write happened after the snapshot started."""
        if snap.gen != self._gen:
            return False
        self.assets, self.envs = snap.assets, snap.envs
        if snap.activity is not None:
            self._activity = list(snap.activity)
        if snap.notes is not None:
            self._notes = snap.notes
        if snap.issues is not None:
            self._issues = snap.issues
        if snap.complete:
            self.sig = snap.sig
            self.fingerprint = snap.fingerprint
            self.loaded = True
        return True

    def scan(self):
        """Synchronous read (scripts and tests)."""
        snap = self.build_snapshot()
        snap.gen = self._gen
        self.apply_snapshot(snap)
        return self.assets, self.envs

    def _signature(self, lister, threads=SCAN_THREADS):
        """Change check: listings of .gmscreen and the asset / environment folders."""
        parts = []

        def recorder(out):
            def L(path):
                ents = lister(path)
                out.append((path, listing_key(ents)))
                return ents
            return L

        L = recorder(parts)
        g = L(self.gms) or Listing()
        for sub in (ISSUES_DIR, ACTIVITY_DIR, NOTES_DIR):
            if g.folder(sub):
                L(os.path.join(self.gms, sub))
        units = self._entity_folders(L)
        skip = self.layout.reserved()

        def unit_parts(unit):
            kind, folder = unit
            out = []
            L2 = recorder(out)
            ents = L2(folder)
            if kind == "environment" and ents:
                for x in sorted(ents.values()):
                    if x.is_dir and not x.name.startswith(".") and x.name.lower() not in skip:
                        L2(os.path.join(folder, x.name))
            return out

        if threads > 1 and len(units) > 4:
            with ThreadPoolExecutor(max_workers=threads, thread_name_prefix="gms-poll") as pool:
                for res in pool.map(unit_parts, units):
                    parts += res
        else:
            for u in units:
                parts += unit_parts(u)
        return hash(tuple(parts))

    def scan_signature(self, cancelled=None):
        return self._signature(Recorder(cancelled))

    def entity(self, key):
        return self.assets.get(key) or self.envs.get(key)

    def entity_for_path(self, path):
        d = model.find_entity_dir(path)
        return self.entity(rel(d, self.root)) if d else None

    def reload_entity(self, key):
        e = self.entity(key)
        if e is not None:
            e.reload_json()
        return e

    def _touched(self):
        self._gen += 1

    # --- writes
    def set_task_status(self, key, task, status):
        e = self.entity(key)
        self._touched()
        before = model.set_task(e.dir, task, status=status)
        old = before.get("status", "not_started")
        if old != status:
            self.log("status", key, task=task, frm=old, to=status)
        return self.reload_entity(key)

    def set_task_assignee(self, key, task, uid):
        e = self.entity(key)
        self._touched()
        before = model.set_task(e.dir, task, assignee=uid)
        if before.get("assignee", "") != uid:
            self.log("assign", key, task=task, frm=before.get("assignee", ""), to=uid)
        return self.reload_entity(key)

    def set_task_file(self, key, task, path):
        e = self.entity(key)
        self._touched()
        model.set_task(e.dir, task, file_path=path)
        return self.reload_entity(key)

    def set_fields(self, key, **fields):
        e = self.entity(key)
        self._touched()

        def fn(d):
            for k, v in fields.items():
                if v is None:
                    d.pop(k, None)
                else:
                    d[k] = v
        model.update_entity(e.dir, fn)
        self.log("edit", key, text=", ".join(fields))
        return self.reload_entity(key)

    def _new_entity(self, folder, kind):
        e = Entity(self.root, folder, model.entity_data(folder), kind)
        e.mark_new()
        return e

    def create_asset(self, name, cat_id, mesh_type, env="", tex_size=2048, description="", assignee=""):
        self._touched()
        d = model.create_asset(self.root, name, cat_id, mesh_type, env, tex_size, self.user_id or os_user(),
                               description, assignee)
        e = self._new_entity(d, "asset")
        self.assets[e.key] = e
        self.log("create", e.key)
        return e

    def create_env(self, name, description="", assignee=""):
        self._touched()
        d = model.create_env(self.root, name, self.user_id or os_user(), description, assignee)
        e = self._new_entity(d, "environment")
        self.envs[e.key] = e
        self.log("create", e.key)
        return e

    def delete_entities(self, keys, log=print):
        """Move assets / environments to <root>/.local/Deleted/<name>_<time> (never shared), so nothing is gone for
        good by accident. Returns the keys deleted."""
        done = []
        stamp = re.sub(r"[^0-9]", "", now_iso())[:14]
        bin_dir = os.path.join(self.root, layout.LOCAL_DIR, "Deleted")
        for key in keys:
            e = self.entity(key)
            if e is None or not os.path.isdir(e.dir):
                continue
            self._touched()
            dst = os.path.join(bin_dir, f"{os.path.basename(e.dir)}_{stamp}")
            os.makedirs(bin_dir, exist_ok=True)
            log(f"Moving {e.key} to {rel(dst, self.root)}")
            shutil.move(e.dir, dst)
            self.assets.pop(key, None)
            self.envs.pop(key, None)
            self.log("delete", key)
            done.append(key)
        return done

    # --- notes
    @staticmethod
    def _safe(key):
        return re.sub(r"[^A-Za-z0-9_.-]", "__", key)

    def notes(self, key):
        if self._notes is None:
            return self._read_note_folder(self._safe(key), list_dir) if self.read_on_demand else []
        return [dict(n) for n in self._notes.get(self._safe(key), [])]

    def add_note(self, key, text, task=""):
        t = now_iso()
        uid = self.user_id or os_user()
        stamp = re.sub(r"[^0-9]", "", t)[:14]
        path = os.path.join(self.gms, NOTES_DIR, self._safe(key), f"{stamp}_{uid}_{uuid.uuid4().hex[:6]}.json")
        note = {"entity": key, "task": task, "author": uid, "time": t, "text": text}
        self._touched()
        write_json(path, note)
        if self._notes is not None:
            self._notes.setdefault(self._safe(key), []).append(dict(note, _path=path))
        self.log("note", key, task=task, text=text[:120])
        return note

    def delete_note(self, note):
        self._touched()
        try:
            os.remove(note["_path"])
        except (OSError, KeyError):
            pass
        if self._notes is not None:
            for sub, rows in self._notes.items():
                self._notes[sub] = [n for n in rows if n.get("_path") != note.get("_path")]

    def note_counts(self):
        if self._notes is not None:
            return {sub: len(rows) for sub, rows in self._notes.items()}
        d = os.path.join(self.gms, NOTES_DIR)
        out = {}
        if os.path.isdir(d):
            for sub in os.listdir(d):
                out[sub] = len(glob.glob(os.path.join(glob.escape(d), glob.escape(sub), "*.json")))
        return out

    # --- activity
    def log(self, action, key, task="", frm="", to="", text=""):
        self._touched()
        entry = project.log_activity(self.root, action, key, task, frm, to, text, uid=self.user_id or os_user())
        if self._activity is not None:
            self._activity.insert(0, entry)

    def activity(self, limit=200, key=None):
        if self._activity is None:
            rows = self._read_activity(list_dir) if self.read_on_demand else []
        else:
            rows = self._activity
        if key is not None:
            rows = [e for e in rows if e.get("entity") == key]
        return rows[:limit]

    # --- issues (Dev Tracker)
    def issues(self):
        """Issues read now (only changed files are read again)."""
        self._issues = self._read_issues(list_dir)
        return [dict(i) for i in self._issues]

    def cached_issues(self):
        if self._issues is None:
            return self.issues() if self.read_on_demand else []
        return [dict(i) for i in self._issues]

    @staticmethod
    def _issue_num(key):
        m = re.search(r"(\d+)$", key)
        return int(m.group(1)) if m else 0

    def _issue_path(self, key):
        return os.path.join(self.gms, ISSUES_DIR, key + ".json")

    def new_issue(self, **fields):
        prefix = self.config.get("issue_prefix", "GMS")
        nums = [self._issue_num(os.path.splitext(os.path.basename(p))[0])
                for p in glob.glob(os.path.join(glob.escape(self.gms), ISSUES_DIR, "*.json"))]
        key = f"{prefix}-{(max(nums) if nums else 0) + 1}"
        t = now_iso()
        issue = {"schema": 1, "key": key, "title": "", "type": "task", "status": "backlog", "priority": "none",
                 "assignee": "", "labels": [], "milestone": "", "description": "", "assets": [], "created": t,
                 "created_by": self.user_id or os_user(), "updated": t}
        issue.update(fields)
        self._touched()
        write_json(self._issue_path(key), issue)
        self.log("create", "issue:" + key, text=issue["title"])
        return issue

    def save_issue(self, issue, changed=""):
        old = read_json(self._issue_path(issue["key"]), {}) or {}
        issue["updated"] = now_iso()
        self._touched()
        write_json(self._issue_path(issue["key"]), issue)
        if old.get("status") != issue.get("status"):
            self.log("status", "issue:" + issue["key"], frm=old.get("status", ""), to=issue["status"])
        elif changed:
            self.log("edit", "issue:" + issue["key"], text=changed)

    def delete_issue(self, key):
        self._touched()
        try:
            os.remove(self._issue_path(key))
            self.log("delete", "issue:" + key)
        except OSError:
            pass

    def milestones(self):
        return sorted({i.get("milestone") for i in self.issues() if i.get("milestone")} |
                      set(self.config.get("milestones", [])))

    def labels(self):
        s = set(self.config.get("labels", []))
        for i in self.issues():
            s.update(i.get("labels", []))
        return sorted(s)
