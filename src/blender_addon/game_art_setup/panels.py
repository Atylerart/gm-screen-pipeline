"""The Pipeline tab in the 3D Viewport sidebar, and the add-on preferences."""
import textwrap

import bpy
from bpy.props import EnumProperty, StringProperty

from . import publish as pub
from . import server
from .common import VIEW_TRANSFORMS, current_entity, current_task, step_collection_name, task_info
from .gms_core import model, publish

# publish dots (grey / blue / green / orange, as in GM's Screen)
STATE_ICON = {"none": "STRIP_COLOR_09", "placeholder": "STRIP_COLOR_05", "current": "STRIP_COLOR_04",
              "changed": "STRIP_COLOR_02"}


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


def draw_publish(layout):
    asset_dir, part = pub.current_part()
    if not part:
        return
    box = layout.box()
    row = box.row()
    row.scale_y = 1.4
    busy = pub.publishing(asset_dir, part)
    row.enabled = not busy
    placeholder = part == "mesh" and pub.will_be_placeholder()
    row.operator("gameart.publish", text="Publishing…" if busy else
                 ("Publish placeholder" if placeholder else "Publish"), icon="EXPORT")
    if placeholder:
        box.label(text="Low is empty: the Blockout goes to Unreal", icon="INFO")
        box.label(text="as a placeholder under the final name.")
    state, tip = pub.status_of_open_file()
    if state:
        for i, line in enumerate(textwrap.wrap(tip, 52)[:4]):
            box.label(text=line, icon=STATE_ICON.get(state, "BLANK1") if i == 0 else "BLANK1")


BLENDER_SKIPS = ("unreal",)       # Implementation is Unreal work: not listed or stepped to in Blender
GO_ICON = {"blender": "FILE_BLEND", "painter": "BRUSH_DATA", "unreal": "EXPORT", "files": "FILE_IMAGE"}


def draw_steps(layout, entity_dir, data, task):
    """Previous step / Next step (they skip omitted tasks)."""
    prev = model.next_step(entity_dir, task, -1, data, BLENDER_SKIPS) if task else ""
    nxt = model.next_step(entity_dir, task, 1, data, BLENDER_SKIPS) if task else ""
    row = layout.row(align=True)
    left = row.row(align=True)
    left.enabled = bool(prev)
    op = left.operator("gameart.step", text=model.TASK_LABELS.get(prev, "Previous step"), icon="TRIA_LEFT")
    op.direction, op.task = -1, prev
    right = row.row(align=True)
    right.enabled = bool(nxt)
    op = right.operator("gameart.step", text=model.TASK_LABELS.get(nxt, "Next step"), icon="TRIA_RIGHT")
    op.direction, op.task = 1, nxt


def draw_tasks(layout, entity_dir, data):
    """Every task of this asset type / environment, in pipeline order: status, and a button that opens it."""
    tb = layout.box()
    tb.label(text="Tasks", icon="PRESET")
    col = tb.column(align=True)
    here = model.file_tasks(bpy.data.filepath)[1] if bpy.data.filepath else []
    for t in model.steps(entity_dir, data, BLENDER_SKIPS):
        st = ((data.get("tasks") or {}).get(t) or {}).get("status")
        r = col.row(align=True)
        r.label(text=model.TASK_LABELS.get(t, t), icon="RADIOBUT_ON" if t in here else "RADIOBUT_OFF")
        r.operator_menu_enum("gameart.set_status", "status", text=status_label(st)).task = t
        sub = r.row(align=True)
        if t in here:
            sub.label(text="open now")
            continue
        app = model.TASK_APPS.get(t, "blender")
        exists = app != "blender" or bool(model.existing_work_file(entity_dir, t))
        text = {"painter": "Painter", "unreal": "Unreal", "files": "Ref"}.get(app, "Open" if exists else "Create")
        op = sub.operator("gameart.step", text=text, icon=GO_ICON.get(app, "FILE_NEW") if exists else "FILE_NEW")
        op.task = t
    return here


def draw_env(layout, env_dir, data, task):
    draw_tasks(layout, env_dir, data)
    tools = layout.box()
    tools.label(text="This step", icon="TOOL_SETTINGS")
    tools.label(text=f"Work in the {step_collection_name(task)} collection.", icon="INFO")
    tools.label(text="Earlier steps show as GUIDE_ collections (read-only).")
    tools.operator("gameart.link_asset", icon="LINKED")
    tools.operator("gameart.make_asset", icon="ASSET_MANAGER")


def draw_asset(layout, context, asset_dir, data, task):
    here = draw_tasks(layout, asset_dir, data)
    if "RIG" in here:
        b = layout.box()
        b.label(text="Rig", icon="ARMATURE_DATA")
        if publish.model_newer_than_rig(asset_dir, data):
            b.label(text="The model file is newer than this rig", icon="ERROR")
        else:
            b.label(text="Model changed? Bring the new Low mesh in:")
        b.operator("gameart.update_rig_mesh", icon="FILE_REFRESH")
    scene = context.scene
    if model.category(data.get("category", ""))[4] and "MDL" in here:
        from .texturing import checker_on
        b = layout.box()
        b.label(text="Model", icon="MESH_DATA")
        b.operator("gameart.uv_checker", icon="TEXTURE", depress=checker_on(context),
                   text="UV Checker (on)" if checker_on(context) else "UV Checker")
        b.operator("gameart.load_trim", icon="MATERIAL")
        b.operator("gameart.reload_refs", icon="IMAGE_REFERENCE")
        b.operator_menu_enum("gameart.preview_look", "view", text=f"Look: {scene.view_settings.view_transform}")
        b.operator("gameart.reset_exporter", icon="FILE_REFRESH")
    if "TEX" in here:
        b = layout.box()
        b.label(text="Texturing", icon="MATERIAL")
        b.label(text="The model is linked (read-only): set materials here.", icon="INFO")
        b.operator("gameart.open_in_painter", icon="BRUSH_DATA")
        from .painter import low_materials
        mats = low_materials(scene)
        if mats:
            col = b.column(align=True)
            for m in mats:
                col.label(text=m.name, icon="MATERIAL")
                row = col.row()
                row.enabled = m.library is None
                row.prop(m, "gms_bake_opacity_ui")
        b.operator("gameart.build_material", icon="NODE_MATERIAL")
        b.prop(scene, "gas_live_textures_ui")
        b.prop(scene, "gas_use_ao_ui")
        b.operator_menu_enum("gameart.preview_look", "view", text=f"Look: {scene.view_settings.view_transform}")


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
            draw_steps(box, entity_dir, data, task)
            draw_publish(layout)
        else:
            box.label(text="This file isn't a task work file: Publish is off.", icon="INFO")
        if kind == "environment":
            draw_env(layout, entity_dir, data, task)
        else:
            draw_asset(layout, context, entity_dir, data, task)


class GAS_PT_unreal(bpy.types.Panel):
    """Level and asset library sync."""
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
        entity_dir, _data = current_entity()
        kind = model.entity_kind(entity_dir) if entity_dir else ""
        if kind == "environment":
            c = layout.column(align=True)
            c.operator("gameart.level_sync", icon="UV_SYNC_SELECT").prefer = "blender"
            c.label(text="Sends this step to its Unreal sublevel and brings", icon="INFO")
            c.label(text="Unreal's changes back. You review every change first.")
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
