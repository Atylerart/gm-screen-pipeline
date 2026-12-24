"""Talking to Blender, Substance 3D Painter / Designer and GM's Screen from any app.

- Blender: the Game Art Setup add-on listens on 127.0.0.1:60055. One JSON line per connection:
  {"token": <this user's secret>, "cmd": {"op": ...}}. If no Blender answers, Blender is started with the file and
  the command in GMS_BLENDER_JOB, which the add-on runs once it has loaded.
- Painter: its remote scripting (HTTP on port 60041), else Painter is started with PIPELINE_PAINTER_JOB.
- GM's Screen: "Show in GM's Screen" writes show_request.json in the app data folder; the running app polls it.
"""
import base64
import json
import os
import secrets
import socket
import subprocess
import tempfile
import threading
import time
import urllib.request

from . import model, project
from .util import (IS_MAC, IS_WIN, app_binary, app_data_dir, detached_kwargs, documents_dir, log_dir, no_window_flags, now_iso,
                   read_json, write_json)

BLENDER_PORT = 60055
BLENDER_JOB_ENV = "GMS_BLENDER_JOB"
ADDON_PATH_ENV = "GMS_ADDON_PATH"      # folder holding game_art_setup/ (GM's Screen's bundled copy, or the add-on's own)
BLENDER_JOB_RUNNER = ("import os, sys; p = os.environ.get('GMS_ADDON_PATH'); p and p not in sys.path and "
                      "sys.path.insert(0, p); import game_art_setup.jobs as j; j.run_job()")
PAINTER_REMOTE_URL = "http://localhost:60041/run.json"
PAINTER_JOB_ENV = "PIPELINE_PAINTER_JOB"
PAINTER_EXE_DEFAULT = ("/Applications/Adobe Substance 3D Painter/Adobe Substance 3D Painter.app" if IS_MAC else
                       r"C:\Program Files\Adobe\Adobe Substance 3D Painter\Adobe Substance 3D Painter.exe")
SHOW_REQUEST = "show_request.json"
APP_ALIVE = "app_alive.json"          # the running GM's Screen rewrites it every few seconds


# ---------------------------------------------------------------------------
# Shared secret
# ---------------------------------------------------------------------------
def token():
    """Per-user secret. Blender only accepts commands that carry it, so only this user's programs can drive it."""
    path = os.path.join(app_data_dir(), "roundtrip_token")
    t = ""
    for _ in range(3):
        try:
            with open(path, "r", encoding="ascii") as f:
                t = f.read().strip()
            if len(t) >= 16:
                return t
            time.sleep(0.05)          # being written by another program
            continue
        except OSError:
            pass
        t = secrets.token_hex(16)
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "w", encoding="ascii") as f:
                f.write(t)
            return t
        except FileExistsError:
            time.sleep(0.05)
        except OSError:
            return t
    return t


def allow_foreground():
    """Windows: let the app we talk to bring its window to the front."""
    if IS_WIN:
        try:
            import ctypes
            ctypes.windll.user32.AllowSetForegroundWindow(-1)   # ASFW_ANY
        except Exception:  # noqa: BLE001
            pass


def bring_to_front(pid=None):
    """Windows: bring this process's (or pid's) main window to the front. Best effort."""
    if not IS_WIN:
        return False
    try:
        import ctypes
        from ctypes import wintypes
        user32 = ctypes.windll.user32
        pid = pid or os.getpid()
        found = []

        @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        def cb(hwnd, _l):
            p = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(p))
            if p.value == pid and user32.IsWindowVisible(hwnd) and user32.GetWindowTextLengthW(hwnd) > 0:
                found.append(hwnd)
            return True
        user32.EnumWindows(cb, 0)
        if not found:
            return False
        if user32.IsIconic(found[0]):
            user32.ShowWindow(found[0], 9)   # SW_RESTORE
        return bool(user32.SetForegroundWindow(found[0]))
    except Exception:  # noqa: BLE001
        return False


