"""Publish: export an asset into its Export folder and import it into Unreal.

Export/ is what Unreal imports (Reimport in Unreal points there too). Publishing writes it and imports it into your
Unreal; checking it in (by hand, in version control) is what shares it with the team. There is one Publish per part of an
asset, pressed in Blender, Painter or GM's Screen:

    part       source (work file)                 written to Export/                 tasks
    mesh       <Asset>.blend                       SM_<Asset>.fbx                     Modeling
               <Asset>_Rig.blend (skeletal)        SK_<Asset>.fbx (+ skeleton)        Rigging
    textures   <Asset>.spp (Painter's exports)     T_<Set>_<Map>.png                  Texturing
    anims      Animations/<Asset>_Anim.blend       Anim/AS_<Asset>_<Action>.fbx       Animation
    images     Images/ (2D / UI assets)            T_<Asset>_<Image>.png              Images (gms_core.images)

Placeholders: while the Low collection of <Asset>.blend is empty, the mesh publish exports the Blockout collection
under the final name. Unreal gets SM_<Asset> right away (with simple collision) and level placements keep working;
the finished mesh later reimports over the same asset.
Skeletal assets (characters): until the rig file has been published, Publish in <Asset>.blend sends the model (Low,
else Blockout) as a static SM_<Asset> placeholder. Publish in <Asset>_Rig.blend sends SK_<Asset> with its skeleton.
Unreal can't turn a static mesh into a skeletal one in place: whatever used SM_<Asset> is pointed at SK_<Asset>
by hand, then the placeholder can be deleted.

asset.json "publish": {part: {"time", "user", "source", "fingerprint": {"size", "mtime", "sha1"}, "files",
"placeholder", "bounds", "comment", "warnings"}}. The fingerprint of the source file at publish time is what the
status dots compare against (a fingerprint, not the file date: syncing changes dates, not content).

Status of a part (status()):
    none          never published                                   grey
    placeholder   the blockout is in Unreal, unchanged since        blue
    current       published and the source hasn't changed since     green
    changed       the source changed since the last publish         orange
"""
import hashlib
import os
import shutil
import threading

from . import apps, layout, model, project, unreal
from .util import cache_dir, make_writable, norm, now_iso, read_json, rel, write_json

PARTS = ("mesh", "textures", "anims", "images")
PART_OF_TASK = {"MDL": "mesh", "RIG": "mesh", "TEX": "textures", "ANIM": "anims", "IMAGES": "images"}
PART_LABEL = {"mesh": "Mesh", "textures": "Textures", "anims": "Animations", "images": "Images"}
STATES = ("none", "placeholder", "current", "changed")
STATE_LABEL = {"none": "Not published", "placeholder": "Placeholder in Unreal", "current": "Published, up to date",
               "changed": "Saved, not published"}
STATE_COLOR = {"none": "#6b7280", "placeholder": "#3b82f6", "current": "#22c55e", "changed": "#f59e0b"}
REQUIRED_MAPS = ("BC", "N", "ORM")
PLACEHOLDER_TOLERANCE = 0.25     # final mesh size / pivot may differ this much from the placeholder before a warning


class PublishError(RuntimeError):
    pass


# ---------------------------------------------------------------------------
# Where things are
# ---------------------------------------------------------------------------
def part_of(task):
    return PART_OF_TASK.get(task, "")


def parts_of_task(asset_dir, task, data=None):
    """The parts a task's Publish sends. Texturing sends the mesh too (with its file's materials) once the
    Texturing file exists, except for skeletal assets (their mesh comes from the rig file) and Material assets (no
    mesh); without the file it sends Painter's exported textures."""
    part = part_of(task)
    if task != "TEX" or not part:
        return [part] if part else []
    data = data if data is not None else model.entity_data(asset_dir)
    if model.is_skeletal(data) or not model.category(data.get("category", ""))[4] or \
            not os.path.isfile(model.tex_file(asset_dir)):
        return ["textures"]
    return ["mesh", "textures"]


def needs_blender(asset_dir, task):
    """True when publishing the task runs background Blender (not Concept, 2D / UI images, or Painter's exports of an
    asset without a Texturing file)."""
    return task not in ("CONCEPT", "IMAGES") and not (task == "TEX" and not os.path.isfile(model.tex_file(asset_dir)))


