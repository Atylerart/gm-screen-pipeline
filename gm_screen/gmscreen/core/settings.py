"""Per-machine settings (not in the project, not in version control)."""
import glob
import os
import re
import shutil

from .util import IS_MAC, IS_WIN, app_data_dir, natural_key, read_json, write_json

DEFAULTS = {
    "recent_projects": [],
    "vcs_servers": [],                 # Plastic servers/organizations used before (newest first)
    "last_project": "",
    "blender_exe": "",
    "painter_exe": "",
    "designer_exe": "",
    "ue_editor_exe": "",
    "nuke_exe": "",
    "nuke_args": "",
    "plastic_checkout_on_open": False,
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


def detect_ue():
    if IS_WIN:
        return _latest([r"C:\Program Files\Epic Games\UE_5.*\Engine\Binaries\Win64\UnrealEditor.exe"])
    if IS_MAC:
        return _latest(["/Users/Shared/Epic Games/UE_5.*/Engine/Binaries/Mac/UnrealEditor.app",
                        "/Applications/Epic Games/UE_5.*/Engine/Binaries/Mac/UnrealEditor.app"])
    return ""


def detect_nuke():
    """Newest Nuke in the usual place, e.g. C:\\Program Files\\Nuke15.1v3\\Nuke15.1.exe."""
    if IS_WIN:
        hits = [h for h in glob.glob(os.path.join(program_files(), "Nuke*", "Nuke*.exe"))
                if re.match(r"(?i)^nuke\d+(\.\d+)*\.exe$", os.path.basename(h))]
        return sorted(hits, key=natural_key)[-1] if hits else ""
    if IS_MAC:   # /Applications/Nuke15.1v3/Nuke15.1v3.app (not the NukeX / Studio / Hiero aliases)
        hits = [h for h in glob.glob("/Applications/Nuke*/Nuke*.app")
                if re.match(r"(?i)^nuke\d+(\.\d+)*(v\d+)?\.app$", os.path.basename(h))]
        return sorted(hits, key=natural_key)[-1] if hits else ""
    return shutil.which("Nuke") or ""


class Settings:
    def __init__(self, path=None):
        self.path = path or os.path.join(app_data_dir(), "settings.json")
        self.data = dict(DEFAULTS)
        self.data.update(read_json(self.path, {}) or {})
        for key, fn in (("blender_exe", detect_blender), ("painter_exe", detect_painter),
                        ("designer_exe", detect_designer), ("ue_editor_exe", detect_ue), ("nuke_exe", detect_nuke)):
            if not self.data.get(key):
                self.data[key] = fn()

    def __getitem__(self, k):
        return self.data.get(k, DEFAULTS.get(k))

    def __setitem__(self, k, v):
        self.data[k] = v
        self.save()

    def save(self):
        write_json(self.path, self.data)

    def project(self, root):
        return self.data.setdefault("projects", {}).setdefault(os.path.normpath(root), {})

    def set_project(self, root, key, value):
        self.project(root)[key] = value
        self.save()

    def add_recent(self, root):
        root = os.path.normpath(root)
        rec = [r for r in self.data.get("recent_projects", []) if os.path.normpath(r) != root]
        self.data["recent_projects"] = [root] + rec[:9]
        self.data["last_project"] = root
        self.save()
