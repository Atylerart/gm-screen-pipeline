"""Publishes: the shared, read-only copy of each task's output that Unreal, the Blender asset library and layouts
read from. Work files stay private to the artist who holds the Plastic lock; a check-in publishes them.

Pure Python (no bpy, no unreal, no Qt). Owned by GM's Screen; copied next to the Blender add-ons and the Unreal
bridge with pipeline_core.py (tools/sync_shared.py). Keep copies identical.

One live version per task (older ones come from Plastic's history, not from extra folders):

    <asset or environment folder>/Publish/<TASK>/   files + publish.json
    (a project can set .gmscreen/project.json "publish": {"layout": "tree"} for <root>/Publish/<entity path>/<TASK>)

File names are fixed (no version in them), so Blender links and Unreal reimports keep pointing at the same files
when a new publish replaces them. "version" in publish.json counts publishes of the task; it is informational.

publish.json:
    {"schema": 1, "version": 3, "task": "MDL", "entity": "Library/Prop/Crate", "kind": "asset",
     "time": iso, "user": "...", "host": "...", "source": "MDL/Crate_MDL_v007.blend", "source_version": 7,
     "changeset": 123, "comment": "...", "files": [{"name", "size", "sha1", "role"}],
     "validation": {"ok": true, "errors": [], "warnings": []}}

Entity json (asset.json, environment.json, effect.json) gets "publish": {TASK: {"version", "time", "user",
"changeset", "state", "message"}} where state is ok | warning | failed | waiting, so trackers can show it.
"""
import hashlib
import json
import os
import re
import shutil
import socket
import time

try:
    from . import pipeline_core as pc
except ImportError:  # loaded as a top-level module (Unreal bridge, Blender add-on fallback)
    import pipeline_core as pc

PUBLISH_VERSION = 1
PUBLISH_DIR = "Publish"           # default; the project's folder layout may rename it (pc.PUBLISH_DIR)
STAGING_PREFIX = ".gms_"
RECORD = "publish.json"
COMMENT_TAG = "[GMS publish]"        # check-ins made by the publisher; the check-in watcher ignores them
TRACKER_TAG = "[GMS tracker]"        # automatic check-ins of tracker data (statuses, notes); also ignored
LAYOUT_TAG = "[GMS layout]"          # folder layout changes (moves only, nothing to publish)
AUTO_TAGS = (COMMENT_TAG, TRACKER_TAG, LAYOUT_TAG)
ENTITY_JSONS = (pc.ASSET_JSON, pc.ENV_JSON, "effect.json")

# Files inside a publish keep fixed names so they can be linked / reimported from:
#   Game asset tasks: MDL -> <Asset>_MDL.blend + SM_<Asset>.fbx (or SK_), RIG -> <Asset>_RIG.blend + SK_<Asset>.fbx,
#   ANIM -> <Asset>_ANIM.blend + Anim/AS_*.fbx, TEX -> T_<Set>_<Map>.<ext>
#   Environment tasks: BLOCKOUT / LAYOUT -> <Env>_<Task>.blend


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------
def now_iso():
    return pc.now_iso()


def read_json(path, default=None):
    return pc.read_json(path, default)


def write_json(path, data):
    pc.write_json(path, data)


def norm(p):
    return os.path.normcase(os.path.normpath(os.path.abspath(p)))


def sha1(path, block=1 << 20):
    h = hashlib.sha1()
    with open(path, "rb") as f:
        while True:
            b = f.read(block)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def project_settings(root):
    data = read_json(os.path.join(root, ".gmscreen", "project.json"), {}) or {}
    return data.get("publish") or {}


def entity_json_path(entity_dir):
    for n in ENTITY_JSONS:
        p = os.path.join(entity_dir, n)
        if os.path.isfile(p):
            return p
    return ""


def entity_kind(entity_dir):
    p = entity_json_path(entity_dir)
    if not p:
        return ""
    base = os.path.basename(p)
    if base == pc.ENV_JSON:
        return "environment"
    if base == "effect.json":
        return "effect"
    data = read_json(p, {}) or {}
    return "vfx_asset" if data.get("domain") == pc.MODE_VFX else "asset"


def entity_name(entity_dir):
    data = read_json(entity_json_path(entity_dir), {}) or {}
    return data.get("name") or os.path.basename(os.path.normpath(entity_dir))


def entity_rel(root, entity_dir):
    return os.path.relpath(entity_dir, root).replace("\\", "/")


