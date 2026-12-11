"""Plastic SCM / Unity Version Control through its command line client (cm).

Pure Python (no bpy, no unreal, no Qt). Owned by GM's Screen; copied next to the Blender add-ons, the Unreal
bridge and the Painter plugin (tools/sync_shared.py). Keep copies identical.

Everything here fails soft: no cm, or a folder that is not in a Plastic workspace, means "no version control",
and the pipeline behaves as before (no locks, no check-in publishing).

Commands used (cm 11.x):
    cm co <path>                         check out (takes the exclusive lock when the server's lock rules match)
    cm fileinfo <path> --format={LockedBy}
    cm status <path> --short --all       pending changes under a path
    cm add / cm ci / cm undo / cm uncounchanged
    cm find changeset "where ..." --format=... --nototal
    cm diff cs:<n> --format={path}       paths a changeset changed
    cm whoami
    cm trigger create|list               the after-clientcheckin trigger that starts publishing
    cm move / cm remove --nodisk         Upgrade project (keeps history) / stop versioning per-person files
    cm history <path> --format=...       the Versions tab
    cm revert <path>#cs:<n> + cm ci      Roll back (a new check-in; later versions stay in the history)
    cm status --header / cm wi / cm update   "new changes from the team" badge and Update workspace
"""
import os
import re
import shutil
import subprocess
import sys

IS_WIN = sys.platform.startswith("win")
IS_MAC = sys.platform == "darwin"

CM_PATHS = [
    r"C:\Program Files\PlasticSCM5\client\cm.exe",
    r"C:\Program Files\Unity Version Control\client\cm.exe",
    "/usr/local/bin/cm",
    "/opt/plasticscm5/client/cm",
    "/Applications/PlasticSCM.app/Contents/Applications/cm.app/Contents/MacOS/cm",
]
WORKSPACE_MARKER = ".plastic"
TRIGGER_NAME = "GMScreenPublish"          # Plastic refuses @#/:"?' and line breaks in trigger names
OLD_TRIGGER_NAMES = ("GM's Screen publish",)
TRIGGER_TYPE = "after-clientcheckin"
TIMEOUT = 120

_cm_cache = []
_ws_cache = {}


class PlasticError(RuntimeError):
    pass


def cm_path():
    """The cm executable, or "" (GMS_CM overrides, for tests)."""
    env = os.environ.get("GMS_CM", "")
    if env:
        return env
    if _cm_cache:
        return _cm_cache[0]
    found = shutil.which("cm") or ""
    if not found:
        for p in CM_PATHS:
            if os.path.isfile(p):
                found = p
                break
    _cm_cache.append(found)
    return found


def available():
    return bool(cm_path())


def _flags():
    return 0x08000000 if IS_WIN else 0   # CREATE_NO_WINDOW


def run(args, cwd=None, timeout=TIMEOUT, stdin=None):
    """(returncode, stdout, stderr). Raises PlasticError if cm is missing or hangs."""
    cm = cm_path()
    if not cm:
        raise PlasticError("Plastic's cm command was not found")
    try:
        extra = {"input": stdin} if stdin is not None else {"stdin": subprocess.DEVNULL}   # never a console
        p = subprocess.run([cm] + list(args), cwd=cwd, capture_output=True, text=True, timeout=timeout,
                           creationflags=_flags(), encoding="utf-8", errors="replace", **extra)
    except subprocess.TimeoutExpired:
        raise PlasticError(f"cm {args[0]} took longer than {timeout} s")
    except OSError as e:
        raise PlasticError(f"cm could not run: {e}")
    if p.returncode != 0 and "handle is invalid" in (p.stderr or p.stdout or "").lower():
        raise PlasticError("cm wanted a console window (\"The handle is invalid\"). It usually asks to sign in: "
                           "open the Plastic app, sign in to your organization, then try again.")
    return p.returncode, p.stdout or "", p.stderr or ""


def _ok(args, cwd=None, timeout=TIMEOUT):
    rc, out, err = run(args, cwd=cwd, timeout=timeout)
    if rc != 0:
        raise PlasticError((err or out).strip() or f"cm {args[0]} failed ({rc})")
    return out


def workspace_root(path):
    """Root folder of the Plastic workspace that holds path (it has a .plastic folder), or ""."""
    d = os.path.abspath(path if os.path.isdir(path) else os.path.dirname(path))
    key = os.path.normcase(d)
    if key in _ws_cache:
        return _ws_cache[key]
    found = ""
    cur = d
    for _ in range(40):
        if os.path.isdir(os.path.join(cur, WORKSPACE_MARKER)):
            found = cur
            break
        nxt = os.path.dirname(cur)
        if nxt == cur:
            break
        cur = nxt
    _ws_cache[key] = found
    return found


