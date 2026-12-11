"""Round trip between Blender, Unreal Engine 5 and Substance 3D Painter: shared helpers.

Pure Python (no bpy, no unreal, no Qt). Owned by GM's Screen; copied next to the Blender add-on, the Unreal
bridge and the Painter plugin together with pipeline_core.py, levelsync.py and ue_import.py. Keep copies identical.

Links between the apps:
- Anything -> Unreal: Epic's Python remote execution (remote_execution.py from the engine install; the UE project
  needs the Python Editor Script Plugin and Project Settings > Plugins > Python > Enable Remote Execution).
- Anything -> Blender: a localhost TCP port opened by the Game Art Setup add-on (one JSON line per command,
  with a per-user token). If no Blender answers, Blender is started with the file and the command in
  GMS_BLENDER_JOB.
- Anything -> Painter: Painter's remote scripting (HTTP, port 60041), else Painter is started with
  PIPELINE_PAINTER_JOB, as Send to Painter does.

Per-user settings (tool paths) come from GM's Screen: %APPDATA%\\GMScreen\\settings.json. Project-wide
round-trip preferences are in <project>/.gmscreen/project.json ("roundtrip"), checked in with the project.
The Unreal project points at the pipeline project with <UE project>/GMScreen.json (also checked in).
"""
import base64
import glob
import importlib.util
import json
import os
import re
import secrets
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request

try:
    from . import pipeline_core as pc
except ImportError:  # loaded as a top-level module (Unreal bridge, Painter)
    import pipeline_core as pc

RT_VERSION = 1
IS_WIN = sys.platform.startswith("win")
IS_MAC = sys.platform == "darwin"

BLENDER_PORT = 60055
PAINTER_REMOTE_URL = "http://localhost:60041/run.json"
RESULT_TAG = "GMS_UE_RESULT "
UE_LINK_FILE = "GMScreen.json"
GMS_DIR = ".gmscreen"
GMS_PROJECT = "project.json"
BLENDER_JOB_ENV = "GMS_BLENDER_JOB"
PAINTER_JOB_ENV = "PIPELINE_PAINTER_JOB"
ASSET_TAG = "gms.asset"            # Unreal metadata tag: asset folder, relative to the project root
ROOT_TAG = "gms.root"              # Unreal metadata tag: project name (sanity check)
IMPORTED_TAG = "gms.imported"      # Unreal metadata tag: time of the last pipeline import (epoch seconds)
LIBRARY_DIR = ".pipeline"           # default Blender asset library folder; see library_dir() (folder layout)
LIBRARY_FILE = "BlenderAssetLibrary.blend"


def library_file(root):
    """The project's generated Blender asset library (.blend), from its folder layout."""
    return pc.asset_library_file(root)


def library_dir(root):
    return os.path.dirname(library_file(root))
OLD_LIBRARY_DIR = "AssetLibrary"    # layout 1: <root>/AssetLibrary/<Project>_Library.blend

PREF_DEFAULTS = {
    "push_on_save": False,          # Blender: push the asset to Unreal on every save
    "auto_push_textures": True,     # Painter: push textures to Unreal after the export on save
    "sync_deletes": False,          # level sync: deletes are ticked in the review list
    "library_engine_content": False,  # asset library: also list /Engine content
}


def app_data_dir():
    if IS_WIN:
        base = os.environ.get("APPDATA") or os.path.expanduser("~")
    elif IS_MAC:
        base = os.path.expanduser("~/Library/Application Support")
    else:
        base = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    return os.path.join(base, "GMScreen")


def read_json(path, default=None):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def write_json(path, data):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
        f.write("\n")
    os.replace(tmp, path)


def norm(p):
    return os.path.normcase(os.path.normpath(os.path.abspath(p))) if p else ""


def settings():
    return read_json(os.path.join(app_data_dir(), "settings.json"), {}) or {}


def tool(key):
    """Path of a tool from GM's Screen settings: blender_exe, painter_exe, designer_exe, ue_editor_exe."""
    return settings().get(key, "") or ""


