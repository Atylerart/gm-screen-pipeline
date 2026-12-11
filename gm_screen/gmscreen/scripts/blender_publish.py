"""Run inside background Blender by GM's Screen's publisher, with the work file open:
    blender -b --factory-startup <work.blend> --python blender_publish.py -- <job.json>

job: {"root", "entity_dir", "task", "kind", "name", "out_dir"}
Writes the publish files into out_dir (a staging folder next to the version folders, so relative links in the
saved .blend stay right once it is copied into v### and latest), checks them, and prints one line
"GMS_RESULT {json}": {"ok", "files": [[name, path, role]], "validation": {"errors", "warnings"}, "error"?}.

Never changes the work file or the asset's Export folder.
"""
import json
import os
import re
import sys
import traceback

import bpy

COLLISION_RE = re.compile(r"^U(CX|BX|SP|CP)_(.+?)(_\d+)?$")


def result(ok, **kw):
    kw["ok"] = ok
    print("GMS_RESULT " + json.dumps(kw), flush=True)


def export_collection():
    for c in bpy.data.collections:
        if c.name.startswith("EXPORT_") and c.library is None:
            return c
    return None


def mesh_checks(coll, errors, warnings, skeletal):
    obs = list(coll.all_objects)
    meshes = [o for o in obs if o.type == "MESH" and not COLLISION_RE.match(o.name)]
    if not meshes:
        errors.append(f"{coll.name} has no mesh")
        return
    names = {o.name for o in meshes}
    for o in obs:
        m = COLLISION_RE.match(o.name)
        if m and m.group(2) not in names:
            warnings.append(f"Collision {o.name} matches no render mesh")
    for o in meshes:
        if any(abs(s - 1.0) > 1e-4 for s in o.scale):
            warnings.append(f"{o.name}: scale not applied ({', '.join(f'{s:g}' for s in o.scale)})")
        if not o.data.uv_layers:
            warnings.append(f"{o.name}: no UV map")
        if not o.material_slots or not any(s.material for s in o.material_slots):
            warnings.append(f"{o.name}: no material (Unreal needs one per texture set)")
        if not o.data.polygons:
            errors.append(f"{o.name}: empty mesh")
    if skeletal and not any(o.type == "ARMATURE" for o in obs):
        errors.append(f"{coll.name}: skeletal asset without an armature")


def export_mesh(coll, out_dir, errors):
    if not len(coll.exporters):
        errors.append(f"{coll.name} has no exporter (use Apply Engine in the Pipeline panel)")
        return ""
    ex = coll.exporters[0]
    old = ex.filepath
    ext = os.path.splitext(old)[1] or ".fbx"
    out = os.path.join(out_dir, coll.name[len("EXPORT_"):] + ext)
    ep = ex.export_properties
    if coll.name.startswith("EXPORT_SM_") and getattr(ep, "apply_scale_options", "") == "FBX_SCALE_ALL":
        ep.apply_scale_options = "FBX_SCALE_NONE"   # same upgrade as Export Mesh (1.3.1)
    try:
        ex.filepath = out
        with bpy.context.temp_override(collection=coll):
            bpy.ops.collection.export_all()
    finally:
        ex.filepath = old
    if not os.path.isfile(out):
        errors.append("The mesh export wrote no file")
        return ""
    return out


