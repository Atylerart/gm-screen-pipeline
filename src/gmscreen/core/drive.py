"""Google Drive copy of a project, written through Google Drive for desktop: Google's app signs in and uploads, and
shows each signed-in account's My Drive as a folder on this computer. Drive gets the same path as this computer with
only the drive letter swapped: D:\\Projects\\Games\\Elixir -> <My Drive>/Projects/Games/Elixir.

Every folder is made; of the files only the tracker's (.gmscreen, asset.json, environment.json), task pictures and the
Ref folders are copied (see is_copied). One way, computer to Drive: nothing is renamed or deleted on either side, and a
file that is newer in Drive is left alone."""
import glob
import ntpath
import os
import shutil

from gms_core import layout, model
from gms_core.util import IS_MAC, IS_WIN, is_inside, open_path, rel
from .jobs import Cancelled

DOWNLOAD_URL = "https://www.google.com/drive/download/"
MY_DRIVE = "My Drive"

SKIP = {".local", ".git", "__pycache__"}      # per-person scratch, version-control internals, Python's cache
UE_GENERATED = {"Binaries", "Build", "DerivedDataCache", "Intermediate", "Saved"}   # next to a .uproject only
MTIME_SLACK_S = 2        # Drive's volumes are FAT32: file times are rounded to 2 seconds


# ---------------------------------------------------------------------------
# Accounts
# ---------------------------------------------------------------------------
def volume_label(drive):
    """Windows: the name Explorer shows next to a drive letter, "" when it can't be read."""
    import ctypes
    buf = ctypes.create_unicode_buffer(261)
    ok = ctypes.windll.kernel32.GetVolumeInformationW(drive, buf, len(buf), None, None, None, None, 0)
    return buf.value if ok else ""


def account_of(my_drive):
    """The account a My Drive folder belongs to, as Google's app names it. On Windows that is the drive's label,
    which Google cuts at 32 characters, so the end of a long address can be missing."""
    if IS_WIN:
        return volume_label(ntpath.splitdrive(my_drive)[0] + "\\")
    return os.path.basename(os.path.dirname(my_drive)).removeprefix("GoogleDrive-")


def find_accounts():
    """[{"my_drive", "account"}] of every account signed in to Google Drive for desktop. Windows: each account is a
    drive with a My Drive folder (its label has no fixed text and the registry doesn't list every letter)."""
    if IS_WIN:
        roots = os.listdrives()
    elif IS_MAC:
        roots = sorted(glob.glob(os.path.expanduser("~/Library/CloudStorage/GoogleDrive-*")))
    else:
        roots = []
    found = [os.path.join(r, MY_DRIVE) for r in roots]
    return [{"my_drive": d, "account": account_of(d)} for d in found if os.path.isdir(d)]


def google_app():
    """What starts Google Drive for desktop, "" when it isn't installed."""
    if IS_WIN:
        path = os.path.join(os.environ.get("ProgramW6432") or r"C:\Program Files", "Google", "Drive File Stream",
                            "launch.bat")
    else:
        path = "/Applications/Google Drive.app"
    return path if os.path.exists(path) else ""


def open_google_app():
    """Open Google Drive for desktop (it asks to sign in when no account is), or its download page."""
    open_path(google_app() or DOWNLOAD_URL)


# ---------------------------------------------------------------------------
# Copying
# ---------------------------------------------------------------------------
def drive_parts(root):
    """Folder names from My Drive down to the project: the path of root without its drive letter.
    (ntpath reads both Windows and Mac / Linux paths.)"""
    _letter, path = ntpath.splitdrive(ntpath.normpath(root))
    parts = [p for p in path.split("\\") if p]
    if not parts:
        raise ValueError(f"{root} is a whole drive, not a project folder.")
    return parts


def target_folder(root, my_drive):
    return os.path.join(my_drive, *drive_parts(root))