# ---------------------------------------------------------------------------
# Blender
# ---------------------------------------------------------------------------
def blender_exe():
    """Blender from GM's Screen's settings; inside Blender (the add-on), this Blender when none is set."""
    exe = app_binary(project.tool("blender_exe"))
    if not exe or not os.path.isfile(exe):
        try:
            import bpy
            exe = bpy.app.binary_path or ""
        except ImportError:
            exe = ""
    if not exe or not os.path.isfile(exe) or not os.path.basename(exe).lower().startswith("blender"):
        raise RuntimeError("Blender not found. Set its path in GM's Screen > Settings > Applications.")
    return exe


def send_to_blender(cmd, timeout=1.5, port=BLENDER_PORT):
    """Send a command to a running Blender with the add-on. Returns its reply dict, or None when none answered."""
    allow_foreground()
    msg = json.dumps({"token": token(), "cmd": cmd}) + "\n"
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=timeout) as s:
            s.sendall(msg.encode("utf-8"))
            s.settimeout(timeout + 3)
            buf = b""
            while not buf.endswith(b"\n"):
                chunk = s.recv(65536)
                if not chunk:
                    break
                buf += chunk
        return json.loads(buf.decode("utf-8")) if buf else {"ok": True}
    except (OSError, ValueError):
        return None


def blender_job_log():
    return os.path.join(log_dir(), "blender_jobs.log")


def launch_blender(cmd=None, blend_file="", background=False, capture=False, factory_startup=False, exe=None):
    """Start Blender, optionally with a file, and run cmd once the add-on has loaded. Background jobs write their
    output to the caller (capture=True) or to blender_jobs.log. exe: this Blender instead of the one in Settings
    (the add-on passes its own). Returns the Popen."""
    args = [exe if exe and os.path.isfile(exe) else blender_exe()]
    env = dict(os.environ)
    if cmd:
        job = os.path.join(tempfile.gettempdir(), f"gms_blender_job_{os.getpid()}_{int(time.time() * 1000)}.json")
        write_json(job, cmd)
        env[BLENDER_JOB_ENV] = job
    if background:
        args += ["-b", "-noaudio"]
        if factory_startup:
            args.append("--factory-startup")
    if blend_file:
        args.append(blend_file)
    if background and cmd:
        args += ["--python-expr", BLENDER_JOB_RUNNER]
    if not background:
        return subprocess.Popen(args, env=env, **detached_kwargs())
    if capture:
        return subprocess.Popen(args, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                encoding="utf-8", errors="replace", creationflags=no_window_flags(),
                                stdin=subprocess.DEVNULL)
    out = open(blender_job_log(), "a", encoding="utf-8")
    out.write(f"\n=== {now_iso()} {(cmd or {}).get('op', '')} {blend_file}\n")
    out.flush()
    return subprocess.Popen(args, env=env, stdout=out, stderr=subprocess.STDOUT, creationflags=no_window_flags(),
                            stdin=subprocess.DEVNULL)


def run_blender_job(cmd, blend_file="", timeout=3600, factory_startup=False, log=None, cancelled=None, exe=None):
    """Run cmd in background Blender and wait. The job answers with a line "GMS_RESULT {json}".
    log(line): optional, gets every output line. cancelled(): optional, True stops Blender.
    Returns (result dict or None, last output lines)."""
    p = launch_blender(cmd, blend_file, background=True, capture=True, factory_startup=factory_startup, exe=exe)
    res, tail = None, []
    t0 = time.time()
    try:
        for line in p.stdout:
            line = line.rstrip()
            if line.startswith("GMS_RESULT "):
                try:
                    res = json.loads(line[len("GMS_RESULT "):])
                except ValueError:
                    pass
            elif line.strip():
                tail = (tail + [line])[-25:]
                if log:
                    log(line)
            if time.time() - t0 > timeout or (cancelled and cancelled()):
                p.kill()
                break
        p.wait(timeout=60)
    finally:
        with open(blender_job_log(), "a", encoding="utf-8") as f:
            f.write(f"\n=== {now_iso()} {cmd.get('op')} {blend_file}\n" + "\n".join(tail) + "\n")
    return res, tail


OPEN_OPS = ("open_file", "open_asset")    # commands that open a file: ask which Blender when one is running


