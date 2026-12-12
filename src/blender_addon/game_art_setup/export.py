"""Exports for Unreal: the export collection's mesh and one FBX per action. Used by Export Mesh / Export Animations
(this person's .local/Export, for Live update UE) and by Publish (into the publish)."""
import os
import re

import bpy

from .common import current_asset, log, update_entity
from .gms_core import model
from .scene import find_export_collection
from .gms_core.util import now_iso, rel

COLLISION_RE = re.compile(r"^U(CX|BX|SP|CP)_(.+?)(_\d+)?$")


def collision_problems(coll):
    """UCX_/UBX_/USP_/UCP_ objects must be named <prefix>_<render mesh name>_## (Unreal's rule)."""
    meshes = {ob.name for ob in coll.all_objects if ob.type == "MESH" and not COLLISION_RE.match(ob.name)}
    return [f"Collision {ob.name} matches no render mesh" for ob in coll.all_objects
            if COLLISION_RE.match(ob.name) and COLLISION_RE.match(ob.name).group(2) not in meshes]


def mesh_checks(coll, skeletal):
    """(errors, warnings) for publishing the export collection."""
    errors, warnings = [], []
    obs = list(coll.all_objects)
    meshes = [o for o in obs if o.type == "MESH" and not COLLISION_RE.match(o.name)]
    if not meshes:
        return [f"{coll.name} has no mesh."], []
    warnings += collision_problems(coll)
    for o in meshes:
        if any(abs(s - 1.0) > 1e-4 for s in o.scale):
            warnings.append(f"{o.name}: scale not applied ({', '.join(f'{s:g}' for s in o.scale)}).")
        if not o.data.uv_layers:
            warnings.append(f"{o.name}: no UV map.")
        if not any(s.material for s in o.material_slots):
            warnings.append(f"{o.name}: no material (Unreal needs one per texture set).")
        if not o.data.polygons:
            errors.append(f"{o.name}: empty mesh.")
    if skeletal and not any(o.type == "ARMATURE" for o in obs):
        errors.append(f"{coll.name}: a skeletal asset needs an armature.")
    return errors, warnings


def export_mesh_to(coll, out_path):
    """Run the collection's FBX exporter with another file name (the exporter keeps its own path)."""
    if not len(coll.exporters):
        from .scene import configure_exporter
        configure_exporter(coll, coll.name[len("EXPORT_"):])
    ex = coll.exporters[0]
    old = ex.filepath
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    try:
        ex.filepath = out_path
        with bpy.context.temp_override(collection=coll):
            bpy.ops.collection.export_all()
    finally:
        ex.filepath = old
    return out_path if os.path.isfile(out_path) else ""


def the_armature(context):
    arm = context.active_object if context.active_object and context.active_object.type == "ARMATURE" else None
    if arm is None:
        arms = [ob for ob in context.scene.objects if ob.type == "ARMATURE" and ob.library is None]
        arm = arms[0] if len(arms) == 1 else None
    return arm


def export_actions_to(context, arm, asset_name, out_dir):
    """One FBX per action: AS_<Asset>_<Action>.fbx (or the action name when it starts with AS_). Armature only,
    baked, deform bones, no leaf bones. Returns the files written."""
    actions = [a for a in bpy.data.actions if a.library is None and (a.users or a.use_fake_user)]
    os.makedirs(out_dir, exist_ok=True)
    if arm.animation_data is None:
        arm.animation_data_create()
    ad = arm.animation_data
    scene = context.scene
    old_action, old_range = ad.action, (scene.frame_start, scene.frame_end)
    old_sel = list(context.selected_objects)
    written = []
    try:
        for ob in context.selected_objects:
            ob.select_set(False)
        arm.select_set(True)
        context.view_layer.objects.active = arm
        for act in actions:
            ad.action = act
            a, b = act.frame_range
            scene.frame_start, scene.frame_end = int(a), int(b)
            clip = act.name if act.name.startswith("AS_") else f"AS_{asset_name}_{act.name}"
            path = os.path.join(out_dir, re.sub(r"[^A-Za-z0-9_]", "_", clip) + ".fbx")
            bpy.ops.export_scene.fbx(
                filepath=path, use_selection=True, object_types={"ARMATURE"},
                apply_unit_scale=True, apply_scale_options="FBX_SCALE_ALL",
                axis_forward="-Z", axis_up="Y", add_leaf_bones=False,
                use_armature_deform_only=True, bake_anim=True, bake_anim_use_all_bones=True,
                bake_anim_use_nla_strips=False, bake_anim_use_all_actions=False,
                bake_anim_force_startend_keying=True, bake_anim_step=1.0, bake_anim_simplify_factor=0.0)
            written.append(path)
    finally:
        ad.action = old_action
        scene.frame_start, scene.frame_end = old_range
        for ob in context.selected_objects:
            ob.select_set(False)
        for ob in old_sel:
            ob.select_set(True)
    return written