def source_file(asset_dir, part, data=None):
    """The work file a part is published from. Mesh: the rig file of a skeletal asset once it exists, else the
    Texturing file once it exists (the mesh with its materials), else the model. Textures: the Texturing file once
    it exists (every map its materials use), else the Painter project's exports."""
    tex = model.tex_file(asset_dir)
    if part == "mesh":
        data = data if data is not None else model.entity_data(asset_dir)
        if model.is_skeletal(data):
            return model.rig_file(asset_dir) if os.path.isfile(model.rig_file(asset_dir)) else \
                model.asset_file(asset_dir)
        return tex if os.path.isfile(tex) else model.asset_file(asset_dir)
    if part == "textures":
        return tex if os.path.isfile(tex) else model.painter_project(asset_dir)
    if part == "anims":
        return model.anim_file(asset_dir)
    return ""


def export_dir(asset_dir):
    return model.export_dir(asset_dir)


def anim_export_dir(asset_dir):
    return os.path.join(export_dir(asset_dir), layout.ANIM_EXPORT_DIR)


def record(asset_dir, part, data=None):
    """The part's publish record from asset.json, or {}."""
    data = data if data is not None else model.entity_data(asset_dir)
    return ((data or {}).get("publish") or {}).get(part) or {}


def exported_files(asset_dir, part, data=None):
    """Files of the part's last publish that are still in Export/."""
    out = []
    for f in record(asset_dir, part, data).get("files", []):
        p = os.path.join(asset_dir, f.replace("/", os.sep))
        if os.path.isfile(p):
            out.append(p)
    return out


# ---------------------------------------------------------------------------
# Fingerprints and status
# ---------------------------------------------------------------------------
_sha_cache = {}            # (normcase path, size, mtime) -> sha1
_sha_lock = threading.Lock()


def sha1(path, block=1 << 20):
    h = hashlib.sha1()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(block), b""):
            h.update(b)
    return h.hexdigest()


def _cached_sha1(path, size, mtime):
    k = (os.path.normcase(path), size, mtime)
    with _sha_lock:
        hit = _sha_cache.get(k)
    if hit:
        return hit
    h = sha1(path)
    with _sha_lock:
        _sha_cache[k] = h
    return h


def fingerprint(path):
    """{"size", "mtime", "sha1"} of a file, or {} when it doesn't exist."""
    try:
        st = os.stat(path)
    except OSError:
        return {}
    return {"size": st.st_size, "mtime": round(st.st_mtime, 3), "sha1": _cached_sha1(path, st.st_size,
                                                                                     round(st.st_mtime, 3))}


def unchanged(path, fp):
    """True when the file still matches a fingerprint. Size first, then the date, then the content (the hash is
    only computed when the date moved, and remembered)."""
    if not fp:                  # there was no source file at publish time (e.g. textures exported by hand)
        return not os.path.isfile(path)
    try:
        st = os.stat(path)
    except OSError:
        return True             # the source is gone (moved / not synced): nothing newer to publish
    if st.st_size != fp.get("size"):
        return False
    mt = round(st.st_mtime, 3)
    if mt == fp.get("mtime"):
        return True
    try:
        return _cached_sha1(path, st.st_size, mt) == fp.get("sha1")
    except OSError:
        return True


def status(asset_dir, part, data=None):
    """none | placeholder | current | changed (see the module doc)."""
    rec = record(asset_dir, part, data)
    if not rec:
        return "none"
    if part == "images":
        from . import images
        return images.state(asset_dir, data)
    src = source_file(asset_dir, part, data)
    if rec.get("source") and rec["source"] != rel(src, asset_dir):
        return "changed"            # e.g. a character's rig file now exists but only the model was published
    if not unchanged(src, rec.get("fingerprint")):
        return "changed"
    for r, fp in (rec.get("inputs") or {}).items():      # e.g. the model under the Texturing file, Painter's maps
        if not unchanged(os.path.join(asset_dir, r.replace("/", os.sep)), fp):
            return "changed"
    return "placeholder" if rec.get("placeholder") else "current"


TASK_FILES = {"MDL": model.asset_file, "RIG": model.rig_file, "TEX": model.tex_file, "ANIM": model.anim_file}


