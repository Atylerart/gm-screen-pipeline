"""Automatic publishing: a Plastic check-in of a work file publishes that task, with nothing for the artist to do.

How a check-in gets here
1. Plastic's after-clientcheckin trigger runs `GMScreen --publish-trigger` on the artist's computer after any
   check-in (Plastic GUI, cm, GM's Screen, the Unreal or Blender Plastic plugins). It only queues the changeset
   and starts a detached worker, so the check-in returns at once.
2. GM's Screen also looks for check-ins of yours that it has not published (every minute while it runs, and at
   start), in case the trigger is not installed or the computer was off.
3. The worker (`GMScreen --publish-worker`, or a thread of the open GM's Screen) works through the queue, one
   at a time per computer (a lock file).

What a publish does, per (entity, task) changed by the changeset
1. Export: background Blender exports the work file into a staging folder next to the versions (meshes, anims,
   a copy of the .blend with links kept relative); textures are taken from the texture export folder (pc.tex_export_dir).
2. Validate. Errors keep the previous publish live and mark the task "publish failed" in the tracker; warnings
   are recorded and shown. The artist is never stopped.
3. Replace <asset>/Publish/<TASK>/ (one live version; older ones are in Plastic's history).
4. Game assets: reimport the shared Unreal assets from the publish (same paths, references kept), in the open
   editor or with the editor's command-line tool. Their .uasset files are checked out first; if someone else holds
   one, Unreal is not updated and the task shows "waiting on <user>" (no automatic retry; the next check-in of the
   asset, or Update Unreal in GM's Screen, tries again).
5. Check in the publish, the entity json and the Unreal assets as one changeset tagged [GMS publish].

Game projects only: VFX projects are not published.

Everything is logged to <app data>/logs/publish.log.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import traceback

from . import pipeline_core as pc
from . import plastic
from . import publish as pub
from . import roundtrip as rt
from .util import IS_MAC, IS_WIN, app_binary, app_data_dir, log_dir, no_window_flags, now_iso, read_json, write_json

SCRIPTS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts")
QUEUE_FILE = "publish_queue.json"
STATE_FILE = "publish_state.json"      # {workspace: {"last_cs": n}}, live pushes
LOCK_FILE = "publish.lock"
GAME_UE_TASKS = ("MDL", "RIG", "ANIM", "TEX")

_thread_lock = threading.Lock()


# ---------------------------------------------------------------------------
# Logging, files
# ---------------------------------------------------------------------------
def log_path():
    return os.path.join(log_dir(), "publish.log")


_sinks = []      # extra log targets (a GM's Screen job dialog while it runs a publish)


def log(msg):
    for fn in list(_sinks):
        try:
            fn(msg)
        except Exception:  # noqa: BLE001
            pass
    line = f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {msg}"
    try:
        with open(log_path(), "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass
    try:
        if sys.stderr is not None:
            sys.stderr.write(line + "\n")
    except Exception:  # noqa: BLE001
        pass


def _p(name):
    return os.path.join(app_data_dir(), name)


class FileLock:
    """One publish worker per computer. A lock older than 2 h, or of a process that is gone, is taken over."""

    def __init__(self, path, stale_s=7200):
        self.path, self.stale_s, self.held = path, stale_s, False

    def acquire(self):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        for _ in range(2):
            try:
                fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                with os.fdopen(fd, "w") as f:
                    f.write(f"{os.getpid()} {time.time()}")
                self.held = True
                return True
            except FileExistsError:
                if not self._stale():
                    return False
                try:
                    os.remove(self.path)
                except OSError:
                    return False
        return False

    def _stale(self):
        try:
            with open(self.path) as f:
                pid, t = f.read().split()
            pid, t = int(pid), float(t)
        except (OSError, ValueError):
            return True
        if time.time() - t > self.stale_s:
            return True
        return not _pid_alive(pid)

    def release(self):
        if self.held:
            try:
                os.remove(self.path)
            except OSError:
                pass
            self.held = False


def _pid_alive(pid):
    if pid == os.getpid():
        return True
    if IS_WIN:
        try:
            import ctypes
            h = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)   # PROCESS_QUERY_LIMITED_INFORMATION
            if not h:
                return False
            code = ctypes.c_ulong()
            ctypes.windll.kernel32.GetExitCodeProcess(h, ctypes.byref(code))
            ctypes.windll.kernel32.CloseHandle(h)
            return code.value == 259   # STILL_ACTIVE
        except Exception:  # noqa: BLE001
            return True
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def _queue_update(fn):
    """Read-modify-write of the queue file under a short lock."""
    lock = FileLock(_p(QUEUE_FILE + ".lock"), stale_s=30)
    for _ in range(100):
        if lock.acquire():
            break
        time.sleep(0.1)
    try:
        q = read_json(_p(QUEUE_FILE), []) or []
        res = fn(q)
        write_json(_p(QUEUE_FILE), q)
        return res
    finally:
        lock.release()


def queue():
    return read_json(_p(QUEUE_FILE), []) or []


def enqueue(job):
    """job: {"workspace", "changeset", "paths"?, "only"?: [[entity_dir, task]], "ue_only"?}"""
    job.setdefault("time", time.time())
    job.setdefault("tries", 0)
    job.setdefault("not_before", 0)

    def fn(q):
        for j in q:
            if j.get("changeset") and j.get("changeset") == job.get("changeset") and \
                    j.get("workspace") == job.get("workspace") and not job.get("only"):
                return False
        q.append(job)
        return True
    return _queue_update(fn)


def state():
    return read_json(_p(STATE_FILE), {}) or {}


def _state_update(fn):
    s = state()
    fn(s)
    write_json(_p(STATE_FILE), s)


def record_result(entity_dir, task, kind, message):
    """Remember a publish outcome for GM's Screen's notices ("ok", "warning", "failed", "waiting").
    Kept in the per-computer state file, so results of a separate worker process are shown too."""
    item = {"time": time.time(), "entity": pub.entity_name(entity_dir), "dir": entity_dir, "task": task,
            "kind": kind, "message": message}

    def fn(s):
        s["recent"] = (s.get("recent") or [])[-29:] + [item]
    try:
        _state_update(fn)
    except OSError:
        pass


def recent_results(after):
    """Publish outcomes newer than the time `after` (seconds since the epoch), oldest first."""
    return [r for r in state().get("recent") or [] if r.get("time", 0) > after]


# ---------------------------------------------------------------------------
# Entry points
# ---------------------------------------------------------------------------
def installed_launcher():
    """GMScreen.exe (Windows) or GMScreen.app/Contents/MacOS/GMScreen of this installed copy, or ""."""
    from .util import app_root
    app = app_root()
    if IS_WIN:
        p = os.path.join(os.path.dirname(app), "GMScreen.exe")
    elif IS_MAC:
        p = os.path.join(os.path.dirname(os.path.dirname(app)), "MacOS", "GMScreen")
    else:
        p = ""
    return p if p and os.path.isfile(p) else ""


def app_command():
    """[program, args...] that starts this GM's Screen (the launcher when installed, else Python + gm_screen.py)."""
    exe = installed_launcher()
    if exe:
        return [exe]
    script = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
                          "gm_screen.py")
    return [sys.executable, script]