def token():
    """Per-user secret shared by the apps of this user (Blender only accepts commands carrying it)."""
    path = os.path.join(app_data_dir(), "roundtrip_token")
    for _ in range(3):
        try:
            with open(path, "r", encoding="ascii") as f:
                t = f.read().strip()
            if len(t) >= 16:
                return t
            time.sleep(0.05)          # being written by another process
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


def no_window_flags():
    if IS_WIN:
        return subprocess.CREATE_NO_WINDOW
    return 0


# ---------------------------------------------------------------------------
# "Show in GM's Screen" (from Unreal or Blender): hand a path to the running GM's Screen, or start it
# ---------------------------------------------------------------------------
SHOW_REQUEST = "show_request.json"
APP_ALIVE = "app_alive.json"          # the running GM's Screen rewrites it every few seconds


def gmscreen_alive(max_age=15.0):
    data = read_json(os.path.join(app_data_dir(), APP_ALIVE), {}) or {}
    return time.time() - float(data.get("time", 0)) < max_age


def show_in_gmscreen(path):
    """Select the asset / environment / effect holding path in GM's Screen. Returns a short status text."""
    write_json(os.path.join(app_data_dir(), SHOW_REQUEST), {"path": path, "time": time.time()})
    if gmscreen_alive():
        return "shown in GM's Screen"
    cmd = (read_json(os.path.join(app_data_dir(), APP_ALIVE), {}) or {}).get("command") or []
    if not cmd:
        raise RuntimeError("GM's Screen has not been started on this PC yet. Start it once, then try again.")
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


def detached_kwargs():
    if IS_WIN:
        return {"creationflags": subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP,
                "close_fds": True}
    return {"start_new_session": True, "close_fds": True}


# ---------------------------------------------------------------------------
# Project
# ---------------------------------------------------------------------------
def project_config(root):
    return read_json(os.path.join(root, GMS_DIR, GMS_PROJECT), {}) or {}


def project_name(root):
    return project_config(root).get("name") or pc.project_name(root)


def content_root(root):
    cfg = project_config(root)
    cr = cfg.get("ue", {}).get("content_root")
    if not cr:
        cr = "/Game/" + project_name(root).replace(" ", "")
    return cr.rstrip("/")


def master_material(root):
    return project_config(root).get("ue", {}).get("master_material") or content_root(root) + \
        "/Materials/M_Master_Standard"


def prefs(root):
    p = dict(PREF_DEFAULTS)
    p.update(project_config(root).get("roundtrip", {}) or {})
    return p


def set_pref(root, key, value):
    path = os.path.join(root, GMS_DIR, GMS_PROJECT)
    cfg = read_json(path, {}) or {}
    cfg.setdefault("roundtrip", {})[key] = value
    write_json(path, cfg)


def uproject_for_root(root):
    s = settings()
    for r, d in (s.get("projects") or {}).items():
        if norm(r) == norm(root) and d.get("uproject"):
            return d["uproject"]
    rel_path = project_config(root).get("ue", {}).get("uproject_rel", "")
    if rel_path:
        p = os.path.normpath(os.path.join(root, rel_path))
        if os.path.isfile(p):
            return p
    return ""


def root_for_uproject(uproject):
    """Pipeline project root for an Unreal project: <UE project>/GMScreen.json, else GM's Screen settings."""
    ue_dir = os.path.dirname(uproject) if uproject.lower().endswith(".uproject") else uproject
    link = read_json(os.path.join(ue_dir, UE_LINK_FILE), {}) or {}
    r = link.get("pipeline_root", "")
    if r:
        r = r if os.path.isabs(r) else os.path.normpath(os.path.join(ue_dir, r))
        if os.path.isdir(r):
            return r
    for root, d in (settings().get("projects") or {}).items():
        up = d.get("uproject", "")
        if up and norm(os.path.dirname(up)) == norm(ue_dir) and os.path.isdir(root):
            return root
    return ""