# ---------------------------------------------------------------------------
# Operators (exports for this person: <asset>/.local/Export)
# ---------------------------------------------------------------------------
def export_mesh(context, report):
    """Export the open asset's mesh to .local/Export and record it in asset.json. Returns the file or ""."""
    coll = find_export_collection()
    asset_dir, data = current_asset()
    if not coll or not asset_dir:
        report({"ERROR"}, "This file has no EXPORT_ collection (open an asset's MDL or RIG file).")
        return ""
    out = export_mesh_to(coll, os.path.join(model.export_dir(asset_dir), coll.name[len("EXPORT_"):] + ".fbx"))
    if not out:
        report({"ERROR"}, "The FBX exporter wrote no file.")
        return ""
    update_entity(asset_dir, lambda d: d.setdefault("exports", {}).__setitem__(
        "mesh", {"file": rel(out, asset_dir), "time": now_iso()}))
    problems = collision_problems(coll)
    if problems:
        report({"WARNING"}, f"Exported {os.path.basename(out)}. " + "; ".join(problems[:4]))
    else:
        report({"INFO"}, f"Exported {os.path.basename(out)}")
    return out


def export_anims(context, report):
    """Export every action to .local/Export/Anim. Returns the files."""
    asset_dir, data = current_asset()
    if not asset_dir:
        report({"ERROR"}, "Open an asset file first.")
        return []
    arm = the_armature(context)
    if arm is None:
        report({"ERROR"}, "Select the armature to export (this file has none, or several).")
        return []
    files = export_actions_to(context, arm, model.entity_name(asset_dir, data),
                              os.path.join(model.export_dir(asset_dir), "Anim"))
    if not files:
        report({"ERROR"}, "No actions to export.")
        return []
    update_entity(asset_dir, lambda d: d.setdefault("exports", {}).__setitem__(
        "anims", {"files": [rel(f, asset_dir) for f in files], "time": now_iso()}))
    report({"INFO"}, f"Exported {len(files)} animation(s)")
    log(f"Animations: {', '.join(os.path.basename(f) for f in files)}")
    return files


class GAS_OT_export_mesh(bpy.types.Operator):
    """Export the EXPORT_ collection as FBX with Unreal's settings into this asset's .local/Export folder (your own
    copy; Publish makes the shared one)"""
    bl_idname = "gameart.export_mesh"
    bl_label = "Export Mesh"

    def execute(self, context):
        if not bpy.data.filepath:
            self.report({"ERROR"}, "Save the file first.")
            return {"CANCELLED"}
        return {"FINISHED"} if export_mesh(context, self.report) else {"CANCELLED"}


class GAS_OT_export_anims(bpy.types.Operator):
    """Export each action as its own FBX (AS_<Asset>_<Action>.fbx) into .local/Export/Anim. In Unreal they import
    onto the asset's skeleton"""
    bl_idname = "gameart.export_anims"
    bl_label = "Export Animations"

    def execute(self, context):
        return {"FINISHED"} if export_anims(context, self.report) else {"CANCELLED"}


class GAS_OT_reset_exporter(bpy.types.Operator):
    """Set the export collection's FBX exporter back to the pipeline's Unreal settings"""
    bl_idname = "gameart.reset_exporter"
    bl_label = "Reset Exporter"

    def execute(self, context):
        from .scene import configure_exporter
        coll = find_export_collection()
        if not coll:
            self.report({"ERROR"}, "This file has no EXPORT_ collection.")
            return {"CANCELLED"}
        out = configure_exporter(coll, coll.name[len("EXPORT_"):])
        self.report({"INFO"}, f"Exporter reset: {out}")
        return {"FINISHED"}


classes = (GAS_OT_export_mesh, GAS_OT_export_anims, GAS_OT_reset_exporter)
