"""Small helpers every module uses: json files, times, per-user folders, starting programs."""
import json
import os
import re
import stat
import subprocess
import sys
import time
from datetime import datetime, timezone

IS_WIN = sys.platform.startswith("win")
IS_MAC = sys.platform == "darwin"


# ---------------------------------------------------------------------------
# Time, names
# ---------------------------------------------------------------------------
def now_iso():
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def parse_iso(text):
    """datetime (always with a time zone) or None."""
    try:
        d = datetime.fromisoformat(text)
    except (TypeError, ValueError):
        return None
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def os_user():
    return os.environ.get("USERNAME") or os.environ.get("USER") or "user"


def os_display_name():
    """The person's full name from the OS account (Windows: the account's display name, e.g. "Austin Tyler"; Mac /
    Linux: the passwd full name), else the login name."""
    try:
        if IS_WIN:
            import ctypes
            size = ctypes.c_ulong(256)
            buf = ctypes.create_unicode_buffer(size.value)
            if ctypes.windll.secur32.GetUserNameExW(3, buf, ctypes.byref(size)) and buf.value.strip():  # NameDisplay
                return buf.value.strip()
        else:
            import pwd
            full = pwd.getpwuid(os.getuid()).pw_gecos.split(",")[0].strip()
            if full:
                return full
    except Exception:  # noqa: BLE001  (domain lookups can fail offline)
        pass
    return os_user()


def natural_key(text):
    """Sort key so 'Blender 5.10' comes after 'Blender 5.9'."""
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", text)]


# ---------------------------------------------------------------------------
# Json files
# ---------------------------------------------------------------------------
def read_json(path, default=None):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def write_json(path, data):
    """Atomic write (temp file + rename): a reader never sees half a file. Two-space indent and a trailing newline,
    so version control can merge the files line by line."""
    folder = os.path.dirname(path)
    if folder:
        os.makedirs(folder, exist_ok=True)
    tmp = f"{path}.{os.getpid()}.tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
        f.write("\n")
    make_writable(path)
    for attempt in range(10):          # Windows: another program reading the file blocks the swap for a moment
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            if attempt == 9:
                os.remove(tmp)
                raise
            time.sleep(0.2)


def make_writable(path):
    """Clear the read-only flag (version control sets it on checked-in files) on a file, or on every file under a
    folder, so a tool can overwrite it. Missing paths are ignored."""
    if os.path.isdir(path):
        for d, _subs, names in os.walk(path):
            for n in names:
                make_writable(os.path.join(d, n))
    elif os.path.isfile(path) and not os.access(path, os.W_OK):
        try:
            os.chmod(path, stat.S_IREAD | stat.S_IWRITE)
        except OSError:
            pass


def update_json(path, fn, stamp=True):
    """Read, change with fn(data), write. Keys fn does not touch are kept (other tools' data). Returns the data.
    Raises OSError when the file can't be read."""
    data = read_json(path)
    if not isinstance(data, dict):
        raise OSError(f"Cannot read {path}")
    fn(data)
    if stamp:
        data["updated"] = now_iso()
    write_json(path, data)
    return data


# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------
def image_has_alpha(path):
    """True when a PNG or TGA file stores an alpha channel (read from its header; other formats: False)."""
    try:
        with open(path, "rb") as f:
            head = f.read(32)
    except OSError:
        return False
    if head[:8] == b"\x89PNG\r\n\x1a\n" and len(head) > 25:
        return head[25] in (4, 6)                     # grey+alpha, RGBA
    if path.lower().endswith(".tga") and len(head) > 17:
        return (head[17] & 0x0F) > 0                  # alpha bits per pixel
    return False


def rel(path, start):
    """Relative path with forward slashes (as stored in json)."""
    return os.path.relpath(path, start).replace("\\", "/")


def norm(path):
    """Comparable form of a path (case-insensitive on Windows)."""
    return os.path.normcase(os.path.normpath(os.path.abspath(path))) if path else ""


def is_inside(path, folder):
    p, f = norm(path), norm(folder)
    return p == f or p.startswith(f.rstrip(os.sep) + os.sep)


def app_data_dir():
    """Per-user settings shared by GM's Screen and the plugins: %APPDATA%/GMScreen,
    ~/Library/Application Support/GMScreen, ~/.config/GMScreen."""
    if IS_WIN:
        base = os.environ.get("APPDATA") or os.path.expanduser("~")
    elif IS_MAC:
        base = os.path.expanduser("~/Library/Application Support")
    else:
        base = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    return os.path.join(base, "GMScreen")


