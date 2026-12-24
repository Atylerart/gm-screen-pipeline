"""Background Blender jobs for GM's Screen (and for the add-on itself):

    blender -b [file.blend] --python-expr <apps.BLENDER_JOB_RUNNER>      with GMS_BLENDER_JOB=<job.json>

Ops:
    build_asset_scene  {asset_dir, out_file, approx_height[, blockout_from]}
                                                              new <Asset>.blend from the startup scene (blockout_from:
                                                              a .blend whose GMS_Breakdown objects become its Blockout)
    build_env_scene    {env_dir, task, out_file}              new <Env>_<Step>.blend (earlier steps as guides)
    publish_export     {root, entity_dir, part, out_dir}      the open asset file's mesh / animations into Export
    open_in_painter    {}                                     the existing .spp, or bake meshes + a new one
    build_library      {root}                                 the project's Blender asset library
    remap_paths        {files, pairs}                         fix paths inside .blend files after folders moved
    to_skeletal        {root, asset_dir}                      after the asset changed to skeletal: the model file's
                                                              EXPORT_SK_ collection + SK_ names, the Texturing file
                                                              relinked (materials kept), library entry renamed
    task_thumbs        {files: [[blend, png, task], ...]}           pictures for task files saved before task pictures
                                                              existed (files opened, never saved)
Each job prints one line "GMS_RESULT {json}" with at least "ok" (and "error" when it failed).
Only functions are called here, never this add-on's operators (they may not be registered in a background Blender).
"""
import json
import os
import traceback

import bpy

from .common import BREAKDOWN_COLL, COLL_BLOCKOUT, COLL_REF, log
from .gms_core import apps, model
from .gms_core.util import read_json


def result(ok, **kw):
    kw["ok"] = ok
    print("GMS_RESULT " + json.dumps(kw), flush=True)


def build_asset_scene(cmd):
    from .scene import add_scale_reference, clear_startup_objects, load_reference_images, setup_model_scene
    asset_dir, out = cmd["asset_dir"], cmd["out_file"]
    data = model.entity_data(asset_dir)
    clear_startup_objects(bpy.context.scene)
    name = model.entity_name(asset_dir, data)
    ref = setup_model_scene(name, data.get("mesh_type", "static").upper(), model.material_name(name, data))
    h = float(cmd.get("approx_height", 1.0))
    bpy.context.scene["gas_ref_height"] = h
    scale_ref = add_scale_reference(ref)
    pieces = _take_blockout(cmd["blockout_from"]) if cmd.get("blockout_from") else 0
    o = g = 0
    ref_dir = model.ref_dir(asset_dir)
    if os.path.isdir(ref_dir) and os.listdir(ref_dir):
        o, g = load_reference_images(bpy.data.collections[COLL_REF], ref_dir, h)
    os.makedirs(os.path.dirname(out), exist_ok=True)
    bpy.ops.wm.save_as_mainfile(filepath=out, check_existing=False)
    from .common import project_root
    from .library import update_entry
    root = project_root(out)
    if root:                                          # in the project's asset library from the start
        update_entry(root, asset_dir, preview=pieces > 0)
        bpy.ops.wm.save_mainfile()
    return {"file": out, "scale_ref": scale_ref, "refs_ortho": o, "refs_grid": g, "blockout_pieces": pieces}


def _take_blockout(path):
    """Append the GMS_Breakdown objects of path into this file's Blockout collection. Returns how many."""
    with bpy.data.libraries.load(path, link=False) as (src, dst):
        dst.collections = [c for c in src.collections if c == BREAKDOWN_COLL]
    blockout = next(c for c in bpy.context.scene.collection.children if c.name == COLL_BLOCKOUT)
    n = 0
    for c in dst.collections:
        if c is None:
            continue
        for ob in list(c.objects):
            blockout.objects.link(ob)
            n += 1
        bpy.data.collections.remove(c)
    return n


