"""Google Drive copy of a project's folders. Drive gets the same path as this computer with only the drive letter
swapped: D:\\Projects\\Games\\Elixir -> <My Drive>/Projects/Games/Elixir.

One way, computer to Drive: folders missing in Drive are made, nothing is renamed or deleted on either side."""
import ntpath
import os

from gms_core.util import is_inside, rel

SKIP = {".local", ".git", "__pycache__"}      # per-person scratch, version-control internals, Python's cache
UE_GENERATED = {"Binaries", "Build", "DerivedDataCache", "Intermediate", "Saved"}   # next to a .uproject only


def drive_parts(root):
    """Folder names from My Drive down to the project: the path of root without its drive letter.
    (ntpath reads both Windows and Mac / Linux paths.)"""
    _letter, path = ntpath.splitdrive(ntpath.normpath(root))
    parts = [p for p in path.split("\\") if p]
    if not parts:
        raise ValueError(f"{root} is a whole drive, not a project folder.")
    return parts


def project_folders(root, cancelled=lambda: False):
    """Every folder of the project as relative paths with /, parents before children. Links and junctions are not
    followed. A folder that can't be read raises OSError: a partial list would look like a finished copy."""
    out, todo = [], [root]
    while todo:
        if cancelled():
            break
        folder = todo.pop()
        with os.scandir(folder) as it:
            entries = list(it)
        skip = SKIP | UE_GENERATED if any(e.name.lower().endswith(".uproject") for e in entries) else SKIP
        for e in entries:
            if e.name not in skip and e.is_dir(follow_symlinks=False) and not e.is_junction():
                out.append(rel(e.path, root))
                todo.append(e.path)
    return sorted(out, key=lambda p: p.split("/"))


def copy_folders(root, my_drive, log=print, cancelled=lambda: False):
    """Make the project's folders under my_drive (a folder on this computer, such as Google Drive for desktop's
    G:\\My Drive). Returns {"target", "made", "total"}."""
    if is_inside(root, my_drive):
        raise ValueError(f"{root} is already in Google Drive.")
    if not os.path.isdir(my_drive):
        raise FileNotFoundError(f"Google Drive folder not found: {my_drive}")
    target = os.path.join(my_drive, *drive_parts(root))
    folders, made = project_folders(root, cancelled), 0
    for sub in [""] + folders:
        if cancelled():
            break
        path = os.path.join(target, *sub.split("/")) if sub else target
        if not os.path.isdir(path):
            os.makedirs(path)
            made += 1
            log(f"Folder: {sub or target}")
    return {"target": target, "made": made, "total": len(folders)}
