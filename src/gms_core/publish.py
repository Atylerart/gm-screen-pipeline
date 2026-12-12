"""Publishing: the shared copy of a task's output that Unreal, the Blender asset library and every layout use.

An artist presses Publish (Blender's Pipeline panel, Painter's File menu, or a task row in GM's Screen):
    1. Export the work file into a staging folder (Blender tasks: meshes, animations and a copy of the .blend;
       TEX: the T_<Set>_<Map> textures Painter exported).
    2. Validate. Errors stop the publish (the previous one stays); warnings are recorded and shown.
    3. Swap the staging folder in as <entity>/Publish/<TASK>/ (one live version, fixed file names, so links and
       reimports keep pointing at the same files).
    4. Update Unreal from the publish (MDL, RIG, ANIM, TEX), unless this user has Live update UE on: then their
       Unreal shows their work files until they turn it off.

Publish/<TASK>/publish.json:
    {"schema": 1, "version": 3, "task": "MDL", "entity": "Assets/Prop/Crate", "name": "Crate", "kind": "asset",
     "time", "user", "host", "source": "MDL/Crate_MDL.blend", "comment",
     "files": [{"name", "size", "sha1", "role"}], "validation": {"ok", "errors", "warnings"}}
The entity json gets "publish": {TASK: {"state": ok | warning | failed, "message", "version", "time", "user"}}.

Published files (fixed names):
    MDL   <Asset>_MDL.blend + SM_<Asset>.fbx (SK_ for skeletal)      role blend / mesh
    RIG   <Asset>_RIG.blend + SK_<Asset>.fbx                          role blend / mesh
    ANIM  <Asset>_ANIM.blend + Anim/AS_*.fbx                          role blend / anim
    TEX   T_<Set>_<Map>.<ext>                                         role texture
    BLOCKOUT, LAYOUT   <Env>_<Task>.blend                             role blend
"""
import hashlib
import os
import shutil
import socket
import time

from . import apps, layout, model, project, unreal
from .util import now_iso, read_json, rel, write_json

SCHEMA = 1
STAGING_PREFIX = ".gms_"
RECORD = "publish.json"
REQUIRED_MAPS = ("BC", "N", "ORM")


class PublishError(RuntimeError):
    pass


# ---------------------------------------------------------------------------
# Where publishes are
# ---------------------------------------------------------------------------
def publish_base(entity_dir):
    return os.path.join(entity_dir, layout.for_path(entity_dir).publish)


def task_dir(entity_dir, task):
    return os.path.join(publish_base(entity_dir), task)


def record(entity_dir, task):
    """publish.json of the task's publish, or None."""
    return read_json(os.path.join(task_dir(entity_dir, task), RECORD))


def files_by_role(entity_dir, task, role):
    rec = record(entity_dir, task) or {}
    d = task_dir(entity_dir, task)
    out = []
    for f in rec.get("files", []):
        p = os.path.join(d, f["name"].replace("/", os.sep))
        if f.get("role") == role and os.path.isfile(p):
            out.append(p)
    return out


def published_file(entity_dir, task, role):
    hits = files_by_role(entity_dir, task, role)
    return hits[0] if hits else ""


def is_publish_path(path):
    """True for anything inside a Publish folder or a publish staging folder."""
    ed = model.find_entity_dir(path)
    if not ed:
        return False
    parts = rel(path, ed).split("/")
    return parts[0] == layout.for_path(ed).publish or any(p.startswith(STAGING_PREFIX) for p in parts)


def staging_dir(entity_dir, task):
    """A new folder at the same depth as Publish/<TASK>, so a .blend saved there keeps its relative links right when
    it is moved into place."""
    d = os.path.join(publish_base(entity_dir), f"{STAGING_PREFIX}{task}_{os.getpid()}_{int(time.time() * 1000)}")
    os.makedirs(d, exist_ok=True)
    return d


# ---------------------------------------------------------------------------
# State shown by the trackers
# ---------------------------------------------------------------------------
def set_state(entity_dir, task, state, message="", rec=None):
    """state: ok | warning | failed."""
    def fn(data):
        p = data.setdefault("publish", {}).setdefault(task, {})
        p.update(state=state, message=message, checked=now_iso())
        if rec:
            p.update(version=rec["version"], time=rec["time"], user=rec["user"])
    try:
        model.update_entity(entity_dir, fn)
    except OSError:
        pass


def state(entity_dir, task, data=None):
    data = data if data is not None else model.entity_data(entity_dir)
    return (data.get("publish") or {}).get(task) or {}


