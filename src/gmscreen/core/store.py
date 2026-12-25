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
import json
import os
import re
import shutil
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

from gms_core import layout, model, project, skeletal
from gms_core.util import now_iso, os_display_name, os_user, rel

from .listing import Listing, list_dir, read_json_entry
from .entity import Entity
from .tracker import ISSUES_DIR, NOTES_DIR, TrackerMixin  # noqa: F401  (re-exported)

ACTIVITY_DIR = project.ACTIVITY_DIR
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
class Store(TrackerMixin):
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
        login = os_user().lower()
        if self.user_id not in self.users:
            self.user_id = next((uid for uid, u in self.users.items()
                                 if uid == login or u.get("os_login", "").lower() == login), "")
        if self.user_id:
            u = self.users[self.user_id]
            if not u.get("name_confirmed") and u.get("name", "").lower() in (login, self.user_id):
                full = os_display_name()        # a name still equal to the login: use the account's full name
                if full.lower() != login:
                    u["name"] = full
                    u["initials"] = "".join(x[0] for x in full.split()[:2]).upper() or u.get("initials", "")
                    self.save_users()
            return self.user_id
        self.user_id = self.add_user(os_display_name(), user_id=re.sub(r"[^a-z0-9_]", "", login) or "user")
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

        def _images(folder, ents, lister2):
            # saving over an image doesn't change its folder's date: 2D / UI assets' Images folders are listed too
            if ents and ents.folder(layout.IMAGES_DIR):
                lister2(os.path.join(folder, layout.IMAGES_DIR))

        def unit_parts(unit):
            kind, folder = unit
            out = []
            L2 = recorder(out)
            ents = L2(folder)
            _images(folder, ents, L2)
            if kind == "environment" and ents:
                for x in sorted(ents.values()):
                    if x.is_dir and not x.name.startswith(".") and x.name.lower() not in skip:
                        own = os.path.join(folder, x.name)
                        _images(own, L2(own), L2)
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

    def change_to_skeletal(self, key):
        """asset.json only (skeletal.change); the Blender files follow in a background job. Returns its info."""
        e = self.entity(key)
        self._touched()
        info = skeletal.change(e.dir, self.user_id or os_user())
        self.log("edit", key, text=f"changed to skeletal mesh ({info['engine_before']} -> {info['engine_name']})")
        self.reload_entity(key)
        return info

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
