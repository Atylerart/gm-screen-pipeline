"""Substance Painter from Blender: Open in Painter (the existing project, or bake meshes + job for a new one), materials from Painter's textures, and the
live texture reload (Blender picks up each Painter export)."""
import os

import bpy
from bpy.props import EnumProperty

from .common import (ADDON_DIR, COLL_HIGH, COLL_LOW, HIGH_SUFFIX, LOW_SUFFIX, VIEW_TRANSFORMS, current_asset,
                     current_task, log, project_root, redraw, set_task, update_entity)
from .gms_core import apps, layout, model
from .scene import build_materials_for_asset, ensure_material, set_view_transform

PLUGIN_FILE = os.path.join(ADDON_DIR, "painter_plugin", apps.PAINTER_PLUGIN_FILE)
CORE_DIR = os.path.join(ADDON_DIR, "gms_core")


def install_plugin():
    """Make sure Painter has the plugin and gms_core. Returns a note when it changed, else ""."""
    if not os.path.isfile(PLUGIN_FILE):
        return ""     # add-on installed without the plugin (GM's Screen's installer puts it in place)
    if apps.install_painter_plugin(PLUGIN_FILE, CORE_DIR):
        return "Painter plugin installed (restart Painter if it was open)"
    return ""


def meshes_in(coll):
    return [ob for ob in coll.all_objects if ob.type == "MESH"] if coll else []


def _bake_names(objs, suffix):
    """Names for the bake FBX: objects end in suffix (_low / _high, how Painter pairs them) and materials lose M_
    (Painter's texture set Crate exports T_Crate_BC for the material M_Crate). [(datablock, name to restore)]."""
    renamed = []

    def rename(idb, new):
        if idb.name == new or idb.library is not None:
            return
        old = idb.name
        try:
            idb.name = new
        except (AttributeError, RuntimeError):
            return
        renamed.append((idb, old))
    for ob in objs:
        if suffix and not (ob.name.endswith(suffix) or suffix + "_" in ob.name):
            rename(ob, ob.name + suffix)
        for s in ob.material_slots:
            m = s.material
            if m is not None and m.name.startswith(model.MATERIAL_PREFIX) and m.name not in [x.name for x, _o in
                                                                                             renamed]:
                base = model.material_base(m.name)
                if base not in bpy.data.materials:
                    rename(m, base)
    return renamed


def export_bake_fbx(objs, path, triangulate, suffix=""):
    """The objects as an FBX for Painter (through a temporary collection: in a Texturing file the model's
    collections are linked / overridden and share their names). Names are Painter's for the export only."""
    tmp = bpy.data.collections.new("GMS_Bake_Export")
    bpy.context.scene.collection.children.link(tmp)
    renamed = _bake_names(objs, suffix)
    try:
        for ob in objs:
            tmp.objects.link(ob)
        bpy.ops.export_scene.fbx(
            filepath=path, collection=tmp.name, use_selection=False, apply_unit_scale=True,
            apply_scale_options="FBX_SCALE_ALL", axis_forward="-Z", axis_up="Y", object_types={"MESH"},
            use_mesh_modifiers=True, mesh_smooth_type="FACE", use_triangles=triangulate, use_tspace=False,
            add_leaf_bones=False, bake_anim=False, path_mode="STRIP", embed_textures=False)
    finally:
        bpy.data.collections.remove(tmp)
        for idb, old in reversed(renamed):
            idb.name = old


