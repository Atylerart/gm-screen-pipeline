"""Talking to Unreal Editor: run Python inside it, import assets, open or create levels.

Two ways in:
- An editor that is open: Epic's Python remote execution (remote_execution.py from the engine install). The Unreal
  project needs the Python Editor Script Plugin and Project Settings > Plugins > Python > Enable Remote Execution
  (GM's Screen > Settings > Project > Set up Unreal project turns both on).
- No editor open: the command-line editor (UnrealEditor-Cmd <uproject> -run=pythonscript -script=...), no window.

Code run inside Unreal answers by printing one line "GMS_UE_RESULT {json}". The editor prints its own log lines
too, so the answer is found by that tag, not by position.
"""
import glob
import importlib.util
import json
import os
import subprocess
import tempfile
import time

from . import model, project, ue_paths
from .util import (IS_MAC, IS_WIN, app_binary, detached_kwargs, image_has_alpha, no_window_flags, norm, now_iso,
                   process_running, rel)

RESULT_TAG = "GMS_UE_RESULT "


class NoEditor(RuntimeError):
    """No open Unreal Editor answered (or none with this project)."""


# ---------------------------------------------------------------------------
# Finding the engine
# ---------------------------------------------------------------------------
def engine_dir(ue_exe):
    """<UE>/Engine from the editor's path (.exe or .app)."""
    p = os.path.normpath(ue_exe)
    if p.endswith(".app"):
        p = os.path.join(p, "Contents", "MacOS", "x")
    for _ in range(8):
        p = os.path.dirname(p)
        if os.path.basename(p) == "Engine":
            return p
    return ""


def editor_cmd_exe(ue_exe):
    """UnrealEditor-Cmd next to UnrealEditor (the console build used to run scripts without a window)."""
    exe = app_binary(ue_exe)
    if IS_MAC and ue_exe.rstrip("/").lower().endswith(".app"):
        cmd = os.path.join(os.path.dirname(ue_exe.rstrip("/")), "UnrealEditor-Cmd")
        return cmd if os.path.isfile(cmd) else exe
    d, base = os.path.split(exe)
    stem, ext = os.path.splitext(base)
    cmd = os.path.join(d, stem + "-Cmd" + ext)
    return cmd if os.path.isfile(cmd) else exe


def editor_running():
    return process_running("UnrealEditor.exe")


_rx_cache = {}


def load_remote_execution(ue_exe=None):
    """Epic's remote_execution.py from the engine install, loaded as a module."""
    ue_exe = ue_exe or project.tool("ue_editor_exe")
    if ue_exe in _rx_cache:
        return _rx_cache[ue_exe]
    eng = engine_dir(ue_exe) if ue_exe else ""
    hits = []
    if eng:
        hits = glob.glob(os.path.join(eng, "Plugins", "Experimental", "PythonScriptPlugin", "Content", "Python",
                                      "remote_execution.py"))
        hits = hits or glob.glob(os.path.join(eng, "Plugins", "**", "PythonScriptPlugin", "Content", "Python",
                                              "remote_execution.py"), recursive=True)
    if not hits:
        raise NoEditor("Unreal's remote_execution.py was not found. Set the Unreal Editor path in "
                       "GM's Screen > Settings > Applications.")
    spec = importlib.util.spec_from_file_location("ue_remote_execution", hits[0])
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    _rx_cache[ue_exe] = mod
    return mod


# ---------------------------------------------------------------------------
# Running code
# ---------------------------------------------------------------------------
def parse_result(lines):
    """The dict printed after RESULT_TAG, or None."""
    for line in lines:
        for part in str(line).splitlines():
            i = part.find(RESULT_TAG)
            if i >= 0:
                try:
                    return json.loads(part[i + len(RESULT_TAG):])
                except ValueError:
                    pass
    return None


