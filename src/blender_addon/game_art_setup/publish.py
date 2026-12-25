"""Publish from Blender: save, export the open asset file into its Export folder (here, on Blender's main thread),
then hand it to gms_core.publish (record, activity, Unreal import) in a worker thread.

<Asset>.blend publishes the mesh: the EXPORT_ collection's Low meshes, or, while Low is still empty, the Blockout
collection as a placeholder under the same name (Unreal gets SM_<Asset> right away; the finished mesh later
reimports over it, so level placements keep working). Skeletal assets: <Asset>.blend (model only) publishes a
static SM_<Asset> placeholder until the rig file has been published; <Asset>_Rig.blend publishes SK_<Asset> with its
skeleton. Animations/<Asset>_Anim.blend publishes one FBX per action.
<Asset>_Tex.blend publishes the mesh with its materials (the model's, linked) and every image those materials use
(T_<Set>_<Map>); trim sheet slots are sent as the trim sheet's own Unreal material.
Environment step files have no Publish: their sublevel is synced with Unreal (Sync Level)."""
import os

import bpy
from bpy.props import StringProperty

from .common import (COLL_BLOCKOUT, current_entity, forget_current, log, notify, project_root, props_dialog, redraw,
                     run_async, user_name)
from .export import COLLISION_RE, export_actions_to, export_mesh_to, mesh_checks, the_armature
from .gms_core import layout, model, publish
from .scene import configure_exporter, find_export_collection

PLACEHOLDER_COLL = "GMS_Placeholder_Export"


# ---------------------------------------------------------------------------
# What the open file publishes
# ---------------------------------------------------------------------------
def current_parts():
    """(asset_dir, [parts]) the open file publishes: mesh for the model / rig file, mesh + textures for the
    Texturing file, anims for the animation file; (None, []) otherwise."""
    if not bpy.data.filepath:
        return None, []
    ed, tasks = model.file_tasks(bpy.data.filepath)
    if not ed or model.entity_kind(ed) != "asset" or not tasks:
        return None, []
    parts = publish.parts_of_task(ed, tasks[0])
    return (ed, parts) if parts else (None, [])


def current_part():
    """(asset_dir, the open file's first part) or (None, "")."""
    ed, parts = current_parts()
    return (ed, parts[0]) if parts else (None, "")


def _is_tex_file(asset_dir):
    return bool(bpy.data.filepath) and model.file_tasks(bpy.data.filepath)[1] == ["TEX"]


def _meshes(coll):
    return [o for o in coll.all_objects if o.type == "MESH" and not COLLISION_RE.match(o.name)] if coll else []


def low_meshes():
    if _is_tex_file(None):
        from .texturing import tex_objects
        return [o for o in tex_objects(bpy.context.scene) if not COLLISION_RE.match(o.name)]
    return _meshes(find_export_collection())


def blockout_meshes():
    return _meshes(bpy.data.collections.get(COLL_BLOCKOUT))


def _is_model_file(asset_dir):
    return bool(bpy.data.filepath) and model.file_tasks(bpy.data.filepath)[1] == ["MDL"]


def will_be_placeholder():
    """True when Publish would send a placeholder: the blockout (Low empty), or a character's model before its rig."""
    asset_dir, _data = current_entity()
    if asset_dir and _is_model_file(asset_dir) and model.is_skeletal(model.entity_data(asset_dir)):
        return not os.path.isfile(model.rig_file(asset_dir)) and bool(low_meshes() or blockout_meshes())
    return not low_meshes() and bool(blockout_meshes())


def bounds(objs):
    """World-space bounding box {"min", "max"} of objects (metres), or None."""
    from mathutils import Vector
    pts = [o.matrix_world @ Vector(c) for o in objs for c in o.bound_box]
    if not pts:
        return None
    return {"min": [round(min(p[i] for p in pts), 4) for i in range(3)],
            "max": [round(max(p[i] for p in pts), 4) for i in range(3)]}


def _export_placeholder(name, mesh_type, out_path, objs=None):
    """Export meshes (default: the Blockout) as <engine name>.fbx with the pipeline's exporter settings."""
    old = bpy.data.collections.get(PLACEHOLDER_COLL)
    if old is not None:
        bpy.data.collections.remove(old)
    tmp = bpy.data.collections.new(PLACEHOLDER_COLL)
    bpy.context.scene.collection.children.link(tmp)
    try:
        for o in (objs if objs is not None else blockout_meshes()):
            tmp.objects.link(o)
        configure_exporter(tmp, model.engine_asset_name(name, mesh_type))
        return export_mesh_to(tmp, out_path)
    finally:
        bpy.data.collections.remove(tmp)