def _task_files(asset_dir, task):
    """(this task's own work files, every other task's work files), relative to the asset folder. Texturing also
    owns the Painter project, so Painter's maps under a publish count as Texturing work."""
    own, other = set(), set()
    for t, fn in TASK_FILES.items():
        (own if t == task else other).add(rel(fn(asset_dir), asset_dir))
    (own if task == "TEX" else other).add(rel(model.painter_project(asset_dir), asset_dir))
    return own, other


def task_state(asset_dir, task, data=None):
    """none | placeholder | current | changed for ONE task's row: "changed" only when a file of this task was saved
    after the last publish that used it (the Modeling row stays green when Texturing publishes the mesh from the
    Texturing file, and turns orange again only when the model file itself changes). "" for tasks with nothing to
    publish."""
    data = data if data is not None else model.entity_data(asset_dir)
    if task == "CONCEPT":
        from . import concept
        return concept.state(asset_dir, data)
    part = part_of(task)
    if not part or model.entity_kind(asset_dir) != "asset":
        return ""
    if part == "images":
        return status(asset_dir, part, data)
    own, other = _task_files(asset_dir, task)
    parts = [part] + [p for p in parts_of_task(asset_dir, task, data) if p != part]
    states = []
    for p in parts:
        rec = record(asset_dir, p, data)
        if not rec:
            states.append("none")
            continue
        files = {}
        src = rec.get("source") or rel(source_file(asset_dir, p, data), asset_dir)
        if src:
            files[src] = rec.get("fingerprint")
        files.update(rec.get("inputs") or {})
        mine = {f: fp for f, fp in files.items() if f in own or (task == "TEX" and p == "textures" and f not in other)}
        if not mine:
            # This task's file wasn't part of that publish (e.g. the rig file of a character that only had its model
            # published): nothing of this task is in Unreal yet, if it has a work file.
            states.append("none" if any(os.path.isfile(os.path.join(asset_dir, f.replace("/", os.sep)))
                                        for f in own) else "")
            continue
        if not all(unchanged(os.path.join(asset_dir, f.replace("/", os.sep)), fp) for f, fp in mine.items()):
            states.append("changed")
        else:
            states.append("placeholder" if rec.get("placeholder") else "current")
    return combine(states)


def task_status(asset_dir, task, data=None):
    """Status of the parts a task publishes ("" for tasks with nothing to publish)."""
    if model.entity_kind(asset_dir) != "asset":
        return ""
    return combine([status(asset_dir, p, data) for p in parts_of_task(asset_dir, task, data)])


def combine(states):
    """One state for several parts: changed > none (when nothing is published) > placeholder > current."""
    states = [s for s in states if s]
    if not states:
        return ""
    if "changed" in states:
        return "changed"
    if all(s == "none" for s in states):
        return "none"
    if "placeholder" in states:
        return "placeholder"
    return "current"


def entity_status(asset_dir, data=None):
    """One state for an asset (its parts that have a task), "" for environments."""
    data = data if data is not None else model.entity_data(asset_dir)
    if model.entity_kind(asset_dir) != "asset":
        return ""
    parts = []
    for t in (data.get("tasks") or {}):
        p = part_of(t)
        if p and p not in parts:
            parts.append(p)
    return combine([status(asset_dir, p, data) for p in parts])


TASK_STATE_HELP = {
    "none": "Not published yet: Unreal doesn't have this task's work.",
    "placeholder": "Unreal has the blockout as a placeholder, and nothing was saved since.",
    "current": "Published, up to date: Unreal has everything saved in this task's file.",
    "changed": "Saved, not published: this task's file was saved after its last publish. Publish to send the "
               "changes to Unreal.",
}


def task_tip(asset_dir, task, data=None, state=None):
    """Tooltip text for a task's publish dot: what the state means, and when / who published last."""
    data = data if data is not None else model.entity_data(asset_dir)
    st = task_state(asset_dir, task, data) if state is None else state
    if not st:
        return ""
    text = TASK_STATE_HELP.get(st, st)
    recs = [record(asset_dir, p, data) for p in parts_of_task(asset_dir, task, data)]
    rec = max((r for r in recs if r), key=lambda r: r.get("time", ""), default=None)
    if rec:
        text += f" Last published {rec.get('time', '')[:16].replace('T', ' ')}"
        text += f" by {rec['user']}." if rec.get("user") else "."
    if part_of(task) == "mesh" and model_newer_than_rig(asset_dir, data):
        text += (f" The model file is newer than {os.path.basename(model.rig_file(asset_dir))}: open the rig file and"
                 " use Update Mesh from Model.")
    return text