def write_ue_link(uproject, root):
    """Point the Unreal project at the pipeline project (relative when possible, so it works for everyone)."""
    ue_dir = os.path.dirname(uproject)
    try:
        r = os.path.relpath(root, ue_dir)
    except ValueError:  # other drive
        r = root
    data = read_json(os.path.join(ue_dir, UE_LINK_FILE), {}) or {}
    data.update({"pipeline_root": r.replace("\\", "/"), "project": project_name(root), "version": RT_VERSION})
    write_json(os.path.join(ue_dir, UE_LINK_FILE), data)
    # Also record it in the pipeline project, for other users' GM's Screen.
    path = os.path.join(root, GMS_DIR, GMS_PROJECT)
    cfg = read_json(path, {}) or {}
    try:
        cfg.setdefault("ue", {})["uproject_rel"] = os.path.relpath(uproject, root).replace("\\", "/")
    except ValueError:
        cfg.setdefault("ue", {})["uproject_rel"] = uproject
    write_json(path, cfg)


def setup_ue_project(uproject, root, log=print):
    """Enable what the round trip needs in the Unreal project: the Python Editor Script Plugin, Editor
    Scripting Utilities, and Python remote execution; write GMScreen.json. Returns the list of changed files."""
    changed = []
    data = read_json(uproject)
    if data is None:
        raise RuntimeError(f"Cannot read {uproject}")
    plugins = data.setdefault("Plugins", [])
    for name in ("PythonScriptPlugin", "EditorScriptingUtilities"):
        hit = next((p for p in plugins if p.get("Name") == name), None)
        if hit is None:
            plugins.append({"Name": name, "Enabled": True})
        elif not hit.get("Enabled"):
            hit["Enabled"] = True
        else:
            continue
        log(f"Enabled plugin {name}")
        if uproject not in changed:
            changed.append(uproject)
    if uproject in changed:
        with open(uproject, "w", encoding="utf-8", newline="\r\n" if IS_WIN else "\n") as f:
            json.dump(data, f, indent="\t")
            f.write("\n")
    ini = os.path.join(os.path.dirname(uproject), "Config", "DefaultEngine.ini")
    if ini_set(ini, "/Script/PythonScriptPlugin.PythonScriptPluginSettings", "bRemoteExecution", "True"):
        log("Enabled Python remote execution in Config/DefaultEngine.ini")
        changed.append(ini)
    write_ue_link(uproject, root)
    changed.append(os.path.join(os.path.dirname(uproject), UE_LINK_FILE))
    return changed


def ini_set(path, section, key, value):
    """Set key=value in an Unreal .ini section, keeping everything else. Returns True if the file changed."""
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            lines = f.read().splitlines()
    except OSError:
        lines = []
    head = f"[{section}]"
    out, in_sec, found, done = [], False, False, False
    for line in lines:
        s = line.strip()
        if s.startswith("[") and s.endswith("]"):
            if in_sec and not done:
                out.append(f"{key}={value}")
                done = True
            in_sec = s == head
            found = found or in_sec
            out.append(line)
            continue
        if in_sec and s.split("=", 1)[0].strip() == key:
            if s == f"{key}={value}":
                return False
            out.append(f"{key}={value}")
            done = True
            continue
        out.append(line)
    if in_sec and not done:
        out.append(f"{key}={value}")
        done = True
    if not found:
        if out and out[-1].strip():
            out.append("")
        out += [head, f"{key}={value}"]
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\r\n" if IS_WIN else "\n") as f:
        f.write("\n".join(out) + "\n")
    return True


# ---------------------------------------------------------------------------
# Assets <-> Unreal paths
# ---------------------------------------------------------------------------
def asset_data(asset_dir):
    return read_json(os.path.join(asset_dir, pc.ASSET_JSON), {}) or {}


def asset_rel(root, asset_dir):
    return os.path.relpath(asset_dir, root).replace("\\", "/")


