"""Long-running work, called from worker threads. Each takes a log(str) callback."""
import json
import os
import shutil
import subprocess
import tempfile

from . import pipeline_core as pc
from .integrations import bundled_addon_parent
from .util import app_binary, no_window_flags

SCRIPTS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts")


class Cancelled(Exception):
    pass


def ref_images(src):
    if not src or not os.path.isdir(src):
        return []
    return sorted(f for f in os.listdir(src) if f.lower().endswith(pc.IMAGE_EXT)
                  and os.path.isfile(os.path.join(src, f)))


def copy_refs(src, dst_dir, log, cancelled=lambda: False):
    files = ref_images(src)
    os.makedirs(dst_dir, exist_ok=True)
    for i, f in enumerate(files, 1):
        if cancelled():
            raise Cancelled()
        dst = os.path.join(dst_dir, f)
        if not os.path.exists(dst):
            shutil.copy2(os.path.join(src, f), dst)
        log(f"Copied ref {i}/{len(files)}: {f}")
    return len(files)


def run_blender_job(blender_exe, job, log, cancelled=lambda: False, addon_path=""):
    """Run scripts/blender_setup.py in background Blender. Returns the GMS_RESULT dict."""
    if not blender_exe or not os.path.exists(blender_exe):
        raise RuntimeError("Blender path is not set or not found (Settings).")
    fd, job_path = tempfile.mkstemp(prefix="gms_job_", suffix=".json")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(job, f)
    exe = app_binary(blender_exe)
    cmd = [exe, "-b", "--python", os.path.join(SCRIPTS, "blender_setup.py"), "--", job_path]
    env = dict(os.environ)
    # Blender's installed add-on is used first; else the dev path from Settings, else the copy that ships with
    # GM's Screen (app/integrations/blender).
    addon_path = addon_path or bundled_addon_parent()
    if addon_path:
        env["GMS_ADDON_PATH"] = addon_path
    log("Running Blender in the background…")
    res = {"ok": False, "error": "Blender gave no result"}
    try:
        p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                             encoding="utf-8", errors="replace", env=env, creationflags=no_window_flags(), stdin=subprocess.DEVNULL)
        for line in p.stdout:
            line = line.rstrip()
            if line.startswith("GMS_RESULT "):
                res = json.loads(line[len("GMS_RESULT "):])
            elif line:
                log(line)
            if cancelled():
                p.kill()
                raise Cancelled()
        p.wait()
    finally:
        try:
            os.remove(job_path)
        except OSError:
            pass
    return res


def build_asset_scene(settings, entity, mesh_type, engine="UE5", approx_height=1.0, log=print,
                      cancelled=lambda: False, addon_path=""):
    out = pc.task_file(entity.dir, entity.name, "MDL")
    job = {"mode": "asset", "asset_dir": entity.dir, "name": entity.name, "mesh_type": mesh_type,
           "engine": engine, "approx_height": approx_height, "out_file": out}
    res = run_blender_job(settings["blender_exe"], job, log, cancelled, addon_path)
    if res.get("ok"):
        pc.set_task(entity.dir, "MDL", status="wip", file_path=out)
    return res


def build_env_scene(settings, entity, log=print, cancelled=lambda: False, addon_path="", task="BLOCKOUT"):
    """First file of an environment's Blender task (Blockout or Layout; a Layout links the latest Blockout file)."""
    out = pc.env_task_file(entity.dir, entity.name, task)
    job = {"mode": "env", "task": task, "name": entity.name, "out_file": out}
    if task == "LAYOUT":
        job["blockout"] = entity.latest_file("BLOCKOUT") or ""
    res = run_blender_job(settings["blender_exe"], job, log, cancelled, addon_path)
    if res.get("ok"):
        for n in res.get("notes") or []:
            log(n)
        pc.set_task(entity.dir, task, status="wip", file_path=out)
    return res


# ---------------------------------------------------------------------------
# VFX
# ---------------------------------------------------------------------------
COPY_CHUNK = 8 * 1024 * 1024


def plan_copy(src_root, names, dst_root, overwrite):
    """(pairs, skipped) for the checked Source items: same rules as the Shot Setup add-on."""
    pairs, skipped = [], []
    for name in names:
        src = os.path.join(src_root, name)
        dst = os.path.join(dst_root, name)
        if os.path.normcase(os.path.abspath(src)) == os.path.normcase(os.path.abspath(dst)):
            skipped.append(name)
        elif os.path.exists(dst) and not overwrite:
            skipped.append(name)
        else:
            pairs.append((src, dst))
    return pairs, skipped