def _local_dir(*sub):
    if IS_WIN:
        base = os.path.join(os.environ.get("LOCALAPPDATA") or app_data_dir(), "GMScreen")
    elif IS_MAC:
        base = os.path.expanduser("~/Library")
    else:
        base = os.path.join(os.environ.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state"), "GMScreen")
    d = os.path.join(base, *sub)
    os.makedirs(d, exist_ok=True)
    return d


def log_dir():
    """%LOCALAPPDATA%/GMScreen/logs, ~/Library/Logs/GMScreen."""
    return _local_dir("Logs", "GMScreen") if IS_MAC else _local_dir("logs")


def cache_dir(*sub):
    """%LOCALAPPDATA%/GMScreen/cache, ~/Library/Caches/GMScreen (thumbnails, Unreal mesh cache)."""
    return _local_dir("Caches", "GMScreen", *sub) if IS_MAC else _local_dir("cache", *sub)


def documents_dir():
    """The user's Documents folder. On Windows it follows OneDrive / folder redirection (Known Folder API), the way
    Painter and Unreal find it."""
    if IS_WIN:
        try:
            import ctypes
            from ctypes import wintypes

            class GUID(ctypes.Structure):
                _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD), ("Data3", wintypes.WORD),
                            ("Data4", ctypes.c_ubyte * 8)]

            # FOLDERID_Documents {FDD39AD0-238F-46AF-ADB4-6C85480369C7}
            fid = GUID(0xFDD39AD0, 0x238F, 0x46AF, (ctypes.c_ubyte * 8)(0xAD, 0xB4, 0x6C, 0x85, 0x48, 0x03, 0x69, 0xC7))
            out = ctypes.c_wchar_p()
            if ctypes.windll.shell32.SHGetKnownFolderPath(ctypes.byref(fid), 0, None, ctypes.byref(out)) == 0:
                try:
                    if out.value:
                        return out.value
                finally:
                    ctypes.windll.ole32.CoTaskMemFree(out)
        except Exception:  # noqa: BLE001  (fall back to the usual place)
            pass
    return os.path.join(os.path.expanduser("~"), "Documents")


# ---------------------------------------------------------------------------
# Starting programs
# ---------------------------------------------------------------------------
def no_window_flags():
    """Windows: run a console program without flashing a console window."""
    return subprocess.CREATE_NO_WINDOW if IS_WIN else 0


def detached_kwargs():
    """Popen arguments for a program that outlives the one starting it. Its standard streams go to the null device:
    a detached program started by a window app (no console) otherwise gets invalid ones, and its first print()
    fails with OSError [Errno 22] (Blender's FBX exporter prints, so Sync Level / Send to Unreal broke)."""
    std = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
    if IS_WIN:
        return {"creationflags": subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP,
                "close_fds": True, **std}
    return {"start_new_session": True, "close_fds": True, **std}


def app_binary(path):
    """macOS: a .app bundle -> the program inside it (Contents/MacOS/<CFBundleExecutable>), so arguments and
    environment reach it. Anything else is returned unchanged."""
    if not path or not IS_MAC or not path.rstrip("/").lower().endswith(".app"):
        return path
    app = path.rstrip("/")
    name = os.path.splitext(os.path.basename(app))[0]
    try:
        import plistlib
        with open(os.path.join(app, "Contents", "Info.plist"), "rb") as f:
            name = plistlib.load(f).get("CFBundleExecutable") or name
    except Exception:  # noqa: BLE001
        pass
    return os.path.join(app, "Contents", "MacOS", name)


def open_path(path):
    """Open a file or folder with the system's default app."""
    if IS_WIN:
        os.startfile(path)  # noqa: S606
    elif IS_MAC:
        subprocess.Popen(["open", path])
    else:
        subprocess.Popen(["xdg-open", path])


def run_capture(cmd, timeout=None, env=None, cwd=None):
    """Run a program without a window and return (exit code, output text). Never raises for the program's own
    failure; OSError / TimeoutExpired propagate."""
    p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", env=env, cwd=cwd,
                       timeout=timeout, creationflags=no_window_flags(), stdin=subprocess.DEVNULL)
    return p.returncode, (p.stdout or "") + (p.stderr or "")


# Windows image name -> the part of a Mac process's path that identifies the same app (pgrep -f).
MAC_PROCESS = {
    "blender.exe": "/Contents/MacOS/Blender",
    "unrealeditor.exe": "/Contents/MacOS/UnrealEditor",
    "adobe substance 3d painter.exe": "/Contents/MacOS/Adobe Substance 3D Painter",
    "adobe substance 3d designer.exe": "/Contents/MacOS/Adobe Substance 3D Designer",
}


def process_running(image):
    """True when a program runs on this computer. image is the Windows file name (blender.exe, UnrealEditor.exe);
    on macOS the matching app is looked up with pgrep. False when it can't be told."""
    try:
        if IS_WIN:
            code, out = run_capture(["tasklist", "/FI", f"IMAGENAME eq {image}", "/NH", "/FO", "CSV"], timeout=30)
            return f'"{image.lower()}"' in out.lower()
        if IS_MAC:
            part = MAC_PROCESS.get(image.lower())
            if not part:
                return False
            pattern = re.sub(r"([.^$*+?()\[\]{}|\\])", r"\\\1", part) + "( |$)"
            code, out = run_capture(["/usr/bin/pgrep", "-if", pattern], timeout=10)
            return code == 0 and bool(out.strip())
    except (OSError, subprocess.SubprocessError):
        return False
    return False
