"""Make Asset from Selection: turn blockout pieces in an environment step file into an asset of that environment.

The pieces become the new asset's Blockout (in its own <Asset>.blend, made by a background Blender), and here they
are swapped for a linked copy of that asset, so the asset can be modelled and textured on its own while the
environment keeps using it (and Unreal gets it as a placeholder until the finished mesh is there)."""
import os
import shutil
import tempfile
import time

import bpy
from bpy.props import EnumProperty, StringProperty
from mathutils import Matrix, Vector

from .common import (ADDON_DIR, BREAKDOWN_COLL, current_env, forget_current, log, project_root, props_dialog,
                     set_task, user_name)
from .gms_core import apps, model
from .linking import place_asset

CATEGORY_ITEMS = [(c[0], c[1], "") for c in model.CATEGORIES if c[4] and c[2] == "STATIC"]


def pieces(context):
    """The selected meshes that belong to this file (not guides, not the scale reference)."""
    return [o for o in context.selected_objects
            if o.type == "MESH" and o.library is None and o.override_library is None
            and not (o.data and o.data.get("gms_scale_ref")) and not o.get("gas_scale_ref")]


def pivot_of(obs):
    """Bottom centre of the pieces' world bounds: the new asset's origin (where it stands on the ground)."""
    pts = [ob.matrix_world @ Vector(c) for ob in obs for c in ob.bound_box]
    lo = Vector((min(p.x for p in pts), min(p.y for p in pts), min(p.z for p in pts)))
    hi = Vector((max(p.x for p in pts), max(p.y for p in pts), max(p.z for p in pts)))
    return Vector(((lo.x + hi.x) / 2, (lo.y + hi.y) / 2, lo.z)), hi.z - lo.z


def write_pieces(obs, pivot, path):
    """Copies of the pieces, moved so pivot is the origin, into a GMS_Breakdown collection in a .blend of their own."""
    coll = bpy.data.collections.new(BREAKDOWN_COLL)
    move = Matrix.Translation(-pivot)
    copies = []
    for ob in obs:
        c = ob.copy()
        c.data = ob.data.copy()
        c.parent = None
        c.matrix_world = move @ ob.matrix_world
        coll.objects.link(c)
        copies.append(c)
    try:
        bpy.data.libraries.write(path, {coll}, path_remap="ABSOLUTE", fake_user=True)
    finally:
        for c in copies:
            mesh = c.data
            bpy.data.objects.remove(c)
            if mesh and mesh.users == 0:
                bpy.data.meshes.remove(mesh)
        bpy.data.collections.remove(coll)


def build_asset_file(cmd):
    """The new asset's <Asset>.blend, made by a background copy of this Blender (tests replace this)."""
    os.environ[apps.ADDON_PATH_ENV] = os.path.dirname(ADDON_DIR)
    res, tail = apps.run_blender_job(cmd, exe=bpy.app.binary_path or None)
    if not res or not res.get("ok"):
        raise RuntimeError((res or {}).get("error") or "Blender stopped without an answer:\n" + "\n".join(tail[-6:]))
    return res


class GAS_OT_make_asset(bpy.types.Operator):
    """Turn the selected pieces into an asset of this environment: makes Environments/<Env>/<Name> with its own
    Blender file (the pieces become its Blockout), then swaps the pieces here for a linked copy of the new asset.
    The asset gets its own Modeling and Texturing tasks, and Unreal gets it as a placeholder until it's modelled"""
    bl_idname = "gameart.make_asset"
    bl_label = "Make Asset from Selection"

    asset_name: StringProperty(name="Name", description="The new asset's name (letters, digits, _ and -)")
    category: EnumProperty(name="Category", items=CATEGORY_ITEMS, default="Prop")

    @classmethod
    def poll(cls, context):
        return bool(current_env()[0]) and bool(pieces(context))

    def invoke(self, context, event):
        active = context.active_object
        if not self.asset_name and active is not None:
            self.asset_name = "".join(ch for ch in active.name.split(".")[0] if ch.isalnum() or ch in "_-")
        return props_dialog(context, self, 420, "Make Asset from Selection", "Make Asset")

    def draw(self, context):
        col = self.layout.column()
        col.prop(self, "asset_name")
        col.prop(self, "category")
        n = len(pieces(context))
        col.label(text=f"{n} selected piece(s) become the asset's Blockout.", icon="INFO")
        col.label(text="Here they are swapped for a linked copy of the asset.")

    def execute(self, context):
        root = project_root()
        env_dir, data = current_env()
        obs = pieces(context)
        name = self.asset_name.strip()
        err = model.validate_name(name)
        if not root or not env_dir:
            self.report({"ERROR"}, "Open an environment step file first")
            return {"CANCELLED"}
        if err or not obs:
            self.report({"ERROR"}, err or "Select the pieces to turn into an asset")
            return {"CANCELLED"}
        try:
            asset_dir = model.create_asset(root, name, self.category, "STATIC", env=model.entity_name(env_dir, data),
                                           user=user_name(root))
        except FileExistsError:
            self.report({"ERROR"}, f"An asset named {name} already exists")
            return {"CANCELLED"}
        except (OSError, ValueError) as e:
            self.report({"ERROR"}, f"Could not create the asset: {e}")
            return {"CANCELLED"}
        pivot, height = pivot_of(obs)
        out = model.asset_file(asset_dir)
        tmp = os.path.join(tempfile.gettempdir(), f"gms_breakdown_{os.getpid()}_{int(time.time() * 1000)}.blend")
        try:
            write_pieces(obs, pivot, tmp)
            build_asset_file({"op": "build_asset_scene", "asset_dir": asset_dir, "out_file": out,
                              "approx_height": max(height, 0.1), "blockout_from": tmp})
        except Exception as e:  # noqa: BLE001  (nothing here changed: undo the new asset folder)
            shutil.rmtree(asset_dir, ignore_errors=True)
            self.report({"ERROR"}, f"Could not make {name}'s Blender file: {e}")
            return {"CANCELLED"}
        finally:
            if os.path.isfile(tmp):
                os.remove(tmp)
        set_task(asset_dir, "MDL", "wip", out)
        for ob in obs:
            bpy.data.objects.remove(ob)
        try:
            inst, _placeholder = place_asset(context, asset_dir, pivot)
        except ValueError as e:
            self.report({"ERROR"}, f"{name} was made, but placing it failed: {e}. Use Link Asset to place it.")
            return {"FINISHED"}
        for ob in context.selected_objects:
            ob.select_set(False)
        inst.select_set(True)
        context.view_layer.objects.active = inst
        if bpy.data.filepath:
            bpy.ops.wm.save_mainfile()
        forget_current()
        log(f"Made {name} from {len(obs)} piece(s): {out}")
        self.report({"INFO"}, f"Made {name} ({os.path.basename(out)}) and placed it here")
        return {"FINISHED"}


classes = (GAS_OT_make_asset,)
