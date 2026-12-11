"""Run inside Blender in background mode by GM's Screen:
    blender -b --python blender_setup.py -- <job.json>

Modes:
  asset / env  game projects: builds the MDL scene, or an environment's Blockout / Layout scene (job "task"; a
               Layout links the latest Blockout file as a guide), with the Game Art Setup add-on's functions.
  shot         VFX: the startup scene (the user's startup.blend, untouched) + the tracking import of the
               Shot Setup add-on (Tracking collection, scene camera, frame range, ref movie background).
  blank        VFX assets: the startup scene saved as the first version.
  remap_paths  Upgrade project: fix the paths inside .blend files that moved (links, images, exporters).
GM's Screen has already made the folders and json. Prints one line "GMS_RESULT {json}" at the end.
"""
import importlib
import importlib.util
import json
import os
import sys
import traceback

import bpy


def result(ok, **kw):
    kw["ok"] = ok
    print("GMS_RESULT " + json.dumps(kw), flush=True)


def load_addon():
    import addon_utils
    for mod in addon_utils.modules():
        info = getattr(mod, "bl_info", {}) or {}
        if info.get("name") == "Game Art Setup" or mod.__name__.endswith("game_art_setup"):
            addon_utils.enable(mod.__name__, default_set=False, persistent=False)
            return sys.modules.get(mod.__name__) or importlib.import_module(mod.__name__)
    path = os.environ.get("GMS_ADDON_PATH", "")   # folder that contains game_art_setup/
    if path:
        sys.path.insert(0, path)
        mod = importlib.import_module("game_art_setup")
        try:
            mod.register()
        except ValueError:
            pass  # already registered
        return mod
    raise RuntimeError("Game Art Setup add-on is not installed in this Blender.")


def load_shot_setup():
    """The Shot Setup add-on that ships with this GM's Screen (same version as the app), loaded under a
    private name so an older installed copy can't get in the way; else the installed add-on."""
    path = os.environ.get("GMS_ADDON_PATH", "")
    init = os.path.join(path, "shot_setup", "__init__.py") if path else ""
    if init and os.path.isfile(init):
        spec = importlib.util.spec_from_file_location("gms_shot_setup", init,
                                                      submodule_search_locations=[os.path.dirname(init)])
        mod = importlib.util.module_from_spec(spec)
        sys.modules["gms_shot_setup"] = mod
        spec.loader.exec_module(mod)
        return mod
    import addon_utils
    for mod in addon_utils.modules():
        info = getattr(mod, "bl_info", {}) or {}
        if info.get("name") == "Shot Setup":
            addon_utils.enable(mod.__name__, default_set=False, persistent=False)
            m = sys.modules.get(mod.__name__) or importlib.import_module(mod.__name__)
            if hasattr(m, "import_tracking_file"):
                return m
    raise RuntimeError("Shot Setup add-on (1.1 or newer) not found: reinstall GM's Screen or install the add-on.")


def load_bundled_game_art_setup():
    """The Game Art Setup that ships with this GM's Screen, under a private name and not registered: used for
    functions an older add-on installed in Blender does not have yet (setup_env_scene)."""
    path = os.environ.get("GMS_ADDON_PATH", "")
    init = os.path.join(path, "game_art_setup", "__init__.py") if path else ""
    if not init or not os.path.isfile(init):
        return None
    spec = importlib.util.spec_from_file_location("gms_game_art_setup", init,
                                                  submodule_search_locations=[os.path.dirname(init)])
    mod = importlib.util.module_from_spec(spec)
    sys.modules["gms_game_art_setup"] = mod
    spec.loader.exec_module(mod)
    return mod