def status_tip(asset_dir, part, data=None, team=None):
    """Tooltip text: the state, and when / who published last."""
    st = status(asset_dir, part, data)
    rec = record(asset_dir, part, data)
    text = STATE_LABEL[st]
    if rec:
        text += f". Last published {rec.get('time', '')[:16].replace('T', ' ')}"
        if rec.get("user"):
            text += f" by {rec['user']}"
        if rec.get("placeholder"):
            text += " (placeholder)"
    if st == "changed":
        text += ". Publish to send the changes to Unreal."
    if part == "mesh" and model_newer_than_rig(asset_dir, data):
        text += (f" The model file is newer than {os.path.basename(model.rig_file(asset_dir))}: open the rig file and"
                 " use Update Mesh from Model.")
    return text


def model_newer_than_rig(asset_dir, data=None):
    """True for a skeletal asset whose model file was saved after its rig file."""
    data = data if data is not None else model.entity_data(asset_dir)
    if not model.is_skeletal(data):
        return False
    try:
        return os.path.getmtime(model.asset_file(asset_dir)) > os.path.getmtime(model.rig_file(asset_dir)) + 1
    except OSError:
        return False


# ---------------------------------------------------------------------------
# Exports done here (textures) and in background Blender (mesh, anims)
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


def export_textures(root, asset_dir, part="textures", out_dir=None):
    """Copy Painter's exports (this person's .local/Textures) into Export/."""
    sets = model.texture_sets(asset_dir)
    data = model.entity_data(asset_dir)
    val = validate_textures(sets, int(data.get("texture_size") or 0))
    files = []
    if not val["errors"]:
        out_dir = out_dir or export_dir(asset_dir)
        os.makedirs(out_dir, exist_ok=True)
        for maps in sets.values():
            for p in maps.values():
                dst = os.path.join(out_dir, os.path.basename(p))
                shutil.copy2(p, dst)
                files.append(dst)
    return {"files": files, "validation": val, "source": model.painter_project(asset_dir)}


def export_in_blender(root, asset_dir, part, out_dir=None):
    """Export the mesh or the animations of the asset's Blender file in background Blender (the add-on's
    publish_export job). Returns the exporter result (see publish())."""
    src = source_file(asset_dir, part)
    if not os.path.isfile(src):
        return {"validation": {"errors": [f"There is no {os.path.basename(src)} yet."], "warnings": []}}
    cmd = {"op": "publish_export", "root": root, "entity_dir": asset_dir, "part": part,
           "out_dir": out_dir or export_dir(asset_dir)}
    res, tail = apps.run_blender_job(cmd, src)
    if res is None:
        res = {"ok": False, "error": "Blender gave no result: " + " | ".join(tail[-3:])}
    if not res.get("ok", True) and res.get("error"):
        res.setdefault("validation", {"errors": [], "warnings": []})["errors"].append(res["error"])
    res["source"] = src
    return res


def default_exporter(root, asset_dir, part):
    if part == "images":
        from . import images
        return images.export(asset_dir)
    if part == "textures" and not os.path.isfile(model.tex_file(asset_dir)):
        return export_textures(root, asset_dir)
    return export_in_blender(root, asset_dir, part)