def build_env_scene(cmd):
    from .scene import clear_startup_objects, setup_env_scene
    env_dir, out = cmd["env_dir"], cmd["out_file"]
    clear_startup_objects(bpy.context.scene)
    task = cmd.get("task", "BLOCKOUT")
    notes = setup_env_scene(bpy.context, model.entity_name(env_dir), task)
    from .steps import link_step_guides
    linked = link_step_guides(env_dir, task)
    if linked:
        notes.append("guides: " + ", ".join(model.ENV_STEP[t] for t in linked))
    os.makedirs(os.path.dirname(out), exist_ok=True)
    bpy.ops.wm.save_as_mainfile(filepath=out, check_existing=False)
    return {"file": out, "notes": notes}


def publish_export(cmd):
    """Export for Publish, then the task's picture (rendered last: it changes the scene, and the file isn't saved)."""
    from .publish import export_open_file
    from .thumbs import publish_picture
    out = export_open_file(cmd["entity_dir"], cmd["part"], cmd["out_dir"])
    out["picture"] = publish_picture()
    return out


def open_in_painter(cmd):
    from .painter import open_in_painter as run
    msgs = []
    if not run(bpy.context, lambda kind, text: msgs.append(text), launch=cmd.get("launch", True)):
        raise RuntimeError("; ".join(msgs) or "Could not open Painter")
    return {"message": "; ".join(msgs)}


def library_entry(cmd):
    """Refresh the asset library entry (and thumbnail) in the open model / Texturing file and save it (in the file
    that is not the library file this removes the entry). cmd["clear"]: other work files of the asset; any that
    still holds an entry is opened, cleared and saved."""
    from .library import entry_in, update_entry
    root, asset_dir = cmd["root"], cmd["asset_dir"]
    entry, placeholder = update_entry(root, asset_dir, preview=True)
    bpy.ops.wm.save_mainfile()
    out = {"entry": entry.name if entry is not None else "", "placeholder": placeholder,
           "file": bpy.data.filepath, "cleared": []}
    for f in cmd.get("clear") or []:
        if entry_in(f, asset_dir):
            bpy.ops.wm.open_mainfile(filepath=f)
            update_entry(root, asset_dir)
            bpy.ops.wm.save_mainfile()
            out["cleared"].append(f)
    return out


def remap_paths(cmd):
    """Rewrite paths inside moved .blend files (linked libraries, images, exporter targets).
    cmd: {"files": [[current path, path before the move]], "pairs": [[old absolute, new absolute]]}. A relative path
    is resolved from where the file used to be, mapped, then made relative to where the file is now."""
    pairs = sorted(((os.path.normcase(os.path.normpath(a)), os.path.normpath(b)) for a, b in cmd.get("pairs", [])),
                   key=lambda x: -len(x[0]))

    def map_abs(p):
        for _ in range(4):
            key = os.path.normcase(os.path.normpath(p))
            for a, b in pairs:
                if key == a or key.startswith(a + os.sep):
                    p = b + os.path.normpath(p)[len(a):]
                    break
            else:
                break
        return os.path.normpath(p)

    def fix(path, old_dir, new_dir):
        if not path:
            return path
        is_rel = path.startswith("//")
        new = map_abs(os.path.normpath(os.path.join(old_dir, path[2:])) if is_rel else path)
        if not is_rel:
            return new
        try:
            return "//" + os.path.relpath(new, new_dir).replace("\\", "/")
        except ValueError:            # another drive (Windows)
            return new

    files = []
    for cur, old in cmd.get("files", []):
        res = {"file": cur, "changed": 0}
        try:
            bpy.ops.wm.open_mainfile(filepath=cur, load_ui=False)
            old_dir, new_dir = os.path.dirname(old), os.path.dirname(cur)
            n = 0
            for coll in (bpy.data.libraries, bpy.data.images, bpy.data.cache_files, bpy.data.movieclips,
                         bpy.data.sounds, bpy.data.fonts):
                for idb in coll:
                    fp = getattr(idb, "filepath", "")
                    if not fp or fp == "<builtin>":
                        continue
                    nf = fix(fp, old_dir, new_dir)
                    if nf != fp:
                        idb.filepath = nf
                        n += 1
            for c in bpy.data.collections:
                for ex in getattr(c, "exporters", []) or []:
                    props = getattr(ex, "export_properties", None)
                    fp = getattr(props, "filepath", "") if props is not None else ""
                    nf = fix(fp, old_dir, new_dir) if fp else fp
                    if nf != fp:
                        props.filepath = nf
                        n += 1
            if n:
                bpy.ops.wm.save_mainfile(filepath=cur, relative_remap=False)
            res["changed"] = n
        except Exception as e:  # noqa: BLE001  (report it and go on with the other files)
            res["error"] = str(e)
        log(f"{os.path.basename(cur)}: {res.get('error') or str(res['changed']) + ' path(s) fixed'}")
        files.append(res)
    errors = [f"{os.path.basename(f['file'])}: {f['error']}" for f in files if f.get("error")]
    return {"files": files, "ok": not errors, "error": "; ".join(errors)}


