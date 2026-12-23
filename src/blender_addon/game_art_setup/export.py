"""Exports for Unreal: the export collection's mesh and one FBX per action, with collision and mesh checks.
Publish uses them to write the asset's Export folder."""
import os
import re

import bpy

from .common import COLL_HIGH, COLL_LOW, COLL_RIG, HIGH_SUFFIX, LOW_SUFFIX
from .gms_core import model
from .scene import configure_exporter, export_collection_name, find_export_collection

COLLISION_RE = re.compile(r"^U(CX|BX|SP|CP)_(.+?)(_\d+)?$")


def _local(name):
    return next((c for c in bpy.data.collections if c.name == name and c.library is None), None)


def _part(obj_name, base, asset):
    """What tells one Low mesh from the others: the user's name without _low, SM_ / SK_ and the asset's name."""
    n = obj_name.removesuffix(LOW_SUFFIX)
    for p in ("SM_", "SK_", base + "_", asset + "_"):
        if n.startswith(p):
            n = n[len(p):]
    n = re.sub(r"[^A-Za-z0-9_]", "_", n).strip("_")
    return n if n and n.lower() != asset.lower() else ""


def apply_object_names(asset_dir, data):
    """Industry names for the model file's meshes (assets made with them; older ones keep theirs): one Low mesh
    is SM_<Asset> (SK_ for characters), several are SM_<Asset>_<Part>; High meshes SM_<Asset>_high (with one Low
    mesh); collision UCX_<Low mesh>_## follows its mesh. Names already right are never touched. Returns renames."""
    if not model.prefixed(data):
        return []
    asset = model.entity_name(asset_dir, data)
    base = model.engine_asset_name(asset, data.get("mesh_type", "static"))
    low, high = _local(COLL_LOW), _local(COLL_HIGH)
    lows = sorted((o for o in (low.all_objects if low else []) if o.type == "MESH" and o.library is None
                   and not COLLISION_RE.match(o.name)), key=lambda o: o.name)
    want = {}
    if len(lows) == 1:
        want[lows[0]] = base
    else:
        for o in lows:
            if not o.name.startswith(base + "_"):
                want[o] = f"{base}_{_part(o.name, base, asset) or len(want) + 1:0>2}"
    done = []
    old_names = {}
    for o, new in want.items():
        if o.name != new and new not in bpy.data.objects:
            old_names[o.name] = new
            done.append((o.name, new))
            o.name = new
    exp = find_export_collection()
    for o in list(exp.all_objects) if exp else []:            # collision follows its render mesh
        m = COLLISION_RE.match(o.name)
        if m and m.group(2) in old_names:
            new = f"U{m.group(1)}_{old_names[m.group(2)]}{m.group(3) or '_00'}"
            if new not in bpy.data.objects:
                done.append((o.name, new))
                o.name = new
    if len(lows) == 1 and high is not None:
        highs = sorted((o for o in high.all_objects if o.type == "MESH" and o.library is None and
                        not o.name.startswith(base + HIGH_SUFFIX)), key=lambda o: o.name)
        taken = sum(1 for o in high.all_objects if o.name.startswith(base + HIGH_SUFFIX))
        for o in highs:
            new = base + HIGH_SUFFIX + (f"_{taken:02d}" if taken else "")
            if new not in bpy.data.objects:
                done.append((o.name, new))
                o.name = new
                taken += 1
    return done


def apply_export_collection_name(asset_dir, data):
    """Model file: the export collection is named for the mesh type (EXPORT_SM_<Asset> / EXPORT_SK_<Asset>, after
    the asset was changed to skeletal), with the matching exporter. Returns [(old, new)]."""
    exp = find_export_collection()
    name = model.entity_name(asset_dir, data)
    mesh_type = data.get("mesh_type", "static").upper()
    want = export_collection_name(name, mesh_type)
    if exp is None or exp.name == want or _local(want) is not None:
        return []
    old = exp.name
    exp.name = want
    configure_exporter(exp, model.engine_asset_name(name, mesh_type))
    return [(old, want)]


def apply_rig_names(asset_dir, data):
    """Rig file: the one armature is named root (Unreal then takes it as the root bone instead of adding one)."""
    rig = _local(COLL_RIG)
    arms = [o for o in (rig.all_objects if rig else []) if o.type == "ARMATURE" and o.library is None]
    if not model.prefixed(data) or len(arms) != 1 or arms[0].name == "root" or "root" in bpy.data.objects:
        return []
    old = arms[0].name
    arms[0].name = "root"
    return [(old, "root")]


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
# Operators
# ---------------------------------------------------------------------------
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


classes = (GAS_OT_reset_exporter,)