def asset_ue_dir(root, asset_dir, data=None):
    data = data if data is not None else asset_data(asset_dir)
    ue = data.get("ue") or {}
    if ue.get("dir"):
        return ue["dir"].rstrip("/")
    if ue.get("mesh"):
        return ue["mesh"].rsplit("/", 1)[0]
    cr = content_root(root)
    name = data.get("name") or os.path.basename(asset_dir)
    if data.get("environment"):
        return f"{cr}/Environments/{data['environment']}/{name}"
    return f"{cr}/{data.get('category', 'Prop')}/{name}"


def asset_engine_name(data):
    ue = data.get("ue") or {}
    if ue.get("mesh"):
        return ue["mesh"].rsplit("/", 1)[-1]
    return data.get("engine_name") or pc.engine_asset_name(data.get("name", ""), data.get("mesh_type", "static"))


def asset_ue_mesh(root, asset_dir, data=None):
    data = data if data is not None else asset_data(asset_dir)
    return asset_ue_dir(root, asset_dir, data) + "/" + asset_engine_name(data)


def iter_assets(root):
    """Every asset folder (Library and environment-unique) of a project."""
    bases = [os.path.join(root, pc.LIBRARY_DIR), os.path.join(root, pc.OLD_LIBRARY_DIR)]
    env_base = os.path.join(root, pc.ENV_DIR)
    if os.path.isdir(env_base):
        for env in sorted(os.listdir(env_base)):
            bases += [os.path.join(env_base, env, pc.ENV_UNIQUE_DIR), os.path.join(env_base, env, pc.OLD_ENV_UNIQUE_DIR)]
    for base in bases:
        if not os.path.isdir(base):
            continue
        for dirpath, dirnames, filenames in os.walk(base):
            if pc.ASSET_JSON in filenames:
                yield dirpath
                dirnames[:] = []
            else:
                dirnames[:] = [d for d in dirnames if not d.startswith(".")]


def upgraded_rel_paths(rel):
    """A project-relative path as written by layout 1 (Library/..., <Env>/Unique/...) and its layout 2 form.
    Unreal metadata tags written before the upgrade keep working."""
    rel = rel.replace("\\", "/")
    out = [rel]
    parts = rel.split("/")
    if parts and parts[0] == pc.OLD_LIBRARY_DIR:
        out.append("/".join([pc.LIBRARY_DIR] + parts[1:]))
    if len(parts) > 2 and parts[0] == pc.ENV_DIR and parts[2] == pc.OLD_ENV_UNIQUE_DIR:
        out.append("/".join(parts[:2] + [pc.ENV_UNIQUE_DIR] + parts[3:]))
    # folders renamed later in Settings > Folder Layout
    for prev in reversed(pc._layout_state.get("previous") or []):
        q = list(parts)
        if q and q[0] == prev.get("assets"):
            q[0] = pc.LIBRARY_DIR
        elif q and q[0] == prev.get("environments"):
            q[0] = pc.ENV_DIR
            if len(q) > 2 and q[2] == prev.get("env_assets"):
                q[2] = pc.ENV_UNIQUE_DIR
        t = "/".join(q)
        if t not in out:
            out.append(t)
    return out


def asset_for_ue_path(root, ue_path, tag=""):
    """Asset folder for an Unreal asset path (mesh, material instance, texture, anim), or ""."""
    if tag:
        for t in upgraded_rel_paths(tag):
            d = os.path.normpath(os.path.join(root, t))
            if os.path.isfile(os.path.join(d, pc.ASSET_JSON)):
                return d
    pkg = ue_path.split(".")[0]
    folder = pkg.rsplit("/", 1)[0]
    for d in iter_assets(root):
        ue_dir = asset_ue_dir(root, d)
        if folder == ue_dir or folder.startswith(ue_dir + "/"):
            return d
    return ""


def env_for_level(root, level_path):
    """Environment folder whose Unreal level is level_path, or ""."""
    lp = level_path.split(".")[0]
    base = os.path.join(root, pc.ENV_DIR)
    if not os.path.isdir(base):
        return ""
    for env in sorted(os.listdir(base)):
        d = os.path.join(base, env)
        data = read_json(os.path.join(d, pc.ENV_JSON))
        if not data:
            continue
        lvl = data.get("ue_level") or f"{content_root(root)}/Maps/{env}"
        if lvl.split(".")[0] == lp:
            return d
    return ""


