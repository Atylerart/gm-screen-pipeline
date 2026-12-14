"""Rig files: bring the model's current Low mesh into <Asset>_Rig.blend, keeping skin weights."""

import bpy

from .common import COLL_LOW
from .gms_core import model
from .scene import append_model_meshes, find_export_collection
from .steps import _save_open_file


class GAS_OT_update_rig_mesh(bpy.types.Operator):
    """Bring the model's current Low mesh into this rig file: each new mesh gets the skin weights, armature and
    parent of the old mesh with the same name (closest surface), then the old mesh is removed. Saves first"""
    bl_idname = "gameart.update_rig_mesh"
    bl_label = "Update Mesh from Model"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return bool(bpy.data.filepath) and model.file_tasks(bpy.data.filepath)[1] == ["RIG"]

    def execute(self, context):
        asset_dir = model.find_entity_dir(bpy.data.filepath)
        mdl = model.existing_work_file(asset_dir, "MDL")
        exp = find_export_collection()
        low = exp and next((c for c in exp.children_recursive if c.name.split(".")[0] == COLL_LOW), None)
        if not mdl or low is None:
            self.report({"ERROR"}, "Needs the model file and this file's Low collection")
            return {"CANCELLED"}
        _save_open_file()
        old = {o.name: o for o in low.objects if o.type == "MESH"}
        new = append_model_meshes(mdl, low)
        from .texturing import apply_tex_materials
        apply_tex_materials(new, asset_dir)           # the Texturing file's materials (linked)
        done, added = 0, 0
        for o in new:
            base = o.name.rsplit(".", 1)[0] if o.name not in old and "." in o.name else o.name
            src = old.get(base)
            if src is None:
                added += 1
                continue
            transfer_skin(src, o)
            bpy.data.objects.remove(src)
            o.name = base
            done += 1
        msg = f"Updated {done} mesh(es) from the model" + (f"; {added} new mesh(es) need skinning" if added else "")
        gone = [n for n in old if n not in {o.name for o in new}]
        if gone:
            msg += f"; kept {len(gone)} mesh(es) the model no longer has: {', '.join(gone[:4])}"
        self.report({"INFO"}, msg)
        return {"FINISHED"}


def transfer_skin(src, dst):
    """Give dst the skin weights (nearest surface), armature modifier and parent of src."""
    dst.parent = src.parent
    dst.matrix_parent_inverse = src.matrix_parent_inverse.copy()
    for g in src.vertex_groups:
        if g.name not in dst.vertex_groups:
            dst.vertex_groups.new(name=g.name)
    dt = dst.modifiers.new("GMS_Weights", "DATA_TRANSFER")
    dt.object = src
    dt.use_vert_data = True
    dt.data_types_verts = {"VGROUP_WEIGHTS"}
    dt.vert_mapping = "POLYINTERP_NEAREST"
    dt.layers_vgroup_select_src = "ALL"
    dt.layers_vgroup_select_dst = "NAME"
    with bpy.context.temp_override(object=dst, active_object=dst):
        bpy.ops.object.modifier_apply(modifier=dt.name)
    for m in src.modifiers:
        if m.type == "ARMATURE":
            am = dst.modifiers.new(m.name, "ARMATURE")
            am.object = m.object
            am.use_vertex_groups = True


classes = (GAS_OT_update_rig_mesh,)