def enabled(path):
    """True when path is inside a Plastic workspace and cm exists."""
    return bool(path and workspace_root(path) and available())


_me = []


def whoami():
    if _me:
        return _me[0]
    try:
        name = _ok(["whoami"], timeout=30).strip()
    except PlasticError:
        name = ""
    if not name:          # whoami only asks the default server (it can be an old organization): use a profile's user
        try:
            out = _ok(["profile", "list", "--format={user}"], timeout=30)
            name = next((ln.strip() for ln in out.splitlines() if ln.strip()), "")
        except PlasticError:
            name = ""
    if name:
        _me.append(name)
    return name


def same_user(a, b):
    """Plastic users can be emails or names; compare loosely."""
    a, b = (a or "").strip().lower(), (b or "").strip().lower()
    return bool(a) and (a == b or a.split("@")[0] == b.split("@")[0])


# ---------------------------------------------------------------------------
# Locks
# ---------------------------------------------------------------------------
LOCKED_RE = re.compile(r"(?:locked|checked out)\s+by\s+(?:user\s+)?['\"]?([^'\"\s,;]+)", re.IGNORECASE)


def lock_owner(path):
    """User holding the exclusive lock on path ("" if none or unknown)."""
    ws = workspace_root(path)
    try:
        rc, out, _err = run(["fileinfo", path, "--format={LockedBy}"], cwd=ws or None, timeout=30)
    except PlasticError:
        return ""
    if rc != 0:
        return ""
    v = out.strip().splitlines()[-1].strip() if out.strip() else ""
    return "" if v.lower() in ("", "-", "none", "false") else v


def checkout(path):
    """Check out (and lock) a file. Returns (ok, locked_by, message). locked_by is set when someone else
    holds the lock; ok is False then."""
    ws = workspace_root(path)
    if not ws or not available():
        return True, "", "not in a Plastic workspace"
    try:
        rc, out, err = run(["co", path], cwd=ws)
    except PlasticError as e:
        return False, "", str(e)
    text = (out + "\n" + err).strip()
    if rc == 0:
        return True, "", text
    m = LOCKED_RE.search(text)
    owner = m.group(1) if m else lock_owner(path)
    if owner and same_user(owner, whoami()):
        return True, "", text          # already ours (checked out earlier, other workspace of the same user)
    if "already checked out" in text.lower() and not owner:
        return True, "", text
    if "private" in text.lower() or "not under source control" in text.lower():
        return True, "", text          # new file: nothing to lock yet
    return False, owner, text


def pending(path):
    """Paths under path with pending changes (checked out, changed, added, private, deleted)."""
    ws = workspace_root(path)
    if not ws:
        return []
    try:
        rc, out, _err = run(["status", path, "--short", "--all"], cwd=ws)
    except PlasticError:
        return []
    if rc != 0:
        return []
    res = []
    for line in out.splitlines():
        line = line.strip()
        if not line:
            continue
        p = line if os.path.isabs(line) else os.path.join(ws, line)
        res.append(os.path.normpath(p))
    return res


def has_pending(path):
    target = os.path.normcase(os.path.normpath(path))
    for p in pending(path):
        if os.path.normcase(p) == target or os.path.normcase(p).startswith(target + os.sep):
            return True
    return False


def add(paths):
    paths = [p for p in paths if p]
    if not paths:
        return
    ws = workspace_root(paths[0])
    run(["add", "-R", "--parents"] + paths, cwd=ws)   # already-controlled items are skipped by cm


def checkout_tree(folder):
    """Check out every controlled file under folder (for Unreal assets the publisher rewrites). Returns
    (ok, locked_by)."""
    ws = workspace_root(folder)
    if not ws or not os.path.isdir(folder):
        return True, ""
    files = []
    for dp, _dn, fn in os.walk(folder):
        files += [os.path.join(dp, f) for f in fn if f.lower().endswith((".uasset", ".umap"))]
    for f in files:
        ok, owner, _msg = checkout(f)
        if not ok:
            return False, owner or "?"
    return True, ""