def open_in_painter(context, report, launch=True):
    """Open the asset's Painter project as it is. Only when it has none yet: export Low / High for baking and let
    Painter make, bake and save <Asset>.spp. An existing project is never remade, reloaded or baked over. True on
    success. launch=False (background Blender): write the Painter job only; the caller starts Painter with it
    (apps.prepare_painter), so Painter isn't a child of a Blender that is about to quit."""
    asset_dir, data = current_asset()
    if not asset_dir:
        report({"ERROR"}, "Open an asset file first")
        return False
    if bpy.data.is_dirty:
        bpy.ops.wm.save_mainfile()
    name = model.entity_name(asset_dir, data)
    spp = model.painter_project(asset_dir, name)
    if os.path.isfile(spp):
        job = apps.write_painter_job(project_root(), asset_dir, "open")
        context.scene["gas_live_textures"] = True
        try:
            note = install_plugin()
            how = apps.painter_run_job(job) if launch else "Painter job written"
        except (OSError, RuntimeError) as e:
            report({"ERROR"}, str(e))
            return False
        report({"WARNING"} if note else {"INFO"}, f"{os.path.basename(spp)}: {how}" + (f". {note}" if note else ""))
        return True
    from .texturing import tree_collection
    low, high = tree_collection(context.scene, COLL_LOW), tree_collection(context.scene, COLL_HIGH)
    low_meshes, high_meshes = meshes_in(low), meshes_in(high)
    if not low_meshes:
        report({"ERROR"}, f"No meshes in the '{COLL_LOW}' collection")
        return False
    notes = []
    bare = [ob for ob in low_meshes if not any(s.material for s in ob.material_slots) and ob.library is None
            and ob.override_library is None]
    if bare:
        mat = ensure_material(model.material_name(name, data))
        for ob in bare:
            ob.data.materials.append(mat)
        notes.append(f"material '{mat.name}' given to {len(bare)} mesh(es) that had none")
    lows = {ob.name.removesuffix(LOW_SUFFIX) for ob in low_meshes}
    bad = [ob.name for ob in high_meshes if ob.name.split(HIGH_SUFFIX)[0] not in lows]
    if bad:
        notes.append("baking pairs <low name>_high with <low name>: rename " + ", ".join(bad[:4]))
    bake_dir = model.bake_dir(asset_dir)
    os.makedirs(bake_dir, exist_ok=True)
    os.makedirs(model.tex_export_dir(asset_dir), exist_ok=True)
    low_fbx = os.path.join(bake_dir, f"{name}_low.fbx")
    from .texturing import checker_suspended
    with checker_suspended(context):          # Painter's texture sets are the real materials, never the checker
        export_bake_fbx(low_meshes, low_fbx, triangulate=True, suffix=LOW_SUFFIX)
    high_fbx = ""
    if high_meshes:
        high_fbx = os.path.join(bake_dir, f"{name}_high.fbx")
        export_bake_fbx(high_meshes, high_fbx, triangulate=False, suffix=HIGH_SUFFIX)
    record_bake_opacity(asset_dir, low_meshes)
    job = apps.write_painter_job(project_root(), asset_dir, "bake", low_fbx, high_fbx)
    set_task(asset_dir, "TEX", "wip")
    context.scene["gas_live_textures"] = True
    try:
        note = install_plugin()
        if note:
            notes.append(note)
        how = apps.painter_run_job(job) if launch else "Painter job written"
    except (OSError, RuntimeError) as e:
        report({"ERROR"}, str(e))
        return False
    msg = f"{name}: low{' and high' if high_fbx else ''} exported, {how}"
    report({"WARNING"} if notes else {"INFO"}, msg + (". " + "; ".join(notes) if notes else ""))
    return True


BAKE_OPACITY_LABEL = "Painter: bake Opacity map from High mesh"
BAKE_OPACITY_TIP = ("When Painter creates this asset's project: add an Opacity channel to this material's texture "
                    "set, turn on the Opacity baker, and bake it from the High mesh with backfaces ignored and a short "
                    "ray distance (0.02), so thin cards only pick up their own high pieces. Painter exports the "
                    "opacity in the BaseColor alpha; Unreal then makes the material Masked and Two Sided. "
                    "An existing Painter project is not changed")


def asset_materials(meshes):
    """The materials on these meshes, in slot order, each once."""
    out = []
    for ob in meshes:
        for s in ob.material_slots:
            if s.material is not None and s.material not in out:
                out.append(s.material)
    return out


def low_materials(scene):
    """The materials on the Low meshes (one texture set each in Painter)."""
    from .texturing import tree_collection
    return asset_materials(meshes_in(tree_collection(scene, COLL_LOW)))


def record_bake_opacity(asset_dir, meshes):
    """asset.json "bake_opacity": the texture sets (materials without M_) ticked for an Opacity bake."""
    sets = sorted(model.material_base(m.name) for m in asset_materials(meshes) if m.get("gms_bake_opacity"))
    if sorted(model.entity_data(asset_dir).get("bake_opacity") or []) == sets:
        return sets

    def fn(d):
        if sets:
            d["bake_opacity"] = sets
        else:
            d.pop("bake_opacity", None)
    update_entity(asset_dir, fn)
    return sets


class GAS_OT_open_in_painter(bpy.types.Operator):
    """Open the asset's Painter project as it is. If it has none yet, the Low and High meshes are exported and Painter
    makes, bakes and saves it. An existing project is never remade or changed"""
    bl_idname = "gameart.open_in_painter"
    bl_label = "Open in Painter"

    def execute(self, context):
        return {"FINISHED"} if open_in_painter(context, self.report) else {"CANCELLED"}