def placeholder_warnings(prev, bounds):
    """Warnings when a finished mesh replaces a placeholder of a different size or pivot (placed copies in levels
    keep their transform, so they would shift). bounds: {"min": [x, y, z], "max": [x, y, z]} in metres."""
    if not prev or not prev.get("placeholder") or not prev.get("bounds") or not bounds:
        return []
    a, b = prev["bounds"], bounds
    out = []
    try:
        sa = [a["max"][i] - a["min"][i] for i in range(3)]
        sb = [b["max"][i] - b["min"][i] for i in range(3)]
        big = max(max(sa), max(sb), 1e-6)
        if any(abs(sa[i] - sb[i]) > PLACEHOLDER_TOLERANCE * big for i in range(3)):
            out.append("The finished mesh is a different size from its placeholder "
                       f"({' x '.join(f'{v:.2f}' for v in sa)} m -> {' x '.join(f'{v:.2f}' for v in sb)} m): "
                       "check the copies placed in levels.")
        ca = [(a["max"][i] + a["min"][i]) / 2 for i in range(3)]
        cb = [(b["max"][i] + b["min"][i]) / 2 for i in range(3)]
        if any(abs(ca[i] - cb[i]) > PLACEHOLDER_TOLERANCE * big for i in range(3)) or \
                abs(a["min"][2] - b["min"][2]) > PLACEHOLDER_TOLERANCE * big:
            out.append("The finished mesh sits differently around its pivot than the placeholder: the copies "
                       "placed in levels will shift. Match the pivot (origin) to the blockout's.")
    except (KeyError, IndexError, TypeError):
        pass
    return out


# ---------------------------------------------------------------------------
# Publish
# ---------------------------------------------------------------------------
def publish(root, asset_dir, part, comment="", user="", exporter=None, update_ue=True, log=print, task="",
            library=True):
    """Export one part into Export/, record it, import it into Unreal, and (mesh) refresh the asset's entry in the
    project's Blender asset library (library=False: the caller does that itself, in the open model file).
    exporter(root, asset_dir, part) -> {"files": [paths written into Export/], "validation": {"errors",
    "warnings"}, "source", "placeholder"?, "bounds"?} (default: textures copied here, mesh / anims in background
    Blender; the add-on passes its in-process export).
    Returns {"ok", "message", "warnings", "unreal"?, "placeholder"?}. Runs for a while: call it off the UI thread."""
    if model.entity_kind(asset_dir) != "asset" or part not in PARTS:
        return {"ok": False, "message": "Only assets publish to Unreal (environments sync their level)."}
    name = model.entity_name(asset_dir)
    label = f"{name} {PART_LABEL[part].lower()}"
    user = user or project.user_name(root, project.current_user(root))
    data = model.entity_data(asset_dir)
    prev = record(asset_dir, part, data)
    make_writable(export_dir(asset_dir))          # checked-in exports are read-only until overwritten
    make_writable(os.path.join(asset_dir, model.ASSET_JSON))
    try:
        out = (exporter or default_exporter)(root, asset_dir, part)
    except PermissionError as e:
        msg = (f"Windows refused to write {getattr(e, 'filename', '') or 'a file'} ({e.strerror or e}). "
               "Close any program that has it open (Unreal, Painter, an image viewer) and publish again.")
        log(f"{label}: not published: {msg}")
        return {"ok": False, "message": msg, "errors": [msg], "warnings": []}
    val = out.get("validation") or {}
    errors, warnings = list(val.get("errors", [])), list(val.get("warnings", []))
    files = [f for f in out.get("files") or [] if os.path.isfile(f)]
    if errors or not files:
        msg = "; ".join(errors[:3]) or "Nothing was exported."
        log(f"{label}: not published: {msg}")
        return {"ok": False, "message": msg, "errors": errors or [msg], "warnings": warnings}
    placeholder = bool(out.get("placeholder"))
    warnings += placeholder_warnings(prev, out.get("bounds"))
    new_rel = [rel(f, asset_dir) for f in files]
    written = {f.lower() for f in new_rel}         # without capitals: Windows and macOS see one file
    for old in prev.get("files", []):              # files the last publish wrote and this one didn't (old actions)
        if old.lower() not in written:
            try:
                os.remove(os.path.join(asset_dir, old.replace("/", os.sep)))
            except OSError:
                pass
    src = out.get("source") or source_file(asset_dir, part)
    inputs = {rel(p, asset_dir): fingerprint(p) for p in out.get("inputs") or [] if os.path.isfile(p)}
    rec = {"time": now_iso(), "user": user, "source": rel(src, asset_dir) if src else "",
           "fingerprint": fingerprint(src) if src else {}, "inputs": inputs, "trims": out.get("trims") or {},
           "files": new_rel, "placeholder": placeholder,
           "bounds": out.get("bounds") or prev.get("bounds"), "comment": comment or "", "warnings": warnings[:10]}
    model.update_entity(asset_dir, lambda d: d.setdefault("publish", {}).__setitem__(part, rec))
    task = task or next((t for t in ("MDL", "TEX", "ANIM", "IMAGES") if PART_OF_TASK[t] == part), "")
    project.log_activity(root, "publish", asset_dir, task, to=PART_LABEL[part], text=comment)
    what = "placeholder (blockout)" if placeholder else PART_LABEL[part].lower()
    warn = "; ".join(warnings[:3])
    log(f"{label}: exported {len(files)} file(s) to {layout.for_path(asset_dir).export}/"
        + (f" (warnings: {warn})" if warn else ""))
    result = {"ok": True, "warnings": warnings, "placeholder": placeholder,
              "message": f"Published the {what}" + (f", with warnings: {warn}" if warn else "")}
    if update_ue:
        ue = update_unreal(root, asset_dir, part, log=log)
        result["unreal"] = ue.get("message", "")
        result["unreal_ok"] = bool(ue.get("ok"))
        result["warnings"] += ue.get("warnings") or []
        if part == "mesh" and library:
            update_library(root, asset_dir, log)
    return result