# ---------------------------------------------------------------------------
# Validation of textures (Blender tasks are validated inside Blender, see the add-on's publish module)
# ---------------------------------------------------------------------------
def image_size(path):
    """(w, h) from a PNG / TGA / JPEG header without loading the image, or None."""
    try:
        with open(path, "rb") as f:
            head = f.read(64 * 1024)
    except OSError:
        return None
    if head[:8] == b"\x89PNG\r\n\x1a\n" and len(head) >= 24:
        return int.from_bytes(head[16:20], "big"), int.from_bytes(head[20:24], "big")
    if path.lower().endswith(".tga") and len(head) >= 18:
        return int.from_bytes(head[12:14], "little"), int.from_bytes(head[14:16], "little")
    if head[:2] == b"\xff\xd8":
        i = 2
        while i + 9 < len(head):
            if head[i] != 0xFF:
                i += 1
                continue
            if head[i + 1] in (0xC0, 0xC1, 0xC2):
                return int.from_bytes(head[i + 7:i + 9], "big"), int.from_bytes(head[i + 5:i + 7], "big")
            i += 2 + int.from_bytes(head[i + 2:i + 4], "big")
    return None


def validate_textures(sets, tex_size=0):
    errors, warnings = [], []
    if not sets:
        errors.append("No T_<Set>_<Map> textures exported yet (save in Painter to export them).")
    for s, maps in sorted(sets.items()):
        missing = [m for m in REQUIRED_MAPS if m not in maps]
        if missing:
            warnings.append(f"Texture set {s} has no {'/'.join(missing)} map.")
        sizes = set()
        for p in maps.values():
            wh = image_size(p)
            if not wh:
                continue
            w, h = wh
            sizes.add(wh)
            if w & (w - 1) or h & (h - 1):
                errors.append(f"{os.path.basename(p)} is {w}x{h}: not a power of two.")
            elif tex_size and max(w, h) > tex_size:
                warnings.append(f"{os.path.basename(p)} is {w}x{h}, larger than the asset's {tex_size} px.")
        if len(sizes) > 1:
            warnings.append(f"Texture set {s}: the maps have different sizes.")
    return {"errors": errors, "warnings": warnings}


def export_textures(entity_dir):
    sets = model.texture_sets(entity_dir)
    data = model.entity_data(entity_dir)
    val = validate_textures(sets, int(data.get("texture_size") or 0))
    files = [(os.path.basename(p), p, "texture") for maps in sets.values() for p in maps.values()]
    return {"files": files, "validation": val, "source": model.painter_project(entity_dir)}


def export_in_blender(root, entity_dir, task, staging):
    """Export a Blender task's work file in background Blender (the add-on's publish export)."""
    src = model.existing_work_file(entity_dir, task)
    if not src:
        return {"validation": {"errors": [f"There is no {model.TASK_LABELS.get(task, task)} work file yet."],
                               "warnings": []}}
    cmd = {"op": "publish_export", "root": root, "entity_dir": entity_dir, "task": task, "out_dir": staging}
    res, tail = apps.run_blender_job(cmd, src)
    if res is None:
        res = {"ok": False, "error": "Blender gave no result: " + " | ".join(tail[-3:])}
    if not res.get("ok", True) and res.get("error"):
        res.setdefault("validation", {"errors": [], "warnings": []})["errors"].append(res["error"])
    res["source"] = src
    return res


# ---------------------------------------------------------------------------
# Writing a publish
# ---------------------------------------------------------------------------
def sha1(path, block=1 << 20):
    h = hashlib.sha1()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(block), b""):
            h.update(b)
    return h.hexdigest()


def _replace_dir(src_dir, dst_dir):
    """Swap src_dir in as dst_dir with renames, so readers never see a half-written publish."""
    old = os.path.join(os.path.dirname(dst_dir), f"{STAGING_PREFIX}old_{os.path.basename(dst_dir)}_{os.getpid()}")
    if os.path.isdir(dst_dir):
        for attempt in range(20):          # a file inside may be open for a moment (Windows)
            try:
                os.replace(dst_dir, old)
                break
            except OSError:
                if attempt == 19:
                    raise PublishError(f"{dst_dir} is in use by another program. Close it and publish again.")
                time.sleep(0.5)
    os.replace(src_dir, dst_dir)
    shutil.rmtree(old, ignore_errors=True)


def write(entity_dir, task, files, source="", comment="", user="", validation=None):
    """Replace the task's publish. files: [(name in the publish, source path, role)]. Files already inside a
    staging folder of this entity are moved, others copied. Returns the record."""
    if not files:
        raise PublishError("Nothing to publish.")
    for _n, src, _r in files:
        if not os.path.isfile(src):
            raise PublishError(f"Missing file: {src}")
    base = publish_base(entity_dir)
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
            in_staging = os.path.basename(os.path.dirname(src)).startswith(STAGING_PREFIX) and \
                os.path.normcase(os.path.dirname(os.path.dirname(src))) == os.path.normcase(base)
            (shutil.move if in_staging else shutil.copy2)(src, dst)
            entries.append({"name": name, "size": os.path.getsize(dst), "sha1": sha1(dst), "role": role})
        prev = record(entity_dir, task) or {}
        rec = {"schema": SCHEMA, "version": int(prev.get("version") or 0) + 1, "task": task,
               "entity": rel(entity_dir, project.find_root(entity_dir) or os.path.dirname(entity_dir)),
               "name": model.entity_name(entity_dir), "kind": model.entity_kind(entity_dir), "time": now_iso(),
               "user": user, "host": socket.gethostname(), "source": rel(source, entity_dir) if source else "",
               "comment": comment or "", "files": entries,
               "validation": validation or {"ok": True, "errors": [], "warnings": []}}
        write_json(os.path.join(build, RECORD), rec)
    except Exception:
        shutil.rmtree(build, ignore_errors=True)
        raise
    _replace_dir(build, task_dir(entity_dir, task))
    return rec


