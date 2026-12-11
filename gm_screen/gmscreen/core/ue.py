"""Unreal Engine 5: push exports through the editor's Python remote execution, and open an environment's level.

Push needs, in the UE project: Python Editor Script Plugin enabled, and
Project Settings > Plugins > Python > Enable Remote Execution = on. The editor must be open.
Uses Epic's own client (remote_execution.py) from the engine install.

Environment levels (Set Dressing, Lighting, Polish): /Game/<Project>/Maps/<Env> unless environment.json names
another level ("ue_level"). Opening one loads it in the editor that already has the project open (remote
execution), else starts the editor with the level. A missing level is first created from a template, in the open
editor or with the editor's command-line tool (UnrealEditor-Cmd -run=pythonscript).
"""
import glob
import importlib.util
import json
import os
import subprocess
import tempfile
import time

from . import pipeline_core as pc
from . import roundtrip as rt
from .util import IS_MAC, IS_WIN, app_binary, no_window_flags, process_running

SCRIPTS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts")


def engine_dir(ue_exe):
    p = os.path.normpath(ue_exe)
    if p.endswith(".app"):
        p = os.path.join(p, "Contents", "MacOS", "x")
    # .../Engine/Binaries/<Platform>/UnrealEditor(.exe)
    for _ in range(6):
        p = os.path.dirname(p)
        if os.path.basename(p) == "Engine":
            return p
    return ""


def load_remote_execution(ue_exe):
    eng = engine_dir(ue_exe) if ue_exe else ""
    hits = []
    if eng:
        hits = glob.glob(os.path.join(eng, "Plugins", "Experimental", "PythonScriptPlugin", "Content",
                                      "Python", "remote_execution.py"))
        if not hits:
            hits = glob.glob(os.path.join(eng, "Plugins", "**", "PythonScriptPlugin", "Content", "Python",
                                          "remote_execution.py"), recursive=True)
    if not hits:
        raise RuntimeError("remote_execution.py not found. Set the Unreal Editor path in Settings.")
    spec = importlib.util.spec_from_file_location("ue_remote_execution", hits[0])
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class NoEditor(RuntimeError):
    """No running Unreal Editor answered (or none with this project)."""


def content_root(project):
    return (project.config.get("ue", {}).get("content_root") or "/Game/" + project.name.replace(" ", "")).rstrip("/")


def ue_dest(project, entity):
    """Content path, per the UE style guide: assets grouped by asset under /Game/<Project>/ (an asset adopted from
    Unreal keeps its original folder)."""
    return rt.asset_ue_dir(project.root, entity.dir, entity.data)


def build_params(project, entity, what=("mesh", "textures", "anims")):
    return rt.build_push_params(project.root, entity.dir, what)


def find_nodes(rx_mod, wait=2.0):
    rx = rx_mod.RemoteExecution()
    rx.start()
    t0 = time.time()
    while time.time() - t0 < wait and not rx.remote_nodes:
        time.sleep(0.1)
    time.sleep(0.3)
    return rx, list(rx.remote_nodes)


def run_in_ue(ue_exe, code, uproject="", log=print, timeout_wait=3.0, strict=False, unattended=True):
    """Send Python code to a running editor. Returns (ok, output_lines). strict: only an editor that has this
    .uproject open (else NoEditor). unattended=False lets Unreal show its dialogs (e.g. save changes)."""
    mod = load_remote_execution(ue_exe)
    rx, nodes = find_nodes(mod, timeout_wait)
    try:
        if not nodes:
            raise NoEditor("No Unreal Editor found. Open the project, and enable Python Remote "
                           "Execution in Project Settings > Plugins > Python.")
        node = None if strict else nodes[0]
        if uproject:
            want = os.path.normcase(os.path.normpath(os.path.dirname(uproject)))
            for n in nodes:
                if os.path.normcase(os.path.normpath(n.get("project_root", ""))) == want:
                    node = n
                    break
        if node is None:
            raise NoEditor("No Unreal Editor with this project open answered.")
        log(f"Connected to {node.get('project_name', '?')} ({node.get('engine_version', '?')})")
        rx.open_command_connection(node["node_id"])
        res = rx.run_command(code, unattended=unattended, exec_mode=mod.MODE_EXEC_FILE)
        lines = [o.get("output", "") for o in res.get("output", [])]
        return bool(res.get("success")), lines
    finally:
        rx.stop()