def export_open_file(asset_dir, part, out_dir):
    """Write the open file's publish into out_dir (the asset's Export folder).
    Returns {"files": [paths], "validation": {"errors", "warnings"}, "source", "placeholder", "bounds"}."""
    if _is_tex_file(asset_dir):
        return _export_tex_file(asset_dir, part, out_dir)
    from .texturing import checker_suspended, trim_ue_paths
    with checker_suspended(bpy.context):        # the UV checker is never published
        out = _export_work_file(asset_dir, part, out_dir)
        if part == "mesh":
            out["trims"] = trim_ue_paths(low_meshes() or blockout_meshes(), project_root())
    return out


def _export_tex_file(asset_dir, part, out_dir):
    """Texturing file: the mesh with this file's materials, or every map they use."""
    from .texturing import export_maps, tex_objects, trim_ue_paths
    data = model.entity_data(asset_dir)
    errors, warnings, files, inputs, out = [], [], [], [], {}
    scene = bpy.context.scene
    if part == "textures":
        from .scene import build_materials_for_asset
        build_materials_for_asset(asset_dir, scene.get("gas_use_ao", False))    # Painter's latest maps wired in
        files, sets, inputs, warnings = export_maps(scene, out_dir)
        val = publish.validate_textures(sets, int(data.get("texture_size") or 0))
        errors, warnings = val["errors"], warnings + val["warnings"]
    elif part == "mesh":
        objs = tex_objects(scene)
        name = model.entity_name(asset_dir, data)
        mesh_type = data.get("mesh_type", "static").upper()
        if not [o for o in objs if not COLLISION_RE.match(o.name)]:
            errors.append("The model's Low collection is empty: publish the placeholder from the model file.")
        else:
            out_path = os.path.join(out_dir, model.engine_asset_name(name, mesh_type) + ".fbx")
            if _export_placeholder(name, mesh_type, out_path, objs):
                files.append(out_path)
            else:
                errors.append("The FBX exporter wrote no file.")
            out["bounds"] = bounds([o for o in objs if not COLLISION_RE.match(o.name)])
            out["trims"] = trim_ue_paths(objs, project_root())
            inputs.append(model.asset_file(asset_dir))       # a model change makes this publish out of date
    out.update({"files": files, "validation": {"errors": errors, "warnings": warnings}, "source": bpy.data.filepath,
                "placeholder": False, "inputs": inputs})
    return out


def _export_work_file(asset_dir, part, out_dir):
    errors, warnings, files = [], [], []
    data = model.entity_data(asset_dir)
    name = model.entity_name(asset_dir, data)
    mesh_type = data.get("mesh_type", "static").upper()
    placeholder, box = False, None
    os.makedirs(out_dir, exist_ok=True)
    skeletal = mesh_type == "SKELETAL"
    if part == "mesh" and skeletal and _is_model_file(asset_dir):
        rec = publish.record(asset_dir, "mesh", data)
        objs = low_meshes() or blockout_meshes()
        if os.path.isfile(model.rig_file(asset_dir)):
            errors.append(f"{name} has a rig file: the mesh is published from "
                          f"{os.path.basename(model.rig_file(asset_dir))}. Open it, use Update Mesh from Model, and "
                          "publish there.")
        elif rec and not rec.get("placeholder"):
            errors.append(f"{name} is a skeletal mesh now: its mesh is published from "
                          f"{os.path.basename(model.rig_file(asset_dir))}. Start Rigging, then publish there.")
        elif not objs:
            errors.append("Nothing to publish: the Low and Blockout collections have no mesh.")
        else:
            # no rig yet: the model goes to Unreal as a static SM_ placeholder
            placeholder, box = True, bounds(objs)
            out_path = os.path.join(out_dir, model.engine_asset_name(name, "STATIC") + ".fbx")
            if _export_placeholder(name, "STATIC", out_path, objs):
                files.append(out_path)
            else:
                errors.append("The FBX exporter wrote no file.")
    elif part == "mesh":
        coll = find_export_collection()
        engine = model.engine_asset_name(name, mesh_type)
        out_path = os.path.join(out_dir, engine + ".fbx")
        low = low_meshes()
        if coll is not None and low:
            e, w = mesh_checks(coll, mesh_type == "SKELETAL")
            errors += e
            warnings += w
            if not errors:
                if export_mesh_to(coll, out_path):
                    files.append(out_path)
                else:
                    errors.append("The FBX exporter wrote no file.")
            box = bounds(low)
        elif blockout_meshes():
            if skeletal:
                errors.append("The Low collection of this rig file is empty: use Update Mesh from Model.")
            else:
                placeholder = True
                box = bounds(blockout_meshes())
                if _export_placeholder(name, mesh_type, out_path):
                    files.append(out_path)
                else:
                    errors.append("The FBX exporter wrote no file.")
        else:
            errors.append("Nothing to publish: the Low and Blockout collections have no mesh.")
    elif part == "anims":
        arm = the_armature(bpy.context)
        if arm is None:
            errors.append("The Animation file needs exactly one armature.")
        else:
            files += export_actions_to(bpy.context, arm, name, os.path.join(out_dir, layout.ANIM_EXPORT_DIR))
            if not files:
                errors.append("There are no actions to publish.")
    else:
        errors.append("This file has nothing to publish.")
    return {"files": files, "validation": {"errors": errors, "warnings": warnings}, "source": bpy.data.filepath,
            "placeholder": placeholder, "bounds": box}