def env_level(root, env_dir):
    data = read_json(os.path.join(env_dir, pc.ENV_JSON), {}) or {}
    return data.get("ue_level") or f"{content_root(root)}/Maps/{os.path.basename(env_dir)}"


def env_layout_file(env_dir):
    """The Blender file that mirrors the level: the Layout file, else the Blockout file."""
    name = os.path.basename(env_dir)
    for task in ("LAYOUT", "BLOCKOUT"):
        f = pc.latest_task_file(env_dir, name, task)
        if f:
            return f
    return ""


def latest_task_file(asset_dir, task):
    data = asset_data(asset_dir)
    return pc.latest_task_file(asset_dir, data.get("name") or os.path.basename(asset_dir), task) or ""


def build_push_params(root, asset_dir, what=("mesh", "textures", "anims"), anim_files=None):
    data = asset_data(asset_dir)
    ex = data.get("exports", {})
    name = data.get("name") or os.path.basename(asset_dir)
    p = {"asset": name, "engine_name": asset_engine_name(data), "mesh_type": data.get("mesh_type", "static"),
         "dest": asset_ue_dir(root, asset_dir, data), "master_material": master_material(root),
         "asset_tag": asset_rel(root, asset_dir), "project": project_name(root),
         "skeleton": (data.get("ue") or {}).get("skeleton", ""), "anim_dest": (data.get("ue") or {}).get("anim_dir", ""),
         "anim_names": (data.get("ue") or {}).get("anims", {})}
    if "mesh" in what and ex.get("mesh", {}).get("file"):
        f = os.path.join(asset_dir, ex["mesh"]["file"])
        if os.path.isfile(f):
            p["mesh"] = f
    if "anims" in what:
        files = anim_files if anim_files is not None else ex.get("anims", {}).get("files", [])
        p["anims"] = [os.path.join(asset_dir, f) for f in files if os.path.isfile(os.path.join(asset_dir, f))]
    if "textures" in what:
        p["textures"] = pc.texture_sets(asset_dir)
    return p


# ---------------------------------------------------------------------------
# Unreal remote execution
# ---------------------------------------------------------------------------
class NoEditor(RuntimeError):
    """No running Unreal Editor answered (or none with this project)."""


def engine_dir(ue_exe):
    p = os.path.normpath(ue_exe)
    if p.endswith(".app"):
        p = os.path.join(p, "Contents", "MacOS", "x")
    for _ in range(6):
        p = os.path.dirname(p)
        if os.path.basename(p) == "Engine":
            return p
    return ""


_rx_cache = {}


def load_remote_execution(ue_exe=None):
    ue_exe = ue_exe or tool("ue_editor_exe")
    if ue_exe in _rx_cache:
        return _rx_cache[ue_exe]
    eng = engine_dir(ue_exe) if ue_exe else ""
    hits = []
    if eng:
        hits = glob.glob(os.path.join(eng, "Plugins", "Experimental", "PythonScriptPlugin", "Content", "Python",
                                      "remote_execution.py"))
        if not hits:
            hits = glob.glob(os.path.join(eng, "Plugins", "**", "PythonScriptPlugin", "Content", "Python",
                                          "remote_execution.py"), recursive=True)
    if not hits:
        raise NoEditor("Unreal's remote_execution.py was not found. Set the Unreal Editor path in "
                       "GM's Screen > Settings > Applications.")
    spec = importlib.util.spec_from_file_location("ue_remote_execution", hits[0])
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    _rx_cache[ue_exe] = mod
    return mod