def push_entity(project, entity, settings, log=print, what=("mesh", "textures", "anims")):
    params = build_params(project, entity, what)
    if not params.get("mesh") and not params.get("textures") and not params.get("anims"):
        raise RuntimeError("Nothing to push: no mesh export, textures or animations found.")
    with open(os.path.join(SCRIPTS, "ue_import.py"), "r", encoding="utf-8") as f:
        code = f.read().replace("__PARAMS__", json.dumps(params))
    log(f"Pushing to {params['dest']}")
    uproject = settings.project(project.root).get("uproject", "")
    ok, lines = run_in_ue(settings["ue_editor_exe"], code, uproject, log)
    result = None
    for line in lines:
        for part in line.splitlines():
            if part.startswith("GMS_UE_RESULT "):
                result = json.loads(part[len("GMS_UE_RESULT "):])
    if result is None:
        result = {"ok": False, "log": lines, "error": "No result from Unreal"}
    for m in result.get("log", []):
        log(m)
    if result.get("ok"):
        pc.record_export(entity.dir, "ue", {"path": params["dest"], "time": pc.now_iso()})
        project.log("ue_push", entity.key, text=params["dest"])
    return result


# ---------------------------------------------------------------------------
# Environment levels
# ---------------------------------------------------------------------------
# (id, label, template level or "" for a blank level, World Partition, what it holds). The templates are the ones
# Unreal's File > New Level offers (BaseEngine.ini TemplateMapInfos).
LEVEL_TEMPLATES = [
    ("basic", "Basic", "/Engine/Maps/Templates/Template_Default", False, "sun, sky, fog and a floor"),
    ("open_world", "Open World", "/Engine/Maps/Templates/OpenWorld", True, "World Partition with a landscape"),
    ("empty", "Empty Level", "", False, "nothing in it"),
    ("empty_open_world", "Empty Open World", "", True, "World Partition, nothing in it"),
]
RESULT_TAG = "GMS_UE_RESULT "


def level_template(tid):
    for t in LEVEL_TEMPLATES:
        if t[0] == tid:
            return t
    return LEVEL_TEMPLATES[0]


def env_level_path(project, env):
    """The environment's level: environment.json "ue_level", else <content root>/Maps/<Env>. The UE style guide
    puts every map in /Game/<Project>/Maps and gives maps no prefix."""
    lvl = (env.data.get("ue_level") or "").strip().rstrip("/")
    return lvl or f"{content_root(project)}/Maps/{env.name}"


def level_file(uproject, level):
    """/Game/A/B -> <project folder>/Content/A/B.umap. None when it is not under /Game (plugin content)."""
    if not uproject or not level.startswith("/Game/"):
        return None
    parts = [p for p in level[len("/Game/"):].split("/") if p]
    if not parts:
        return None
    return os.path.join(os.path.dirname(uproject), "Content", *parts) + ".umap"


def level_from_file(uproject, path):
    """A .umap under <project>/Content -> /Game/... package path, else None."""
    content = os.path.normcase(os.path.normpath(os.path.join(os.path.dirname(uproject), "Content")))
    p = os.path.normpath(path)
    if not os.path.normcase(p).startswith(content + os.sep) or not p.lower().endswith(".umap"):
        return None
    rel_path = os.path.relpath(p, os.path.join(os.path.dirname(uproject), "Content"))[:-5]
    return "/Game/" + rel_path.replace(os.sep, "/")


