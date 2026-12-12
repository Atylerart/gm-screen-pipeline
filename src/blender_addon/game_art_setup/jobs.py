"""Background Blender jobs for GM's Screen (and for the add-on itself):

    blender -b [file.blend] --python-expr <apps.BLENDER_JOB_RUNNER>      with GMS_BLENDER_JOB=<job.json>

Ops:
    build_asset_scene  {asset_dir, out_file, approx_height}   new asset's Modeling file from the startup scene
    build_env_scene    {env_dir, task, out_file}              new Blockout / Layout file
    publish_export     {root, entity_dir, task, out_dir}      publish files of the open work file
    export_mesh        {}                                     the open asset's mesh into .local/Export
    send_to_painter    {}                                     the open Modeling file's bake meshes, then Painter
    build_library      {root}                                 the project's Blender asset library
    remap_paths        {files, pairs}                         fix paths inside .blend files after folders moved
Each job prints one line "GMS_RESULT {json}" with at least "ok" (and "error" when it failed).
Only functions are called here, never this add-on's operators (they may not be registered in a background Blender).
"""
import json
import os
import traceback

import bpy

from .common import COLL_REF, log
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
    ref = setup_model_scene(model.entity_name(asset_dir, data), data.get("mesh_type", "static").upper())
    h = float(cmd.get("approx_height", 1.0))
    bpy.context.scene["gas_ref_height"] = h
    scale_ref = add_scale_reference(ref)
    o = g = 0
    ref_dir = model.ref_dir(asset_dir)
    if os.path.isdir(ref_dir) and os.listdir(ref_dir):
        o, g = load_reference_images(bpy.data.collections[COLL_REF], ref_dir, h)
    os.makedirs(os.path.dirname(out), exist_ok=True)
    bpy.ops.wm.save_as_mainfile(filepath=out, check_existing=False)
    return {"file": out, "scale_ref": scale_ref, "refs_ortho": o, "refs_grid": g}


def build_env_scene(cmd):
    from .scene import clear_startup_objects, setup_env_scene
    env_dir, task, out = cmd["env_dir"], cmd.get("task", "BLOCKOUT"), cmd["out_file"]
    clear_startup_objects(bpy.context.scene)
    blockout = model.existing_work_file(env_dir, "BLOCKOUT") if task == "LAYOUT" else ""
    notes = setup_env_scene(bpy.context, model.entity_name(env_dir), task, blockout)
    os.makedirs(os.path.dirname(out), exist_ok=True)
    bpy.ops.wm.save_as_mainfile(filepath=out, check_existing=False)
    return {"file": out, "notes": notes}


def publish_export(cmd):
    from .publish import export_open_file
    out = export_open_file(cmd["entity_dir"], cmd["task"], cmd["out_dir"])
    out["files"] = [list(f) for f in out["files"]]
    return out


def export_mesh(cmd):
    from .export import export_mesh as do_export
    msgs = []
    out = do_export(bpy.context, lambda kind, text: msgs.append(text))
    if not out:
        raise RuntimeError("; ".join(msgs) or "Nothing exported")
    return {"file": out}


def send_to_painter(cmd):
    from .painter import send_to_painter as send
    msgs = []
    if not send(bpy.context, lambda kind, text: msgs.append(text)):
        raise RuntimeError("; ".join(msgs) or "Could not send to Painter")
    return {"message": "; ".join(msgs)}


def build_library(cmd):
    from .library import build_library as build
    return {"count": build(cmd["root"])}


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


OPS = {"build_asset_scene": build_asset_scene, "build_env_scene": build_env_scene, "publish_export": publish_export,
       "export_mesh": export_mesh, "send_to_painter": send_to_painter, "build_library": build_library, "remap_paths": remap_paths}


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