def worker_command():
    """Command that runs the worker without a window: the installed launcher, else this Python + gm_screen.py."""
    exe = installed_launcher()
    if exe:
        return [exe, "--publish-worker"]
    exe = sys.executable
    base = os.path.basename(exe).lower()
    script = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
                          "gm_screen.py")
    py = exe
    if IS_WIN and base == "python.exe" and os.path.isfile(os.path.join(os.path.dirname(exe), "pythonw.exe")):
        py = os.path.join(os.path.dirname(exe), "pythonw.exe")
    return [py, script, "--publish-worker"]


def spawn_worker():
    kw = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL,
          "close_fds": True}
    if IS_WIN:
        kw["creationflags"] = 0x00000008 | 0x00000200 | 0x08000000   # DETACHED | NEW_GROUP | NO_WINDOW
    else:
        kw["start_new_session"] = True
    try:
        subprocess.Popen(worker_command(), **kw)
        return True
    except OSError as e:
        log(f"Could not start the publish worker: {e}")
        return False


def trigger_main(stdin_text="", env=None):
    """`--publish-trigger`: called by Plastic after a check-in. Must return fast."""
    env = env if env is not None else os.environ
    comment = env.get("PLASTIC_COMMENT", "")
    if comment.startswith(pub.AUTO_TAGS):
        return 0
    css = plastic.changesets_from_env(env.get("PLASTIC_CHANGESET", ""))
    paths = [l.strip().strip('"') for l in (stdin_text or "").splitlines() if l.strip()]
    ws = env.get("PLASTIC_WKSPACE_PATH") or env.get("PLASTIC_WORKSPACE_PATH") or ""
    if not ws:
        for p in paths + [os.getcwd()]:
            ws = plastic.workspace_root(p)
            if ws:
                break
    if not ws:
        log(f"Trigger: no workspace (changesets {css}); ignored")
        return 0
    if not css:
        enqueue({"workspace": ws, "changeset": 0, "paths": paths})
    for cs in css:
        enqueue({"workspace": ws, "changeset": cs, "paths": paths if len(css) == 1 else []})
    log(f"Trigger: queued changeset(s) {css or '?'} in {ws}")
    _state_update(lambda s: s.setdefault("workspaces", {}).setdefault(ws, {}).__setitem__(
        "last_cs", max([s.get("workspaces", {}).get(ws, {}).get("last_cs", 0)] + css)))
    spawn_worker()
    return 0