def library_file(asset_dir, data=None):
    """The work file that holds the asset's Blender library entry: the Texturing file once it exists and the
    finished mesh is published (the mesh with its materials and textures), else the model file (the blockout
    placeholder, or the bare mesh before texturing)."""
    data = data if data is not None else model.entity_data(asset_dir)
    tex = model.tex_file(asset_dir)
    rec = record(asset_dir, "mesh", data)
    if os.path.isfile(tex) and rec and not rec.get("placeholder"):
        return tex
    return model.asset_file(asset_dir)


def library_candidates(asset_dir):
    """Work files that may hold the entry (the model and Texturing files that exist)."""
    return [f for f in (model.asset_file(asset_dir), model.tex_file(asset_dir)) if os.path.isfile(f)]


def fresh_parts(asset_dir, data=None):
    """Parts whose publish still matches its work files."""
    return [p for p in PARTS if status(asset_dir, p, data) in ("current", "placeholder")]


def refresh_fingerprints(asset_dir, parts):
    """After the pipeline itself re-saved a work file (its library entry), the publishes that matched before match
    again, so the dot doesn't turn orange for a change nobody made."""
    if not parts:
        return

    def upd(d):
        for p in parts:
            rec = (d.get("publish") or {}).get(p)
            if not rec:
                continue
            if rec.get("source") and rec.get("fingerprint"):
                rec["fingerprint"] = fingerprint(os.path.join(asset_dir, rec["source"].replace("/", os.sep)))
            for r, fp in list((rec.get("inputs") or {}).items()):
                if fp:
                    rec["inputs"][r] = fingerprint(os.path.join(asset_dir, r.replace("/", os.sep)))
    model.update_entity(asset_dir, upd)


def _same(a, b):
    return os.path.normcase(os.path.normpath(a)) == os.path.normcase(os.path.normpath(b))


def update_library(root, asset_dir, log=print, skip=()):
    """Refresh the asset's Blender asset library entry (placeholder, bare or textured mesh, thumbnail) in its
    library file, and remove a stale entry from the other work file, in background Blender. skip: files the caller
    updates itself (the one open in Blender). The library is the project folder itself, so this is all a publish
    has to do there."""
    target = library_file(asset_dir)
    files = [f for f in [target] + [f for f in library_candidates(asset_dir) if not _same(f, target)]
             if os.path.isfile(f) and not any(_same(f, s) for s in skip)]
    if not files:
        return bool(skip)
    fresh = fresh_parts(asset_dir)
    try:
        res, tail = apps.run_blender_job({"op": "library_entry", "root": root, "asset_dir": asset_dir,
                                          "clear": files[1:]}, files[0], timeout=600)
    except Exception as e:  # noqa: BLE001
        log(f"Blender asset library not updated: {e}")
        return False
    refresh_fingerprints(asset_dir, fresh)
    if not res or not res.get("ok", True):
        log("Blender asset library not updated: " + ((res or {}).get("error") or " | ".join(tail[-3:])))
        return False
    return True