def checkin(paths, comment):
    """Check in paths (files or folders, recursively), adding new files. Returns the changeset number or 0."""
    paths = [p for p in paths if p and os.path.exists(p)]
    if not paths:
        return 0
    ws = workspace_root(paths[0])
    try:
        add(paths)
    except PlasticError:
        pass
    for p in paths:
        try:
            run(["uncounchanged", "-R", p], cwd=ws)
        except PlasticError:
            pass
    rc, out, err = run(["ci"] + paths + ["-c", comment, "--all"], cwd=ws, timeout=1800)
    text = out + "\n" + err
    if rc != 0:
        if "no changes" in text.lower() or "nothing to check" in text.lower():
            return 0
        raise PlasticError(text.strip())
    m = re.search(r"cs:(\d+)", text)
    return int(m.group(1)) if m else 0


def checkin_keep_lock(paths, comment, keep_open=""):
    """Check in, then check keep_open out again so the person who still has it open keeps the lock
    (a check-in releases it). Returns the changeset number (0 = nothing to check in)."""
    cs = checkin(paths, comment)
    if keep_open and os.path.isfile(keep_open):
        try:
            checkout(keep_open)
        except PlasticError:
            pass
    return cs


def undo(paths):
    paths = [p for p in paths if p]
    if not paths:
        return
    run(["undo", "-r"] + paths, cwd=workspace_root(paths[0]))


def remove(path):
    """Delete a controlled file or folder (cm rm), falling back to a plain delete for private items."""
    ws = workspace_root(path)
    try:
        rc, _o, _e = run(["rm", path], cwd=ws)
    except PlasticError:
        rc = 1
    if rc != 0 and os.path.exists(path):
        if os.path.isdir(path):
            shutil.rmtree(path)
        else:
            os.remove(path)


def is_controlled(path):
    """True when Plastic knows the item (it has history). Private (never checked in) items are False."""
    ws = workspace_root(path)
    if not ws:
        return False
    try:
        rc, out, _err = run(["history", path, "--format={changesetid}", "--limit=1"], cwd=ws)
    except PlasticError:
        return False
    return rc == 0 and bool(out.strip())


def move(src, dst):
    """Move or rename keeping history (cm move); private items are moved on disk. Creates dst's parent."""
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    ws = workspace_root(src)
    if ws and available():
        try:
            rc, _o, _e = run(["move", src, dst], cwd=ws)
            if rc == 0 and os.path.exists(dst):
                return
        except PlasticError:
            pass
    shutil.move(src, dst)


def untrack(path):
    """Stop versioning path but keep it on disk (cm remove --nodisk). No-op for private items."""
    ws = workspace_root(path)
    if not ws or not available():
        return
    try:
        run(["remove", path, "--nodisk"], cwd=ws)
    except PlasticError:
        pass


IGNORE_FILE = "ignore.conf"


def ensure_ignore_rules(path, rules):
    """Add rules (lines) to the workspace's ignore.conf if missing. Returns the rules added."""
    ws = workspace_root(path)
    if not ws:
        return []
    f = os.path.join(ws, IGNORE_FILE)
    try:
        with open(f, "r", encoding="utf-8") as fh:
            have = {ln.strip() for ln in fh}
    except OSError:
        have = set()
    new = [r for r in rules if r.strip() not in have]
    if new:
        with open(f, "a", encoding="utf-8") as fh:
            fh.write("\n# GM's Screen: per-person files, never checked in\n" + "\n".join(new) + "\n")
    return new


# ---------------------------------------------------------------------------
# History, rollback, workspace update
# ---------------------------------------------------------------------------
HIST_SEP = "#~#"


def history(path, limit=50):
    """[{changeset, owner, date, comment}] of a file, newest first. [] when not controlled or cm is missing."""
    ws = workspace_root(path)
    if not ws:
        return []
    fmt = HIST_SEP.join(["{changesetid}", "{owner}", "{date}", "{comment}"]) + HIST_SEP + "|"
    try:
        rc, out, _err = run(["history", path, f"--format={fmt}", f"--limit={int(limit)}"], cwd=ws, timeout=120)
    except PlasticError:
        return []
    if rc != 0:
        return []
    res = []
    for rec in out.split(HIST_SEP + "|"):
        rec = rec.strip()
        if not rec:
            continue
        parts = rec.split(HIST_SEP)
        if len(parts) < 4 or not parts[0].strip().isdigit():
            continue
        res.append({"changeset": int(parts[0]), "owner": parts[1].strip(), "date": parts[2].strip(),
                    "comment": parts[3].strip()})
    res.sort(key=lambda r: -r["changeset"])
    return res