LEVEL_CODE = r'''
import json
import unreal

P = json.loads(__PARAMS__)
res = {"ok": False, "level": P["level"], "created": False, "loaded": False}


def done():
    print("GMS_UE_RESULT " + json.dumps(res))


def current_level():
    try:
        world = unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem).get_editor_world()
        return world.get_outermost().get_name() if world else ""
    except Exception:
        return ""


def run():
    les = unreal.get_editor_subsystem(unreal.LevelEditorSubsystem)
    level = P["level"]
    exists = unreal.EditorAssetLibrary.does_asset_exist(level)
    if exists and P.get("load") and current_level() == level:
        res.update(ok=True, loaded=True, note="already open")
        return
    if P.get("save_first") and (unreal.EditorLoadingAndSavingUtils.get_dirty_map_packages()
                                or unreal.EditorLoadingAndSavingUtils.get_dirty_content_packages()):
        # Unreal's own Save Content dialog; Cancel keeps the current level open
        if not unreal.EditorLoadingAndSavingUtils.save_dirty_packages_with_dialog(True, True):
            res["error"] = "Cancelled in Unreal (unsaved changes)"
            return
    if not exists:
        if not P.get("template_id"):
            res["error"] = "The level does not exist: " + level
            return
        if P.get("template"):
            ok = les.new_level_from_template(level, P["template"])
        else:
            ok = les.new_level(level, bool(P.get("partitioned")))
        if not ok:
            res["error"] = "Unreal could not create " + level
            return
        les.save_current_level()
        res.update(created=True, loaded=True)
    elif P.get("load"):
        if not les.load_level(level):
            res["error"] = "Unreal could not load " + level
            return
        res["loaded"] = True
    res["ok"] = True


try:
    run()
except Exception as e:  # reported to GM's Screen
    res["error"] = str(e)
done()
'''


def level_code(level, template_id=None, load=True, save_first=True):
    t = level_template(template_id) if template_id else None
    params = {"level": level, "load": load, "save_first": save_first, "template_id": template_id or "",
              "template": t[2] if t else "", "partitioned": bool(t and t[3])}
    return LEVEL_CODE.replace("__PARAMS__", repr(json.dumps(params)))


def parse_result(lines):
    for line in lines:
        for part in str(line).splitlines():
            i = part.find(RESULT_TAG)
            if i >= 0:
                try:
                    return json.loads(part[i + len(RESULT_TAG):])
                except ValueError:
                    pass
    return None


def editor_cmd_exe(ue_exe):
    """UnrealEditor-Cmd(.exe) next to UnrealEditor(.exe): the console build used for commandlets. On macOS
    UnrealEditor.app -> Engine/Binaries/Mac/UnrealEditor-Cmd when the engine has it, else the editor program."""
    exe = app_binary(ue_exe)
    if IS_MAC and ue_exe.rstrip("/").lower().endswith(".app"):
        cmd = os.path.join(os.path.dirname(ue_exe.rstrip("/")), "UnrealEditor-Cmd")
        return cmd if os.path.isfile(cmd) else exe
    d, base = os.path.split(exe)
    root, ext = os.path.splitext(base)
    cmd = os.path.join(d, root + "-Cmd" + ext)
    return cmd if os.path.isfile(cmd) else exe


def editor_running():
    """True when an Unreal Editor runs on this computer (Windows, macOS). Unknown elsewhere: False."""
    return process_running("UnrealEditor.exe")


def _short_path(path):
    """Windows 8.3 path (no spaces) when the drive has them, else the path."""
    if not IS_WIN:
        return path
    try:
        import ctypes
        buf = ctypes.create_unicode_buffer(1024)
        n = ctypes.windll.kernel32.GetShortPathNameW(path, buf, 1024)
        return buf.value if 0 < n < 1024 else path
    except Exception:  # noqa: BLE001
        return path


