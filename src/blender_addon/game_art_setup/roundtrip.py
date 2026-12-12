"""Live update UE in Blender: the switch, Push Now, and the push after each save while it is on."""
import time

import bpy
from bpy.app.handlers import persistent

from .common import current_asset, current_task, log, notify, project_root, redraw, run_async
from .export import export_anims, export_mesh
from .gms_core import live
from . import publish as pub

_state = {"busy": False, "last": "", "switching": False}


def status():
    return _state["last"]


def busy():
    return _state["busy"] or _state["switching"]


# ---------------------------------------------------------------------------
# Push the open work file to this person's Unreal
# ---------------------------------------------------------------------------
def push_current(context, report, quiet=False):
    """Export the open asset file and reimport it into the open Unreal Editor (worker thread)."""
    asset_dir, data = current_asset()
    task = current_task() or "MDL"
    if not asset_dir or task not in ("MDL", "RIG", "ANIM"):
        report({"ERROR"}, "Open an asset's Modeling, Rigging or Animation file first")
        return False
    if _state["busy"]:
        report({"WARNING"}, "A push is already running")
        return False
    root = project_root()
    if bpy.data.is_dirty and bpy.data.filepath and not quiet:
        bpy.ops.wm.save_mainfile()
    if task == "ANIM":
        anims = export_anims(context, report)
        if not anims:
            return False
        what, mesh = ("anims",), ""
    else:
        mesh = export_mesh(context, report)
        if not mesh:
            return False
        what, anims = ("mesh", "textures"), None
    _state["busy"] = True
    name = data.get("name", "")
    lines = []

    def work():
        return live.push_work(root, asset_dir, what, mesh=mesh, anims=anims, log=lines.append, quiet=quiet)

    def done(res, err):
        _state["busy"] = False
        redraw()
        if res and res.get("silent"):
            _state["last"] = "Unreal isn't open: nothing sent"
            return
        if err is not None:
            _state["last"] = "Send failed"
            notify(f"Sending {name} to Unreal failed: {err}", "ERROR")
            return
        if res.get("ok"):
            _state["last"] = f"{name} sent {time.strftime('%H:%M:%S')}"
            if quiet:
                log(_state["last"])
            else:
                notify(f"{name} is updated in your Unreal.\n" + "\n".join(lines[-8:]))
        else:
            _state["last"] = "Send failed"
            notify(f"Sending {name} to Unreal failed: {res.get('error')}\n" + "\n".join(lines[-8:]), "ERROR")
    run_async(work, done)
    report({"INFO"}, f"Sending {name} to Unreal…")
    return True


class GAS_OT_push(bpy.types.Operator):
    """Send this work file to your open Unreal Editor now (same Unreal asset, references kept). Only while Live
    update UE is on: otherwise Unreal uses publishes"""
    bl_idname = "gameart.push"
    bl_label = "Send to Unreal Now"

    @classmethod
    def poll(cls, context):
        return live.enabled() and not _state["busy"]

    def execute(self, context):
        return {"FINISHED"} if push_current(context, self.report) else {"CANCELLED"}


@persistent
def on_save_post(*_a):
    if bpy.app.background or _state["busy"] or not live.enabled():
        return
    if current_asset()[0] is None or current_task() not in ("MDL", "RIG", "ANIM"):
        return
    bpy.app.timers.register(lambda: (push_current(bpy.context, lambda *_a: None, quiet=True), None)[1],
                            first_interval=0.3)


# ---------------------------------------------------------------------------
# The switch (shared with Painter and GM's Screen: one setting per person)
# ---------------------------------------------------------------------------
def set_live(on):
    """Turn Live update UE on or off. Off puts every asset you sent back to its publish in Unreal (worker thread)
    and switches this file's links back to publishes."""
    if _state["switching"]:
        return
    _state["switching"] = True
    n = pub.swap_links(on)
    if n:
        log(f"{n} linked asset(s) now use {'work files' if on else 'publishes'}")

    def done(msg, err):
        _state["switching"] = False
        redraw()
        if err is not None:
            notify(f"Live update UE: {err}", "ERROR")
        else:
            _state["last"] = ""
            notify(msg)
    run_async(lambda: live.set_enabled(on, log=log), done)


def _get_live(_self):
    return live.enabled()


def _set_live(_self, value):
    if bool(value) != live.enabled():
        set_live(bool(value))


def register():
    bpy.types.WindowManager.gas_live_update_ue = bpy.props.BoolProperty(
        name="Live update UE",
        description="On: each save sends this work file to YOUR open Unreal, and layouts show work files. "
                    "Off: Unreal and layouts use publishes (turning it off puts your Unreal back to the publishes). "
                    "The same switch as in Painter and GM's Screen",
        get=_get_live, set=_set_live)
    bpy.app.handlers.save_post.append(on_save_post)


def unregister():
    if on_save_post in bpy.app.handlers.save_post:
        bpy.app.handlers.save_post.remove(on_save_post)
    if hasattr(bpy.types.WindowManager, "gas_live_update_ue"):
        del bpy.types.WindowManager.gas_live_update_ue


classes = (GAS_OT_push,)