def catch_up(ws):
    """Queue check-ins of the current user in workspace ws that were never published. The first call for a
    workspace only remembers where it is (older check-ins are not published)."""
    if not ws or not plastic.available():
        return 0
    st = state().get("workspaces", {}).get(ws, {})
    if "last_cs" not in st:
        last = plastic.last_changeset(ws)
        _state_update(lambda s: s.setdefault("workspaces", {}).setdefault(ws, {}).__setitem__("last_cs", last))
        return 0
    found = plastic.my_changesets_after(ws, st["last_cs"])
    n = 0
    top = st["last_cs"]
    for cs, comment in found:
        top = max(top, cs)
        if comment.startswith(pub.AUTO_TAGS):
            continue
        if enqueue({"workspace": ws, "changeset": cs}):
            n += 1
    if top != st["last_cs"]:
        _state_update(lambda s: s["workspaces"][ws].__setitem__("last_cs", top))
    if n:
        log(f"Catch-up: queued {n} check-in(s) in {ws}")
    return n


def worker_main(settings=None, stop=lambda: False):
    """Process the queue until it is empty (jobs waiting for a retry are left). Returns jobs done."""
    if not _thread_lock.acquire(blocking=False):
        return 0
    lock = FileLock(_p(LOCK_FILE))
    try:
        if not lock.acquire():
            return 0
        if settings is None:
            from .settings import Settings
            settings = Settings(os.environ.get("GMS_SETTINGS") or None)
        done = 0
        while not stop():
            job = _next_job()
            if job is None:
                break
            try:
                process_job(job, settings)
            except Exception:  # noqa: BLE001
                log("Publish job failed:\n" + traceback.format_exc())
            _finish_job(job)
            done += 1
        return done
    finally:
        lock.release()
        _thread_lock.release()


def _next_job():
    now = time.time()

    def fn(q):
        for j in q:
            if j.get("not_before", 0) <= now and not j.get("running"):
                j["running"] = os.getpid()
                return dict(j)
        return None
    return _queue_update(fn)


def _finish_job(job, _again=None):
    def fn(q):
        q[:] = [j for j in q if not (j.get("time") == job.get("time") and j.get("changeset") == job.get("changeset")
                                    and j.get("workspace") == job.get("workspace"))]
    _queue_update(fn)


# ---------------------------------------------------------------------------
# One job
# ---------------------------------------------------------------------------
def find_project_root(path):
    d = os.path.abspath(path if os.path.isdir(path) else os.path.dirname(path))
    for _ in range(30):
        if os.path.isfile(os.path.join(d, rt.GMS_DIR, rt.GMS_PROJECT)) or \
                os.path.isfile(os.path.join(d, pc.BLENDER_PROJECT_MARKER)):
            return d
        nd = os.path.dirname(d)
        if nd == d:
            break
        d = nd
    return ""