def export_actions(name, out_dir, errors):
    arms = [o for o in bpy.context.scene.objects if o.type == "ARMATURE" and o.library is None]
    if len(arms) != 1:
        errors.append(f"Expected one armature in the ANIM file, found {len(arms)}")
        return []
    arm = arms[0]
    actions = [a for a in bpy.data.actions if a.library is None and (a.users or a.use_fake_user)]
    if not actions:
        errors.append("No actions to publish")
        return []
    if arm.animation_data is None:
        arm.animation_data_create()
    view = bpy.context.view_layer
    for o in view.objects:
        o.select_set(False)
    arm.select_set(True)
    view.objects.active = arm
    anim_dir = os.path.join(out_dir, "Anim")
    os.makedirs(anim_dir, exist_ok=True)
    files = []
    for act in actions:
        arm.animation_data.action = act
        a, b = act.frame_range
        bpy.context.scene.frame_start, bpy.context.scene.frame_end = int(a), int(b)
        clip = act.name if act.name.startswith("AS_") else f"AS_{name}_{act.name}"
        clip = re.sub(r"[^A-Za-z0-9_]", "_", clip)
        path = os.path.join(anim_dir, clip + ".fbx")
        bpy.ops.export_scene.fbx(
            filepath=path, use_selection=True, object_types={"ARMATURE"},
            apply_unit_scale=True, apply_scale_options="FBX_SCALE_ALL",
            axis_forward="-Z", axis_up="Y", add_leaf_bones=False,
            use_armature_deform_only=True, bake_anim=True, bake_anim_use_all_bones=True,
            bake_anim_use_nla_strips=False, bake_anim_use_all_actions=False,
            bake_anim_force_startend_keying=True, bake_anim_step=1.0, bake_anim_simplify_factor=0.0)
        files.append(path)
    return files


def link_checks(root, warnings):
    """Layouts and asset files should link published assets, not someone's work file."""
    try:        # the project's folder layout (GM's Screen > Settings > Folder Layout); defaults if none
        with open(os.path.join(root, ".gmscreen", "layout.json"), encoding="utf-8") as f:
            names = (json.load(f) or {}).get("names") or {}
    except (OSError, ValueError, AttributeError):
        names = {}
    pub_name = names.get("publish") or "Publish"
    work_dirs = {(names.get("MDL") or "MDL").upper(), (names.get("RIG") or "RIG").upper()}
    for lib in bpy.data.libraries:
        p = os.path.normcase(os.path.abspath(bpy.path.abspath(lib.filepath)))
        parts = os.path.normpath(p).split(os.sep)
        if not os.path.isfile(p):
            warnings.append(f"Missing linked file: {lib.filepath}")
        elif os.path.normcase(pub_name) not in parts and os.path.basename(os.path.dirname(p)).upper() in work_dirs:
            warnings.append(f"Links a work file instead of a publish: {os.path.basename(p)}")


def save_copy(out_dir, filename):
    path = os.path.join(out_dir, filename)
    bpy.ops.wm.save_as_mainfile(filepath=path, copy=True, relative_remap=True, compress=True, check_existing=False)
    return path


def main():
    job = json.load(open(sys.argv[sys.argv.index("--") + 1], encoding="utf-8"))
    task, name, out_dir, kind = job["task"], job["name"], job["out_dir"], job["kind"]
    errors, warnings, files = [], [], []
    os.makedirs(out_dir, exist_ok=True)
    if kind == "asset" and task in ("MDL", "RIG"):
        coll = export_collection()
        if coll is None:
            errors.append("No EXPORT_ collection in the file")
        else:
            skeletal = coll.name.startswith("EXPORT_SK_")
            mesh_checks(coll, errors, warnings, skeletal)
            if not errors:
                out = export_mesh(coll, out_dir, errors)
                if out:
                    files.append([os.path.basename(out), out, "mesh"])
    elif kind == "asset" and task == "ANIM":
        for p in export_actions(name, out_dir, errors):
            files.append(["Anim/" + os.path.basename(p), p, "anim"])
    link_checks(job["root"], warnings)
    if not errors:
        b = save_copy(out_dir, f"{name}_{task}.blend")
        files.insert(0, [os.path.basename(b), b, "blend"])
    result(not errors, files=files, validation={"errors": errors, "warnings": warnings})


try:
    main()
except Exception as e:  # noqa: BLE001
    traceback.print_exc()
    result(False, error=f"{type(e).__name__}: {e}", validation={"errors": [str(e)], "warnings": []})
