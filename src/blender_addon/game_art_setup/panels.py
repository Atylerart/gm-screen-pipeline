"""The Pipeline tab in the 3D Viewport sidebar, and the add-on preferences."""
import textwrap

import bpy
from bpy.props import EnumProperty, StringProperty

from . import publish as pub
from . import roundtrip, server
from .common import VIEW_TRANSFORMS, current_entity, current_task, task_info
from .gms_core import live, model, publish

STATE_ICON = {"ok": "CHECKMARK", "warning": "ERROR", "failed": "CANCEL"}


def status_label(status):
    return model.STATUS_LABEL.get(status or "not_started", status or "Not started")


def draw_this_task(layout, entity_dir, task):
    """Status, assignee and latest note of the open task (what GM's Screen shows)."""
    info = task_info(entity_dir, task)
    col = layout.column(align=True)
    r = col.row(align=True)
    r.label(text=f"{model.TASK_LABELS.get(task, task)} (this file)", icon="FILE_BLEND")
    r.operator_menu_enum("gameart.set_status", "status", text=status_label(info.get("status"))).task = task
    col.label(text=f"Assigned to: {info.get('assignee') or 'nobody yet'}", icon="USER")
    note = info.get("note")
    if note:
        lines = textwrap.wrap(" ".join(note.get("text", "").split()), 52)
        col.label(text=f"Latest note, {note.get('author') or '?'} ({note.get('time', '')[:10]}):", icon="TEXT")
        for line in lines[:3]:
            col.label(text="    " + line)
        if len(lines) > 3:
            col.label(text="    … (the full note is in GM's Screen)")


def draw_publish(layout, entity_dir, data, task):
    if task not in model.PUBLISHED_TASKS:
        return
    box = layout.box()
    st = publish.state(entity_dir, task, data)
    rec = publish.record(entity_dir, task)
    row = box.row()
    row.scale_y = 1.4
    busy = pub.publishing(entity_dir, task)
    row.enabled = not busy
    row.operator("gameart.publish", text="Publishing…" if busy else "Publish", icon="EXPORT")
    if st.get("state") == "failed":
        box.label(text="Last publish failed:", icon="CANCEL")
        for line in textwrap.wrap(st.get("message", ""), 52)[:3]:
            box.label(text="    " + line)
    if rec:
        box.label(text=f"Published #{rec.get('version')} by {rec.get('user') or '?'}, {rec.get('time', '')[:16]}"
                       .replace("T", " "), icon=STATE_ICON.get(st.get("state"), "CHECKMARK"))
        if st.get("state") == "warning":
            for line in textwrap.wrap(st.get("message", ""), 52)[:3]:
                box.label(text="    " + line)
    elif st.get("state") != "failed":
        box.label(text="Not published yet: layouts and Unreal can't use it.", icon="INFO")


def draw_env(layout, env_dir, data, task):
    tb = layout.box()
    tb.label(text="Tasks", icon="CHECKBOX_HLT")
    col = tb.column(align=True)
    for tid, label, _code, app in model.ENV_TASKS:
        if tid == task:
            continue
        st = ((data.get("tasks") or {}).get(tid) or {}).get("status")
        r = col.row(align=True)
        r.label(text=label, icon="BLENDER" if app == "blender" else "WORLD_DATA")
        r.operator_menu_enum("gameart.set_status", "status", text=status_label(st)).task = tid
        if app == "blender":
            exists = bool(model.existing_work_file(env_dir, tid))
            r.operator("gameart.task_file", text="Open" if exists else "Create",
                       icon="FILE_FOLDER" if exists else "FILE_NEW").task = tid
    tb.label(text="Set Dressing, Lighting and Polish are done in Unreal", icon="INFO")
    tb.label(text="(open them from GM's Screen).")
    tools = layout.box()
    tools.label(text="Layout", icon="TOOL_SETTINGS")
    tools.operator("gameart.link_asset", icon="LINKED")
    if task == "LAYOUT":
        tools.operator("gameart.blockout_guide", icon="FILE_REFRESH")


def draw_asset(layout, context, asset_dir, data, task):
    tb = layout.box()
    tb.label(text="Other tasks", icon="CHECKBOX_HLT")
    col = tb.column(align=True)
    for t in model.tasks_for(data.get("category", ""), data.get("mesh_type", "static")):
        if t == task:
            continue
        r = col.row(align=True)
        r.label(text=model.TASK_LABELS.get(t, t))
        r.operator_menu_enum("gameart.set_status", "status",
                             text=status_label(((data.get("tasks") or {}).get(t) or {}).get("status"))).task = t
        sub = r.row(align=True)
        if t == "TEX":
            sub.enabled = task == "MDL"
            sub.operator("gameart.send_to_painter", text="Painter", icon="BRUSH_DATA")
        else:
            exists = bool(model.existing_work_file(asset_dir, t))
            sub.enabled = exists or t != "ANIM" or bool(model.existing_work_file(asset_dir, "RIG"))
            sub.operator("gameart.task_file", text="Open" if exists else "Create",
                         icon="FILE_FOLDER" if exists else "FILE_NEW").task = t
    if "TEX" in (data.get("tasks") or {}) and task != "MDL":
        tb.label(text="Texturing starts from the Modeling file.", icon="INFO")
    if model.category(data.get("category", ""))[4] and task == "MDL":
        scene = context.scene
        b = layout.box()
        b.label(text="Model", icon="MESH_DATA")
        b.operator("gameart.reload_refs", icon="IMAGE_REFERENCE")
        b.operator("gameart.send_to_painter", icon="BRUSH_DATA")
        b.operator("gameart.build_material", icon="MATERIAL")
        b.prop(scene, "gas_live_textures_ui")
        b.prop(scene, "gas_use_ao_ui")
        b.operator_menu_enum("gameart.preview_look", "view", text=f"Look: {scene.view_settings.view_transform}")
        b.operator("gameart.reset_exporter", icon="FILE_REFRESH")