def find_entity_dir(path, root=""):
    """Nearest folder at or above path that has an asset.json, environment.json or effect.json (stops at root)."""
    d = path if os.path.isdir(path) else os.path.dirname(path)
    stop = norm(root) if root else ""
    for _ in range(12):
        if entity_json_path(d):
            return d
        if stop and norm(d) == stop:
            break
        nd = os.path.dirname(d)
        if nd == d:
            break
        d = nd
    return ""


# ---------------------------------------------------------------------------
# Where publishes live
# ---------------------------------------------------------------------------
def publish_base(root, entity_dir):
    """Folder holding the task folders of one entity's publishes."""
    pc._ensure(root)
    if project_settings(root).get("layout") == "tree":
        return os.path.join(root, pc.PUBLISH_DIR, entity_rel(root, entity_dir))
    return os.path.join(entity_dir, pc.PUBLISH_DIR)


def task_dir(root, entity_dir, task):
    return os.path.join(publish_base(root, entity_dir), task)


def is_publish_path(root, path):
    """True for anything inside a Publish area (so check-ins of publishes never publish again)."""
    pc._ensure(root)
    parts = os.path.relpath(path, root).replace("\\", "/").split("/")
    return pc.PUBLISH_DIR in parts or any(p.startswith(STAGING_PREFIX) for p in parts)


def record(root, entity_dir, task):
    """publish.json of the task's publish, or None."""
    return read_json(os.path.join(task_dir(root, entity_dir, task), RECORD))


def current_version(root, entity_dir, task):
    rec = record(root, entity_dir, task)
    return int(rec.get("version") or 0) if rec else 0


def published_file(root, entity_dir, task, role="", ext=""):
    """Path of a published file, by role ("blend", "mesh", "texture", "anim") or extension; "" if none."""
    rec = record(root, entity_dir, task)
    if not rec:
        return ""
    for f in rec.get("files", []):
        if (role and f.get("role") == role) or (ext and f["name"].lower().endswith(ext)):
            p = os.path.join(task_dir(root, entity_dir, task), f["name"].replace("/", os.sep))
            if os.path.isfile(p):
                return p
    return ""


def files_by_role(root, entity_dir, task, role):
    rec = record(root, entity_dir, task) or {}
    d = task_dir(root, entity_dir, task)
    return [os.path.join(d, f["name"].replace("/", os.sep)) for f in rec.get("files", []) if f.get("role") == role]


def staging_dir(root, entity_dir, task):
    """A fresh folder at the same depth as the task folder, so a .blend saved there keeps its relative links
    right when it is moved into place."""
    d = os.path.join(publish_base(root, entity_dir), f"{STAGING_PREFIX}{task}_{os.getpid()}_{int(time.time()*1000)}")
    os.makedirs(d, exist_ok=True)
    return d


# ---------------------------------------------------------------------------
# Writing a publish
# ---------------------------------------------------------------------------
class PublishError(RuntimeError):
    pass


def _replace_dir(src_dir, dst_dir):
    """Swap src_dir in as dst_dir (renames), so readers never see a half-written publish."""
    parent = os.path.dirname(dst_dir)
    old = os.path.join(parent, f"{STAGING_PREFIX}old_{os.path.basename(dst_dir)}_{os.getpid()}")
    if os.path.isdir(dst_dir):
        for attempt in range(20):   # a file inside may be open for a moment (Windows)
            try:
                os.replace(dst_dir, old)
                break
            except OSError:
                if attempt == 19:
                    _overwrite_into(src_dir, dst_dir)
                    shutil.rmtree(src_dir, ignore_errors=True)
                    return
                time.sleep(0.5)
    os.replace(src_dir, dst_dir)
    shutil.rmtree(old, ignore_errors=True)


def _overwrite_into(src_dir, dst_dir):
    """Fallback when the folder itself cannot be renamed: replace its files one by one."""
    keep = set()
    for dp, _dn, fn in os.walk(src_dir):
        for f in fn:
            rel = os.path.relpath(os.path.join(dp, f), src_dir)
            keep.add(os.path.normcase(rel))
            dst = os.path.join(dst_dir, rel)
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copy2(os.path.join(dp, f), dst)
    for dp, _dn, fn in os.walk(dst_dir):
        for f in fn:
            rel = os.path.relpath(os.path.join(dp, f), dst_dir)
            if os.path.normcase(rel) not in keep:
                try:
                    os.remove(os.path.join(dp, f))
                except OSError:
                    pass