def blender_running():
    """True when a Blender with the add-on answers on its command port (nothing is sent to it)."""
    return send_to_blender({"op": "ping"}) is not None


def blender_do(cmd, blend_file="", choose=None):
    """Send cmd to a running Blender, else start Blender with blend_file and cmd. Returns a short status.
    choose(): for a command that opens a file while a Blender is running, ask the person: "this" (the running
    Blender), "new" (start another Blender with the file) or None (cancel)."""
    if choose is not None and cmd.get("op") in OPEN_OPS and blender_running():
        pick = choose()
        if pick is None:
            return "cancelled"
        if pick == "new":
            launch_blender(cmd, blend_file)
            return "starting a new Blender"
    reply = send_to_blender(cmd)
    if reply is not None:
        if not reply.get("ok", True):
            raise RuntimeError(reply.get("error", "Blender refused the command"))
        return "sent to Blender"
    launch_blender(cmd, blend_file)
    return "starting Blender"


class CommandServer:
    """Localhost TCP server inside Blender. Commands are queued; the add-on runs the queue on Blender's main thread
    (bpy is not thread safe). Only commands carrying this user's token are accepted."""

    def __init__(self, port=BLENDER_PORT):
        self.port = port
        self.queue = []
        self.lock = threading.Lock()
        self.sock = None
        self.running = False
        self.info = {}
        self.tok = ""

    def start(self):
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        if IS_WIN:
            s.setsockopt(socket.SOL_SOCKET, getattr(socket, "SO_EXCLUSIVEADDRUSE", 0) or socket.SO_REUSEADDR, 1)
        try:
            s.bind(("127.0.0.1", self.port))
        except OSError:
            s.close()
            return False          # another Blender has the port
        s.listen(4)
        s.settimeout(0.5)
        self.sock = s
        self.tok = token()
        self.running = True
        threading.Thread(target=self._loop, name="gms-blender-port", daemon=True).start()
        return True

    def stop(self):
        self.running = False
        try:
            if self.sock:
                self.sock.close()
        except OSError:
            pass
        self.sock = None

    def pop_all(self):
        with self.lock:
            q, self.queue = self.queue, []
        return q

    def _loop(self):
        while self.running:
            try:
                conn, _addr = self.sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            try:
                conn.settimeout(3)
                buf = b""
                while not buf.endswith(b"\n") and len(buf) < 1 << 20:
                    chunk = conn.recv(65536)
                    if not chunk:
                        break
                    buf += chunk
                msg = json.loads(buf.decode("utf-8"))
                # compare_digest takes the same time whatever the input, so the token can't be guessed from timing
                if not secrets.compare_digest(str(msg.get("token", "")), self.tok):
                    reply = {"ok": False, "error": "bad token"}
                elif not isinstance(msg.get("cmd"), dict):
                    reply = {"ok": False, "error": "no command"}
                elif msg["cmd"].get("op") == "ping":          # "is a Blender with the add-on running?"
                    reply = {"ok": True, "pid": os.getpid()}
                    reply.update(self.info)
                else:
                    with self.lock:
                        self.queue.append(msg["cmd"])
                    reply = {"ok": True, "pid": os.getpid()}
                    reply.update(self.info)
                conn.sendall((json.dumps(reply) + "\n").encode("utf-8"))
            except (OSError, ValueError):
                pass
            finally:
                try:
                    conn.close()
                except OSError:
                    pass


# ---------------------------------------------------------------------------
# Painter and Designer
# ---------------------------------------------------------------------------
PAINTER_PYTHON_REL = ("Adobe", "Adobe Substance 3D Painter", "python")
PAINTER_PLUGIN_FILE = "pipeline_bridge.py"


def painter_python_dir():
    """Painter's user python folder: Documents/Adobe/Adobe Substance 3D Painter/python."""
    return os.path.join(documents_dir(), *PAINTER_PYTHON_REL)


