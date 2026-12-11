"""Open files in Blender, Painter, Designer, Unreal; Plastic SCM checkout."""
import os
import shutil
import subprocess

from .util import IS_WIN, app_binary, no_window_flags

PLASTIC_CM_PATHS = [
    r"C:\Program Files\PlasticSCM5\client\cm.exe",
    r"C:\Program Files\Unity Version Control\client\cm.exe",
    "/usr/local/bin/cm",                 # Unity Version Control / Plastic for macOS puts cm here
    "/opt/homebrew/bin/cm",
    "/Applications/PlasticSCM.app/Contents/Applications/cm.app/Contents/MacOS/cm",
    "/Applications/Unity Version Control.app/Contents/Applications/cm.app/Contents/MacOS/cm",
]


class LaunchError(Exception):
    pass


def launch(exe, *args, env=None):
    if not exe:
        raise LaunchError("Application path is not set (Settings).")
    # macOS: a .app bundle is run through the program inside it, so arguments (-flags, files) and env reach it
    # the same way as on Windows (open -a would drop env and needs --args).
    program = app_binary(exe)
    if not os.path.isfile(program):
        raise LaunchError(f"Not found: {exe}")
    cmd = [program, *args]
    full_env = None
    if env:
        full_env = dict(os.environ)
        full_env.update(env)
    try:
        files = [a for a in args if os.path.isfile(a)]
        extra = {} if IS_WIN else {"start_new_session": True, "stdin": subprocess.DEVNULL}   # outlives GM's Screen
        return subprocess.Popen(cmd, cwd=os.path.dirname(files[-1]) if files else None, env=full_env, **extra)
    except OSError as e:
        raise LaunchError(str(e)) from e


def app_for(path):
    ext = os.path.splitext(path)[1].lower()
    return {".blend": "blender_exe", ".spp": "painter_exe", ".sbs": "designer_exe", ".sbsar": "designer_exe",
            ".uproject": "ue_editor_exe", ".nk": "nuke_exe"}.get(ext)


def open_file(settings, path):
    key = app_for(path)
    if not key:
        from .util import open_path
        open_path(path)
        return None
    if key == "nuke_exe":
        import shlex
        args = shlex.split(settings["nuke_args"] or "", posix=not IS_WIN)
        return launch(settings[key], *args, path)
    return launch(settings[key], path)


# ---------------------------------------------------------------------------
# Plastic SCM (Unity Version Control)
# ---------------------------------------------------------------------------
def plastic_cm():
    found = shutil.which("cm")
    if found:
        return found
    for p in PLASTIC_CM_PATHS:
        if os.path.isfile(p):
            return p
    return ""


def plastic_checkout(path):
    """Check out a file before editing. Respects exclusive-checkout (lock) rules on the server.
    Returns (ok, message). ok is True if no cm, or the file is private (not under control yet)."""
    cm = plastic_cm()
    if not cm:
        return True, "Plastic cm not found; skipped checkout."
    try:
        r = subprocess.run([cm, "checkout", path], cwd=os.path.dirname(path), capture_output=True,
                           text=True, timeout=60, creationflags=no_window_flags(), stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired) as e:
        return False, f"cm checkout failed: {e}"
    out = (r.stdout + r.stderr).strip()
    if r.returncode == 0:
        return True, out or "Checked out."
    low = out.lower()
    if "not in a workspace" in low or "is not under source control" in low or "private" in low \
            or "not controlled" in low:
        return True, out
    return False, out or f"cm exited with {r.returncode}"


def is_windows():
    return IS_WIN
