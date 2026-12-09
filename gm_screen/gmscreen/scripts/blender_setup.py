"""Run inside Blender in background mode by GM's Screen:
    blender -b --python blender_setup.py -- <job.json>

Modes:
  asset / env  game projects: builds the MDL scene, or an environment's Blockout / Layout scene (job "task"; a
               Layout links the latest Blockout file as a guide), with the Game Art Setup add-on's functions.
  shot         VFX: the startup scene (the user's startup.blend, untouched) + the tracking import of the
               Shot Setup add-on (Tracking collection, scene camera, frame range, ref movie background).
  blank        VFX assets: the startup scene saved as the first version.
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


def clear_startup():
    for ob in list(bpy.context.scene.objects):
        if ob.name in ("Cube", "Light", "Camera"):
            bpy.data.objects.remove(ob)


def main():
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    with open(argv[0], "r", encoding="utf-8") as f:
        job = json.load(f)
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
        ref_dir = os.path.join(job["asset_dir"], gas.REF_DIR)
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