def install_painter_plugin(plugin_file, core_dir):
    """Copy the Painter plugin to python/startup and this gms_core package to python/modules (only files that
    differ). Returns True when something changed (Painter needs a restart if it was open)."""
    base = painter_python_dir()
    pairs = [(plugin_file, os.path.join(base, "startup", PAINTER_PLUGIN_FILE))]
    for dirpath, dirnames, filenames in os.walk(core_dir):
        dirnames[:] = [d for d in dirnames if d != "__pycache__"]
        for f in filenames:
            if f.endswith(".py"):
                src = os.path.join(dirpath, f)
                pairs.append((src, os.path.join(base, "modules", "gms_core", os.path.relpath(src, core_dir))))
    changed = False
    for src, dst in pairs:
        with open(src, "rb") as fh:
            data = fh.read()
        try:
            with open(dst, "rb") as fh:
                if fh.read() == data:
                    continue
        except OSError:
            pass
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        with open(dst, "wb") as fh:
            fh.write(data)
        changed = True
    return changed


def painter_remote(script, timeout=2.0):
    body = json.dumps({"python": base64.b64encode(script.encode("utf-8")).decode("ascii")}).encode("utf-8")
    req = urllib.request.Request(PAINTER_REMOTE_URL, data=body, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "replace")


CREATE_BREAKAWAY_FROM_JOB = 0x01000000


def launch_painter(job_path=""):
    """Start Painter on its own: detached, and on Windows outside any job object of the program starting it (a
    program that closes its job takes every process in it along). Without permission to leave the job, it starts
    inside it."""
    exe = app_binary(project.tool("painter_exe") or PAINTER_EXE_DEFAULT)
    if not os.path.isfile(exe):
        raise RuntimeError(f"Painter not found: {exe}. Set it in GM's Screen > Settings > Applications.")
    env = dict(os.environ)
    env.pop(BLENDER_JOB_ENV, None)
    if job_path:
        env[PAINTER_JOB_ENV] = job_path
    args = [exe, "--enable-remote-scripting", "--disable-version-checking"]
    kw = detached_kwargs()
    if IS_WIN:
        try:
            subprocess.Popen(args, env=env, **dict(kw, creationflags=kw["creationflags"] | CREATE_BREAKAWAY_FROM_JOB))
            return
        except OSError:          # the job doesn't allow breaking away
            pass
    subprocess.Popen(args, env=env, **kw)


def prepare_painter(root, asset_dir, blend_file, log=None, cancelled=None):
    """An asset without a Painter project: background Blender exports Low / High and writes the Painter job, then
    Painter is started (or handed the job) from this process, which outlives that Blender. Returns the job's result
    dict ({"ok": False, "error"} on failure)."""
    res, tail = run_blender_job({"op": "open_in_painter", "root": root, "asset_dir": asset_dir, "launch": False},
                                blend_file, log=log, cancelled=cancelled)
    if not res or not res.get("ok"):
        return {"ok": False, "error": (res or {}).get("error") or "\n".join(tail[-5:]) or "no answer"}
    how = painter_run_job(model.painter_job_path(asset_dir))
    res["message"] = "; ".join(m for m in (res.get("message", ""), how) if m)
    return res


def painter_run_job(job_path):
    """Hand a job to the running Painter, else start Painter with it. Returns a short status."""
    try:
        painter_remote(f"import pipeline_bridge\npipeline_bridge.run_job({job_path!r})\n")
        return "sent to Painter"
    except Exception:  # noqa: BLE001  (Painter not running)
        launch_painter(job_path)
        return "starting Painter"


def write_painter_job(root, asset_dir, mode, low="", high=""):
    """Job file for the Painter plugin. mode "bake": create / update the project from low+high FBX and bake;
    "open": open the existing .spp. Returns the job path."""
    from . import layout
    data = model.entity_data(asset_dir)
    name = model.entity_name(asset_dir, data)
    path = model.painter_job_path(asset_dir)
    job = read_json(path, {}) or {}
    job.update({"schema": 1, "asset": name, "asset_dir": asset_dir, "project_root": root, "mode": mode,
                "spp": model.painter_project(asset_dir, name), "export_dir": model.tex_export_dir(asset_dir),
                "pipeline_dir": os.path.join(asset_dir, layout.PIPELINE_DIR), "auto_export_on_save": True,
                "texture_size": int(data.get("texture_size", 2048)), "normal_format": "DirectX", "sent": now_iso()})
    job["low"] = low or job.get("low") or os.path.join(model.bake_dir(asset_dir), f"{name}_low.fbx")
    job["high"] = high or job.get("high") or ""
    job["bake_opacity"] = list(data.get("bake_opacity") or [])     # texture sets that bake Opacity from the High mesh
    write_json(path, job)
    return path