def run_in_editor(code, uproject="", ue_exe=None, wait=3.0, strict=False, unattended=True, log=None):
    """Run Python code in an open editor. Returns (ok, output lines). strict: only an editor with this .uproject
    open (else NoEditor). unattended=False lets Unreal show its dialogs (e.g. save changes)."""
    # rx.start() joins the UDP multicast group editors answer on; every editor with remote execution on shows up in
    # rx.remote_nodes with its project_root. We pick the one with this project, open a TCP command connection to it
    # and run the code as a file; everything it prints comes back in res["output"].
    mod = load_remote_execution(ue_exe)
    rx = mod.RemoteExecution()
    rx.start()
    try:
        t0 = time.time()
        while time.time() - t0 < wait and not rx.remote_nodes:
            time.sleep(0.1)
        time.sleep(0.3)
        nodes = list(rx.remote_nodes)
        if not nodes:
            raise NoEditor("No Unreal Editor answered. Open the project in Unreal with Python remote execution on "
                           "(GM's Screen > Settings > Project > Set up Unreal project).")
        node = None if (strict and uproject) else nodes[0]
        if uproject:
            want = norm(os.path.dirname(uproject))
            for n in nodes:
                if norm(n.get("project_root", "")) == want:
                    node = n
                    break
        if node is None:
            raise NoEditor("No Unreal Editor with this project open answered.")
        if log:
            log(f"Connected to Unreal ({node.get('project_name', '?')})")
        rx.open_command_connection(node["node_id"])
        res = rx.run_command(code, unattended=unattended, exec_mode=mod.MODE_EXEC_FILE)
        lines = [o.get("output", "") for o in res.get("output", [])]
        if not res.get("success") and res.get("result"):
            lines.append(str(res.get("result")))
        return bool(res.get("success")), lines
    finally:
        rx.stop()


def _script_file(uproject):
    """Where the command-line editor's script goes: the Unreal project's own Saved/GMScreen folder, named with plain
    characters, written with forward slashes. Never a Windows short (8.3) path or the user's Temp folder: Unreal's
    command line can't run a script given as e.g. C:\\Users\\NAME~1\\...\\GMS_UE~1.PY."""
    folder = os.path.join(os.path.dirname(os.path.abspath(uproject)), "Saved", "GMScreen")
    try:
        os.makedirs(folder, exist_ok=True)
    except OSError:
        folder = tempfile.gettempdir()
    return os.path.join(folder, f"gms_script_{os.getpid()}_{int(time.time() * 1000)}.py")


def offline_command(exe, uproject, script):
    """The command line for UnrealEditor-Cmd running one Python script with no window."""
    args = ["-run=pythonscript", "-unattended", "-nopause", "-nosplash", "-nosound", "-stdout", "-FullStdOutLogOutput"]
    if IS_WIN:      # the quotes must sit around the value only (-script="...")
        return " ".join([subprocess.list2cmdline([exe, uproject])] + args
                        + [f'-script="{script.replace(chr(92), "/")}"'])
    return [exe, uproject] + args + [f"-script={script}"]


LAST_OFFLINE_OUTPUT = []        # the last lines the command-line editor printed (shown when it gave no result)


def run_offline(code, uproject, ue_exe=None, log=print, cancelled=lambda: False):
    """Run code with the command-line editor (no window; a minute or more). Returns the result dict or None."""
    ue_exe = ue_exe or project.tool("ue_editor_exe")
    script = _script_file(uproject)
    with open(script, "w", encoding="utf-8") as f:
        f.write(code)
    exe = editor_cmd_exe(ue_exe)
    cmd = offline_command(exe, uproject, script)
    log(f"Running Unreal without a window ({os.path.basename(exe)}); this can take a minute…")
    res, tail = None, []
    try:
        p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                             errors="replace", cwd=os.path.dirname(uproject), creationflags=no_window_flags(),
                             stdin=subprocess.DEVNULL)
        for line in p.stdout:
            line = line.rstrip()
            r = parse_result([line])
            if r is not None:
                res = r
            tail = (tail + [line])[-15:]
            if cancelled():
                p.kill()
                return {"ok": False, "error": "Cancelled"}
        p.wait()
    finally:
        try:
            os.remove(script)
        except OSError:
            pass
    LAST_OFFLINE_OUTPUT[:] = tail
    if res is None:
        log("Unreal output:\n" + "\n".join(tail))
    return res