def create_level_offline(ue_exe, uproject, level, template_id, log=print, cancelled=lambda: False):
    """Create the level with the editor's command-line tool (no editor window): UnrealEditor-Cmd <uproject>
    -run=pythonscript. Needs the Python Editor Script Plugin in the project. Returns the result dict."""
    fd, script = tempfile.mkstemp(prefix="gms_ue_level_", suffix=".py")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(level_code(level, template_id, load=False, save_first=False))
    exe = editor_cmd_exe(ue_exe)
    args = ["-run=pythonscript", "-unattended", "-nopause", "-nosplash", "-nosound", "-stdout",
            "-FullStdOutLogOutput"]
    if IS_WIN:   # the quotes must sit around the value only (-script="...")
        cmd = " ".join([subprocess.list2cmdline([exe, uproject])] + args + [f'-script="{_short_path(script)}"'])
    else:
        cmd = [exe, uproject] + args + [f"-script={script}"]
    log(f"Creating {level} ({level_template(template_id)[1]}) with {os.path.basename(exe)}…")
    res = None
    tail = []
    try:
        p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                             errors="replace", cwd=os.path.dirname(uproject), creationflags=no_window_flags(), stdin=subprocess.DEVNULL)
        for line in p.stdout:
            line = line.rstrip()
            r = parse_result([line])
            if r is not None:
                res = r
            elif line and ("Error" in line or "LogPython" in line):
                log(line)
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
    if res is None:
        for t in tail:
            log(t)
        res = {"ok": False, "error": "Unreal's command-line tool gave no result. Is the Python Editor Script "
                                     "Plugin enabled in the project?"}
    return res


def open_level(project, env, settings, template_id=None, log=print, cancelled=lambda: False, launch_fn=None,
               allow_second=False):
    """Open the environment's level in Unreal (worker thread). Creates it first from template_id when it does not
    exist. Returns {"ok", "level", "created", "via": "editor" | "launch", "error"?, "note"?, "running"?}.
    "running": an editor is open but did not answer; call again with allow_second=True to start another one."""
    ue_exe = settings["ue_editor_exe"]
    uproject = settings.project(project.root).get("uproject", "")
    level = env_level_path(project, env)
    umap = level_file(uproject, level)
    exists = bool(umap) and os.path.isfile(umap)
    if not exists and not template_id:
        return {"ok": False, "level": level, "error": f"{level} does not exist"}
    log(f"Level: {level}" + ("" if exists else " (new)"))
    try:   # 1. an editor that already has the project open
        log("Looking for an open Unreal Editor with this project…")
        ok, lines = run_in_ue(ue_exe, level_code(level, None if exists else template_id), uproject, log,
                              timeout_wait=2.0, strict=True, unattended=False)
        res = parse_result(lines) or {"ok": False, "error": "No result from Unreal"}
        res.update(level=level, via="editor")
        if res.get("note"):
            log(res["note"])
        return res
    except NoEditor:
        pass
    except Exception as e:  # noqa: BLE001  (remote_execution.py missing, socket errors): start the editor instead
        log(f"Remote execution: {e}")
    if not allow_second and editor_running():
        return {"ok": False, "level": level, "running": True,
                "error": "Unreal Editor is open, but GM's Screen cannot reach it. Turn on Remote Execution in "
                         "Project Settings > Plugins > Python (and the Python Editor Script Plugin), or close "
                         "Unreal and try again."}
    created = False
    if not exists:   # 2. create it without opening the editor
        res = create_level_offline(ue_exe, uproject, level, template_id, log, cancelled)
        if not res.get("ok"):
            res.update(level=level, via="launch")
            return res
        created = bool(res.get("created"))
        exists = os.path.isfile(umap) if umap else True
    log("Starting Unreal Editor…")
    from . import launch as launch_mod
    (launch_fn or launch_mod.launch)(ue_exe, uproject, level)
    return {"ok": True, "level": level, "created": created, "via": "launch"}