def publish_task(root, entity_dir, task, comment="", user="", exporter=None, update_ue=True, log=print,
                 library=True, files=None):
    """Publish the parts a task makes (Modeling / Rigging: mesh, Texturing: mesh with its materials + textures,
    Painting: textures, Animation: anims, Images: a 2D / UI asset's images). Several parts: one result (ok when all were published). Concept (assets
    and environments): the flattened images of its paintings into Ref/ (files: which paintings; None: every one
    saved after its last publish), nothing to Unreal."""
    if task == "CONCEPT":
        from . import concept
        return concept.publish(root, entity_dir, files, comment, user, log)
    parts = parts_of_task(entity_dir, task) if model.entity_kind(entity_dir) == "asset" else []
    if not parts:
        label = model.TASK_LABELS.get(task, task)
        return {"ok": False, "message": f"{label} has nothing to publish (it is done in Unreal or synced as a level)."}
    if len(parts) == 1:
        return publish(root, entity_dir, parts[0], comment, user, exporter, update_ue, log, task=task,
                       library=library)
    results = [publish(root, entity_dir, p, comment, user, exporter, False, log, task=task) for p in parts]
    out = {"ok": all(r.get("ok") for r in results), "warnings": [w for r in results for w in r.get("warnings", [])],
           "errors": [e for r in results for e in r.get("errors", [])],
           "message": "; ".join(f"{PART_LABEL[p]}: {r.get('message', '')}" for p, r in zip(parts, results)),
           "placeholder": any(r.get("placeholder") for r in results)}
    if update_ue and out["ok"]:      # one import: the mesh with every texture set (import_params "mesh")
        ue = update_unreal(root, entity_dir, "mesh", log=log)
        out["unreal"] = ue.get("message", "")
        out["unreal_ok"] = bool(ue.get("ok"))
        out["warnings"] = list(out.get("warnings") or []) + (ue.get("warnings") or [])
        if library and "mesh" in parts:
            update_library(root, entity_dir, log)
    return out


# ---------------------------------------------------------------------------
# Unreal
# ---------------------------------------------------------------------------
def fbx_material_names(path):
    """Material names in an FBX file (binary or ASCII), in file order: the slots Unreal makes from it. [] when the
    file can't be read."""
    import re
    import struct
    try:
        with open(path, "rb") as f:
            data = f.read()
    except OSError:
        return []
    out = []
    if data.startswith(b"Kaydara FBX Binary"):
        for m in re.finditer(rb"\x00\x01Material", data):
            end = m.end()                     # the name string is "<name>\x00\x01Material", stored as S + uint32 length
            for start in range(m.start(), max(5, end - 1024), -1):
                if data[start - 5:start - 4] == b"S" and struct.unpack("<I", data[start - 4:start])[0] == end - start:
                    name = data[start:m.start()].decode("utf-8", "replace")
                    if name not in out:
                        out.append(name)
                    break
    else:
        for m in re.finditer(rb'Material: [^,]*, "Material::([^"]*)"', data):
            name = m.group(1).decode("utf-8", "replace")
            if name not in out:
                out.append(name)
    return out


def import_params(root, asset_dir, part):
    """Import parameters from the files in Export/: mesh -> mesh + textures, textures -> textures, anims -> anims,
    images -> images ({texture name: file})."""
    data = model.entity_data(asset_dir)
    mesh, textures, anims = "", {}, []
    if part == "mesh":
        hits = exported_files(asset_dir, "mesh", data)
        mesh = hits[0] if hits else ""
    if part in ("mesh", "textures"):
        textures = model.texture_sets(asset_dir, export_dir(asset_dir))
    if part == "anims":
        anims = exported_files(asset_dir, "anims", data)
    params = unreal.import_params(root, asset_dir, mesh, textures, anims)
    images = exported_files(asset_dir, "images", data) if part == "images" else []
    params["images"] = {os.path.splitext(os.path.basename(f))[0]: f for f in images}
    params["trims"] = record(asset_dir, "mesh", data).get("trims") or {}
    params["slots"] = fbx_material_names(mesh) if mesh else []     # the mesh's slots in Unreal = these, in order
    placeholder = bool(record(asset_dir, "mesh", data).get("placeholder"))
    params["placeholder"] = placeholder if mesh else False
    if placeholder and model.is_skeletal(data):
        # a character before its rig: the model goes to Unreal as a static SM_ placeholder
        params["mesh_type"] = "static"
        params["engine_name"] = model.engine_asset_name(model.entity_name(asset_dir, data), "STATIC")
    return params