# ---------------------------------------------------------------------------
# Painting apps (Concept). To add one: an entry here, its path setting in GM's Screen's settings.py (DEFAULTS +
# a detect_ function) and a row in Settings > Applications.
# ---------------------------------------------------------------------------
PAINT_APPS = {"photoshop": {"label": "Photoshop", "setting": "photoshop_exe"},
              "moko": {"label": "Moko", "setting": "moko_exe"}}
CONCEPT_APPS = list(PAINT_APPS) + ["blender"]          # the choices for "Concept opens in"


def concept_app(settings):
    """The app Concept opens in for this user: their choice (painting_app), else the first painting app whose path
    is set, else Blender."""
    choice = (settings or {}).get("painting_app") or ""
    if choice in CONCEPT_APPS:
        return choice
    return next((k for k, a in PAINT_APPS.items() if (settings or {}).get(a["setting"])), "blender")


def app_label(app):
    return PAINT_APPS[app]["label"] if app in PAINT_APPS else {"blender": "Blender"}.get(app, app)


def open_painting(app, path):
    """Open a painting in Photoshop / Moko (the path from GM's Screen > Settings > Applications)."""
    a = PAINT_APPS[app]
    exe = project.tool(a["setting"])
    if not exe or not os.path.exists(exe):
        raise RuntimeError(f"{a['label']} not found. Set its path in GM's Screen > Settings > Applications.")
    if IS_MAC and exe.rstrip("/").lower().endswith(".app"):
        cmd = ["open", "-a", exe, path]          # an app bundle takes the file through Launch Services
    else:
        cmd = [exe, path]
    subprocess.Popen(cmd, **detached_kwargs())
    return f"opening in {a['label']}"


def designer_open(path):
    exe = app_binary(project.tool("designer_exe"))
    if not exe or not os.path.isfile(exe):
        raise RuntimeError("Substance Designer not found. Set its path in GM's Screen > Settings > Applications.")
    subprocess.Popen([exe] + ([path] if path else []), **detached_kwargs())
    return "starting Designer"


# ---------------------------------------------------------------------------
# GM's Screen
# ---------------------------------------------------------------------------
def gmscreen_alive(max_age=15.0):
    data = read_json(os.path.join(app_data_dir(), APP_ALIVE), {}) or {}
    return time.time() - float(data.get("time", 0)) < max_age


def mark_gmscreen_alive(command):
    """Called by the running GM's Screen every few seconds. command: how to start it (for Show in GM's Screen)."""
    write_json(os.path.join(app_data_dir(), APP_ALIVE), {"time": time.time(), "pid": os.getpid(), "command": command})


def show_in_gmscreen(path):
    """Select the asset or environment holding path in GM's Screen, starting it if needed. Returns a status."""
    write_json(os.path.join(app_data_dir(), SHOW_REQUEST), {"path": path, "time": time.time()})
    if gmscreen_alive():
        return "shown in GM's Screen"
    cmd = (read_json(os.path.join(app_data_dir(), APP_ALIVE), {}) or {}).get("command") or []
    if not cmd:
        raise RuntimeError("GM's Screen has not been started on this computer yet. Start it once, then try again.")
    subprocess.Popen(list(cmd), **detached_kwargs())
    return "starting GM's Screen"


def take_show_request(max_age=120.0):
    """For GM's Screen: the path asked for (once), or ""."""
    p = os.path.join(app_data_dir(), SHOW_REQUEST)
    data = read_json(p, {}) or {}
    if not data.get("path"):
        return ""
    try:
        os.remove(p)
    except OSError:
        pass
    return data["path"] if time.time() - float(data.get("time", 0)) < max_age else ""