def run_in_ue(code, uproject="", ue_exe=None, wait=3.0, unattended=True, log=print, strict=False):
    """Send Python code to a running editor. Returns (ok, output lines)."""
    # Unreal's own client (remote_execution.py from the engine folder): rx.start() joins the UDP multicast group the
    # editors answer on; each running editor with remote execution on shows up in rx.remote_nodes with its
    # project_root. We pick the editor that has this project open, open a TCP command connection to it, and run the
    # code as a file; everything it prints comes back in res["output"].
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
            raise NoEditor("No Unreal Editor answered. Open the project in Unreal, with Python remote execution "
                           "on (GM's Screen > Settings > Project > Set up Unreal project).")
        node = None if strict else nodes[0]
        if uproject:
            want = norm(os.path.dirname(uproject))
            for n in nodes:
                if norm(n.get("project_root", "")) == want:
                    node = n
                    break
        if node is None:
            raise NoEditor("No Unreal Editor with this project open answered.")
        rx.open_command_connection(node["node_id"])
        res = rx.run_command(code, unattended=unattended, exec_mode=mod.MODE_EXEC_FILE)
        lines = [o.get("output", "") for o in res.get("output", [])]
        if not res.get("success") and res.get("result"):
            lines.append(str(res.get("result")))
        return bool(res.get("success")), lines
    finally:
        rx.stop()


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


# The answer of code run in Unreal is the line it prints starting with RESULT_TAG ("GMS_UE_RESULT {json}"). The editor
# also prints its own log lines, so we look for the tag instead of using the last line.
def ue_call(func, params, root="", log=print, wait=3.0):
    """Call gms_bridge.ops.<func>(params) inside the running editor. Needs the GM's Screen Unreal bridge,
    installed per user in Documents/UnrealEngine/Python. Returns the function's result dict."""
    code = ("import json, importlib\n"
            "try:\n    import gms_bridge.ops as _gms_ops\nexcept ImportError as _e:\n"
            f"    print({RESULT_TAG!r} + json.dumps({{'ok': False, 'error': 'GM\\'s Screen Unreal bridge not "
            "installed for this user (GM\\'s Screen > Settings > Integrations): ' + str(_e)}))\n"
            "else:\n"
            f"    _gms_ops.remote({func!r}, {json.dumps(json.dumps(params))})\n")
    uproject = uproject_for_root(root) if root else ""
    ok, lines = run_in_ue(code, uproject, wait=wait, log=log)
    res = parse_result(lines)
    if res is None:
        res = {"ok": False, "error": "No answer from Unreal: " + " | ".join(str(x) for x in lines[-5:])}
    for m in res.get("log", []) or []:
        log(m)
    return res


def ue_import_script():
    here = os.path.dirname(os.path.abspath(__file__))
    for p in (os.path.join(here, "ue_import.py"), os.path.join(os.path.dirname(here), "scripts", "ue_import.py")):
        if os.path.isfile(p):
            return p
    raise RuntimeError("ue_import.py is missing next to roundtrip.py")


def push_asset(root, asset_dir, what=("mesh", "textures", "anims"), log=print, anim_files=None):
    """Import an asset's exports into the open editor, in place (same Unreal paths, references kept)."""
    params = build_push_params(root, asset_dir, what, anim_files)
    if not params.get("mesh") and not params.get("textures") and not params.get("anims"):
        raise RuntimeError("Nothing to push: no mesh export, textures or animations found.")
    with open(ue_import_script(), "r", encoding="utf-8") as f:
        code = f.read().replace("__PARAMS__", json.dumps(params))
    log(f"Pushing {params['asset']} to {params['dest']}")
    ok, lines = run_in_ue(code, uproject_for_root(root), log=log)
    result = parse_result(lines) or {"ok": False, "log": lines, "error": "No result from Unreal"}
    for m in result.get("log", []):
        log(m)
    if result.get("ok"):
        pc.record_export(asset_dir, "ue", {"path": params["dest"], "time": pc.now_iso()})
    return result


# ---------------------------------------------------------------------------
# Blender link
# ---------------------------------------------------------------------------
def allow_foreground():
    """Let the app we talk to bring its window to the front (Windows blocks that otherwise)."""
    if IS_WIN:
        try:
            import ctypes
            ctypes.windll.user32.AllowSetForegroundWindow(-1)   # ASFW_ANY
        except Exception:
            pass