def update_unreal(root, asset_dir, part, log=print, offline=True):
    """Import the part's Export files into Unreal (the open editor, else the command-line editor).
    Returns {"ok", "message"}."""
    from . import ue_paths
    name = model.entity_name(asset_dir)
    if not ue_paths.uproject_for_root(root) or not project.tool("ue_editor_exe"):
        return {"ok": True, "message": "Unreal not updated: set the Unreal project and editor in GM's Screen."}
    params = import_params(root, asset_dir, part)
    if not unreal.has_files(params):
        return {"ok": True, "message": "Nothing in Export for Unreal yet."}
    try:
        res = unreal.import_asset(root, asset_dir, params, offline=offline, log=log)
    except Exception as e:  # noqa: BLE001
        res = {"ok": False, "error": str(e)}
    if not res.get("ok"):
        set_pending(root, asset_dir, part, True)
        msg = (f"Unreal update failed: {res.get('error', 'no answer')}. The publish is saved; Unreal gets it "
               "automatically the next time it opens this project.")
        log(f"{name}: {msg}")
        return {"ok": False, "message": msg}
    set_pending(root, asset_dir, part, False)
    warns = list(res.get("warnings") or [])
    log(f"{name}: imported into Unreal ({params['dest']})" + (f"; problems: {'; '.join(warns)}" if warns else ""))
    return {"ok": True, "warnings": warns, "message": f"Imported into Unreal ({params['dest']})."
            + (" Problems: " + "; ".join(warns) if warns else "")}


# Publishes Unreal didn't get (the import failed): kept on this PC and imported when Unreal next opens the project
# (the Unreal bridge calls import_pending at editor start).
def _pending_file():
    return cache_dir("ue_pending.json")


def pending_imports(root):
    """[(asset_dir, part)] still to import into this PC's Unreal for the project."""
    data = read_json(_pending_file(), {}) or {}
    out = []
    for key, parts in (data.get(norm(root)) or {}).items():
        d = os.path.join(root, key.replace("/", os.sep))
        if os.path.isdir(d):
            out += [(d, p) for p in parts if p in PARTS]
    return out


def set_pending(root, asset_dir, part, pending):
    """Remember (or forget) that Unreal didn't get the part's publish. A mesh import brings the textures too."""
    try:
        path = _pending_file()
        data = read_json(path, {}) or {}
        proj = data.setdefault(norm(root), {})
        key = rel(asset_dir, root)
        parts = set(proj.get(key, []))
        if pending:
            parts.add(part)
        else:
            parts -= {part, "textures"} if part == "mesh" else {part}
        if parts:
            proj[key] = sorted(parts)
        else:
            proj.pop(key, None)
        if not proj:
            data.pop(norm(root), None)
        write_json(path, data)
    except OSError:
        pass


def import_pending(root, log=print, run_code=None):
    """Import the publishes Unreal didn't get. run_code(code) -> result dict runs the import code; inside Unreal the
    bridge passes one that runs it in place (default: through update_unreal). Returns how many were imported."""
    done = 0
    for asset_dir, part in pending_imports(root):
        now = pending_imports(root)
        if (asset_dir, part) not in now or (part == "textures" and (asset_dir, "mesh") in now):
            continue                                  # done already, or the mesh import brings them
        if run_code is None:
            ok = update_unreal(root, asset_dir, part, log=log).get("ok")
        else:
            params = import_params(root, asset_dir, part)
            if not unreal.has_files(params):
                set_pending(root, asset_dir, part, False)
                continue
            res = run_code(unreal.import_code(params)) or {}
            for m in res.get("log", []) or []:
                log(m)
            ok = bool(res.get("ok"))
            if ok:
                model.record_export(asset_dir, "ue", {"path": params["dest"], "time": now_iso()})
            set_pending(root, asset_dir, part, not ok)
        done += bool(ok)
        log(f"{model.entity_name(asset_dir)}: {'imported into Unreal' if ok else 'Unreal import failed again'}")
    return done