def rollback(path, changeset, comment):
    """Make the file's content at changeset the newest version: cm revert path#cs:N, then check it in.
    Nothing is lost: every later version stays in the history. Returns the new changeset (0 if nothing changed).
    Raises PlasticError with cm's message (for example: the file has changes that are not checked in)."""
    ws = workspace_root(path)
    if not ws:
        raise PlasticError("Not in a Plastic workspace")
    if has_pending(path):
        raise PlasticError(f"{os.path.basename(path)} has changes that are not checked in. Check them in or "
                           "undo them first, so they are not lost.")
    _ok(["revert", f"{path}#cs:{int(changeset)}"], cwd=ws, timeout=600)
    return checkin([path], comment)


def update_workspace(path):
    """Bring the workspace up to date with the server (cm update). Returns cm's output."""
    ws = workspace_root(path)
    if not ws:
        raise PlasticError("Not in a Plastic workspace")
    return _ok(["update"], cwd=ws, timeout=3600)


def controlled_changes(path):
    """Controlled items under path with changes (checked out, changed, moved, deleted, added); private files are
    left out. Falls back to pending() if this cm has no --controlledchanged (untested against a real cm)."""
    ws = workspace_root(path)
    if not ws:
        return []
    try:
        rc, out, _e = run(["status", path, "--short", "--controlledchanged"], cwd=ws)
    except PlasticError:
        rc, out = 1, ""
    if rc != 0:
        return pending(path)
    return [os.path.normpath(ln.strip() if os.path.isabs(ln.strip()) else os.path.join(ws, ln.strip()))
            for ln in out.splitlines() if ln.strip()]


def checkin_all_changes(path, comment, also_add=()):
    """Check in every controlled change under path (moves included) plus the files in also_add, without adding
    private files. Returns the changeset number (0 = nothing)."""
    ws = workspace_root(path)
    if also_add:
        try:
            add(list(also_add))
        except PlasticError:
            pass
    rc, out, err = run(["ci", path, "-c", comment, "--all"], cwd=ws, timeout=3600)
    text = out + "\n" + err
    if rc != 0:
        if "no changes" in text.lower() or "nothing to check" in text.lower():
            return 0
        raise PlasticError(text.strip())
    m = re.search(r"cs:(\d+)", text)
    return int(m.group(1)) if m else 0


TRACKER_FILES = ("asset.json", "environment.json", "effect.json", "shot.json", "vfx_asset.json")


def is_tracker_file(root, path):
    """GM's Screen's own data: everything in <root>/.gmscreen and the per-item json files. Never work files."""
    rel = os.path.relpath(path, root).replace("\\", "/")
    if rel.startswith("../"):
        return False
    if rel == ".gmscreen/layout.json":
        return False       # goes in with the folder moves it describes (Settings > Folder Layout)
    return rel.startswith(".gmscreen/") or os.path.basename(path).lower() in TRACKER_FILES


def tracker_pending(root):
    """Tracker files under root with changes that are not checked in."""
    return [p for p in pending(root) if os.path.isfile(p) and is_tracker_file(root, p)]


def checkin_tracker(root, who=""):
    """Check in tracker data only (statuses, assignees, notes, issues, activity). Returns (changeset, count)."""
    files = tracker_pending(root)
    if not files:
        return 0, 0
    from .publish import TRACKER_TAG
    cs = checkin(files, f"{TRACKER_TAG} statuses and notes" + (f" ({who})" if who else ""))
    return cs, len(files)


def _workspace_head(ws):
    """(changeset the workspace is on, branch name like /main) or (0, "")."""
    cur, branch = 0, ""
    try:
        rc, out, _e = run(["status", "--header"], cwd=ws, timeout=60)
        m = re.search(r"cs:(\d+)", out) if rc == 0 else None
        cur = int(m.group(1)) if m else 0
        rc, out, _e = run(["wi"], cwd=ws, timeout=60)
        m = re.search(r"(?:br:)?(/[^@\s]*)@", out) if rc == 0 else None
        branch = m.group(1) if m else ""
    except PlasticError:
        pass
    return cur, branch


def incoming(path):
    """Number of changesets on the server, on the workspace's branch, newer than the workspace. 0 if unknown.
    (Untested against a real server: anything unexpected in cm's output gives 0, so the badge just hides.)"""
    ws = workspace_root(path)
    if not ws or not available():
        return 0
    cur, branch = _workspace_head(ws)
    if not cur or not branch:
        return 0
    q = f"where branch = '{branch}' and changesetid > {cur}"
    try:
        rc, out, _e = run(["find", "changeset", q, "--format={changesetid}", "--nototal"], cwd=ws, timeout=60)
    except PlasticError:
        return 0
    return len([ln for ln in out.splitlines() if ln.strip().isdigit()]) if rc == 0 else 0