def bring_to_front(pid=None):
    """Bring this process's (or pid's) main window to the front. Windows only; best effort."""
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
        hwnd = found[0]
        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, 9)   # SW_RESTORE
        return bool(user32.SetForegroundWindow(hwnd))
    except Exception:
        return False


def send_to_blender(cmd, timeout=1.5, port=BLENDER_PORT):
    """Send a command to a running Blender with the add-on. Returns its reply dict, or None if none answered."""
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


def job_log_path():
    base = os.environ.get("LOCALAPPDATA") if IS_WIN else None
    d = os.path.join(base, "GMScreen", "logs") if base else os.path.join(app_data_dir(), "logs")
    os.makedirs(d, exist_ok=True)
    return os.path.join(d, "blender_jobs.log")


def app_binary(path):
    """On macOS a .app bundle path -> its executable (Contents/MacOS/<CFBundleExecutable>); else unchanged."""
    if not path or not IS_MAC or not path.rstrip("/").lower().endswith(".app"):
        return path
    app = path.rstrip("/")
    name = os.path.splitext(os.path.basename(app))[0]
    try:
        import plistlib
        with open(os.path.join(app, "Contents", "Info.plist"), "rb") as f:
            name = plistlib.load(f).get("CFBundleExecutable") or name
    except (OSError, ValueError, Exception):
        pass
    return os.path.join(app, "Contents", "MacOS", name)


PAINTER_EXE_DEFAULT = ("/Applications/Adobe Substance 3D Painter/Adobe Substance 3D Painter.app" if IS_MAC else
                       r"C:\Program Files\Adobe\Adobe Substance 3D Painter\Adobe Substance 3D Painter.exe")


def launch_blender(cmd, blend_file="", background=False, extra_args=(), capture=False):
    """Start Blender (optionally with a file) and run cmd once the add-on has loaded. A background job's output
    goes to the caller (capture=True: read it with communicate()) or to logs/blender_jobs.log."""
    exe = app_binary(tool("blender_exe"))
    if not exe or not os.path.isfile(exe):
        raise RuntimeError("Blender not found. Set its path in GM's Screen > Settings > Applications.")
    job = os.path.join(tempfile.gettempdir(), f"gms_blender_job_{int(time.time() * 1000)}.json")
    write_json(job, cmd)
    env = dict(os.environ)
    env[BLENDER_JOB_ENV] = job
    args = [exe]
    if background:
        args += ["-b", "-noaudio"]
    if blend_file:
        args.append(blend_file)
    if background:
        args += ["--python-expr", "import game_art_setup.rt_blender as r; r.run_env_job()"]
    args += list(extra_args)
    if background:
        if capture:
            return subprocess.Popen(args, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                    creationflags=no_window_flags(), stdin=subprocess.DEVNULL)
        out = open(job_log_path(), "ab")
        out.write(f"\n=== {time.strftime('%Y-%m-%d %H:%M:%S')} {cmd.get('op')} {blend_file}\n".encode("utf-8"))
        out.flush()
        return subprocess.Popen(args, env=env, stdout=out, stderr=subprocess.STDOUT,
                                creationflags=no_window_flags(), stdin=subprocess.DEVNULL)
    return subprocess.Popen(args, env=env, **detached_kwargs())


def blender_do(cmd, blend_file=""):
    """Send cmd to a running Blender, else start Blender with blend_file and cmd. Returns a short status."""
    reply = send_to_blender(cmd)
    if reply is not None:
        if not reply.get("ok", True):
            raise RuntimeError(reply.get("error", "Blender refused the command"))
        return "sent to Blender"
    launch_blender(cmd, blend_file)
    return "starting Blender"