class GAS_PT_panel(bpy.types.Panel):
    bl_label = "Game Art"
    bl_idname = "GAS_PT_panel"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Pipeline"

    def draw(self, context):
        layout = self.layout
        row = layout.row(align=True)
        row.operator("gameart.start", text="New Asset", icon="FILE_NEW").what = "ASSET"
        row.operator("gameart.start", text="New Environment", icon="WORLD").what = "ENV"
        if bpy.data.filepath:
            layout.operator("gameart.show_in_gmscreen", icon="WINDOW")
        entity_dir, data = current_entity()
        if not entity_dir:
            layout.label(text="Open an asset or environment file", icon="INFO")
            layout.label(text="(from GM's Screen), or make a new one above.")
            return
        task = current_task()
        kind = model.entity_kind(entity_dir)
        box = layout.box()
        if kind == "environment":
            box.label(text=f"Environment: {model.entity_name(entity_dir, data)}", icon="WORLD")
        else:
            box.label(text=f"{data.get('name')}  ({data.get('category')}, {data.get('mesh_type')})",
                      icon="OBJECT_DATA")
        if task:
            draw_this_task(box, entity_dir, task)
            draw_publish(layout, entity_dir, data, task)
        else:
            box.label(text="This file isn't a task work file: Publish is off.", icon="INFO")
        if kind == "environment":
            draw_env(layout, entity_dir, data, task)
        else:
            draw_asset(layout, context, entity_dir, data, task)


class GAS_PT_unreal(bpy.types.Panel):
    """Live update UE, level and asset library sync."""
    bl_label = "Unreal"
    bl_idname = "GAS_PT_unreal"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Pipeline"
    bl_parent_id = "GAS_PT_panel"

    def draw_header(self, context):
        self.layout.label(icon="LINKED" if server.running() else "UNLINKED")

    def draw(self, context):
        layout = self.layout
        on = live.enabled()
        col = layout.column(align=True)
        row = col.row()
        row.enabled = not roundtrip.busy()
        row.prop(context.window_manager, "gas_live_update_ue", toggle=True,
                 icon="REC" if on else "RADIOBUT_OFF")
        if on:
            col.label(text="Saves go to your Unreal; layouts show work files.")
        else:
            col.label(text="Unreal and layouts use publishes.")
        entity_dir, _data = current_entity()
        kind = model.entity_kind(entity_dir) if entity_dir else ""
        if kind == "asset" and on and current_task() in ("MDL", "RIG", "ANIM"):
            col.operator("gameart.push", icon="EXPORT")
        if roundtrip.status():
            col.label(text=roundtrip.status())
        if kind == "environment":
            c = layout.column(align=True)
            c.operator("gameart.level_sync", icon="UV_SYNC_SELECT").prefer = "blender"
            c.label(text="Sends your layout to the Unreal level and brings", icon="INFO")
            c.label(text="Unreal's changes back. You review every change first.")
        layout.operator("gameart.library_sync", icon="ASSET_MANAGER")
        layout.label(text="Unreal can reach this Blender" if server.running()
                     else "Unreal is talking to another open Blender",
                     icon="CHECKMARK" if server.running() else "INFO")


class GAS_Preferences(bpy.types.AddonPreferences):
    bl_idname = __package__

    mannequin_path: StringProperty(
        name="Scale reference (FBX/glTF/OBJ)", subtype="FILE_PATH",
        description="For example SKM_Manny exported from Unreal. Empty = a 1.8 m box")
    view_transform: EnumProperty(name="Preview look", items=[(v, v, "") for v in VIEW_TRANSFORMS],
                                 default=VIEW_TRANSFORMS[0],
                                 description="ACES 1.3 is closest to Unreal's default tone mapper")

    def draw(self, context):
        col = self.layout.column()
        col.prop(self, "mannequin_path")
        col.prop(self, "view_transform")
        col.label(text="Applications (Painter, Unreal) are set in GM's Screen > Settings.", icon="INFO")


classes = (GAS_Preferences, GAS_PT_panel, GAS_PT_unreal)