def _no_result():
    last = [ln for ln in LAST_OFFLINE_OUTPUT if ln.strip()][-3:]
    return {"ok": False, "error": "No result from Unreal" + (": " + " | ".join(last) if last else "")}


def run(code, uproject, ue_exe=None, log=print, offline=True, wait=2.0):
    """Run code in the editor that has the project open, else (offline=True) with the command-line editor.
    Returns the result dict ({"ok": False, "error"} when nothing answered)."""
    try:
        _ok, lines = run_in_editor(code, uproject, ue_exe=ue_exe, wait=wait, strict=True)
        res = parse_result(lines)
        if res is None:
            res = {"ok": False, "error": "No answer from Unreal: " + " | ".join(str(x) for x in lines[-5:])}
        return res
    except NoEditor:
        if not offline:
            raise
    if not uproject or not os.path.isfile(uproject):
        return {"ok": False, "error": "The Unreal project (.uproject) is not set (GM's Screen > Settings > Project)."}
    return run_offline(code, uproject, ue_exe, log) or _no_result()


def bridge_call(func, params, root="", wait=3.0, log=print, unattended=True):
    """Call gms_bridge.ops.<func>(params) inside the open editor (needs the GM's Screen Unreal bridge, installed
    per user in Documents/UnrealEngine/Python). Returns the function's result dict. unattended=False when the call
    may need Unreal's own dialogs (Save changes / Save As): in unattended mode Unreal answers them "no" itself,
    which makes switching away from an unsaved level fail."""
    code = ("import json\n"
            "try:\n    import gms_bridge.ops as _gms_ops\nexcept ImportError as _e:\n"
            f"    print({RESULT_TAG!r} + json.dumps({{'ok': False, 'error': 'The GM\\'s Screen Unreal bridge is not "
            "installed for this user (GM\\'s Screen > Settings > Integrations): ' + str(_e)}))\n"
            "else:\n"
            f"    _gms_ops.remote({func!r}, {json.dumps(json.dumps(params))})\n")
    uproject = ue_paths.uproject_for_root(root) if root else ""
    _ok, lines = run_in_editor(code, uproject, wait=wait, unattended=unattended)
    res = parse_result(lines)
    if res is None:
        res = {"ok": False, "error": "No answer from Unreal: " + " | ".join(str(x) for x in lines[-5:])}
    for m in res.get("log", []) or []:
        log(m)
    return res


# ---------------------------------------------------------------------------
# Importing assets (ue_import.py runs inside Unreal)
# ---------------------------------------------------------------------------
def import_code(params):
    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "ue_import.py"), "r", encoding="utf-8") as f:
        return f.read().replace("__PARAMS__", json.dumps(params))


def import_params(root, asset_dir, mesh="", textures=None, anims=None):
    """What ue_import.py needs to import into an asset's Unreal folder (reimports keep the same paths)."""
    data = model.entity_data(asset_dir)
    ue = data.get("ue") or {}
    textures = textures or {}
    return {"masked": sorted(s for s, maps in textures.items() if maps.get("BC") and image_has_alpha(maps["BC"])),
            "asset": model.entity_name(asset_dir, data), "engine_name": ue_paths.asset_engine_name(data),
            "mesh_type": data.get("mesh_type", "static"), "dest": ue_paths.asset_ue_dir(root, asset_dir, data),
            "master_material": ue_paths.master_material(root), "asset_tag": rel(asset_dir, root),
            "project": project.name(root), "skeleton": ue.get("skeleton", ""), "anim_dest": ue.get("anim_dir", ""),
            "anim_names": ue.get("anims", {}), "mesh": mesh or "", "textures": textures, "anims": anims or []}


def has_files(params):
    """True when import parameters hold something to import."""
    return any(params.get(k) for k in ("mesh", "textures", "anims", "images"))


