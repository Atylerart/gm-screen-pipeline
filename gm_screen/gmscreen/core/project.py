"""Storage layer. Everything the UI reads or writes goes through Project.

v1 backend: files in the project folder, shared through version control (Plastic SCM) or a shared drive.
- Game projects: asset.json / environment.json, written by GM's Screen and the DCC add-ons.
- VFX projects: shot.json / effect.json in the shot folders (shots.py), asset.json in Assets/<Type>/<Asset>.
- .gmscreen/: project.json, users.json, issues/<KEY>.json, notes/<entity>/<time>_<user>.json,
  activity/<user>.jsonl. One file per item or per writer, so merges rarely conflict.
A server backend later replaces this class with the same methods.

Reading is split so the window never waits on the disk (shared and cloud drives can take seconds per folder):
- build_snapshot() reads the whole project on the app's scan thread: one listing per folder, several folders at a
  time, json files only when their date or size changed, no other file contents.
- apply_snapshot() swaps the result in on the UI thread. Views then only read memory.
- scan_signature() is the cheap change check for polling: listings of the folders that hold the metadata.
Writes happen on the UI thread through pipeline_core; the changed json is then read again in place, and every
write bumps a counter so a snapshot that was read before the write is not applied over it.
"""
import glob
import json
import os
import shutil
import re
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed

from . import pipeline_core as pc
from .shots import (Effect, Shot, effect_candidates, file_stamp, is_effect_listing, scan_shot, shot_folders)
from .constants import (GMS_ACTIVITY, GMS_DIR, GMS_ISSUES, GMS_NOTES, GMS_PROJECT, GMS_USERS)
from .util import Listing, list_dir, now_iso, os_user, read_json, read_json_entry, rel, write_json

USER_COLORS = ["#3b82f6", "#22c55e", "#f59e0b", "#ef4444", "#a855f7", "#14b8a6", "#ec4899", "#84cc16"]
SCAN_THREADS = 8          # folders read at the same time (cloud and network drives answer much faster in parallel)


class ScanCancelled(Exception):
    pass


def listing_key(entries):
    return None if entries is None else tuple(sorted(entries.values()))


class Recorder:
    """list_dir for one scan: keeps every listing (the change signature and the fingerprint are made from them),
    counts folders and stops the scan when cancelled() turns true. Safe to call from several threads."""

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
        """Recorded listing, else read now (used to build the signature after the scan)."""
        if path in self.listings:
            return self.listings[path]
        return self(path)

    def fingerprint(self):
        return hash(tuple(sorted((p, listing_key(e)) for p, e in self.listings.items())))


