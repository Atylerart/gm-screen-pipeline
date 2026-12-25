"""Per-task Blender layouts: when a task's file is opened the first time, its preset changes the editors (the user's
own changes are kept after that; the file remembers that the preset was applied).

A preset is {"replace": {editor to replace: (editor to show, height in px or 0)}}, by task id. Add a task's preset
to TASK_PRESETS; nothing else is needed."""
import bpy
from bpy.app.handlers import persistent

from .common import current_task, log, project_root
from .gms_core import project

TASK_PRESETS = {
    # Layout: the project's Asset Browser at the bottom instead of the Timeline, tall enough to pick assets from
    "LAYOUT": {"replace": {"TIMELINE": ("ASSETS", 280)}},
}
APPLIED_PROP = "gms_ui_preset"


def _show_project_library(area, root):
    params = getattr(area.spaces.active, "params", None)
    if params is None or not root:
        return
    try:
        params.asset_library_reference = project.name(root)
    except (TypeError, AttributeError):
        pass                                          # the library is not registered yet: Blender keeps its default


def _resize(window, screen, area, height):
    """Drag the area's top edge so it is height px tall (scaled with the UI)."""
    target = int(height * bpy.context.preferences.system.ui_scale)
    delta = target - area.height
    if not height or abs(delta) < 4:
        return
    try:
        with bpy.context.temp_override(window=window, screen=screen, area=area):
            bpy.ops.screen.area_move(x=area.x + area.width // 2, y=area.y + area.height, delta=delta)
    except Exception as e:  # noqa: BLE001
        log(f"Layout preset: could not resize the {area.ui_type} editor: {e}")


def _is(area, editor):
    """Is the area showing editor ("TIMELINE", "ASSETS", or any Area.ui_type)? The Timeline is a Dope Sheet mode in
    newer Blender, so the space's mode counts too."""
    if area.ui_type == editor:
        return True
    space = area.spaces.active
    if editor == "TIMELINE":
        return area.type == "DOPESHEET_EDITOR" and getattr(space, "mode", "") == "TIMELINE"
    if editor == "ASSETS":
        return area.type == "FILE_BROWSER" and getattr(space, "browse_mode", "") == "ASSETS"
    return False


def _show(area, editor):
    try:
        area.ui_type = editor
        return
    except TypeError:
        pass
    if editor == "ASSETS":
        area.type = "FILE_BROWSER"
        area.spaces.active.browse_mode = "ASSETS"
    elif editor == "TIMELINE":
        area.type = "DOPESHEET_EDITOR"
        area.spaces.active.mode = "TIMELINE"
    else:
        raise TypeError(f"unknown editor {editor}")


def apply_preset(task, root=""):
    """Apply the task's preset to every open window. Returns how many editors changed."""
    preset = TASK_PRESETS.get(task)
    wm = bpy.context.window_manager
    if not preset or wm is None:
        return 0
    changed = 0
    for window in wm.windows:
        screen = window.screen
        for area in list(screen.areas):
            new = next((v for k, v in preset.get("replace", {}).items() if _is(area, k)), None)
            if not new:
                continue
            ui_type, height = new
            try:
                _show(area, ui_type)
            except (TypeError, AttributeError) as e:
                log(f"Layout preset: could not show {ui_type}: {e}")
                continue
            if ui_type == "ASSETS":
                _show_project_library(area, root)
            _resize(window, screen, area, height)
            changed += 1
    return changed


def apply_once():
    """The open file's task preset, the first time the file is opened with this add-on."""
    scene = bpy.context.scene
    task = current_task()
    if scene is None or not task or task not in TASK_PRESETS or scene.get(APPLIED_PROP) == task:
        return
    if apply_preset(task, project_root()):
        scene[APPLIED_PROP] = task


@persistent
def on_load_post(*_a):
    if not bpy.app.background:
        bpy.app.timers.register(lambda: (apply_once(), None)[1], first_interval=1.5)


def register():
    bpy.app.handlers.load_post.append(on_load_post)


def unregister():
    if on_load_post in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.remove(on_load_post)