def copy_items(pairs, log, cancelled=lambda: False):
    """Copy files / folders (folders merge, same-name files are replaced). Each file goes to .partial first,
    so a cancelled or failed copy never leaves a half file under the real name. Returns (copied, failed)."""
    files = []
    for src, dst in pairs:
        if os.path.isdir(src):
            for root, _dirs, names in os.walk(src):
                rel_dir = os.path.relpath(root, src)
                droot = dst if rel_dir == "." else os.path.join(dst, rel_dir)
                os.makedirs(droot, exist_ok=True)
                files += [(os.path.join(root, f), os.path.join(droot, f), os.path.basename(src)) for f in names]
            os.makedirs(dst, exist_ok=True)
        else:
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            files.append((src, dst, os.path.basename(src)))
        if cancelled():
            raise Cancelled()
    total = sum(os.path.getsize(f[0]) for f in files) or 1
    done, failed, bad_items, last = 0, [], set(), 0.0
    import time
    for i, (src, dst, item) in enumerate(files, 1):
        part = dst + ".partial"
        try:
            with open(src, "rb") as fi, open(part, "wb") as fo:
                while True:
                    if cancelled():
                        raise Cancelled()
                    buf = fi.read(COPY_CHUNK)
                    if not buf:
                        break
                    fo.write(buf)
                    done += len(buf)
                    if time.monotonic() - last > 1.5:
                        last = time.monotonic()
                        log(f"  copying {i}/{len(files)} files, {done / 1e9:.2f}/{total / 1e9:.2f} GB "
                            f"({100 * done / total:.0f}%)")
            shutil.copystat(src, part)
            os.replace(part, dst)
        except Cancelled:
            raise
        except OSError as e:
            failed.append(f"{os.path.basename(src)} ({e})")
            bad_items.add(item)
        finally:
            if os.path.exists(part):
                try:
                    os.remove(part)
                except OSError:
                    pass
    copied = [os.path.basename(s) for s, _ in pairs if os.path.basename(s) not in bad_items]
    log(f"  copied {len(files)} file(s), {done / 1e9:.2f} GB")
    return copied, failed


def build_shot_file(settings, effect, task_id, track_file="", plate="", log=print, cancelled=lambda: False,
                    addon_path="", out=None):
    """First version of an effect task (.blend) in background Blender: the startup scene + tracking import."""
    out = out or pc.shot_task_file(effect.dir, effect.code, effect.name, task_id, 1)
    if os.path.exists(out):
        raise RuntimeError(f"Already exists: {out}")
    job = {"mode": "shot", "out_file": out, "track_file": track_file, "plate": plate,
           "source_dir": os.path.join(effect.shot.dir, pc.SOURCE_DIR)}
    res = run_blender_job(settings["blender_exe"], job, log, cancelled, addon_path)
    if res.get("ok"):
        pc.set_shot_task(effect.dir, task_id, status="wip", file_path=out)
        for n in res.get("notes") or []:
            log(f"Note: {n}")
    return res


def build_blank_file(settings, out, log=print, cancelled=lambda: False):
    """Save Blender's startup scene as out (first version of a VFX asset task)."""
    if os.path.exists(out):
        raise RuntimeError(f"Already exists: {out}")
    return run_blender_job(settings["blender_exe"], {"mode": "blank", "out_file": out}, log, cancelled)


def _nk_path(p):
    return p.replace("\\", "/").replace('"', '\\"')


def write_comp_script(path, shot, effect, first=None, last=None, fps=None, ref=None, ref_info=None,
                      app_version=""):
    """A starting Nuke script: Root frame range / fps / format from the shot, a Read node for the ref movie.
    Written only if the file does not exist."""
    if os.path.exists(path):
        raise RuntimeError(f"Already exists: {path}")
    ref_info = ref_info or {}
    w, h = ref_info.get("width"), ref_info.get("height")
    lines = ["#! nuke", f"# Created by GM's Screen {app_version} for {shot} {effect}", "Root {", " inputs 0",
             f' name "{_nk_path(path)}"']
    if first is not None and last is not None:
        lines += [f" first_frame {int(first)}", f" last_frame {int(last)}", " lock_range true"]
    if fps:
        lines.append(f" fps {fps:g}")
    if w and h:
        lines.append(f' format "{w} {h} 0 0 {w} {h} 1 {shot}_plate"')
    lines.append("}")
    if ref:
        n = ref_info.get("frames")
        lines += ["Read {", " inputs 0", " file_type mov", f' file "{_nk_path(ref)}"']
        if n:
            lines += [" first 1", f" last {int(n)}", f" origlast {int(n)}", " origset true"]
        if first is not None and int(first) != 1:
            lines += [' frame_mode "start at"', f" frame {int(first)}"]
        lines += [" name Read_ref", " xpos 0", " ypos -150", "}", "Viewer {", " inputs 1", " name Viewer1",
                  " xpos 0", " ypos 0", "}"]
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(lines) + "\n")
    return path


def remap_blend_paths(settings, job, log, cancelled=lambda: False):
    """Upgrade project: background Blender fixes the paths inside moved .blend files (scripts/blender_setup.py,
    mode remap_paths). Returns its GMS_RESULT dict."""
    job = dict(job, mode="remap_paths")
    return run_blender_job(settings["blender_exe"], job, log, cancelled, settings.data.get("addon_dev_path", ""))