class Entity:
    """An asset or an environment."""

    def __init__(self, root, folder, data, kind, mtime=None):
        self.root = root
        self.dir = folder
        self.data = data
        self.type = kind                       # "asset" | "environment"
        self.key = rel(folder, root)           # e.g. Library/Prop/Crate_Wood_A
        self.name = data.get("name") or os.path.basename(folder)
        self.vfx = data.get("domain") == pc.MODE_VFX   # VFX asset library (Assets/<Type>/<Asset>)
        self.json_path = os.path.join(folder, pc.ASSET_JSON if kind == "asset" else pc.ENV_JSON)
        if mtime is None:
            st = file_stamp(self.json_path)
            mtime = st[0] if st else 0
        self.mtime = mtime
        self.scanned = False                   # True: the file lists below come from scan_files()
        self._versions = {}                    # task -> [(version, path, ext)]
        self._files = {}                       # path -> (mtime, size)
        self._custom_thumb = None              # (path, stamp)
        self._ref_image = None                 # (path, stamp)
        self._tex_sets = None
        self._thumbs = None

    def reload_json(self):
        """After a write: read the json again; the file lists stay."""
        data = read_json(self.json_path)
        if isinstance(data, dict):
            self.data = data
            self.name = data.get("name") or os.path.basename(self.dir)
            self._thumbs = None
        return self

    def mark_new(self):
        """Folders just created by GM's Screen: no files yet."""
        self.scanned = True
        self._tex_sets = {}
        self._thumbs = None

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
        if self.type == "environment":
            return pc.env_task_entries(self.data)
        t = self.data.get("tasks", {})
        known = pc.VFX_ASSET_TASK_IDS if self.vfx else pc.TASK_ORDER
        order = [k for k in known if k in t] + [k for k in t if k not in known]
        return [(k, t[k]) for k in order]

    def task(self, task_id):
        return dict(self.tasks()).get(task_id)

    def status(self):
        return pc.rollup_status([t.get("status", "not_started") for _, t in self.tasks()])

    def assignees(self):
        return sorted({t.get("assignee") for _, t in self.tasks() if t.get("assignee")})

    def has_model(self):
        if self.vfx:
            return "MODEL" in self.data.get("tasks", {})
        return self.type == "asset" and pc.category(self.category)[4]

    def type_label(self):
        if self.type != "asset":
            return "Environment"
        return pc.vfx_asset_type(self.category)[1] if self.vfx else pc.category(self.category)[1]

    def task_label(self, task_id):
        if self.vfx:
            return pc.vfx_asset_task(task_id)[1] if task_id in pc.VFX_ASSET_TASK_IDS else task_id
        return pc.TASK_LABELS.get(task_id, task_id)

    def task_code(self, task_id):
        if self.vfx:
            return pc.vfx_asset_task(task_id)[2] if task_id in pc.VFX_ASSET_TASK_IDS else task_id
        if self.type == "environment":
            return pc.env_task(task_id)[3]
        return task_id

    def task_app(self, task_id):
        """'blender', 'painter' (game TEX) or 'unreal' (environment Set Dressing, Lighting, Polish)."""
        if self.type == "environment":
            return pc.env_task(task_id)[4]
        return "painter" if task_id in ("TEX", "TEXTURE") else "blender"

    def task_dir(self, task_id):
        if self.vfx:
            return pc.vfx_asset_task_dir(self.dir, task_id)
        return os.path.join(self.dir, pc.TASK_DIRS.get(task_id, task_id))

    def _task_folder_name(self, task_id):
        if self.vfx:
            return pc.vfx_asset_task(task_id)[1] if task_id in pc.VFX_ASSET_TASK_IDS else task_id
        return pc.TASK_DIRS.get(task_id, task_id)

    def _scan_tasks(self):
        if self.vfx:
            return list(pc.VFX_ASSET_TASK_IDS)
        return list(pc.ENV_BLENDER_TASKS) if self.type == "environment" else list(pc.ASSET_TASKS)

    # --- files
    def task_versions(self, task_id):
        """[(version, path, ext)] newest last."""
        if task_id in self._versions:
            return self._versions[task_id]
        if self.scanned:
            return []
        if self.vfx:
            return pc.vfx_asset_versions(self.dir, task_id)
        out = []
        if task_id == "TEX":
            spp = pc.painter_project(self.dir, self.name)
            if os.path.isfile(spp):
                out.append((0, spp, "spp"))
            for v, p in pc.versions(self.dir, self.name, "TEX", "spp"):
                out.append((v, p, "spp"))
            ddir = os.path.join(pc.task_dir(self.dir, "TEX"), pc.TEX_DESIGNER_DIR)
            if os.path.isdir(ddir):
                for f in sorted(os.listdir(ddir)):
                    if f.lower().endswith(".sbs"):
                        out.append((0, os.path.join(ddir, f), "sbs"))
            return out
        if task_id not in pc.TASK_DIRS:
            return out
        for v, p in pc.versions(self.dir, self.name, task_id, "blend"):
            out.append((v, p, "blend"))
        return out

    def file_info(self, path):
        """(mtime, size) of a work file, texture or ref from the scan (read now if this entity was not scanned)."""
        info = self._files.get(path)
        if info is None and not self.scanned:
            info = file_stamp(path)
        return info

    def latest_file(self, task_id, ext=None):
        vs = [x for x in self.task_versions(task_id) if ext is None or x[2] == ext]
        if not vs:
            return None
        if task_id in ("TEX", "TEXTURE") and ext is None:
            spp = [x for x in vs if x[2] == "spp"]
            vs = spp or vs
        return sorted(vs, key=lambda x: (x[0], (self.file_info(x[1]) or (0, 0))[0]))[-1][1]

    def texture_sets(self):
        """{set_name: {map: path}} from the texture export folder (game assets)."""
        if self._tex_sets is None:
            return {} if self.vfx else pc.texture_sets(self.dir)
        return self._tex_sets

    def _first_ref_image(self):
        if self.scanned:
            return self._ref_image
        ref = os.path.join(self.dir, pc.VFX_REF_DIR if self.vfx else pc.REF_DIR)
        if not self.vfx and not os.path.isdir(ref):
            ref = os.path.join(self.dir, pc.OLD_REF_DIR)
        if os.path.isdir(ref):
            for f in sorted(os.listdir(ref)):
                if f.lower().endswith(pc.IMAGE_EXT) and not f.lower().endswith(".exr"):
                    path = os.path.join(ref, f)
                    return path, file_stamp(path)
        return None

    def _custom(self):
        if self.scanned:
            return self._custom_thumb
        t = os.path.join(self.dir, pc.THUMBNAIL_FILE)
        st = file_stamp(t)
        return (t, st) if st else None

    def _src(self, kind, path):
        st = self.file_info(path)
        return (kind, path, st) if st else None

    def thumbnail_sources(self):
        """Candidate images, best first, as (kind, path, (mtime, size)): thumbnail.png, the latest work file's
        preview, the BC texture, the first ref image."""
        if self._thumbs is not None:
            return self._thumbs
        out = []
        c = self._custom()
        if c:
            out.append(("image",) + c)
        if self.vfx:
            for task in ("LOOKDEV", "MODEL", "RIG", "FX"):
                f = self.latest_file(task, "blend") if task in self.data.get("tasks", {}) else None
                if f:
                    out.append(self._src("blend", f))
                    break
        else:
            for task in (("MDL", "RIG", "ANIM") if self.type == "asset" else ("LAYOUT", "BLOCKOUT")):
                f = self.latest_file(task)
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
        """Work files, textures, refs and thumbnails for the views, one listing per folder (scan thread)."""
        entries = entries if entries is not None else (lister(self.dir) or Listing())
        self._versions, self._files = {}, {}
        t = entries.file(pc.THUMBNAIL_FILE)
        self._custom_thumb = (os.path.join(self.dir, t.name), (t.mtime, t.size)) if t else None
        listed = {}

        def sub(*names):
            """(path, listing) of a sub folder by its names on disk; listing None if missing."""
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

        for task in self._scan_tasks():
            folder, ents = sub(self._task_folder_name(task))
            if ents is None:
                continue
            if self.vfx:
                exts = (".blend", ".spp") if task == "TEXTURE" else (".blend",)
                rows = []
                for name, p in files(folder, ents, lambda n: n.lower().endswith(exts) and not n.startswith(".")):
                    m = pc.VFX_ASSET_VERSION_RE.search(name)
                    rows.append((int(m.group(1)) if m else 0, self._files[p][0], p, os.path.splitext(name)[1][1:].lower()))
                self._versions[task] = [(v, p, e) for v, _m, p, e in sorted(rows)]
                continue
            out = []
            if task == "TEX":
                spp = ents.file(f"{self.name}.spp")
                if spp:
                    p = os.path.join(folder, spp.name)
                    self._files[p] = (spp.mtime, spp.size)
                    out.append((0, p, "spp"))
                out += [(v, p, "spp") for v, p in self._game_versions(folder, ents, "TEX", "spp")]
                dfolder, dents = sub(self._task_folder_name("TEX"), pc.TEX_DESIGNER_DIR)
                for name, p in sorted(files(dfolder, dents, lambda n: n.lower().endswith(".sbs"))):
                    out.append((0, p, "sbs"))
            else:
                out = [(v, p, "blend") for v, p in self._game_versions(folder, ents, task, "blend")]
            self._versions[task] = out
        if not self.vfx:
            efolder, eents = sub(pc.LOCAL_DIR, "Textures") if entries.folder(pc.LOCAL_DIR) else (None, None)
            sets = {}
            for name, p in sorted(files(efolder, eents, lambda n: bool(pc.TEX_FILE_RE.match(n)))):
                m = pc.TEX_FILE_RE.match(name)
                sets.setdefault(m.group("set"), {})[m.group("map").upper()] = p
            self._tex_sets = sets
        else:
            self._tex_sets = {}
        rfolder, rents = sub(pc.VFX_REF_DIR if self.vfx else pc.REF_DIR)
        if rents is None and not self.vfx:
            rfolder, rents = sub(pc.OLD_REF_DIR)
        refs = sorted(files(rfolder, rents, lambda n: n.lower().endswith(pc.IMAGE_EXT) and not n.lower().endswith(".exr")))
        self._ref_image = (refs[0][1], self._files[refs[0][1]]) if refs else None
        self.scanned = True
        self._thumbs = None
        self.thumbnail_sources()
        return self

    def _game_versions(self, folder, ents, task, ext):
        """[(version, path)] like pipeline_core.versions, from a listing: <name>_<task>.<ext> (the work file,
        version CURRENT_VERSION) and layout 1 <name>_<task>_v###.<ext> files."""
        stem = f"{self.name}_{task}".lower()
        out = []
        for en in (ents or {}).values():
            low = en.name.lower()
            if en.is_dir:
                continue
            if low == f"{stem}.{ext}":
                v = pc.CURRENT_VERSION
            elif low.startswith(stem + "_") and low.endswith("." + ext):
                m = pc.VERSION_RE.search(en.name)
                if not m:
                    continue
                v = int(m.group(1))
            else:
                continue
            p = os.path.join(folder, en.name)
            self._files[p] = (en.mtime, en.size)
            out.append((v, p))
        return sorted(out)