class CommandServer:
    """Localhost TCP server for the Blender add-on. Commands are queued; the add-on drains the queue on its
    main thread (bpy is not thread safe). Only commands carrying this user's token are accepted."""

    def __init__(self, port=BLENDER_PORT):
        self.port = port
        self.queue = []
        self.lock = threading.Lock()
        self.sock = None
        self.thread = None
        self.running = False
        self.info = {}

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
        self.thread = threading.Thread(target=self._loop, name="gms-roundtrip", daemon=True)
        self.thread.start()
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
        tok = self.tok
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
                # One JSON line per connection: {"token": ..., "cmd": {...}}. The token is this OS user's secret
                # (token()), so only this user's programs can drive Blender. compare_digest takes the same time
                # whatever the input, so the token can't be guessed character by character from timing.
                # The command is only queued here: bpy is not thread safe, and rt_blender._drain() runs the queue
                # on Blender's main thread.
                msg = json.loads(buf.decode("utf-8"))
                if not secrets.compare_digest(str(msg.get("token", "")), tok):
                    reply = {"ok": False, "error": "bad token"}
                elif not isinstance(msg.get("cmd"), dict):
                    reply = {"ok": False, "error": "no command"}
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
# Painter
# ---------------------------------------------------------------------------
def painter_remote(script, timeout=2.0):
    body = json.dumps({"python": base64.b64encode(script.encode("utf-8")).decode("ascii")}).encode("utf-8")
    req = urllib.request.Request(PAINTER_REMOTE_URL, data=body, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "replace")


def launch_painter(job_path):
    exe = app_binary(tool("painter_exe") or PAINTER_EXE_DEFAULT)
    if not os.path.isfile(exe):
        raise RuntimeError(f"Painter not found: {exe} (set it in GM's Screen > Settings > Applications)")
    env = dict(os.environ)
    env[PAINTER_JOB_ENV] = job_path
    subprocess.Popen([exe, "--enable-remote-scripting", "--disable-version-checking"], env=env,
                     **detached_kwargs())


def painter_job_path(asset_dir):
    return os.path.join(pc.task_dir(asset_dir, "TEX"), pc.PIPELINE_DIR, "painter_job.json")


def write_open_job(root, asset_dir):
    """Job that opens the asset's existing .spp (no re-bake). Returns the job path."""
    data = asset_data(asset_dir)
    name = data.get("name") or os.path.basename(asset_dir)
    tex = pc.task_dir(asset_dir, "TEX")
    path = painter_job_path(asset_dir)
    job = read_json(path, {}) or {}
    job.update({"schema": pc.SCHEMA_VERSION, "asset": name, "spp": pc.painter_project(asset_dir, name),
                "export_dir": pc.tex_export_dir(asset_dir), "pipeline_dir": os.path.join(tex, pc.PIPELINE_DIR),
                "auto_export_on_save": True, "mode": "open", "project_root": root,
                "texture_size": int(data.get("texture_size", 2048)), "normal_format": "DirectX",
                "sent": pc.now_iso()})
    job.setdefault("low", os.path.join(tex, pc.TEX_BAKE_DIR, f"{name}_low.fbx"))
    write_json(path, job)
    return path


def painter_run_job(job_path):
    script = f"import pipeline_bridge\npipeline_bridge.run_job({job_path!r})\n"
    try:
        painter_remote(script)
        return "sent to Painter"
    except Exception:
        launch_painter(job_path)
        return "starting Painter"


def designer_open(path):
    exe = tool("designer_exe")
    if not exe or not os.path.isfile(exe):
        raise RuntimeError("Substance Designer not found. Set its path in GM's Screen > Settings > Applications.")
    subprocess.Popen([exe, path], **detached_kwargs())
    return "starting Designer"


def latest_sbs(asset_dir):
    d = os.path.join(pc.task_dir(asset_dir, "TEX"), pc.TEX_DESIGNER_DIR)
    if not os.path.isdir(d):
        return ""
    files = sorted((f for f in os.listdir(d) if f.lower().endswith(".sbs")),
                   key=lambda f: os.path.getmtime(os.path.join(d, f)))
    return os.path.join(d, files[-1]) if files else ""
