"""Helpers every part of the add-on uses: the open file's project / asset / environment / task, messages, running
work off the main thread, dialogs."""
import contextlib
import json
import os
import threading
import time
import traceback

import bpy

from .gms_core import layout, model, project

TAG = "[Game Art Setup]"
ADDON_DIR = os.path.dirname(os.path.abspath(__file__))
LAST_ROOT_FILE = "game_art_setup_last_root.json"

# Collections in a model file
COLL_REF = "Ref"
COLL_BLOCKOUT = "Blockout"
COLL_HIGH = "High"
COLL_LOW = "Low"
COLL_RIG = "Rig"                 # armature, in <Asset>_Rig.blend only (never in the model file)
COLL_COLLISION = "Collision"
GUIDE_PREFIX = "GUIDE_"          # earlier environment steps, linked read-only into a later step's file
BREAKDOWN_COLL = "GMS_Breakdown"  # carries the pieces Make Asset from Selection hands to the new asset file


def step_collection_name(task):
    """The one collection an environment step file works in: Blockout, Layout, Dressing, Lighting, Polish."""
    return model.ENV_STEP.get(task, COLL_BLOCKOUT)
LOW_SUFFIX = "_low"
HIGH_SUFFIX = "_high"

# View transforms, best first. UE5's default tonemapper is ACES based, so ACES 1.3 is the closest Blender match.
VIEW_TRANSFORMS = ["ACES 1.3", "ACES 2.0", "AgX", "Khronos PBR Neutral", "Standard", "Filmic"]
STATUS_ITEMS = [(s[0], s[1], model.STATUS_HELP.get(s[0], "")) for s in model.STATUSES]


def log(msg):
    print(f"{TAG} {msg}")


def prefs():
    addon = bpy.context.preferences.addons.get(__package__)
    return addon.preferences if addon else None


# ---------------------------------------------------------------------------
# Project root
# ---------------------------------------------------------------------------
def _last_root_path():
    return os.path.join(bpy.utils.user_resource("CONFIG", create=True), LAST_ROOT_FILE)


def load_last_root():
    try:
        with open(_last_root_path(), "r", encoding="utf-8") as f:
            return json.load(f).get("root", "")
    except (OSError, ValueError):
        return ""


def save_last_root(root):
    try:
        with open(_last_root_path(), "w", encoding="utf-8") as f:
            json.dump({"root": root}, f)
    except OSError:
        pass


def blender_project_root():
    """Root of Blender's active project (File > Project), or ""."""
    p = getattr(bpy.data, "project", None)
    if p is not None and getattr(p, "root_path", ""):
        return os.path.normpath(bpy.path.abspath(p.root_path))
    return ""


def project_root(path=""):
    """Project of the open file, else Blender's active project, else the last project used here."""
    path = path or bpy.data.filepath
    root = project.find_root(path) if path else ""
    if root:
        return root
    root = blender_project_root()
    if root and layout.is_project_root(root):
        return root
    last = load_last_root()
    return last if last and layout.is_project_root(last) else ""


# ---------------------------------------------------------------------------
# The open file's asset / environment / task (cached: panels redraw often and drives can be slow)
# ---------------------------------------------------------------------------
_cache = {"key": None, "time": 0.0, "value": (None, None)}


def current_entity(max_age=1.0):
    """(entity_dir, data) of the asset or environment the open file belongs to, else (None, None)."""
    path = bpy.data.filepath
    now = time.monotonic()
    if _cache["key"] == path and now - _cache["time"] < max_age:
        return _cache["value"]
    d = model.find_entity_dir(path) if path else ""
    value = (d, model.entity_data(d)) if d else (None, None)
    _cache.update(key=path, time=now, value=value)
    return value


def forget_current():
    _cache["key"] = None


def current_asset(max_age=1.0):
    d, data = current_entity(max_age)
    return (d, data) if d and model.entity_kind(d) == "asset" else (None, None)


def current_env(max_age=1.0):
    d, data = current_entity(max_age)
    return (d, data) if d and model.entity_kind(d) == "environment" else (None, None)


def current_task():
    """Task of the open file, from the folder it is in ("" when not a task work file)."""
    return model.task_of_path(bpy.data.filepath)[1] if bpy.data.filepath else ""


def update_entity(entity_dir, fn):
    try:
        model.update_entity(entity_dir, fn)
    except OSError as e:
        log(f"Could not write {entity_dir}: {e}")
    forget_current()


def set_task(entity_dir, task, status=None, file_path=None):
    try:
        model.set_task(entity_dir, task, status=status, file_path=file_path)
    except OSError as e:
        log(f"Could not update {task} in {entity_dir}: {e}")
    forget_current()