def import_asset(root, asset_dir, params, offline=False, log=print):
    """Import into Unreal (open editor; with offline=True also without one). Records the import in asset.json.
    Returns the result dict."""
    if not has_files(params):
        return {"ok": False, "error": "Nothing to send: no mesh, textures, animations or images."}
    uproject = ue_paths.uproject_for_root(root)
    log(f"Sending {params['asset']} to Unreal ({params['dest']})")
    res = run(import_code(params), uproject, log=log, offline=offline)
    for m in res.get("log", []) or []:
        log(m)
    if res.get("ok"):
        try:
            model.record_export(asset_dir, "ue", {"path": params["dest"], "time": now_iso()})
        except OSError:
            pass
    return res


# ---------------------------------------------------------------------------
# Levels
# ---------------------------------------------------------------------------
# (id, label, template level or "" for a blank level, World Partition, what it holds): the choices of Unreal's
# File > New Level.
LEVEL_TEMPLATES = [
    ("basic", "Basic", "/Engine/Maps/Templates/Template_Default", False, "sun, sky, fog and a floor"),
    ("open_world", "Open World", "/Engine/Maps/Templates/OpenWorld", True, "World Partition with a landscape"),
    ("empty", "Empty Level", "", False, "nothing in it"),
    ("empty_open_world", "Empty Open World", "", True, "World Partition, nothing in it"),
]

LEVEL_CODE = r'''
import json
import unreal

P = json.loads(__PARAMS__)
res = {"ok": False, "level": P["level"], "created": False, "loaded": False}


def run():
    les = unreal.get_editor_subsystem(unreal.LevelEditorSubsystem)
    level = P["level"]
    exists = unreal.EditorAssetLibrary.does_asset_exist(level)
    if exists and P.get("load") and current_level() == level:
        res.update(loaded=True, note="already open")   # just focus the task's step sublevel in the open level
        if P.get("subs"):
            res["sublevels"] = ensure_sublevels(P["subs"])
            if P.get("current"):
                res["current"] = make_current(P["current"])
        res["ok"] = True
        return
    if P.get("save_first") and not save_changes_first():   # Cancel keeps the current level open
        res["error"] = "Cancelled in Unreal (unsaved changes)"
        return
    if not exists:
        if not P.get("template_id"):
            res["error"] = "The level does not exist: " + level
            return
        made = create_level(level, P.get("template", ""), bool(P.get("partitioned")), save_first=False)
        res.update({k: v for k, v in made.items() if k != "ok"})
        if not made.get("ok"):
            return
        res["loaded"] = True
    elif P.get("load"):
        if not les.load_level(level):
            res["error"] = "Unreal could not load " + level
            return
        res["loaded"] = True
    if P.get("subs"):                       # every step's sublevel, and the task's one is where new actors go
        if current_level() != level and not les.load_level(level):
            res["error"] = "Unreal could not load " + level
            return
        made = ensure_sublevels(P["subs"])
        res["sublevels"] = made
        if P.get("current"):
            res["current"] = make_current(P["current"])
    res["ok"] = True


try:
    run()
except Exception as e:
    res["error"] = str(e)
print("GMS_UE_RESULT " + json.dumps(res))
'''


def _ue_level_src():
    """ue_level.py's text, pasted ahead of LEVEL_CODE so an editor without the bridge has create_level()."""
    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "ue_level.py"), "r", encoding="utf-8") as f:
        return f.read()


def level_template(tid):
    for t in LEVEL_TEMPLATES:
        if t[0] == tid:
            return t
    return LEVEL_TEMPLATES[0]


def level_code(level, template_id=None, load=True, save_first=True, subs=None, current=""):
    t = level_template(template_id) if template_id else None
    params = {"level": level, "load": load, "save_first": save_first, "template_id": template_id or "",
              "template": t[2] if t else "", "partitioned": bool(t and t[3]), "subs": list(subs or []),
              "current": current}
    return _ue_level_src() + "\n" + LEVEL_CODE.replace("__PARAMS__", repr(json.dumps(params)))


def level_exists(uproject, level):
    return bool(uproject) and level.startswith("/Game/") and os.path.isfile(ue_paths.level_file(uproject, level))