def remap_paths(cmd):
    """Upgrade project: rewrite paths inside moved .blend files (linked libraries, images, exporter targets).
    cmd: {"files": [[current path, path before the upgrade]], "pairs": [[old absolute, new absolute]]}.
    A relative path (//...) is resolved from where the file USED to be, mapped, then made relative to where the file
    is now. Logs one line per file; returns [{file, changed, error?}]."""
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
                return os.path.normpath(p)
        return os.path.normpath(p)

    def fix(path, old_dir, new_dir):
        if not path:
            return path
        rel = path.startswith("//")
        abs_old = os.path.normpath(os.path.join(old_dir, path[2:])) if rel else os.path.normpath(path)
        abs_new = map_abs(abs_old)
        if rel:
            try:
                out = "//" + os.path.relpath(abs_new, new_dir).replace("\\", "/")
            except ValueError:            # another drive on Windows
                out = abs_new
        else:
            out = abs_new
        return out

    results = []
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
                    if not fp or (coll is bpy.data.fonts and fp == "<builtin>"):
                        continue
                    nf = fix(fp, old_dir, new_dir)
                    if nf != fp:
                        idb.filepath = nf
                        n += 1
            for c in bpy.data.collections:
                for ex in getattr(c, "exporters", []) or []:
                    props = getattr(ex, "export_properties", None)
                    fp = getattr(props, "filepath", "") if props is not None else ""
                    if fp:
                        nf = fix(fp, old_dir, new_dir)
                        if nf != fp:
                            props.filepath = nf
                            n += 1
            if n:
                bpy.ops.wm.save_mainfile(filepath=cur, relative_remap=False)
            res["changed"] = n
        except Exception as e:  # noqa: BLE001 - report and go on with the other files
            res["error"] = str(e)
        print(f"{os.path.basename(cur)}: {res.get('error') or str(res['changed']) + ' path(s) fixed'}", flush=True)
        results.append(res)
    return results


def clear_startup():
    for ob in list(bpy.context.scene.objects):
        if ob.name in ("Cube", "Light", "Camera"):
            bpy.data.objects.remove(ob)


def main():
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    with open(argv[0], "r", encoding="utf-8") as f:
        job = json.load(f)
    if job["mode"] == "remap_paths":
        files = remap_paths(job)
        result(not any(f.get("error") for f in files), files=files,
               error="; ".join(f"{os.path.basename(f['file'])}: {f['error']}" for f in files if f.get("error")))
        return
    out = job["out_file"]
    os.makedirs(os.path.dirname(out), exist_ok=True)
    if job["mode"] == "shot":
        # The startup scene stays as it is: it is the user's template.
        ss = load_shot_setup()
        scene = bpy.context.scene
        notes = []
        if job.get("track_file"):
            notes = ss.import_tracking_file(bpy.context, job["track_file"], job.get("source_dir", ""),
                                            job.get("plate", ""))
        else:
            notes.append("no tracking imported")
        bpy.ops.wm.save_as_mainfile(filepath=out, check_existing=False)
        r = scene.render
        result(True, file=out, frame_start=scene.frame_start, frame_end=scene.frame_end,
               fps=round(r.fps / (r.fps_base or 1.0), 3), notes=notes)
        return
    if job["mode"] == "blank":
        bpy.ops.wm.save_as_mainfile(filepath=out, check_existing=False)
        result(True, file=out)
        return
    gas = load_addon()
    clear_startup()
    if job["mode"] == "asset":
        name, mesh_type = job["name"], job["mesh_type"].upper()
        ref = gas.setup_model_scene(name, mesh_type, job.get("engine", "UE5"))
        h = float(job.get("approx_height", 1.0))
        bpy.context.scene["gas_ref_height"] = h
        scale_ref = gas.add_scale_reference(ref)
        o = g = 0
        core = getattr(gas, "pc", None)          # the add-on's pipeline_core (follows the project's folder layout)
        if core is not None and hasattr(core, "ref_dir"):
            ref_dir = core.ref_dir(job["asset_dir"])
        else:                                    # older add-on
            ref_dir = os.path.join(job["asset_dir"], getattr(gas, "REF_DIR", None) or getattr(core, "REF_DIR", "Ref"))
        if os.path.isdir(ref_dir) and os.listdir(ref_dir):
            o, g = gas.load_reference_images(bpy.data.collections[gas.COLL_REF], ref_dir, h)
        bpy.ops.wm.save_as_mainfile(filepath=out, check_existing=False)
        result(True, file=out, scale_ref=scale_ref, refs_ortho=o, refs_grid=g)
    elif job["mode"] == "env":
        task = job.get("task", "LAYOUT")
        mod = gas if hasattr(gas, "setup_env_scene") else load_bundled_game_art_setup()
        if mod is None or not hasattr(mod, "setup_env_scene"):
            raise RuntimeError("Game Art Setup 1.2 or newer is needed for environment tasks: reinstall GM's Screen.")
        notes = mod.setup_env_scene(bpy.context, job["name"], task, job.get("blockout", ""))
        bpy.ops.wm.save_as_mainfile(filepath=out, check_existing=False)
        result(True, file=out, notes=notes)
    else:
        result(False, error=f"Unknown mode {job['mode']}")


try:
    main()
except Exception as e:  # report to GM's Screen
    traceback.print_exc()
    result(False, error=str(e))