# ---------------------------------------------------------------------------
# Publish button
# ---------------------------------------------------------------------------
_busy = set()


class GAS_OT_publish(bpy.types.Operator):
    """Publish: save, check and export this file into the asset's Export folder, and import it into your Unreal.
    While the Low collection is empty, the Blockout goes to Unreal as a placeholder under the final name.
    Check the Export folder in to share it"""
    bl_idname = "gameart.publish"
    bl_label = "Publish"

    comment: StringProperty(name="What changed", description="Optional note shown in GM's Screen's Activity")

    @classmethod
    def poll(cls, context):
        return bool(current_parts()[1])

    def invoke(self, context, event):
        _d, parts = current_parts()
        title = "Publish placeholder (Blockout)" if parts == ["mesh"] and will_be_placeholder() else \
            "Publish " + " and ".join(publish.PART_LABEL.get(p, "").lower() for p in parts)
        return props_dialog(context, self, 420, title, "Publish")

    def execute(self, context):
        asset_dir, parts = current_parts()
        root = project_root()
        if not asset_dir or not root:
            self.report({"ERROR"}, "Open an asset's Blender file first")
            return {"CANCELLED"}
        if any((asset_dir, p) in _busy for p in parts):
            self.report({"WARNING"}, "This asset is already publishing")
            return {"CANCELLED"}
        if bpy.data.is_dirty:
            bpy.ops.wm.save_mainfile()
        try:
            outs = {p: export_open_file(asset_dir, p, model.export_dir(asset_dir)) for p in parts}
        except Exception as e:  # noqa: BLE001
            self.report({"ERROR"}, f"Export failed: {e}")
            return {"CANCELLED"}
        from .thumbs import publish_picture
        publish_picture()                    # GM's Screen shows what was just published
        for p in parts:
            _busy.add((asset_dir, p))
        comment, user = self.comment, user_name(root)
        task = model.file_tasks(bpy.data.filepath)[1][0]
        label = f"{model.entity_name(asset_dir)} " + " and ".join(publish.PART_LABEL[p].lower() for p in parts)
        open_file = bpy.data.filepath
        here = "mesh" in parts and task in ("MDL", "TEX")     # this open file may hold the library entry

        def work():
            return publish.publish_task(root, asset_dir, task, comment, user,
                                        exporter=lambda _r, _d, p: outs[p], log=log, library=not here)

        def done(res, err):
            for p in parts:
                _busy.discard((asset_dir, p))
            forget_current()
            redraw()
            if err is not None:
                notify(f"{label}: publish failed.\n{err}", "ERROR")
            elif not res.get("ok"):
                notify(f"{label}: not published.\n" + "\n".join(res.get("errors") or [res.get("message", "")]),
                       "ERROR")
            else:
                if here and bpy.data.filepath == open_file:
                    _library_after_publish(root, asset_dir, open_file)
                lines = [f"{label}: {res['message']}"] + ([res["unreal"]] if res.get("unreal") else [])
                notify("\n".join(lines), "INFO" if not res.get("warnings") else "ERROR")
        run_async(work, done)
        self.report({"INFO"}, f"Publishing {label}…")
        return {"FINISHED"}


def _library_after_publish(root, asset_dir, open_file):
    """The library entry after a mesh publish: refreshed (or removed) in the open file here, the other work file
    in background Blender."""
    from .library import make_preview, needs_update, update_entry
    fresh = publish.fresh_parts(asset_dir)
    entry, _p = update_entry(root, asset_dir)
    if entry is not None:
        make_preview(entry)
    bpy.ops.wm.save_mainfile()
    publish.refresh_fingerprints(asset_dir, fresh)
    if needs_update(asset_dir, skip=(open_file,)):
        run_async(lambda: publish.update_library(root, asset_dir, log, skip=(open_file,)), lambda _r, _e: None)


def publishing(asset_dir, part):
    return (asset_dir, part) in _busy


def status_of_open_file():
    """(state, tooltip) of the open file's publish, or ("", "")."""
    asset_dir, parts = current_parts()
    if not parts:
        return "", ""
    _d, data = current_entity()
    task = model.file_tasks(bpy.data.filepath)[1][0]
    state = publish.task_state(asset_dir, task, data)        # only this file's own saves count (as in GM's Screen)
    return state, publish.task_tip(asset_dir, task, data, state=state)


classes = (GAS_OT_publish,)