def job_targets(job):
    """{(root, entity_dir, task): ue_only} for a job."""
    ws = job["workspace"]
    if job.get("only"):
        out = {}
        for e, t in job["only"]:
            root = find_project_root(e)
            if root:
                out[(root, e, t)] = bool(job.get("ue_only"))
        return out
    paths = list(job.get("paths") or [])
    if job.get("changeset"):
        try:
            paths += plastic.changeset_paths(ws, job["changeset"])
        except plastic.PlasticError as e:
            log(f"cs:{job['changeset']}: {e}")
    out = {}
    for p in paths:
        root = find_project_root(p)
        if not root:
            continue
        ed, task = pub.task_of_path(root, p)
        if ed and task:
            out[(root, ed, task)] = False
    return out


def process_job(job, settings):
    targets = job_targets(job)
    if not targets:
        log(f"cs:{job.get('changeset')}: no pipeline work files in it")
        return
    order = lambda kv: pc.TASK_ORDER.index(kv[0][2]) if kv[0][2] in pc.TASK_ORDER else 99   # noqa: E731
    for (root, ed, task), ue_only in sorted(targets.items(), key=order):
        try:
            publish_task(root, ed, task, settings, changeset=job.get("changeset", 0), ue_only=ue_only)
        except Exception as e:  # noqa: BLE001
            log(f"{pub.entity_rel(root, ed)} {task}: {e}\n{traceback.format_exc()}")
            pub.set_state(ed, task, "failed", f"Publish error: {e}")
            record_result(ed, task, "failed", f"Publish error: {e}")


def publish_task(root, entity_dir, task, settings, changeset=0, ue_only=False, user="", comment=""):
    """Publish one task of one entity. Returns {"ok", "record"?, "retry"?, "message"}."""
    name = pub.entity_name(entity_dir)
    label = f"{name} {task}"
    rec = None
    if not ue_only:
        log(f"Publishing {label} (cs:{changeset})")
        out = export_task(root, entity_dir, task, settings)
        val = out.get("validation") or {"ok": True, "errors": [], "warnings": []}
        val["ok"] = not val.get("errors")
        if not val["ok"]:
            msg = "; ".join(val["errors"][:3])
            log(f"{label}: validation failed: {msg}")
            pub.set_state(entity_dir, task, "failed", msg)
            record_result(entity_dir, task, "failed", msg)
            _cleanup(out)
            _checkin_state(root, entity_dir, label, changeset)
            return {"ok": False, "message": msg}
        try:
            if not out.get("files"):
                pub.set_state(entity_dir, task, "failed", "Nothing to publish")
                record_result(entity_dir, task, "failed", "Nothing to publish")
                return {"ok": False, "message": "Nothing to publish"}
            if not user:
                user = plastic.whoami() if plastic.enabled(entity_dir) else ""
            rec = pub.create(root, entity_dir, task, [tuple(f) for f in out["files"]], source=out.get("source", ""),
                             source_version=out.get("source_version", 0), changeset=changeset, user=user,
                             comment=comment or _cs_comment(entity_dir, changeset), validation=val)
        finally:
            _cleanup(out)
        warn = "; ".join(val.get("warnings", [])[:3])
        pub.set_state(entity_dir, task, "warning" if warn else "ok", warn, rec)
        log(f"{label}: published (#{rec['version']})" + (f" (warnings: {warn})" if warn else ""))
    ue_paths, retry_msg = [], ""
    if pub.entity_kind(entity_dir) == "asset" and task in GAME_UE_TASKS:
        ok, ue_paths, retry_msg = update_unreal(root, entity_dir, task, settings)
        if not ok and retry_msg:
            pub.set_state(entity_dir, task, "waiting", retry_msg, rec)
            record_result(entity_dir, task, "waiting", retry_msg)
    paths = [pub.task_dir(root, entity_dir, task), pub.entity_json_path(entity_dir)] + ue_paths
    if plastic.enabled(root):
        ver = f" #{rec['version']}" if rec else " (Unreal update)"
        cs_note = f" from cs:{changeset}" if changeset else ""
        try:
            new_cs = checkin_grouped(paths, f"{pub.COMMENT_TAG} {label}{ver}{cs_note}")
            if new_cs:
                log(f"{label}: checked in as cs:{new_cs}")
        except plastic.PlasticError as e:
            log(f"{label}: check-in of the publish failed: {e}")
            pub.set_state(entity_dir, task, "warning", f"Published locally, check-in failed: {e}", rec)
            record_result(entity_dir, task, "warning", f"Published on this PC, but its check-in failed: {e}")
            return {"ok": True, "record": rec, "waiting": bool(retry_msg), "message": str(e)}
    if rec and not retry_msg:
        warn = (pub.state(entity_dir, task) or {}).get("message", "") if rec else ""
        record_result(entity_dir, task, "warning" if warn else "ok",
                      f"Published #{rec['version']}" + (f" with warnings: {warn}" if warn else ""))
    return {"ok": True, "record": rec, "waiting": bool(retry_msg), "message": retry_msg}