class Snapshot:
    """What build_snapshot() read. apply_snapshot() swaps it in on the UI thread."""

    def __init__(self, gen):
        self.gen = gen
        self.assets, self.envs, self.shots, self.effects = {}, {}, {}, {}
        self.activity = None          # [entry] newest first
        self.notes = None             # {entity folder name: [note]}
        self.issues = None
        self.sig = None
        self.fingerprint = None
        self.complete = False
        self.done = self.total = 0
        self.folders = 0
        self.seconds = 0.0

    def partial_copy(self):
        s = Snapshot(self.gen)
        s.assets, s.envs, s.shots = dict(self.assets), dict(self.envs), dict(self.shots)
        s.effects = {e.key: e for sh in s.shots.values() for e in sh.effects}
        s.activity, s.notes, s.issues = self.activity, self.notes, self.issues
        s.done, s.total = self.done, self.total
        return s


class Project:
    def __init__(self, root, user_id=None, mode=None):
        self.root = os.path.normpath(os.path.abspath(root))
        self.gms = os.path.join(self.root, GMS_DIR)
        os.makedirs(self.gms, exist_ok=True)
        cfg_path = os.path.join(self.gms, GMS_PROJECT)
        self.config = read_json(cfg_path)
        if not self.config:
            name = pc.project_name(self.root)
            self.config = {
                "schema": 1,
                "name": name,
                "issue_prefix": self._prefix(name),
                "mode": mode or pc.MODE_GAME,
                "created": now_iso(),
            }
            if self.config["mode"] == pc.MODE_GAME:
                self.config["layout"] = pc.LAYOUT_VERSION
                self.config["ue"] = {"content_root": "/Game/" + re.sub(r"[^A-Za-z0-9_]", "", name.title().replace(" ", ""))}
            write_json(cfg_path, self.config)
        pc.use_layout(self.root)          # this project's folder names (Settings > Folder Layout)
        self.users = self._load_users()
        self.user_id = user_id if user_id in self.users else None
        self.assets = {}
        self.envs = {}
        self.shots = {}
        self.effects = {}
        self.loaded = False          # a complete snapshot has been applied
        self.read_on_demand = True   # False in the app: before the first snapshot, notes / activity are empty
        self.sig = None              # change signature of the applied snapshot
        self.fingerprint = None      # content fingerprint of the applied snapshot
        self._gen = 0                # bumped by every write
        self._activity = None        # [entry] newest first, once read
        self._notes = None           # {entity folder name: [note]}, once read
        self._issues = None
        self._json_cache = {}        # path -> (mtime, size, text): json files read by earlier scans
        self._jsonl_cache = {}       # path -> (mtime, size, [entries])

    # ------------------------------------------------------------------ config
    @property
    def mode(self):
        return self.config.get("mode") or pc.MODE_GAME

    @property
    def vfx(self):
        return self.mode == pc.MODE_VFX

    def statuses(self):
        return pc.statuses_for(self.mode)

    @staticmethod
    def _prefix(name):
        words = re.findall(r"[A-Za-z0-9]+", name)
        p = "".join(w[0] for w in words).upper() if len(words) > 1 else (words[0][:3].upper() if words else "GMS")
        return p[:5] or "GMS"

    @property
    def name(self):
        return self.config.get("name", os.path.basename(self.root))

    def save_config(self):
        write_json(os.path.join(self.gms, GMS_PROJECT), self.config)

    # ------------------------------------------------------------------ users
    def _load_users(self):
        data = read_json(os.path.join(self.gms, GMS_USERS), {}) or {}
        return {u["id"]: u for u in data.get("users", []) if u.get("id")}

    def save_users(self):
        write_json(os.path.join(self.gms, GMS_USERS),
                   {"users": sorted(self.users.values(), key=lambda u: u["id"])})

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
        """Pick or create the user for this machine (OS login name)."""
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

    # ------------------------------------------------------------------ reading (scan thread)
    def _entity_folders(self, lister):
        """[(kind, folder)] that may hold asset.json / environment.json, listing their parent folders."""
        r = self.root

        def subdirs(path):
            ents = lister(path)
            return [os.path.join(path, e.name) for e in sorted((ents or {}).values())
                    if e.is_dir and not e.name.startswith(".")]

        out = []
        if self.vfx:
            for t in subdirs(os.path.join(r, pc.VFX_ASSET_DIR)):
                out += [("asset", a) for a in subdirs(t)]
        else:
            for lib in (pc.LIBRARY_DIR, pc.OLD_LIBRARY_DIR):      # Library: projects not upgraded yet
                for c in subdirs(os.path.join(r, lib)):
                    out += [("asset", a) for a in subdirs(c)]
            out += [("environment", e) for e in subdirs(os.path.join(r, pc.ENV_DIR))]
        return out

    def _scan_entity_folder(self, kind, folder, lister):
        """[Entity] in one folder; an environment folder also yields its own assets (Assets/<Asset>)."""
        ents = lister(folder)
        if ents is None:
            return []
        out = []
        j = ents.file(pc.ENV_JSON if kind == "environment" else pc.ASSET_JSON)
        if j:
            data = read_json_entry(os.path.join(folder, j.name), j, self._json_cache)
            if isinstance(data, dict):
                out.append(Entity(self.root, folder, data, kind, mtime=j.mtime).scan_files(lister, ents))
        for u in ((ents.folder(pc.ENV_UNIQUE_DIR), ents.folder(pc.OLD_ENV_UNIQUE_DIR)) if kind == "environment"
                  else ()):
            if u:
                udir = os.path.join(folder, u.name)
                for x in sorted((lister(udir) or {}).values()):
                    if x.is_dir and not x.name.startswith("."):
                        out += self._scan_entity_folder("asset", os.path.join(udir, x.name), lister)
        return out

    def _read_activity(self, lister):
        d = os.path.join(self.gms, GMS_ACTIVITY)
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
        sd = os.path.join(self.gms, GMS_NOTES, sub)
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
        d = os.path.join(self.gms, GMS_ISSUES)
        out = []
        for en in (lister(d) or {}).values():
            if en.is_dir or not en.name.lower().endswith(".json"):
                continue
            i = read_json_entry(os.path.join(d, en.name), en, self._json_cache)
            if isinstance(i, dict) and i.get("key"):
                out.append(i)
        return sorted(out, key=lambda i: self._issue_num(i["key"]))

    def build_snapshot(self, progress=None, partial=None, cancelled=None, threads=SCAN_THREADS):
        """Read the whole project (scan thread). progress(done, total) after each shot / asset; partial(snapshot)
        about once a second with what has been read so far (for the first load of a big project). Raises
        ScanCancelled when cancelled() turns true. Changes nothing on self except the read caches."""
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
            # 1. team data in .gmscreen: activity, issues, notes
            gms = rec(self.gms) or Listing()
            snap.activity = self._read_activity(rec)
            snap.issues = self._read_issues(rec)
            notes = {}
            if gms.folder(GMS_NOTES):
                subs = [e.name for e in sorted((rec(os.path.join(self.gms, GMS_NOTES)) or {}).values()) if e.is_dir]
                run(pool, [(s, self._read_note_folder, (s, rec)) for s in subs],
                    lambda sub, res: notes.__setitem__(sub, res))
            snap.notes = notes

            # 2. assets / environments and shots, several at a time
            jobs = [((kind, folder), self._scan_entity_folder, (kind, folder, rec))
                    for kind, folder in self._entity_folders(rec)]
            if self.vfx:
                root_ents = rec(self.root) or Listing()
                jobs += [(("shot", n), scan_shot, (self.root, os.path.join(self.root, n), rec, None, self._json_cache))
                         for n in shot_folders(self.root, root_ents)]
            snap.total = len(jobs)

            def take(tag, res):
                if tag[0] == "shot":
                    if res is not None:
                        snap.shots[res.key] = res
                        for e in res.effects:
                            snap.effects[e.key] = e
                else:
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
        snap.shots = dict(sorted(snap.shots.items(), key=lambda kv: kv[0].lower()))
        snap.effects = {e.key: e for s in snap.shots.values() for e in s.effects}
        snap.sig = self._signature(rec.get, threads=1)
        snap.fingerprint = rec.fingerprint()
        snap.folders = rec.count
        snap.seconds = time.monotonic() - t0
        snap.complete = True
        return snap

    def apply_snapshot(self, snap):
        """UI thread. False (nothing changed) when a write happened after the snapshot started."""
        if snap.gen != self._gen:
            return False
        self.assets, self.envs, self.shots, self.effects = snap.assets, snap.envs, snap.shots, snap.effects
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
        """Synchronous read (scripts and tests; the app reads on its scan thread)."""
        snap = self.build_snapshot()
        snap.gen = self._gen
        self.apply_snapshot(snap)
        return self.assets, self.envs

    def _signature(self, lister, threads=SCAN_THREADS):
        """Change check: listings of .gmscreen, the asset / environment folders, and in VFX projects the root,
        the shot and effect folders and their CG folders (new work files show up as changed folder dates).
        Several folders are listed at a time; the result does not depend on the order they answer in."""
        parts = []

        def recorder(out):
            def L(path):
                ents = lister(path)
                out.append((path, listing_key(ents)))
                return ents
            return L

        L = recorder(parts)
        g = L(self.gms) or Listing()
        for sub in (GMS_ISSUES, GMS_ACTIVITY, GMS_NOTES):
            if g.folder(sub):
                L(os.path.join(self.gms, sub))
        units = [("entity", kind, folder) for kind, folder in self._entity_folders(L)]
        if self.vfx:
            units += [("shot", "", os.path.join(self.root, n)) for n in shot_folders(self.root, L(self.root) or Listing())]

        def unit_parts(unit):
            what, kind, folder = unit
            out = []
            L2 = recorder(out)
            ents = L2(folder)
            if what == "entity":
                for u in ((ents.folder(pc.ENV_UNIQUE_DIR), ents.folder(pc.OLD_ENV_UNIQUE_DIR))
                          if kind == "environment" and ents else ()):
                    if not u:
                        continue
                    udir = os.path.join(folder, u.name)
                    for x in sorted((L2(udir) or {}).values()):
                        if x.is_dir and not x.name.startswith("."):
                            L2(os.path.join(udir, x.name))
                return out
            for en in effect_candidates(ents):
                ed = os.path.join(folder, en.name)
                eents = L2(ed)
                cg = eents.folder("CG") if is_effect_listing(eents) else None
                if cg:
                    L2(os.path.join(ed, cg.name))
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
        """Cheap change check for polling (scan thread): folder listings only, no file contents."""
        return self._signature(Recorder(cancelled))

    def entity(self, key):
        return self.assets.get(key) or self.envs.get(key) or self.effects.get(key) or self.shots.get(key)

    def reload_entity(self, key):
        """Read the entity's json again (after a write)."""
        e = self.entity(key)
        if e is not None:
            e.reload_json()
        return e

    def _touched(self):
        self._gen += 1

    # ------------------------------------------------------------------ writes
    def set_task_status(self, key, task, status):
        e = self.entity(key)
        self._touched()
        if e.type == "effect":
            old = e.task(task).get("status", "not_started")
            pc.set_shot_task(e.dir, task, status=status, user=self.user_id or os_user())
            if old != status:
                self.log("status", key, task=task, frm=old, to=status)
            return self.reload_entity(key)
        before = pc.set_task(e.dir, task, status=status)
        old = before.get("status", "not_started")
        if old != status:
            self.log("status", key, task=task, frm=old, to=status)
        return self.reload_entity(key)

    def set_task_assignee(self, key, task, uid):
        e = self.entity(key)
        self._touched()
        if e.type == "effect":
            cur = e.task(task)
            old = cur.get("assignee", "")
            # keep the status the task shows now (it may come from the files)
            pc.set_shot_task(e.dir, task, assignee=uid, user=self.user_id or os_user(),
                             status=cur["status"] if cur.get("derived") else None)
            if old != uid:
                self.log("assign", key, task=task, frm=old, to=uid)
            return self.reload_entity(key)
        before = pc.set_task(e.dir, task, assignee=uid)
        if before.get("assignee", "") != uid:
            self.log("assign", key, task=task, frm=before.get("assignee", ""), to=uid)
        return self.reload_entity(key)

    def set_fields(self, key, **fields):
        e = self.entity(key)
        self._touched()
        if e.type == "shot":
            pc.ensure_shot_json(e.dir, self.user_id or os_user())
        elif e.type == "effect":
            pc.ensure_effect_json(e.dir, self.user_id or os_user())

        def fn(d):
            for k, v in fields.items():
                if v is None:
                    d.pop(k, None)
                else:
                    d[k] = v
        pc.update_json(e.json_path, fn)
        self.log("edit", key, text=", ".join(fields))
        return self.reload_entity(key)

    def _new_entity(self, folder, kind):
        e = Entity(self.root, folder, read_json(os.path.join(folder, pc.ENV_JSON if kind == "environment"
                                                             else pc.ASSET_JSON)) or {}, kind)
        e.mark_new()
        return e

    def create_asset(self, name, cat_id, mesh_type, env="", tex_size=2048, description=""):
        self._touched()
        d = pc.create_asset_folders(self.root, name, cat_id, mesh_type, env, tex_size,
                                    self.user_id or os_user(), description)
        e = self._new_entity(d, "asset")
        self.assets[e.key] = e
        self.log("create", e.key)
        return e

    # ------------------------------------------------------------------ VFX
    def create_shot_effect(self, shot, effect, shot_fields=None, effect_fields=None):
        """Folders + shot.json / effect.json (nothing is copied here). Returns the Effect."""
        uid = self.user_id or os_user()
        self._touched()
        shot_dir, _effect_dir = pc.create_shot_effect(self.root, shot, effect, uid, shot_fields, effect_fields)
        s = self.shots.get(shot)
        if s is None:
            s = Shot(self.root, shot_dir)
            s.scanned = True
            if os.path.isdir(s.source_dir):
                s.source = Listing()       # just made; the copy job fills it and the next scan lists it
            self.shots[shot] = s
        else:
            s.reload_json()
        e = Effect(s, effect)
        e.mark_new()
        s.effects = sorted([x for x in s.effects if x.name != effect] + [e], key=lambda x: x.name.lower())
        self.effects[e.key] = e
        self.log("create", e.key)
        return e

    def set_task_file(self, key, task, path):
        e = self.entity(key)
        self._touched()
        if e.type == "effect":
            cur = e.task(task)
            pc.set_shot_task(e.dir, task, file_path=path, user=self.user_id or os_user(),
                             status=("wip" if cur["status"] == "not_started" else cur["status"])
                             if cur.get("derived") else None)
            e.add_work_file(task, path)
        else:
            pc.set_task(e.dir, task, file_path=path)
        return self.reload_entity(key)

    def create_vfx_asset(self, name, type_id, description=""):
        self._touched()
        d = pc.create_vfx_asset_folders(self.root, name, type_id, self.user_id or os_user(), description)
        e = self._new_entity(d, "asset")
        self.assets[e.key] = e
        self.log("create", e.key)
        return e

    def cast_assets(self, effect_key, asset_keys, add=True):
        """Link (or unlink) library assets to an effect: the breakdown, stored in effect.json "assets"."""
        e = self.effects[effect_key]
        self._touched()
        pc.ensure_effect_json(e.dir, self.user_id or os_user())

        def fn(d):
            cur = list(d.get("assets", []))
            for k in asset_keys:
                if add and k not in cur:
                    cur.append(k)
                elif not add and k in cur:
                    cur.remove(k)
            d["assets"] = cur
        pc.update_json(e.json_path, fn)
        self.log("cast" if add else "uncast", effect_key, text=", ".join(os.path.basename(k) for k in asset_keys))
        return self.reload_entity(effect_key)

    def delete_entities(self, keys, log=print):
        """Delete assets / environments from the project. In Plastic: a remove (cm rm), which can be undone
        in Plastic until it is checked in. What Plastic doesn't track (personal exports, files never checked
        in) is moved to <root>/.local/Deleted/<name>_<time> (never checked in), so nothing is gone for good by
        accident.
        VFX assets are also taken out of every effect that used them. Returns the keys deleted."""
        from . import plastic
        done = []
        stamp = re.sub(r"[^0-9]", "", now_iso())[:14]
        bin_dir = os.path.join(self.root, pc.LOCAL_DIR, "Deleted")
        if plastic.enabled(self.root):
            try:
                plastic.ensure_ignore_rules(self.root, [pc.LOCAL_DIR])
            except OSError:
                pass
        for key in keys:
            e = self.entity(key)
            if e is None or e.type not in ("asset", "environment") or not os.path.isdir(e.dir):
                continue
            self._touched()
            if e.vfx:
                for eff in self.used_in(key):
                    log(f"Taking {e.name} out of {eff.key}")
                    self.cast_assets(eff.key, [key], add=False)
            if plastic.enabled(e.dir) and plastic.is_controlled(e.dir):
                log(f"Removing {e.key} in Plastic (undo it in Plastic until you check in)")
                try:       # not plastic.remove(): its fallback deletes private files for good
                    rc, out, err = plastic.run(["rm", e.dir], cwd=plastic.workspace_root(e.dir))
                    if rc != 0:
                        log(f"Plastic could not remove it ({(out + err).strip()[:200]}); moving it aside instead")
                except plastic.PlasticError as ex:
                    log(f"Plastic could not remove it ({ex}); moving it aside instead")
            if os.path.isdir(e.dir):                       # private leftovers, or no Plastic at all
                dst = os.path.join(bin_dir, f"{os.path.basename(e.dir)}_{stamp}")
                os.makedirs(bin_dir, exist_ok=True)
                log(f"Moving {e.key} to {os.path.relpath(dst, self.root)}")
                shutil.move(e.dir, dst)
            self.assets.pop(key, None)
            self.envs.pop(key, None)
            self.log("delete", key)
            done.append(key)
        return done

    def used_in(self, asset_key):
        """Effects that use this asset, sorted by key."""
        return sorted((e for e in self.effects.values() if asset_key in e.assets()), key=lambda e: e.key)

    def create_env(self, name, description="", assignee=""):
        self._touched()
        d = pc.create_env_folders(self.root, name, self.user_id or os_user(), description, assignee)
        e = self._new_entity(d, "environment")
        self.envs[e.key] = e
        self.log("create", e.key)
        return e

    # ------------------------------------------------------------------ notes
    @staticmethod
    def _safe(key):
        return re.sub(r"[^A-Za-z0-9_.-]", "__", key)

    def notes(self, key):
        if self._notes is None:          # not read yet
            return self._read_note_folder(self._safe(key), list_dir) if self.read_on_demand else []
        return [dict(n) for n in self._notes.get(self._safe(key), [])]

    def add_note(self, key, text, task=""):
        t = now_iso()
        uid = self.user_id or os_user()
        stamp = re.sub(r"[^0-9]", "", t)[:14]
        path = os.path.join(self.gms, GMS_NOTES, self._safe(key),
                            f"{stamp}_{uid}_{uuid.uuid4().hex[:6]}.json")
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
        d = os.path.join(self.gms, GMS_NOTES)
        out = {}
        if os.path.isdir(d):
            for sub in os.listdir(d):
                out[sub] = len(glob.glob(os.path.join(glob.escape(d), glob.escape(sub), "*.json")))
        return out

    # ------------------------------------------------------------------ activity
    def log(self, action, key, task="", frm="", to="", text=""):
        uid = self.user_id or os_user()
        path = os.path.join(self.gms, GMS_ACTIVITY, f"{uid}.jsonl")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        entry = {"time": now_iso(), "user": uid, "action": action, "entity": key}
        for k, v in (("task", task), ("from", frm), ("to", to), ("text", text)):
            if v:
                entry[k] = v
        self._touched()
        with open(path, "a", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
        if self._activity is not None:
            self._activity.insert(0, entry)

    def activity(self, limit=200, key=None):
        if self._activity is None:       # not read yet
            rows = self._read_activity(list_dir) if self.read_on_demand else []
        else:
            rows = self._activity
        if key is not None:
            rows = [e for e in rows if e.get("entity") == key]
        return rows[:limit]

    # ------------------------------------------------------------------ issues
    def issues(self):
        """Issues read now (the dev tracker edits them); only changed files are read again."""
        self._issues = self._read_issues(list_dir)
        return [dict(i) for i in self._issues]

    def cached_issues(self):
        """Issues from the last scan or read (dashboard)."""
        if self._issues is None:
            return self.issues() if self.read_on_demand else []
        return [dict(i) for i in self._issues]

    @staticmethod
    def _issue_num(key):
        m = re.search(r"(\d+)$", key)
        return int(m.group(1)) if m else 0

    def new_issue(self, **fields):
        prefix = self.config.get("issue_prefix", "GMS")
        nums = [self._issue_num(os.path.splitext(os.path.basename(p))[0])
                for p in glob.glob(os.path.join(glob.escape(self.gms), GMS_ISSUES, "*.json"))]
        key = f"{prefix}-{(max(nums) if nums else 0) + 1}"
        t = now_iso()
        issue = {"schema": 1, "key": key, "title": "", "type": "task", "status": "backlog",
                 "priority": "none", "assignee": "", "labels": [], "milestone": "",
                 "description": "", "assets": [], "created": t,
                 "created_by": self.user_id or os_user(), "updated": t}
        issue.update(fields)
        self._touched()
        write_json(os.path.join(self.gms, GMS_ISSUES, key + ".json"), issue)
        self.log("create", "issue:" + key, text=issue["title"])
        return issue

    def save_issue(self, issue, changed=""):
        old = read_json(os.path.join(self.gms, GMS_ISSUES, issue["key"] + ".json"), {}) or {}
        issue["updated"] = now_iso()
        self._touched()
        write_json(os.path.join(self.gms, GMS_ISSUES, issue["key"] + ".json"), issue)
        if old.get("status") != issue.get("status"):
            self.log("status", "issue:" + issue["key"], frm=old.get("status", ""), to=issue["status"])
        elif changed:
            self.log("edit", "issue:" + issue["key"], text=changed)

    def delete_issue(self, key):
        self._touched()
        try:
            os.remove(os.path.join(self.gms, GMS_ISSUES, key + ".json"))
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