def user_name(root=""):
    root = root or project_root()
    return project.current_user(root) if root else os.environ.get("USERNAME") or os.environ.get("USER") or "user"


_info_cache = {}


def task_info(entity_dir, task, max_age=3.0):
    """Status / assignee / latest note (what GM's Screen shows), cached."""
    key = (entity_dir, task)
    hit = _info_cache.get(key)
    if hit and time.monotonic() - hit[0] < max_age:
        return hit[1]
    info = model.task_info(project.find_root(entity_dir), entity_dir, task)
    _info_cache.clear()
    _info_cache[key] = (time.monotonic(), info)
    return info


# ---------------------------------------------------------------------------
# UI helpers
# ---------------------------------------------------------------------------
def any_window():
    wm = bpy.context.window_manager
    return wm.windows[0] if wm and wm.windows else None


def redraw():
    try:
        for w in bpy.context.window_manager.windows:
            for a in w.screen.areas:
                a.tag_redraw()
    except (AttributeError, ReferenceError):
        pass


def notify(text, icon="INFO", title="Game Art Setup"):
    """Popup (and console line). Safe from timers and handlers."""
    log(text)
    if bpy.app.background:
        return
    win = any_window()
    if win is None:
        return
    lines = str(text).split("\n")

    def draw(self, _ctx):
        for line in lines[:20]:
            self.layout.label(text=line)
    try:
        with bpy.context.temp_override(window=win):
            bpy.context.window_manager.popup_menu(draw, title=title, icon=icon)
    except Exception:  # noqa: BLE001
        pass


def props_dialog(context, op, width, title, confirm_text):
    wm = context.window_manager
    try:
        return wm.invoke_props_dialog(op, width=width, title=title, confirm_text=confirm_text)
    except TypeError:
        return wm.invoke_props_dialog(op, width=width)


def ui_ctx():
    """Context with a window, screen, area and region (the largest 3D view, else the largest area), for running an
    operator that opens a dialog from a timer: a dialog needs a region to open in."""
    win = bpy.context.window or any_window()
    if win is None:
        return contextlib.nullcontext()
    areas = sorted(win.screen.areas, key=lambda a: (a.type == "VIEW_3D", a.width * a.height), reverse=True)
    area = areas[0] if areas else None
    region = next((r for r in area.regions if r.type == "WINDOW"), None) if area else None
    kw = {"window": win, "screen": win.screen}
    if area is not None and region is not None:
        kw.update(area=area, region=region)
    return bpy.context.temp_override(**kw)


def win_ctx():
    """Context with a window (timers and handlers have none, and some operators need one)."""
    if bpy.context.window is not None:
        return contextlib.nullcontext()
    win = any_window()
    if win is None:
        return contextlib.nullcontext()
    return bpy.context.temp_override(window=win, screen=win.screen, scene=bpy.context.scene,
                                     view_layer=bpy.context.view_layer)


def run_op(idname, *args, **kwargs):
    """Call an operator from a timer or handler, with a window in the context."""
    mod, name = idname.split(".")
    op = getattr(getattr(bpy.ops, mod), name)
    win = any_window()
    if win is not None:
        with bpy.context.temp_override(window=win, screen=win.screen):
            return op(*args, **kwargs)
    return op(*args, **kwargs)


def run_async(fn, done):
    """fn() in a worker thread (no bpy in it); done(result, error) later on the main thread."""
    box = {}

    def work():
        try:
            box["result"] = fn()
        except Exception as e:  # noqa: BLE001
            box["error"] = e
            box["trace"] = traceback.format_exc()

    th = threading.Thread(target=work, daemon=True)
    th.start()

    def poll():
        if th.is_alive():
            return 0.25
        if "trace" in box:
            log(box["trace"])
        try:
            done(box.get("result"), box.get("error"))
        except Exception:  # noqa: BLE001
            log(traceback.format_exc())
        return None
    bpy.app.timers.register(poll, first_interval=0.25)


def later(fn, delay=0.2):
    """Run fn() once on the main thread after delay seconds."""
    bpy.app.timers.register(lambda: (fn(), None)[1], first_interval=delay)


def root_layer_active():
    """Imports go to the scene's own collection (the active one may be linked or overridden)."""
    try:
        vl = bpy.context.view_layer
        vl.update()
        vl.active_layer_collection = vl.layer_collection
        if vl.objects.active is not None and vl.objects.active.mode != "OBJECT":
            with win_ctx():
                bpy.ops.object.mode_set(mode="OBJECT")
    except Exception:  # noqa: BLE001
        pass


def same_file(a, b):
    return bool(a) and bool(b) and os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))