def _cs_comment(entity_dir, cs):
    if not cs or not plastic.enabled(entity_dir):
        return ""
    try:
        return plastic.changeset_comment(plastic.workspace_root(entity_dir), cs)
    except plastic.PlasticError:
        return ""


def _checkin_state(root, entity_dir, label, cs):
    if plastic.enabled(root):
        try:
            checkin_grouped([pub.entity_json_path(entity_dir)], f"{pub.COMMENT_TAG} {label} validation"
                            + (f" (cs:{cs})" if cs else ""))
        except plastic.PlasticError as e:
            log(f"{label}: could not check in the publish state: {e}")


def checkin_grouped(paths, comment):
    """Check in paths, one changeset per Plastic workspace (the Unreal project can be its own workspace)."""
    groups = {}
    for p in paths:
        if p and os.path.exists(p):
            ws = plastic.workspace_root(p)
            if ws:
                groups.setdefault(ws, []).append(p)
    last = 0
    for _ws, ps in groups.items():
        last = plastic.checkin(ps, comment) or last
    return last


def _cleanup(out):
    d = out.get("staging")
    if d:
        shutil.rmtree(d, ignore_errors=True)


# ---------------------------------------------------------------------------
# Export + validation per task
# ---------------------------------------------------------------------------
def staging_dir(root, entity_dir, task):
    return pub.staging_dir(root, entity_dir, task)


def work_file(entity_dir, task):
    """Latest work file of a Blender task."""
    kind = pub.entity_kind(entity_dir)
    name = pub.entity_name(entity_dir)
    if kind == "environment":
        sub = pc.ENV_BLOCKOUT_DIR if task == "BLOCKOUT" else pc.ENV_LAYOUT_DIR
        d = os.path.join(entity_dir, sub)
        best = (-1, "")
        try:
            for f in os.listdir(d):
                m = re.match(rf"^{re.escape(name)}_{sub}_v(\d{{3,}})\.blend$", f, re.I)
                if m and int(m.group(1)) > best[0]:
                    best = (int(m.group(1)), os.path.join(d, f))
        except OSError:
            pass
        return best[1]
    return pc.latest_task_file(entity_dir, name, task) or ""


def file_version(path):
    m = re.search(r"_v(\d+)\.\w+$", path or "")
    return int(m.group(1)) if m else 0


def export_task(root, entity_dir, task, settings):
    kind = pub.entity_kind(entity_dir)
    if kind == "asset" and task == "TEX":
        return export_textures(root, entity_dir)
    if kind in ("asset", "environment") and task in ("MDL", "RIG", "ANIM", "BLOCKOUT", "LAYOUT"):
        src = work_file(entity_dir, task)
        if not src:
            return {"validation": {"errors": [f"No {task} work file found"], "warnings": []}}
        return export_blender(root, entity_dir, task, src, settings)
    return {"validation": {"errors": [f"{task} has no publisher"], "warnings": []}}


IMG_EXT = (".png", ".tga", ".tif", ".tiff", ".jpg", ".jpeg", ".exr")
REQUIRED_MAPS = ("BC", "N", "ORM")


def image_size(path):
    """(w, h) from a PNG / TGA / JPEG header without loading the image, or None."""
    try:
        with open(path, "rb") as f:
            head = f.read(64 * 1024)
    except OSError:
        return None
    low = path.lower()
    if head[:8] == b"\x89PNG\r\n\x1a\n" and len(head) >= 24:
        return int.from_bytes(head[16:20], "big"), int.from_bytes(head[20:24], "big")
    if low.endswith(".tga") and len(head) >= 18:
        return int.from_bytes(head[12:14], "little"), int.from_bytes(head[14:16], "little")
    if head[:2] == b"\xff\xd8":
        i = 2
        while i + 9 < len(head):
            if head[i] != 0xFF:
                i += 1
                continue
            marker = head[i + 1]
            if marker in (0xC0, 0xC1, 0xC2):
                return int.from_bytes(head[i + 7:i + 9], "big"), int.from_bytes(head[i + 5:i + 7], "big")
            i += 2 + int.from_bytes(head[i + 2:i + 4], "big")
    return None


