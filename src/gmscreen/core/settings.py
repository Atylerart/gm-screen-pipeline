"""Per-user settings for this computer (settings.json in the app data folder, shared with the plugins: they read
the app paths and change only their own keys)."""
import copy
import glob
import os
import shutil

from gms_core.project import settings_path
from gms_core.util import IS_MAC, IS_WIN, natural_key, read_json, write_json

DEFAULTS = {
    "recent_projects": [],
    "last_project": "",
    "blender_exe": "",
    "painter_exe": "",
    "designer_exe": "",
    "ue_editor_exe": "",
    "photoshop_exe": "",
    "moko_exe": "",
    "painting_app": "",           # Concept paintings open in: photoshop | moko | blender ("": the first one set up)
    "auto_wip_on_open": True,     # opening a Not Started / Ready task sets it to In Progress
    "integrations_offered": "",   # macOS / Linux: version whose first start offered the add-on install
    "projects": {},          # root -> {"user_id": ..., "uproject": ...}
}


def _latest(patterns):
    hits = []
    for p in patterns:
        hits += glob.glob(p)
    return sorted(hits, key=natural_key)[-1] if hits else ""


def program_files():
    return os.environ.get("ProgramW6432") or os.environ.get("ProgramFiles") or r"C:\Program Files"


def blender_installs():
    """Every Blender found in the usual install places (newest last)."""
    if IS_WIN:
        hits = glob.glob(os.path.join(program_files(), "Blender Foundation", "Blender*", "blender.exe"))
    elif IS_MAC:   # /Applications/Blender.app, Blender 5.3.app, ~/Applications/...
        hits = [h for base in ("/Applications", os.path.expanduser("~/Applications"))
                for h in glob.glob(os.path.join(base, "Blender*.app", "Contents", "MacOS", "Blender"))]
    else:
        hits = [shutil.which("blender")] if shutil.which("blender") else []
    return sorted(hits, key=natural_key)


def detect_blender():
    if IS_WIN:
        found = blender_installs()
        return found[-1] if found else ""
    if IS_MAC:   # the plain Blender.app first (the one the Dock opens), else the newest Blender*.app
        main = "/Applications/Blender.app/Contents/MacOS/Blender"
        if os.path.isfile(main):
            return main
        found = blender_installs()
        return found[-1] if found else ""
    return shutil.which("blender") or ""


def detect_painter():
    if IS_WIN:
        return _latest([r"C:\Program Files\Adobe\Adobe Substance 3D Painter\Adobe Substance 3D Painter.exe"])
    if IS_MAC:
        return _latest(["/Applications/Adobe Substance 3D Painter*/Adobe Substance 3D Painter.app",
                        "/Applications/Adobe Substance 3D Painter.app"])
    return ""


def detect_designer():
    if IS_WIN:
        return _latest([r"C:\Program Files\Adobe\Adobe Substance 3D Designer\Adobe Substance 3D Designer.exe"])
    if IS_MAC:
        return _latest(["/Applications/Adobe Substance 3D Designer*/Adobe Substance 3D Designer.app",
                        "/Applications/Adobe Substance 3D Designer.app"])
    return ""


def detect_photoshop():
    if IS_WIN:
        return _latest([os.path.join(program_files(), "Adobe", "Adobe Photoshop*", "Photoshop.exe")])
    if IS_MAC:
        return _latest(["/Applications/Adobe Photoshop*/Adobe Photoshop*.app"])
    return ""


def detect_moko():
    """Moko (Cubebrush): the installer's all-users folder (Program Files\\Moko\\Moko.exe) first, then a just-for-me
    install (%LOCALAPPDATA%\\Programs\\Moko); the first one that exists."""
    if IS_WIN:
        local = os.environ.get("LOCALAPPDATA", "")
        places = [os.path.join(program_files(), "Moko", "Moko.exe")]
        places += [os.path.join(local, "Programs", "Moko", "Moko.exe")] if local else []
    elif IS_MAC:
        places = ["/Applications/Moko.app", os.path.expanduser("~/Applications/Moko.app")]
    else:
        places = []
    return next((p for p in places if os.path.exists(p)), "")


def detect_ue():
    if IS_WIN:
        return _latest([r"C:\Program Files\Epic Games\UE_5.*\Engine\Binaries\Win64\UnrealEditor.exe"])
    if IS_MAC:
        return _latest(["/Users/Shared/Epic Games/UE_5.*/Engine/Binaries/Mac/UnrealEditor.app",
                        "/Applications/Epic Games/UE_5.*/Engine/Binaries/Mac/UnrealEditor.app"])
    return ""


class Settings:
    """settings.json. Saving writes only the keys this object changed onto the file as it is now, so a plugin's
    change made meanwhile (for example by the Blender add-on) is kept. A change is a key set with s[key] = value,
    or any value in s.data that differs from when it was read or last saved (the Settings dialog edits s.data)."""

    def __init__(self, path=None):
        self.path = path or settings_path()
        self.data = dict(DEFAULTS)
        self.data.update(read_json(self.path, {}) or {})
        self._changed = set()
        moved = set()
        for key, fn in (("blender_exe", detect_blender), ("painter_exe", detect_painter),
                        ("designer_exe", detect_designer), ("ue_editor_exe", detect_ue),
                        ("photoshop_exe", detect_photoshop), ("moko_exe", detect_moko)):
            if not self.data.get(key):
                self.data[key] = fn()
            elif not os.path.exists(self.data[key]):    # moved or uninstalled since: use where it is now, if found
                found = fn()
                if found:
                    self.data[key] = found
                    moved.add(key)
        self._base = copy.deepcopy(self.data)
        if moved:            # saved at once: the plugins read the paths from the file
            self._changed |= moved
            self.save()

    def __getitem__(self, k):
        return self.data.get(k, DEFAULTS.get(k))

    def __setitem__(self, k, v):
        self.data[k] = v
        self._changed.add(k)
        self.save()

    def save(self):
        current = read_json(self.path, {}) or {}
        edited = {k for k, v in self.data.items() if k not in self._base or v != self._base[k]}
        for k in self._changed | edited | {k for k in self.data if k not in current}:
            current[k] = self.data[k]
        self._changed.clear()
        write_json(self.path, current)
        self.data.update(current)
        self._base = copy.deepcopy(self.data)

    def project(self, root):
        """This computer's settings for one project (a dict). After changing it, call save() (it is marked as
        changed here, so save() writes it)."""
        self._changed.add("projects")
        return self.data.setdefault("projects", {}).setdefault(os.path.normpath(root), {})

    def set_project(self, root, key, value):
        self.project(root)[key] = value
        self._changed.add("projects")
        self.save()

    def add_recent(self, root):
        root = os.path.normpath(root)
        rec = [r for r in self.data.get("recent_projects", []) if os.path.normpath(r) != root]
        self.data["recent_projects"] = [root] + rec[:9]
        self.data["last_project"] = root
        self._changed |= {"recent_projects", "last_project"}
        self.save()