def create(root, entity_dir, task, files, source="", source_version=0, changeset=0, comment="", user="",
           validation=None, extra=None):
    """Replace the task's publish. files: [(name in publish, source path, role)]; sources may already be inside a
    staging folder of this task (they are moved, not copied). Returns the record."""
    if not files:
        raise PublishError("Nothing to publish")
    for _n, src, _r in files:
        if not os.path.isfile(src):
            raise PublishError(f"Missing file: {src}")
    base = publish_base(root, entity_dir)
    os.makedirs(base, exist_ok=True)
    build = os.path.join(base, f"{STAGING_PREFIX}new_{task}_{os.getpid()}")
    shutil.rmtree(build, ignore_errors=True)
    os.makedirs(build)
    try:
        entries = []
        for name, src, role in files:
            name = name.replace("\\", "/")
            dst = os.path.join(build, name.replace("/", os.sep))
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            if os.path.basename(os.path.dirname(os.path.dirname(src))) == os.path.basename(base) and \
                    os.path.basename(os.path.dirname(src)).startswith(STAGING_PREFIX):
                shutil.move(src, dst)
            else:
                shutil.copy2(src, dst)
            entries.append({"name": name, "size": os.path.getsize(dst), "sha1": sha1(dst), "role": role})
        rec = {"schema": PUBLISH_VERSION, "version": current_version(root, entity_dir, task) + 1, "task": task,
               "entity": entity_rel(root, entity_dir), "name": entity_name(entity_dir),
               "kind": entity_kind(entity_dir), "time": now_iso(), "user": user or pc.os_user(),
               "host": socket.gethostname(),
               "source": os.path.relpath(source, entity_dir).replace("\\", "/") if source else "",
               "source_version": int(source_version or 0), "changeset": int(changeset or 0),
               "comment": comment or "", "files": entries,
               "validation": validation or {"ok": True, "errors": [], "warnings": []}}
        if extra:
            rec.update(extra)
        write_json(os.path.join(build, RECORD), rec)
    except Exception:
        shutil.rmtree(build, ignore_errors=True)
        raise
    _replace_dir(build, task_dir(root, entity_dir, task))
    return rec


# ---------------------------------------------------------------------------
# Publish state on the entity (for trackers)
# ---------------------------------------------------------------------------
def set_state(entity_dir, task, state, message="", rec=None):
    """state: ok | warning | failed | waiting. Kept in the entity json so every tracker shows it."""
    path = entity_json_path(entity_dir)
    if not path:
        return

    def fn(data):
        p = data.setdefault("publish", {}).setdefault(task, {})
        p["state"] = state
        p["message"] = message
        p["checked"] = now_iso()
        if rec:
            p.update({"version": rec["version"], "time": rec["time"], "user": rec["user"],
                      "changeset": rec.get("changeset", 0)})
    try:
        pc.update_json(path, fn)
    except OSError:
        pass


def state(entity_dir, task):
    data = read_json(entity_json_path(entity_dir), {}) or {}
    return (data.get("publish") or {}).get(task) or {}


# ---------------------------------------------------------------------------
# What a changed file means
# ---------------------------------------------------------------------------
def game_task_folders():
    """{folder name: task id} for the project's folder layout."""
    return {pc.TASK_DIRS[t]: t for t in ("MDL", "RIG", "ANIM", "TEX", "BLOCKOUT", "LAYOUT")}


def task_of_path(root, path):
    """(entity_dir, task) that a work file belongs to, or ("", "")."""
    if is_publish_path(root, path):
        return "", ""
    ed = find_entity_dir(path, root)
    if not ed:
        return "", ""
    rel = os.path.relpath(path, ed).replace("\\", "/")
    parts = rel.split("/")
    if len(parts) < 2:
        return ed, ""
    kind = entity_kind(ed)
    if kind not in ("asset", "environment"):
        return ed, ""          # VFX (effects, VFX assets) are not published (game projects only)
    t = game_task_folders().get(parts[0], "")
    if kind == "asset" and t in ("BLOCKOUT", "LAYOUT"):
        t = ""
    if kind == "environment" and t not in ("BLOCKOUT", "LAYOUT"):
        t = ""
    return ed, t


def group_changes(root, paths):
    """{(entity_dir, task): [paths]} for changed paths; Publish areas and unknown files are left out."""
    out = {}
    for p in paths:
        ed, t = task_of_path(root, p)
        if ed and t:
            out.setdefault((ed, t), []).append(p)
    return out