def validate_textures(sets, tex_size=0):
    errors, warnings = [], []
    if not sets:
        errors.append("No T_<Set>_<Map> textures exported yet (save in Painter to export them)")
    for s, maps in sorted(sets.items()):
        missing = [m for m in REQUIRED_MAPS if m not in maps]
        if missing:
            warnings.append(f"Texture set {s}: no {'/'.join(missing)} map")
        sizes = set()
        for m, p in maps.items():
            wh = image_size(p)
            if not wh:
                continue
            w, h = wh
            sizes.add(wh)
            if w & (w - 1) or h & (h - 1):
                errors.append(f"{os.path.basename(p)} is {w}x{h}: not a power of two")
            elif tex_size and max(w, h) > tex_size:
                warnings.append(f"{os.path.basename(p)} is {w}x{h}, larger than the asset's {tex_size} px")
        if len(sizes) > 1:
            warnings.append(f"Texture set {s}: maps have different sizes")
    return {"errors": errors, "warnings": warnings}


def export_textures(root, entity_dir):
    sets = pc.texture_sets(entity_dir)
    data = read_json(os.path.join(entity_dir, pc.ASSET_JSON), {}) or {}
    val = validate_textures(sets, int(data.get("tex_size") or 0))
    files = [(os.path.basename(p), p, "texture") for maps in sets.values() for p in maps.values()]
    spp = pc.painter_project(entity_dir, pub.entity_name(entity_dir))
    src = spp if spp and os.path.isfile(spp) else ""
    if not src:
        tex_dir = pc.task_dir(entity_dir, "TEX")
        cands = sorted(f for f in os.listdir(tex_dir) if f.lower().endswith(".spp")) if os.path.isdir(tex_dir) else []
        src = os.path.join(tex_dir, cands[-1]) if cands else ""
    return {"files": files, "validation": val, "source": src, "source_version": file_version(src)}


def blender_exe(settings):
    exe = settings["blender_exe"] if settings is not None else ""
    if not exe or not os.path.exists(exe):
        raise RuntimeError("Blender path is not set (GM's Screen > Settings > Applications)")
    return app_binary(exe)


def export_blender(root, entity_dir, task, src, settings):
    """Run scripts/blender_publish.py on the work file in background Blender."""
    from .integrations import bundled_addon_parent
    staging = staging_dir(root, entity_dir, task)
    job = {"root": root, "entity_dir": entity_dir, "task": task, "out_dir": staging,
           "kind": pub.entity_kind(entity_dir), "name": pub.entity_name(entity_dir)}
    fd, job_path = tempfile.mkstemp(prefix="gms_publish_", suffix=".json")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(job, f)
    env = dict(os.environ)
    parent = bundled_addon_parent()
    if parent:
        env["GMS_ADDON_PATH"] = parent
    cmd = [blender_exe(settings), "-b", "--factory-startup", src, "--python",
           os.path.join(SCRIPTS, "blender_publish.py"), "--", job_path]
    res = None
    tail = []
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", env=env,
                           timeout=3600, creationflags=no_window_flags(), stdin=subprocess.DEVNULL)
        for line in (p.stdout or "").splitlines():
            if line.startswith("GMS_RESULT "):
                res = json.loads(line[len("GMS_RESULT "):])
            elif line.strip():
                tail = (tail + [line])[-20:]
    except subprocess.TimeoutExpired:
        res = {"ok": False, "error": "Blender took longer than an hour"}
    finally:
        try:
            os.remove(job_path)
        except OSError:
            pass
    if res is None:
        log("Blender output:\n" + "\n".join(tail))
        res = {"ok": False, "error": "Blender gave no result"}
    if not res.get("ok"):
        res.setdefault("validation", {"errors": [], "warnings": []})
        res["validation"].setdefault("errors", []).append(res.get("error") or "Export failed")
    res["staging"] = staging
    res["source"] = src
    res["source_version"] = file_version(src)
    return res


