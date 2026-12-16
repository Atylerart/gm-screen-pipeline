"""Work GM's Screen hands to background Blender: first scene of a new asset / environment, publish exports and
path remapping after a folder rename. Each function runs on a worker thread (see ui.widgets.Job)."""
import os
import shutil

from gms_core import apps, model


class Cancelled(Exception):
    pass


def ref_images(src):
    """Image files directly in a folder (sorted names), [] when it is not a folder."""
    if not src or not os.path.isdir(src):
        return []
    return sorted(f for f in os.listdir(src) if f.lower().endswith(model.IMAGE_EXT)
                  and os.path.isfile(os.path.join(src, f)))


def copy_refs(src, dst_dir, log=print, cancelled=lambda: False):
    files = ref_images(src)
    os.makedirs(dst_dir, exist_ok=True)
    for i, f in enumerate(files, 1):
        if cancelled():
            raise Cancelled()
        dst = os.path.join(dst_dir, f)
        if not os.path.exists(dst):
            shutil.copy2(os.path.join(src, f), dst)
        log(f"Reference {i}/{len(files)}: {f}")
    return len(files)


def _run(cmd, log, cancelled, blend_file=""):
    res, tail = apps.run_blender_job(cmd, blend_file, log=log, cancelled=cancelled)
    if cancelled():
        raise Cancelled()
    if not res:
        raise RuntimeError("Blender stopped without an answer:\n" + "\n".join(tail[-8:]))
    if not res.get("ok"):
        raise RuntimeError(res.get("error") or "Blender reported a problem.")
    return res


def build_asset_scene(asset_dir, approx_height=1.0, log=print, cancelled=lambda: False):
    """The asset's <Asset>.blend: collections, exporter, scale reference, reference images."""
    out = model.asset_file(asset_dir)
    log(f"Blender (background): building {os.path.basename(out)}")
    return _run({"op": "build_asset_scene", "asset_dir": asset_dir, "out_file": out,
                 "approx_height": approx_height}, log, cancelled)


def build_env_scene(env_dir, task="BLOCKOUT", log=print, cancelled=lambda: False):
    """One environment step's <Env>_<Step>.blend (the earlier steps' files are linked in as guides)."""
    out = model.env_file(env_dir, task)
    log(f"Blender (background): building {os.path.basename(out)}")
    return _run({"op": "build_env_scene", "env_dir": env_dir, "task": task, "out_file": out}, log, cancelled)


def remap_paths(job, log=print, cancelled=lambda: False):
    """Fix library / image paths inside .blend files after a folder rename (job from gms_core.relayout.apply)."""
    return _run(job, log, cancelled)


def task_thumbs(files, log=print, cancelled=lambda: False):
    """Pictures for task files saved before Blender made one on every save: [[blend, png, task], ...], one
    background Blender for all of them (files are opened, never saved)."""
    log(f"Blender (background): pictures for {len(files)} file(s)")
    try:
        return _run({"op": "task_thumbs", "files": files}, log, cancelled)
    except RuntimeError as e:
        if "Unknown background job" in str(e):
            raise RuntimeError("The Game Art Setup add-on installed in Blender is older than this GM's Screen. "
                               "Help > Setup check > Install / update installs this version's add-on.") from e
        raise