def task_thumbs(cmd):
    """Pictures for task files that have none yet: open each file (without saving it), render its picture."""
    from .thumbs import render_open_file
    out = []
    for blend, png, task in cmd.get("files", []):
        res = {"file": blend, "png": png}
        try:
            bpy.ops.wm.open_mainfile(filepath=blend, load_ui=False)
            res["made"] = bool(render_open_file(png, task=task))
        except Exception as e:  # noqa: BLE001  (report it and go on with the other files)
            res["made"], res["error"] = False, str(e)
        log(f"{os.path.basename(blend)}: " + ("picture made" if res["made"] else res.get("error") or "nothing to draw"))
        out.append(res)
    return {"files": out}


def _open(path):
    if not bpy.data.filepath or os.path.normcase(os.path.normpath(bpy.data.filepath)) != \
            os.path.normcase(os.path.normpath(path)):
        bpy.ops.wm.open_mainfile(filepath=path)


def to_skeletal(cmd):
    """The asset's Blender files after asset.json changed to skeletal. The Texturing file's materials are read
    before the model changes (its link to the old names breaks once the model is saved)."""
    from .export import apply_export_collection_name, apply_object_names
    from .library import rename_entry, update_entry
    from .texturing import model_slot_materials, relink_model
    root, asset_dir = cmd["root"], cmd["asset_dir"]
    data = model.entity_data(asset_dir)
    mdl, tex = model.asset_file(asset_dir), model.tex_file(asset_dir)
    out = {"files": [], "renamed": []}
    mats = {}
    if os.path.isfile(tex):
        _open(tex)
        mats = model_slot_materials(asset_dir)
    if os.path.isfile(mdl):
        _open(mdl)
        renamed = apply_export_collection_name(asset_dir, data) + apply_object_names(asset_dir, data)
        entry = rename_entry(asset_dir, data)
        renamed += [entry] if entry else []
        if renamed:
            bpy.ops.wm.save_mainfile()
            out["files"].append(mdl)
            out["renamed"] += [list(r) for r in renamed]
    if os.path.isfile(tex):
        _open(tex)
        changed = relink_model(asset_dir, data, mats, out["renamed"])
        entry = rename_entry(asset_dir, data)
        if entry:
            out["renamed"].append(list(entry))
        if changed or entry:
            update_entry(root, asset_dir)
            bpy.ops.wm.save_mainfile()
            out["files"].append(tex)
    return out


OPS = {"build_asset_scene": build_asset_scene, "build_env_scene": build_env_scene, "publish_export": publish_export,
       "open_in_painter": open_in_painter, "library_entry": library_entry, "remap_paths": remap_paths,
       "task_thumbs": task_thumbs, "to_skeletal": to_skeletal}


def run_job():
    path = os.environ.pop(apps.BLENDER_JOB_ENV, "")
    cmd = read_json(path, {}) or {} if path else {}
    if path:
        try:
            os.remove(path)
        except OSError:
            pass
    op = cmd.get("op", "")
    try:
        if op not in OPS:
            raise RuntimeError(f"Unknown background job '{op}'")
        out = OPS[op](cmd) or {}
        ok = out.pop("ok", True)
        result(ok, **out)
    except Exception as e:  # noqa: BLE001
        traceback.print_exc()
        result(False, error=f"{type(e).__name__}: {e}")