# ---------------------------------------------------------------------------
# Unreal
# ---------------------------------------------------------------------------
def ue_content_dir(uproject, ue_path):
    """Disk folder of a /Game/... path."""
    rel = ue_path.strip("/")
    if rel.startswith("Game/"):
        rel = rel[5:]
    return os.path.join(os.path.dirname(uproject), "Content", rel.replace("/", os.sep))


def publish_push_params(root, entity_dir, task):
    """roundtrip.build_push_params, but every file comes from the latest publish."""
    p = rt.build_push_params(root, entity_dir, what=())
    data = rt.asset_data(entity_dir)
    mesh_task = "RIG" if data.get("mesh_type") == "skeletal" and pub.record(root, entity_dir, "RIG") else "MDL"
    if task in ("MDL", "RIG"):
        m = pub.published_file(root, entity_dir, mesh_task, role="mesh")
        if m:
            p["mesh"] = m
    if task in ("MDL", "RIG", "TEX"):
        sets = {}
        for f in pub.files_by_role(root, entity_dir, "TEX", "texture"):
            mm = pc.TEX_FILE_RE.match(os.path.basename(f))
            if mm:
                sets.setdefault(mm.group("set"), {})[mm.group("map").upper()] = f
        if sets:
            p["textures"] = sets
    if task == "ANIM":
        p["anims"] = pub.files_by_role(root, entity_dir, "ANIM", "anim")
    return p


def ue_code(params):
    with open(rt.ue_import_script(), "r", encoding="utf-8") as f:
        return f.read().replace("__PARAMS__", json.dumps(params))


def update_unreal(root, entity_dir, task, settings, log_fn=None):
    """Reimport the shared Unreal assets from the latest publish. Returns (ok, changed paths, retry message)."""
    log_fn = log_fn or log
    uproject = rt.uproject_for_root(root)
    ue_exe = (settings["ue_editor_exe"] if settings is not None else "") or rt.tool("ue_editor_exe")
    if not uproject or not ue_exe:
        log_fn(f"{pub.entity_name(entity_dir)}: no Unreal project / editor set for this project; Unreal not updated")
        return True, [], ""
    params = publish_push_params(root, entity_dir, task)
    if not (params.get("mesh") or params.get("textures") or params.get("anims")):
        return True, [], ""
    content = ue_content_dir(uproject, params["dest"])
    anim_content = ue_content_dir(uproject, params["anim_dest"]) if params.get("anim_dest") else ""
    if plastic.enabled(content):
        for folder in [content] + ([anim_content] if anim_content else []):
            ok, owner = plastic.checkout_tree(folder)
            if not ok:
                msg = f"Waiting on {owner}: they have this asset's Unreal files checked out"
                log_fn(f"{pub.entity_name(entity_dir)}: {msg}")
                return False, [], msg
    code = ue_code(params)
    res = None
    try:
        ok, lines = rt.run_in_ue(code, uproject, ue_exe=ue_exe, wait=2.0, strict=True)
        res = rt.parse_result(lines)
    except rt.NoEditor:
        res = run_ue_offline(ue_exe, uproject, code, log_fn)
    except Exception as e:  # noqa: BLE001
        res = {"ok": False, "error": str(e)}
    res = res or {"ok": False, "error": "No result from Unreal"}
    if not res.get("ok"):
        log_fn(f"{pub.entity_name(entity_dir)}: Unreal update failed: {res.get('error')}")
        return False, [], ""
    pc.record_export(entity_dir, "ue", {"path": params["dest"], "time": now_iso(), "from": "publish"})
    log_fn(f"{pub.entity_name(entity_dir)}: Unreal assets in {params['dest']} updated from the publish")
    return True, [content] + ([anim_content] if anim_content else []), ""


def run_ue_offline(ue_exe, uproject, code, log_fn=log):
    """Run code with UnrealEditor-Cmd -run=pythonscript (no window). Returns the result dict."""
    from .ue import _short_path, editor_cmd_exe
    fd, script = tempfile.mkstemp(prefix="gms_ue_publish_", suffix=".py")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(code)
    exe = editor_cmd_exe(ue_exe)
    args = ["-run=pythonscript", "-unattended", "-nopause", "-nosplash", "-nosound", "-stdout",
            "-FullStdOutLogOutput"]
    if IS_WIN:
        cmd = " ".join([subprocess.list2cmdline([exe, uproject])] + args + [f'-script="{_short_path(script)}"'])
    else:
        cmd = [exe, uproject] + args + [f"-script={script}"]
    log_fn(f"Updating Unreal with {os.path.basename(exe)} (no editor open)")
    res, tail = None, []
    try:
        p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                             errors="replace", cwd=os.path.dirname(uproject), creationflags=no_window_flags(), stdin=subprocess.DEVNULL)
        for line in p.stdout:
            line = line.rstrip()
            r = rt.parse_result([line])
            if r is not None:
                res = r
            tail = (tail + [line])[-15:]
        p.wait()
    finally:
        try:
            os.remove(script)
        except OSError:
            pass
    if res is None:
        log_fn("Unreal output:\n" + "\n".join(tail))
    return res