def is_copied(path, lay):
    """True for a file (relative path with /) whose contents go to Drive, not just its folder."""
    *folders, name = path.split("/")
    if name.endswith(".tmp"):                                   # util.write_json's half-written files
        return False
    return (name in (model.ASSET_JSON, model.ENV_JSON) or layout.GMS_DIR in folders or lay.ref in folders
            or folders[:1] == [lay["project_ref"]]
            or folders[-2:] == [layout.PIPELINE_DIR, model.TASK_THUMBS_DIR])


def project_items(root, cancelled=lambda: False):
    """{relative path with /: None for a folder, (mtime, size) for a file that is copied}, parents before children.
    Links and junctions are not followed. A folder that can't be read raises OSError: a partial list would look like
    a finished copy."""
    lay = layout.load(root)
    out, todo = {}, [root]
    while todo:
        if cancelled():
            raise Cancelled()
        folder = todo.pop()
        with os.scandir(folder) as it:
            entries = list(it)
        skip = SKIP | UE_GENERATED if any(e.name.lower().endswith(".uproject") for e in entries) else SKIP
        for e in entries:
            path = rel(e.path, root)
            if e.is_dir(follow_symlinks=False):
                if e.name not in skip and not e.is_junction():
                    out[path] = None
                    todo.append(e.path)
            elif e.is_file(follow_symlinks=False) and is_copied(path, lay):
                try:
                    st = os.stat(e.path)                         # DirEntry.stat can be out of date on Windows
                except FileNotFoundError:                       # replaced or deleted meanwhile
                    continue
                out[path] = (st.st_mtime, st.st_size)
    return dict(sorted(out.items(), key=lambda kv: kv[0].split("/")))


def _needs_copy(stamp, dst):
    try:
        have = os.stat(dst)
    except FileNotFoundError:
        return True
    age = stamp[0] - have.st_mtime
    return age > MTIME_SLACK_S or (abs(age) <= MTIME_SLACK_S and stamp[1] != have.st_size)


def copy_project(root, link, known=None, log=print, cancelled=lambda: False):
    """Bring the linked account up to date with the project. link: an entry of find_accounts(). known: "items" of an
    earlier call; Drive is not touched when nothing changed since. Returns {"target", "items", "folders" and "files"
    (how many were made / copied), "failed": ["path: why"]}; failed files are left out of items, so the next call
    tries them again."""
    my_drive = link["my_drive"]
    if is_inside(root, my_drive):
        raise ValueError(f"{root} is already in Google Drive.")
    known = known or {}
    target = target_folder(root, my_drive)
    items = project_items(root, cancelled)
    todo = [p for p, stamp in items.items() if p not in known or known[p] != stamp]
    res = {"target": target, "items": items, "folders": 0, "files": 0, "failed": []}
    if known and not todo:
        return res
    if not os.path.isdir(my_drive):
        raise FileNotFoundError(f"{my_drive} not found. Is Google Drive for desktop running and signed in?")
    if account_of(my_drive) != link["account"]:          # drive letters can change hands between accounts
        raise RuntimeError(f"{my_drive} now belongs to another Google account than the one you linked.")
    os.makedirs(target, exist_ok=True)
    for path in todo:
        if cancelled():
            raise Cancelled()
        src, dst = (os.path.join(base, *path.split("/")) for base in (root, target))
        if items[path] is None:
            if not os.path.isdir(dst):
                os.makedirs(dst, exist_ok=True)
                res["folders"] += 1
                log(f"Folder: {path}")
            continue
        try:
            if _needs_copy(items[path], dst):
                shutil.copyfile(src, dst)
                shutil.copystat(src, dst)
                res["files"] += 1
                log(f"File: {path}")
        except OSError as e:                             # locked or gone: the other files still go
            del items[path]
            if os.path.exists(src):
                res["failed"].append(f"{path}: {e.strerror or e}")
                log(f"ERROR {res['failed'][-1]}")
    return res