class GAS_OT_build_material(bpy.types.Operator):
    """Wire Painter's exported textures (T_<Set>_BC / _N / _ORM / _E) into this Texturing file's material of the
    same name, like Unreal's material (rebuilds those materials' nodes)"""
    bl_idname = "gameart.build_material"
    bl_label = "Build Materials"

    def execute(self, context):
        asset_dir, _ = current_asset()
        if not asset_dir:
            self.report({"ERROR"}, "Open an asset file first")
            return {"CANCELLED"}
        sets = build_materials_for_asset(asset_dir, context.scene.get("gas_use_ao", False))
        if not sets:
            self.report({"WARNING"}, "No textures from Painter yet: save in Painter to export them")
            return {"CANCELLED"}
        self.report({"INFO"}, "Materials built: " + ", ".join(sets))
        return {"FINISHED"}


class GAS_OT_preview_look(bpy.types.Operator):
    """How colours look in the viewport. ACES 1.3 is closest to Unreal's default"""
    bl_idname = "gameart.preview_look"
    bl_label = "Preview Look"

    view: EnumProperty(name="View Transform", items=[(v, v, "") for v in VIEW_TRANSFORMS])

    def execute(self, context):
        self.report({"INFO"}, f"View transform: {set_view_transform(context.scene, self.view)}")
        return {"FINISHED"}


# ---------------------------------------------------------------------------
# Live textures: reload images Painter re-exported, rebuild materials when texture sets change
# ---------------------------------------------------------------------------
_live = {"stamp": None, "mtimes": {}}


def live_textures_tick():
    """Every 2 s. Never raises: an exception would stop Blender calling the timer, and live textures with it."""
    try:
        _live_textures()
    except Exception as e:  # noqa: BLE001
        if str(e) != _live.get("error"):        # once per different error, not every 2 s
            _live["error"] = str(e)
            log(f"Live textures: {e}")
    return 2.0


def _live_textures():
    scene = bpy.context.scene if bpy.context else None
    if scene is None or not scene.get("gas_live_textures", False):
        return
    asset_dir, _ = current_asset(max_age=5.0)
    if not asset_dir:
        return
    changed = False
    stamp_path = os.path.join(asset_dir, layout.PIPELINE_DIR, "last_export.json")
    try:
        stamp = os.path.getmtime(stamp_path)
    except OSError:
        stamp = None
    if stamp and stamp != _live["stamp"]:
        first = _live["stamp"] is None
        _live["stamp"] = stamp
        if not first and current_task() == "TEX":
            build_materials_for_asset(asset_dir, scene.get("gas_use_ao", False))
            changed = True
    seen = _live["mtimes"]                  # file times kept here, not on the images (linked images can't be edited)
    for img in bpy.data.images:
        if img.source != "FILE" or not img.filepath:
            continue
        path = os.path.normcase(os.path.normpath(bpy.path.abspath(img.filepath, library=img.library)))
        try:
            mt = os.path.getmtime(path)
        except OSError:
            continue
        if path not in seen:
            seen[path] = mt
        elif mt > seen[path] + 0.01:
            try:
                img.reload()
                seen[path] = mt
                changed = True
            except RuntimeError:
                pass      # still being written: next tick
    if changed:
        redraw()


def register_props():
    bpy.types.Material.gms_bake_opacity_ui = bpy.props.BoolProperty(
        name=BAKE_OPACITY_LABEL, description=BAKE_OPACITY_TIP,
        get=lambda m: bool(m.get("gms_bake_opacity", False)),
        set=lambda m, v: m.__setitem__("gms_bake_opacity", v))
    bpy.types.Scene.gas_live_textures_ui = bpy.props.BoolProperty(
        name="Live Textures", description="Reload textures in Blender each time Painter exports them",
        get=lambda s: bool(s.get("gas_live_textures", False)),
        set=lambda s, v: s.__setitem__("gas_live_textures", v))
    bpy.types.Scene.gas_use_ao_ui = bpy.props.BoolProperty(
        name="Multiply AO into Base Color", description="Off matches Unreal (AO only affects indirect light there)",
        get=lambda s: bool(s.get("gas_use_ao", False)), set=lambda s, v: s.__setitem__("gas_use_ao", v))


classes = (GAS_OT_open_in_painter, GAS_OT_build_material, GAS_OT_preview_look)


def register():
    register_props()
    if not bpy.app.timers.is_registered(live_textures_tick):
        bpy.app.timers.register(live_textures_tick, first_interval=2.0, persistent=True)


def unregister():
    if bpy.app.timers.is_registered(live_textures_tick):
        bpy.app.timers.unregister(live_textures_tick)
    for name in ("gas_live_textures_ui", "gas_use_ao_ui"):
        if hasattr(bpy.types.Scene, name):
            delattr(bpy.types.Scene, name)
    if hasattr(bpy.types.Material, "gms_bake_opacity_ui"):
        del bpy.types.Material.gms_bake_opacity_ui