# ---------------------------------------------------------------------------
# From GM's Screen
# ---------------------------------------------------------------------------
def update_unreal_now(root, entity_dir, task, settings):
    """Update Unreal from the current publish (e.g. after "waiting on <user>"), and check it in. Returns a
    message."""
    ok, ue_paths, waiting = update_unreal(root, entity_dir, task, settings)
    if waiting:
        pub.set_state(entity_dir, task, "waiting", waiting)
        return waiting
    if not ok:
        return "Unreal could not be updated (see the publish log)."
    st = pub.state(entity_dir, task)
    if st.get("state") == "waiting":
        pub.set_state(entity_dir, task, "ok", "")
    if plastic.enabled(root) and ue_paths:
        try:
            checkin_grouped(ue_paths + [pub.entity_json_path(entity_dir)],
                            f"{pub.COMMENT_TAG} {pub.entity_name(entity_dir)} {task} (Unreal update)")
        except plastic.PlasticError as e:
            return f"Unreal updated; check-in failed: {e}"
    return "Unreal is updated from the publish."


# ---------------------------------------------------------------------------
# Live mode: your own saves in your own Unreal; undo goes back to the publish
# ---------------------------------------------------------------------------
LIVE_FILE = "live_pushes.json"     # written by the Blender add-on / Painter plugin: {asset_dir: {"time", "task"}}


def live_pushes():
    return read_json(os.path.join(rt.app_data_dir(), LIVE_FILE), {}) or {}


def restore_reverted(settings, log_fn=log):
    """For each asset you pushed live to your Unreal: when its work files have no pending changes any more and
    no newer publish exists, the change was undone -> put your Unreal back to the latest publish."""
    live = live_pushes()
    if not live:
        return 0
    n = 0
    keep = {}
    for asset_dir, info in live.items():
        if not os.path.isfile(os.path.join(asset_dir, pc.ASSET_JSON)):
            continue
        root = find_project_root(asset_dir)
        if not root or not plastic.enabled(asset_dir):
            continue
        task = info.get("task", "MDL")
        if plastic.has_pending(os.path.join(asset_dir, task)):
            keep[asset_dir] = info
            continue
        st = pub.state(asset_dir, task)
        published_after = st.get("time") and st.get("time") >= info.get("time", "")
        if published_after:
            continue          # checked in and published: Unreal already has it
        if any(j for j in queue() if not j.get("only")):
            keep[asset_dir] = info     # a check-in may still be on its way to being published
            continue
        if not pub.record(root, asset_dir, task):
            continue
        uproject = rt.uproject_for_root(root)
        params = publish_push_params(root, asset_dir, task)
        content = ue_content_dir(uproject, params["dest"]) if uproject else ""
        try:
            rt.run_in_ue(ue_code(params), uproject, wait=1.0, strict=True)
        except Exception as e:  # noqa: BLE001
            log_fn(f"{pub.entity_name(asset_dir)}: could not reload the publish in Unreal: {e}")
        if content and plastic.enabled(content):
            try:
                plastic.undo([content])
            except plastic.PlasticError as e:
                log_fn(f"{pub.entity_name(asset_dir)}: undo of the Unreal files failed: {e}")
        log_fn(f"{pub.entity_name(asset_dir)}: your changes were undone, so your Unreal shows the publish again")
        n += 1

    def write(_s):
        p = os.path.join(rt.app_data_dir(), LIVE_FILE)
        cur = read_json(p, {}) or {}
        for k in list(cur):
            if k not in keep and k in live and cur[k] == live[k]:
                cur.pop(k)
        write_json(p, cur)
    write(None)
    return n
