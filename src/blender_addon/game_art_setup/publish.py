"""Publish from Blender: save, export the open asset file into its Export folder (here, on Blender's main thread),
then hand it to gms_core.publish (record, activity, Unreal import) in a worker thread.

<Asset>.blend publishes the mesh: the EXPORT_ collection's Low meshes, or, while Low is still empty, the Blockout
collection as a placeholder under the same name (Unreal gets SM_<Asset> right away; the finished mesh later
reimports over it, so level placements keep working). Animations/<Asset>_Anim.blend publishes one FBX per action.
<Env>.blend has no Publish: its level is synced with Unreal (Sync Level)."""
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
def current_part():
    """(asset_dir, part) the open file publishes: ("…", "mesh") for <Asset>.blend, "anims" for the animation file;
    (None, "") otherwise."""
    if not bpy.data.filepath:
        return None, ""
    ed, tasks = model.file_tasks(bpy.data.filepath)
    if not ed or model.entity_kind(ed) != "asset" or not tasks:
        return None, ""
    part = publish.part_of(tasks[0])
    return (ed, part) if part in ("mesh", "anims") else (None, "")


def _meshes(coll):
    return [o for o in coll.all_objects if o.type == "MESH" and not COLLISION_RE.match(o.name)] if coll else []


def low_meshes():
    return _meshes(find_export_collection())


def blockout_meshes():
    return _meshes(bpy.data.collections.get(COLL_BLOCKOUT))


def will_be_placeholder():
    """True when Publish would send the blockout (Low is empty, Blockout has meshes)."""
    return not low_meshes() and bool(blockout_meshes())


def bounds(objs):
    """World-space bounding box {"min", "max"} of objects (metres), or None."""
    from mathutils import Vector
    pts = [o.matrix_world @ Vector(c) for o in objs for c in o.bound_box]
    if not pts:
        return None
    return {"min": [round(min(p[i] for p in pts), 4) for i in range(3)],
            "max": [round(max(p[i] for p in pts), 4) for i in range(3)]}


def _export_placeholder(name, mesh_type, out_path):
    """Export the Blockout meshes as <engine name>.fbx with the pipeline's exporter settings."""
    old = bpy.data.collections.get(PLACEHOLDER_COLL)
    if old is not None:
        bpy.data.collections.remove(old)
    tmp = bpy.data.collections.new(PLACEHOLDER_COLL)
    bpy.context.scene.collection.children.link(tmp)
    try:
        for o in blockout_meshes():
            tmp.objects.link(o)
        configure_exporter(tmp, model.engine_asset_name(name, mesh_type))
        return export_mesh_to(tmp, out_path)
    finally:
        bpy.data.collections.remove(tmp)


def export_open_file(asset_dir, part, out_dir):
    """Write the open file's publish into out_dir (the asset's Export folder).
    Returns {"files": [paths], "validation": {"errors", "warnings"}, "source", "placeholder", "bounds"}."""
    errors, warnings, files = [], [], []
    data = model.entity_data(asset_dir)
    name = model.entity_name(asset_dir, data)
    mesh_type = data.get("mesh_type", "static").upper()
    placeholder, box = False, None
    os.makedirs(out_dir, exist_ok=True)
    if part == "mesh":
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
            if mesh_type == "SKELETAL":
                errors.append("The Low collection is empty. Skeletal assets publish their finished, rigged mesh "
                              "(a blockout placeholder only works for static meshes).")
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
        return bool(current_part()[1])

    def invoke(self, context, event):
        _d, part = current_part()
        title = "Publish placeholder (Blockout)" if part == "mesh" and will_be_placeholder() else \
            f"Publish {publish.PART_LABEL.get(part, '').lower()}"
        return props_dialog(context, self, 420, title, "Publish")

    def execute(self, context):
        asset_dir, part = current_part()
        root = project_root()
        if not asset_dir or not root:
            self.report({"ERROR"}, "Open an asset's Blender file first")
            return {"CANCELLED"}
        if (asset_dir, part) in _busy:
            self.report({"WARNING"}, "This asset is already publishing")
            return {"CANCELLED"}
        if bpy.data.is_dirty:
            bpy.ops.wm.save_mainfile()
        try:
            out = export_open_file(asset_dir, part, model.export_dir(asset_dir))
        except Exception as e:  # noqa: BLE001
            self.report({"ERROR"}, f"Export failed: {e}")
            return {"CANCELLED"}
        _busy.add((asset_dir, part))
        comment, user = self.comment, user_name(root)
        label = f"{model.entity_name(asset_dir)} {publish.PART_LABEL[part].lower()}"

        def work():
            return publish.publish(root, asset_dir, part, comment, user, exporter=lambda *_a: out, log=log)

        def done(res, err):
            _busy.discard((asset_dir, part))
            forget_current()
            redraw()
            if err is not None:
                notify(f"{label}: publish failed.\n{err}", "ERROR")
            elif not res.get("ok"):
                notify(f"{label}: not published.\n" + "\n".join(res.get("errors") or [res.get("message", "")]),
                       "ERROR")
            else:
                lines = [f"{label}: {res['message']}"] + ([res["unreal"]] if res.get("unreal") else [])
                notify("\n".join(lines), "INFO" if not res.get("warnings") else "ERROR")
        run_async(work, done)
        self.report({"INFO"}, f"Publishing {label}…")
        return {"FINISHED"}


def publishing(asset_dir, part):
    return (asset_dir, part) in _busy


def status_of_open_file():
    """(state, tooltip) of the open file's publish, or ("", "")."""
    asset_dir, part = current_part()
    if not part:
        return "", ""
    _d, data = current_entity()
    return publish.status(asset_dir, part, data), publish.status_tip(asset_dir, part, data)


classes = (GAS_OT_publish,)