# ---------------------------------------------------------------------------
# Changesets
# ---------------------------------------------------------------------------
CS_RE = re.compile(r"cs:(\d+)")


def changesets_from_env(value):
    """PLASTIC_CHANGESET of the after-clientcheckin trigger ("cs:12@rep:x@repserver:y", maybe several)."""
    return sorted({int(n) for n in CS_RE.findall(value or "")})


def my_changesets_after(ws, after_id):
    """[(id, comment)] of the current user's changesets newer than after_id, oldest first."""
    q = f"where owner = 'me' and changesetid > {int(after_id)}"
    rc, out, _err = run(["find", "changeset", q, "--format={changesetid}#~#{comment}#~#|", "--nototal"], cwd=ws)
    if rc != 0:
        return []
    res = []
    for chunk in out.split("#~#|"):
        chunk = chunk.strip()
        if not chunk or "#~#" not in chunk:
            continue
        cid, _, comment = chunk.partition("#~#")
        if cid.strip().isdigit():
            res.append((int(cid.strip()), comment.strip()))
    return sorted(res)


def last_changeset(ws):
    rc, out, _err = run(["find", "changeset", "--format={changesetid}", "--nototal"], cwd=ws)
    ids = [int(x) for x in out.split() if x.strip().isdigit()] if rc == 0 else []
    return max(ids) if ids else 0


def changeset_paths(ws, cs):
    """Workspace paths changed by a changeset (added / changed / moved; deleted ones are left out)."""
    rc, out, _err = run(["diff", f"cs:{int(cs)}", "--format={status}#{path}"], cwd=ws)
    if rc != 0:
        return []
    res = []
    for line in out.splitlines():
        if "#" not in line:
            continue
        st, _, p = line.partition("#")
        if st.strip().upper().startswith("D"):
            continue
        p = p.strip().strip('"')
        if not p:
            continue
        if not os.path.isabs(p) or p.startswith("/") and not os.path.exists(p):
            p = os.path.join(ws, p.lstrip("/\\").replace("/", os.sep))
        res.append(os.path.normpath(p))
    return res


def changeset_comment(ws, cs):
    rc, out, _err = run(["find", "changeset", f"where changesetid = {int(cs)}", "--format={comment}", "--nototal"],
                        cwd=ws)
    return out.strip() if rc == 0 else ""


# ---------------------------------------------------------------------------
# The check-in trigger
# ---------------------------------------------------------------------------
def trigger_command(app_cmd):
    """Script field of the trigger: the GM's Screen program (a path or [program, args]) + --publish-trigger."""
    parts = list(app_cmd) if isinstance(app_cmd, (list, tuple)) else [app_cmd]
    return " ".join(f'"{p}"' if " " in p else p for p in parts + ["--publish-trigger"])


def workspace_server(cwd):
    """Server of the workspace's repository (e.g. myorg@cloud or host:8087), from `cm wi`; "" if unknown.
    Triggers live on a server, so they must be made on this one, not the client's default server."""
    try:
        rc, out, _err = run(["wi"], cwd=cwd, timeout=30)
    except PlasticError:
        return ""
    if rc != 0:
        return ""
    for ln in out.splitlines():
        ln = ln.strip()
        if "@" in ln:
            parts = ln.split()[-1].split("@")        # br:/main@rep@org@cloud -> [br:/main, rep, org, cloud]
            if len(parts) >= 3:
                return "@".join(parts[2:])
    return ""


def _server_args(cwd):
    srv = workspace_server(cwd) if cwd else ""
    return [f"--server={srv}"] if srv else []


def trigger_installed(cwd=None):
    try:
        rc, out, _err = run(["trigger", "list", TRIGGER_TYPE] + _server_args(cwd), cwd=cwd, timeout=30)
    except PlasticError:
        return False
    low = out.lower()
    return rc == 0 and any(n.lower() in low for n in (TRIGGER_NAME,) + OLD_TRIGGER_NAMES)


def install_trigger(app_cmd, cwd=None):
    """Register the after-clientcheckin trigger on the workspace's server. Returns (ok, message)."""
    if trigger_installed(cwd):
        return True, "The check-in trigger is already installed."
    srv = _server_args(cwd)
    try:
        rc, out, err = run(["trigger", "create", TRIGGER_TYPE, TRIGGER_NAME, trigger_command(app_cmd)] + srv,
                           cwd=cwd, timeout=60)
    except PlasticError as e:
        return False, str(e)
    if rc != 0:
        return False, (err or out).strip()
    return True, (out or "Trigger created.").strip()