def open_level(root, env_dir, template_id=None, log=print, cancelled=lambda: False, allow_second=False, task=""):
    """Open an environment's main level in Unreal with every step's sublevel (made when missing), the task's
    sublevel current; create the main level first from template_id when it doesn't exist.
    Returns {"ok", "level", "created", "via": "editor" | "launch", "error"?, "running"?}. "running": an editor is
    open but didn't answer; call again with allow_second=True to start another one."""
    ue_exe = project.tool("ue_editor_exe")
    uproject = ue_paths.uproject_for_root(root)
    if not uproject:
        return {"ok": False, "error": "Set the Unreal project in Settings > Project first."}
    level = ue_paths.env_level(root, env_dir)
    subs = list(ue_paths.env_sublevels(root, env_dir).values())
    cur = ue_paths.env_sublevel(root, env_dir, task) if task else ""
    exists = level_exists(uproject, level)
    if not exists and not template_id:
        return {"ok": False, "level": level, "missing": True, "error": f"{level} does not exist"}
    try:            # 1. the editor that already has the project open
        _ok, lines = run_in_editor(level_code(level, None if exists else template_id, subs=subs, current=cur),
                                   uproject, ue_exe, wait=2.0, strict=True, unattended=False)
        res = parse_result(lines) or {"ok": False, "error": "No answer from Unreal"}
        res.update(level=level, via="editor")
        return res
    except NoEditor:
        pass
    except Exception as e:  # noqa: BLE001  (remote_execution.py missing, socket errors): start the editor instead
        log(f"Remote execution: {e}")
    if not allow_second and editor_running():
        return {"ok": False, "level": level, "running": True,
                "error": "Unreal Editor is open, but GM's Screen can't reach it. Turn on Remote Execution in Project "
                         "Settings > Plugins > Python, or close Unreal and try again."}
    created = False
    if not exists:  # 2. create it without opening the editor
        res = run_offline(level_code(level, template_id, load=False, save_first=False, subs=subs), uproject, ue_exe,
                          log,
                          cancelled) or {"ok": False, "error": "Unreal's command-line tool gave no result. Is the "
                                                               "Python Editor Script Plugin on in the project?"}
        if not res.get("ok"):
            res.update(level=level, via="launch")
            return res
        created = bool(res.get("created"))
    log("Starting Unreal Editor…")
    launch_editor(uproject, level, ue_exe)
    return {"ok": True, "level": level, "created": created, "via": "launch"}


def editor_ready(uproject, ue_exe=None):
    """True when an editor with this project open answers, has the GM's Screen bridge loaded and has finished
    starting up (its level loaded, the asset registry done scanning)."""
    try:
        _ok, lines = run_in_editor(READY_CODE, uproject, ue_exe, wait=3.0, strict=True)
    except Exception:
        return False
    return any("GMS_READY" in str(x) for x in lines)


READY_CODE = """import unreal
import gms_bridge.ops
try:
    _w = unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem).get_editor_world()
    _busy = unreal.AssetRegistryHelpers.get_asset_registry().is_loading_assets()
except Exception:
    _w, _busy = True, False
print('GMS_READY' if _w is not None and not _busy else 'GMS_STARTING')
"""


def start_editor(root, env_dir=""):
    """Start Unreal on the project, on the environment's main level when it exists. Returns "" or an error."""
    uproject = ue_paths.uproject_for_root(root)
    if not uproject:
        return "Set the Unreal project in GM's Screen > Settings > Project first."
    level = ue_paths.env_level(root, env_dir) if env_dir else ""
    if level and not level_exists(uproject, level):
        level = ""
    try:
        launch_editor(uproject, level)
    except Exception as e:  # noqa: BLE001
        return str(e)
    return ""


def launch_editor(uproject, level="", ue_exe=None):
    exe = app_binary(ue_exe or project.tool("ue_editor_exe"))
    if not exe or not os.path.isfile(exe):
        raise RuntimeError("Unreal Editor not found. Set its path in GM's Screen > Settings > Applications.")
    args = [exe, uproject] + ([level] if level else [])
    subprocess.Popen(args, cwd=os.path.dirname(uproject), **detached_kwargs())
