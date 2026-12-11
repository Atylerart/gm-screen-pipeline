import json
import os
import re
import subprocess
import sys
from collections import namedtuple
from datetime import datetime, timezone

IS_WIN = sys.platform.startswith("win")
IS_MAC = sys.platform == "darwin"


def now_iso():
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def parse_iso(s):
    try:
        return datetime.fromisoformat(s)
    except (TypeError, ValueError):
        return None


def os_user():
    return os.environ.get("USERNAME") or os.environ.get("USER") or "user"


def read_json(path, default=None):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def read_json_entry(path, entry, cache=None):
    """A json file found in a listing, parsed; None if unreadable. With cache ({path: (mtime, size, text)}, kept
    between scans) the file is read again only when its date or size changed, which saves a download per file
    and scan on cloud drives. Each call returns a new object."""
    text = None
    if cache is not None and entry is not None:
        hit = cache.get(path)
        if hit and hit[0] == entry.mtime and hit[1] == entry.size:
            text = hit[2]
    if text is None:
        try:
            with open(path, "r", encoding="utf-8") as f:
                text = f.read()
        except (OSError, ValueError):
            return None
        if cache is not None and entry is not None:
            cache[path] = (entry.mtime, entry.size, text)
    try:
        return json.loads(text)
    except ValueError:
        return None


def write_json(path, data):
    """Atomic write (temp file + rename), same as the add-on. Stable key order for clean merges."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
        f.write("\n")
    os.replace(tmp, path)


# ---------------------------------------------------------------------------
# Folder listings (scan thread)
# ---------------------------------------------------------------------------
Entry = namedtuple("Entry", "name is_dir mtime size")


class Listing(dict):
    """{name: Entry} for one folder. find() ignores case, like Windows and macOS file names do."""

    def find(self, name):
        e = self.get(name)
        if e is None:
            low = name.lower()
            for k, v in self.items():
                if k.lower() == low:
                    return v
        return e

    def file(self, name):
        e = self.find(name)
        return e if e is not None and not e.is_dir else None

    def folder(self, name):
        e = self.find(name)
        return e if e is not None and e.is_dir else None


def list_dir(path):
    """Listing of a folder, or None when it cannot be read. One os.scandir call: on Windows names, folder flags,
    sizes and dates all come with the listing, so a cloud or network drive is asked once per folder."""
    out = Listing()
    try:
        with os.scandir(path) as it:
            for e in it:
                try:
                    is_dir = e.is_dir()
                    st = e.stat()
                except OSError:
                    continue
                out[e.name] = Entry(e.name, is_dir, st.st_mtime, 0 if is_dir else st.st_size)
    except OSError:
        return None
    return out


def rel(path, start):
    return os.path.relpath(path, start).replace("\\", "/")


def open_path(path):
    """Open a file or folder with the OS default handler."""
    if IS_WIN:
        os.startfile(path)  # noqa: S606
    elif IS_MAC:
        subprocess.Popen(["open", path])
    else:
        subprocess.Popen(["xdg-open", path])


def app_data_dir():
    if IS_WIN:
        base = os.environ.get("APPDATA") or os.path.expanduser("~")
    elif IS_MAC:
        base = os.path.expanduser("~/Library/Application Support")
    else:
        base = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    d = os.path.join(base, "GMScreen")
    os.makedirs(d, exist_ok=True)
    return d


def log_dir():
    """Per-PC log folder: %LOCALAPPDATA%\\GMScreen\\logs on Windows (the launcher points here too)."""
    if IS_WIN:
        d = os.path.join(os.environ.get("LOCALAPPDATA") or app_data_dir(), "GMScreen", "logs")
    elif IS_MAC:
        d = os.path.expanduser("~/Library/Logs/GMScreen")
    else:
        d = os.path.join(os.environ.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state"), "GMScreen", "logs")
    os.makedirs(d, exist_ok=True)
    return d


def cache_dir(*sub):
    """Per-PC cache (thumbnails, media info): %LOCALAPPDATA%\\GMScreen\\cache on Windows."""
    if IS_WIN:
        base = os.path.join(os.environ.get("LOCALAPPDATA") or app_data_dir(), "GMScreen", "cache")
    elif IS_MAC:
        base = os.path.expanduser("~/Library/Caches/GMScreen")
    else:
        base = os.path.join(os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache"), "GMScreen")
    d = os.path.join(base, *sub)
    os.makedirs(d, exist_ok=True)
    return d


def app_root():
    """Folder that holds gm_screen.py (the 'app' folder of an installed copy)."""
    return os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def natural_key(s):
    """Sort key so 'Blender 5.10' comes after 'Blender 5.9'."""
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", s)]


def no_window_flags():
    return subprocess.CREATE_NO_WINDOW if IS_WIN else 0


def app_binary(path):
    """On macOS a .app bundle path -> the program inside it (Contents/MacOS/<CFBundleExecutable>); else unchanged.
    GM's Screen stores Mac apps as .app bundles; anything that runs them with arguments needs the program."""
    from .roundtrip import app_binary as _app_binary
    return _app_binary(path)


# Windows image name -> the part of a Mac process's path that identifies the same app (pgrep -f).
MAC_PROCESS = {
    "blender.exe": "/Contents/MacOS/Blender",
    "unrealeditor.exe": "/Contents/MacOS/UnrealEditor",
    "adobe substance 3d painter.exe": "/Contents/MacOS/Adobe Substance 3D Painter",
    "adobe substance 3d designer.exe": "/Contents/MacOS/Adobe Substance 3D Designer",
}


def process_running(image):
    """True if a program runs on this computer. image is the Windows name (blender.exe, UnrealEditor.exe...);
    on macOS the matching app is looked up with pgrep. False when it cannot be told (other systems, errors)."""
    try:
        if IS_WIN:
            r = subprocess.run(["tasklist", "/FI", f"IMAGENAME eq {image}", "/NH", "/FO", "CSV"],
                               capture_output=True, text=True, timeout=30, creationflags=no_window_flags(),
                               errors="replace", stdin=subprocess.DEVNULL)
            return f'"{image.lower()}"' in (r.stdout or "").lower()
        if IS_MAC:
            part = MAC_PROCESS.get(image.lower())
            if not part:
                return False
            pattern = re.sub(r"([.^$*+?()\[\]{}|\\])", r"\\\1", part) + "( |$)"   # POSIX ERE, spaces kept
            r = subprocess.run(["/usr/bin/pgrep", "-if", pattern], capture_output=True, text=True, timeout=10, stdin=subprocess.DEVNULL)
            return r.returncode == 0 and bool((r.stdout or "").strip())
    except (OSError, subprocess.SubprocessError):
        return False
    return False