def publish_task(root, entity_dir, task, comment="", user="", exporter=None, update_ue=True, log=print):
    """Publish one task. exporter(root, entity_dir, task, staging) -> {"files", "validation", "source"} does the
    Blender export (default: background Blender; the add-on passes its in-process export).
    Returns {"ok", "message", "record"?, "warnings"?, "unreal"?}. Runs for a while: call it off the UI thread."""
    from . import live
    name = model.entity_name(entity_dir)
    label = f"{name} {model.TASK_LABELS.get(task, task)}"
    user = user or project.user_name(root, project.current_user(root))
    staging = ""
    try:
        if task == "TEX":
            out = export_textures(entity_dir)
        elif task in model.PUBLISHED_TASKS:
            staging = staging_dir(entity_dir, task)
            out = (exporter or export_in_blender)(root, entity_dir, task, staging)
        else:
            return {"ok": False, "message": f"{label} has nothing to publish (it is done in Unreal)."}
        val = out.get("validation") or {}
        val = {"errors": list(val.get("errors", [])), "warnings": list(val.get("warnings", []))}
        val["ok"] = not val["errors"]
        if not val["ok"] or not out.get("files"):
            msg = "; ".join(val["errors"][:3]) or "Nothing to publish."
            set_state(entity_dir, task, "failed", msg)
            log(f"{label}: not published: {msg}")
            return {"ok": False, "message": msg, "errors": val["errors"], "warnings": val["warnings"]}
        rec = write(entity_dir, task, [tuple(f) for f in out["files"]], source=out.get("source", ""),
                    comment=comment, user=user, validation=val)
    finally:
        if staging:
            shutil.rmtree(staging, ignore_errors=True)
    warn = "; ".join(val["warnings"][:3])
    set_state(entity_dir, task, "warning" if warn else "ok", warn, rec)
    log(f"{label}: published #{rec['version']}" + (f" (warnings: {warn})" if warn else ""))
    project.log_activity(root, "publish", entity_dir, task, to=str(rec["version"]), text=comment)
    result = {"ok": True, "record": rec, "warnings": val["warnings"],
              "message": f"Published #{rec['version']}" + (f" with warnings: {warn}" if warn else "")}
    if update_ue and task in model.UE_TASKS and model.entity_kind(entity_dir) == "asset":
        if live.enabled():
            result["unreal"] = "Live update UE is on, so your Unreal keeps showing your work file."
        else:
            res = update_unreal(root, entity_dir, task, log=log)
            result["unreal"] = res.get("message", "")
    return result


# ---------------------------------------------------------------------------
# Unreal from the publish
# ---------------------------------------------------------------------------
def publish_import_params(root, entity_dir, task):
    """Import parameters with every file taken from the publish. task MDL / RIG: mesh + textures, TEX: textures,
    ANIM: animations."""
    data = model.entity_data(entity_dir)
    mesh_task = "RIG" if data.get("mesh_type") == "skeletal" and record(entity_dir, "RIG") else "MDL"
    mesh, textures, anims = "", {}, []
    if task in ("MDL", "RIG"):
        mesh = published_file(entity_dir, mesh_task, "mesh")
    if task in ("MDL", "RIG", "TEX"):
        for f in files_by_role(entity_dir, "TEX", "texture"):
            m = model.TEX_FILE_RE.match(os.path.basename(f))
            if m:
                textures.setdefault(m.group("set"), {})[m.group("map").upper()] = f
    if task == "ANIM":
        anims = files_by_role(entity_dir, "ANIM", "anim")
    return unreal.import_params(root, entity_dir, mesh, textures, anims)


def update_unreal(root, entity_dir, task, log=print, offline=True):
    """Reimport the asset's Unreal assets from its publish (open editor, else the command-line editor).
    Returns {"ok", "message"}."""
    from . import ue_paths
    name = model.entity_name(entity_dir)
    if not ue_paths.uproject_for_root(root) or not project.tool("ue_editor_exe"):
        return {"ok": True, "message": "Unreal not updated: set the Unreal project and editor in GM's Screen."}
    params = publish_import_params(root, entity_dir, task)
    if not (params["mesh"] or params["textures"] or params["anims"]):
        return {"ok": True, "message": "Nothing published for Unreal yet."}
    try:
        res = unreal.import_asset(root, entity_dir, params, offline=offline, log=log)
    except Exception as e:  # noqa: BLE001
        res = {"ok": False, "error": str(e)}
    if not res.get("ok"):
        msg = f"Unreal update failed: {res.get('error', 'no answer')}"
        log(f"{name}: {msg}")
        return {"ok": False, "message": msg}
    log(f"{name}: Unreal updated from the publish ({params['dest']})")
    return {"ok": True, "message": f"Unreal updated ({params['dest']})."}
