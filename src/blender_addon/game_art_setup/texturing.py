"""Texturing in Blender, and the material tools of the model file.

Model file (<Asset>.blend):
  UV Checker       a checker material (10 cm squares, 1 m blocks at the project's texel density) to check UVs at
                   real-world scale. Toggling it off puts the model's materials back; it is never published.
  Load Trim Sheet  links a trim sheet's material (a Material asset's <Trim>_Tex.blend) so the model is built and UV'd
                   on it. It stays linked: a later change to the trim sheet shows up here.

Texturing file (<Asset>_Tex.blend):
  Links the model's export collection with a library override, so the mesh is always the model's (read-only) while
  the materials are set here (object-level slots). Trim sheet slots stay linked to the trim sheet (asked once when
  the file is made). Painter's maps (T_<Set>_BC / N / ORM / E) are wired into the material named after the set.
  Publish sends this file's mesh with these materials, and every image the materials use (export_maps)."""
import os
import shutil

import bpy
from bpy.props import BoolProperty, EnumProperty

from .common import (COLL_HIGH, COLL_REF, current_asset, current_entity, current_task, forget_current, log,
                     project_root, props_dialog, run_async, set_task)
from .gms_core import model, publish, ue_paths
from .gms_core.util import rel
from .scene import (build_materials_for_asset, ensure_collection, ensure_material, export_collection_name,
                    layer_collection, set_units, set_view_transform, tidy_fake_users)

CHECKER = "GMS_UVChecker"
CHECKER_PROP = "gms_checker_before"     # object -> the slot materials the checker replaced
SQUARE_M = 0.1                          # one checker square = 10 cm when the UVs are at the texel density target
TEX_SLOTS = "tex_slots"                 # asset.json: {object: [{"material", "file"}]} saved from the Texturing file


def tree_collection(scene, name):
    """A collection reachable from the scene by name (the scene's own, an override or a linked one)."""
    stack = list(scene.collection.children)
    while stack:
        c = stack.pop(0)
        if c.name == name:
            return c
        stack.extend(c.children)
    return None


def trim_dir_of(mat):
    """The trim sheet (Material asset) a linked material comes from, else ""."""
    lib = mat.library if mat is not None else None
    if lib is None:
        return ""
    path = bpy.path.abspath(lib.filepath, library=lib.library) if lib.library else bpy.path.abspath(lib.filepath)
    d = model.find_asset_dir(os.path.normpath(path))
    return d if d and model.is_trim_sheet(model.entity_data(d)) else ""


def trim_ue_paths(objs, root):
    """{slot material name: the trim sheet's Unreal material} for every trim slot on objs."""
    out = {}
    for ob in objs:
        for slot in getattr(ob, "material_slots", []):
            d = trim_dir_of(slot.material)
            if d and root:
                out[slot.material.name] = (f"{ue_paths.asset_ue_dir(root, d)}/"
                                           f"MI_{model.material_base(slot.material.name)}")
    return out


# ---------------------------------------------------------------------------
# UV checker (model file)
# ---------------------------------------------------------------------------
def checker_material(tex_size, density):
    """Checker in UV space: SQUARE_M squares and 1 m blocks when the UVs are at density px/m on a tex_size map."""
    mat = ensure_material(CHECKER)
    mat.use_fake_user = False
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()
    n, ln = nt.nodes, nt.links
    out = n.new("ShaderNodeOutputMaterial")
    out.location = (500, 0)
    bsdf = n.new("ShaderNodeBsdfPrincipled")
    bsdf.location = (250, 0)
    bsdf.inputs["Roughness"].default_value = 0.8
    uv = n.new("ShaderNodeTexCoord")
    uv.location = (-700, 0)
    per_tile_m = tex_size / float(density)          # metres one 0-1 UV tile covers at the target density
    fine = n.new("ShaderNodeTexChecker")
    fine.location = (-450, 150)
    fine.inputs["Scale"].default_value = per_tile_m / SQUARE_M
    fine.inputs["Color1"].default_value = (0.75, 0.75, 0.75, 1)
    fine.inputs["Color2"].default_value = (0.25, 0.25, 0.25, 1)
    coarse = n.new("ShaderNodeTexChecker")
    coarse.location = (-450, -150)
    coarse.inputs["Scale"].default_value = per_tile_m
    coarse.inputs["Color1"].default_value = (1.0, 0.55, 0.2, 1)
    coarse.inputs["Color2"].default_value = (0.3, 0.6, 1.0, 1)
    mix = n.new("ShaderNodeMix")
    mix.data_type = "RGBA"
    mix.blend_type = "MULTIPLY"
    mix.inputs["Factor"].default_value = 0.5
    mix.location = (0, 0)
    for c in (fine, coarse):
        ln.new(uv.outputs["UV"], c.inputs["Vector"])
    ln.new(fine.outputs["Color"], mix.inputs["A"])
    ln.new(coarse.outputs["Color"], mix.inputs["B"])
    ln.new(mix.outputs["Result"], bsdf.inputs["Base Color"])
    ln.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
    mat["gms_checker_scale"] = f"{int(SQUARE_M * 100)} cm squares, 1 m blocks at {density} px/m, {tex_size} px"
    return mat


def checker_on(context):
    return any(ob.get(CHECKER_PROP) is not None for ob in context.scene.objects)


def model_meshes(context):
    return [ob for ob in context.scene.objects if ob.type == "MESH" and ob.library is None and
            ob.override_library is None and not ob.get("gas_scale_ref") and
            not any(c.name == COLL_REF for c in ob.users_collection)]


def set_checker(context, on):
    """Put the checker on every model mesh (remembering their materials), or put their materials back."""
    n = 0
    if on:
        _d, data = current_asset()
        data = data or {}
        mat = checker_material(int(data.get("texture_size") or 2048),
                               int(data.get("texel_density_target") or model.TEXEL_DENSITY_TARGET))
        for ob in model_meshes(context):
            if ob.get(CHECKER_PROP) is not None:
                continue
            ob[CHECKER_PROP] = [s.material.name if s.material else "" for s in ob.material_slots] or [""]
            ob[CHECKER_PROP + "_lib"] = [s.material.library.filepath if s.material and s.material.library else ""
                                         for s in ob.material_slots] or [""]
            if not ob.material_slots:
                ob.data.materials.append(mat)
                ob[CHECKER_PROP] = []
            for s in ob.material_slots:
                s.material = mat
            n += 1
        return n
    for ob in context.scene.objects:
        before = ob.get(CHECKER_PROP)
        if before is None:
            continue
        libs = list(ob.get(CHECKER_PROP + "_lib") or [])
        before = list(before)
        if not before:                       # it had no slot: remove the one the checker added
            ob.data.materials.clear()
        for i, s in enumerate(ob.material_slots):
            name = before[i] if i < len(before) else ""
            lib = libs[i] if i < len(libs) else ""
            s.material = next((m for m in bpy.data.materials if m.name == name and
                               ((m.library.filepath if m.library else "") == lib)), None) if name else None
        del ob[CHECKER_PROP]
        if CHECKER_PROP + "_lib" in ob:
            del ob[CHECKER_PROP + "_lib"]
        n += 1
    return n


class checker_suspended:
    """with checker_suspended(context): the model's own materials are on (for exports), the checker comes back."""

    def __init__(self, context):
        self.context = context
        self.was = False

    def __enter__(self):
        self.was = checker_on(self.context)
        if self.was:
            set_checker(self.context, False)

    def __exit__(self, *exc):
        if self.was:
            set_checker(self.context, True)
        return False


class GAS_OT_uv_checker(bpy.types.Operator):
    """Show a UV checker on the model at real-world scale: 10 cm squares and 1 m blocks when the UVs are at the
    asset's texel density (asset.json texel density target on its texture size). Press again to put the model's
    materials back. The checker is never published"""
    bl_idname = "gameart.uv_checker"
    bl_label = "UV Checker"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return bool(current_asset()[0]) and current_task() in ("MDL", "SCULPT")

    def execute(self, context):
        on = not checker_on(context)
        n = set_checker(context, on)
        self.report({"INFO"}, (f"UV checker on {n} mesh(es)" if on else f"Materials back on {n} mesh(es)"))
        return {"FINISHED"}


# ---------------------------------------------------------------------------
# Trim sheets
# ---------------------------------------------------------------------------
def trim_sheets(root, env=""):
    """[(asset_dir, name)] of the Material assets whose Texturing file holds their material: shared ones and the
    given environment's."""
    out = []
    for d in model.iter_assets(root):
        data = model.entity_data(d)
        if not model.is_trim_sheet(data):
            continue
        if data.get("environment") and data["environment"] != env:
            continue
        if os.path.isfile(model.tex_file(d)):
            out.append((d, model.entity_name(d, data)))
    return sorted(out, key=lambda t: t[1].lower())


def trim_items(self, context):
    root = project_root()
    _d, data = current_asset()
    items = [(d, n + ("  (environment)" if model.entity_data(d).get("environment") else ""), d)
             for d, n in trim_sheets(root, (data or {}).get("environment", ""))] if root else []
    return items or [("", "(no trim sheets: make a Material asset and its Texturing file)", "")]


def link_trim(trim_dir):
    """Link the trim sheet's material from its Texturing file. Returns it (or None)."""
    name = model.material_name(model.entity_name(trim_dir), model.entity_data(trim_dir))
    path = model.tex_file(trim_dir)
    for m in bpy.data.materials:
        if m.name == name and m.library is not None and \
                os.path.normcase(bpy.path.abspath(m.library.filepath)) == os.path.normcase(path):
            return m
    with bpy.data.libraries.load(path, link=True, relative=True) as (src, dst):
        dst.materials = [name] if name in src.materials else []
    return dst.materials[0] if dst.materials and dst.materials[0] is not None else None


class GAS_OT_load_trim(bpy.types.Operator):
    """Link a trim sheet's material (shared, or this environment's) to model and UV on it. In Edit Mode it goes on
    the selected faces, else on the selected objects. It stays linked: changes to the trim sheet show up here, and
    Unreal gets the trim sheet's own material for it"""
    bl_idname = "gameart.load_trim"
    bl_label = "Load Trim Sheet"
    bl_property = "trim"
    bl_options = {"REGISTER", "UNDO"}

    trim: EnumProperty(name="Trim sheet", items=trim_items)

    @classmethod
    def poll(cls, context):
        return bool(current_asset()[0])

    def invoke(self, context, event):
        context.window_manager.invoke_search_popup(self)
        return {"RUNNING_MODAL"}

    def execute(self, context):
        if not self.trim:
            return {"CANCELLED"}
        mat = link_trim(self.trim)
        if mat is None:
            self.report({"ERROR"}, f"{os.path.basename(model.tex_file(self.trim))} has no material named "
                                   f"{model.entity_name(self.trim)}")
            return {"CANCELLED"}
        obs = [o for o in context.selected_objects if o.type == "MESH" and o.library is None]
        edit = context.mode == "EDIT_MESH"
        for ob in obs:
            idx = next((i for i, s in enumerate(ob.material_slots) if s.material == mat), -1)
            if idx < 0:
                ob.data.materials.append(mat)
                idx = len(ob.material_slots) - 1
            if edit and ob == context.edit_object:
                ob.active_material_index = idx
                bpy.ops.object.material_slot_assign()
            elif not edit and len(ob.material_slots) == 1:
                pass
        self.report({"INFO"}, f"Trim sheet {mat.name} linked" + (f" on {len(obs)} object(s)" if obs else
                                                                 ": select objects to put it on"))
        return {"FINISHED"}


# ---------------------------------------------------------------------------
# The Texturing file
# ---------------------------------------------------------------------------
def make_tex_scene(asset_dir):
    """Set up a new <Asset>_Tex.blend in the open (empty) file. Returns the trim slots found [(object, material)]."""
    scene = bpy.context.scene
    set_units(scene)
    set_view_transform(scene)
    ensure_collection(COLL_REF).hide_render = True
    data = model.entity_data(asset_dir)
    name = model.entity_name(asset_dir, data)
    trims = []
    if model.category(data.get("category", ""))[4]:
        trims = _link_model(asset_dir, data, name)
    else:
        _preview_plane(name, model.material_name(name, data))
    build_materials_for_asset(asset_dir, scene.get("gas_use_ao", False))
    scene["gas_asset"] = name
    scene["gas_live_textures"] = True
    return trims


def _link_model(asset_dir, data, name):
    mdl = model.asset_file(asset_dir)
    exp_name = export_collection_name(name, data.get("mesh_type", "static").upper())
    with bpy.data.libraries.load(mdl, link=True, relative=True) as (src, dst):
        dst.collections = [c for c in (exp_name, COLL_HIGH) if c in src.collections]
    scene, view_layer = bpy.context.scene, bpy.context.view_layer
    trims = []
    for c in [c for c in dst.collections if c is not None]:
        scene.collection.children.link(c)
        if c.name == COLL_HIGH:
            c.hide_render = True
            lc = layer_collection(c)
            if lc:
                lc.hide_viewport = True          # there for Painter's bake, hidden while texturing
            continue
        over = c.override_hierarchy_create(scene, view_layer, do_fully_editable=True)
        if any(ch is c for ch in scene.collection.children) and over is not None and over is not c:
            scene.collection.children.unlink(c)
        for ob in (over or c).all_objects:
            if ob.type != "MESH":
                continue
            for slot in ob.material_slots:
                mat = slot.material
                if trim_dir_of(mat):                 # the model's own link to the trim sheet: nothing to override
                    trims.append((ob.name, mat.name))    # (an override pointing at it would not survive a reload)
                    continue
                slot.link = "OBJECT"
                if mat is None or mat.name == CHECKER:
                    slot.material = ensure_material(model.material_name(name, data))
                else:
                    slot.material = ensure_material(mat.name)
    return trims


def _model_library(asset_dir):
    """The open Texturing file's link to the asset's model file, or None."""
    mdl = os.path.normcase(os.path.normpath(model.asset_file(asset_dir)))
    return next((lib for lib in bpy.data.libraries
                 if os.path.normcase(os.path.normpath(bpy.path.abspath(lib.filepath))) == mdl), None)


def _overrides_of(lib, ids):
    return [i for i in ids if i.override_library is not None and i.override_library.reference is not None
            and i.override_library.reference.library == lib]


def model_slot_materials(asset_dir):
    """The open Texturing file's materials on the model's meshes: {mesh name in the model: [(slot link, material
    name or "")]}."""
    lib = _model_library(asset_dir)
    return {} if lib is None else {
        ob.override_library.reference.name: [(s.link, s.material.name if s.material else "") for s in ob.material_slots]
        for ob in _overrides_of(lib, bpy.data.objects)}


def _swap_prefix(n):
    for a, b in (("SM_", "SK_"), ("SK_", "SM_"), ("UCX_SM_", "UCX_SK_"), ("UCX_SK_", "UCX_SM_")):
        if n.startswith(a):
            return b + n[len(a):]
    return n


def relink_model(asset_dir, data, materials=None, renames=()):
    """Texturing file: link the model again when its export collection was renamed (the asset changed to skeletal:
    EXPORT_SM_<Asset> -> EXPORT_SK_<Asset>), keeping this file's materials. materials: model_slot_materials() taken
    before the model was changed (default: as they are now); renames: [(old mesh name, new)] in the model.
    Returns True when the model was linked again."""
    name = model.entity_name(asset_dir, data)
    want = export_collection_name(name, data.get("mesh_type", "static").upper())
    lib = _model_library(asset_dir)
    if lib is None or any(c.library == lib and c.name == want for c in bpy.data.collections):
        return False
    with bpy.data.libraries.load(model.asset_file(asset_dir), link=True) as (src, _dst):
        if want not in src.collections:
            return False                                # the model hasn't been changed yet
    mats = model_slot_materials(asset_dir) if materials is None else materials
    for ob in _overrides_of(lib, bpy.data.objects):
        bpy.data.objects.remove(ob)
    for c in _overrides_of(lib, bpy.data.collections):
        bpy.data.collections.remove(c)
    bpy.data.libraries.remove(lib)
    _link_model(asset_dir, data, name)
    back = {new: old for old, new in renames}
    for ob in _overrides_of(_model_library(asset_dir), bpy.data.objects):
        ref = ob.override_library.reference.name
        saved = mats.get(back.get(ref, ref)) or mats.get(_swap_prefix(ref)) or []
        for slot, (link, mat_name) in zip(ob.material_slots, saved):
            mat = next((m for m in bpy.data.materials if m.name == mat_name and m.library is None), None)
            if link == "OBJECT" and mat is not None:
                slot.link = "OBJECT"
                slot.material = mat
    log(f"{os.path.basename(bpy.data.filepath)}: linked {want} from the model")
    return True


def _preview_plane(name, material):
    """A Material asset (trim sheet): a 2 m preview plane carrying the material <Name>."""
    coll = ensure_collection("Preview")
    mesh = bpy.data.meshes.new(f"{name}_Preview")
    s = 1.0
    mesh.from_pydata([(-s, -s, 0), (s, -s, 0), (s, s, 0), (-s, s, 0)], [], [(0, 1, 2, 3)])
    uv = mesh.uv_layers.new(name="UVMap")
    for loop, co in zip(uv.data, ((0, 0), (1, 0), (1, 1), (0, 1))):
        loop.uv = co
    mesh.materials.append(ensure_material(material))
    ob = bpy.data.objects.new(f"{name}_Preview", mesh)
    coll.objects.link(ob)
    return ob


def tex_objects(scene):
    """The meshes the Texturing file publishes: the overridden export collection's (or the preview plane)."""
    return [ob for ob in scene.objects if ob.type == "MESH" and (ob.override_library is not None or
                                                               ob.name.endswith("_Preview"))]


def save_slot_map(asset_dir, scene):
    """Remember which material each object's slots use (asset.json tex_slots): the rig file applies the same."""
    root = project_root()
    out = {}
    for ob in tex_objects(scene):
        slots = []
        for s in ob.material_slots:
            m = s.material
            f = ""
            if m is not None and m.library is not None:
                f = os.path.normpath(bpy.path.abspath(m.library.filepath))
                f = rel(f, root) if root else f
            slots.append({"material": m.name if m else "", "file": f})
        out[ob.name] = slots
    model.update_entity(asset_dir, lambda d: d.__setitem__(TEX_SLOTS, out))


def apply_tex_materials(objs, asset_dir):
    """Give copies of the model's meshes (the rig file's) the Texturing file's materials, by object name.
    Returns how many slots were set."""
    slots = model.entity_data(asset_dir).get(TEX_SLOTS) or {}
    tex = model.tex_file(asset_dir)
    root = project_root()
    n = 0
    for ob in objs:
        base = ob.name.rsplit(".", 1)[0] if ob.name not in slots and "." in ob.name else ob.name
        for i, s in enumerate(slots.get(base) or []):
            if i >= len(ob.data.materials) or not s.get("material"):
                continue
            path = os.path.join(root, s["file"].replace("/", os.sep)) if s.get("file") and root else tex
            if not os.path.isfile(path):
                continue
            mat = next((m for m in bpy.data.materials if m.name == s["material"] and m.library is not None and
                        os.path.normcase(bpy.path.abspath(m.library.filepath)) == os.path.normcase(path)), None)
            if mat is None:
                with bpy.data.libraries.load(path, link=True, relative=True) as (src, dst):
                    dst.materials = [s["material"]] if s["material"] in src.materials else []
                mat = dst.materials[0] if dst.materials and dst.materials[0] is not None else None
            if mat is not None:
                ob.data.materials[i] = mat
                n += 1
    return n


class GAS_OT_confirm_trims(bpy.types.Operator):
    """This model uses trim sheets. Keep them linked (Unreal uses the trim sheet's own material for them), or give
    this asset its own copy of each to paint on"""
    bl_idname = "gameart.confirm_trims"
    bl_label = "Trim Sheets"

    keep: BoolProperty(name="Keep the trim sheets linked", default=True)

    def invoke(self, context, event):
        return props_dialog(context, self, 440, "Trim sheets in this model", "OK")

    def draw(self, context):
        col = self.layout.column()
        names = sorted({s.material.name for ob in tex_objects(context.scene) for s in ob.material_slots
                        if trim_dir_of(s.material)})
        col.label(text="The model uses: " + ", ".join(names), icon="MATERIAL")
        col.prop(self, "keep")
        col.label(text="Off: this asset gets its own copy of each (painted like its other materials).")

    def execute(self, context):
        if self.keep:
            return {"FINISHED"}
        n = 0
        for ob in tex_objects(context.scene):
            for s in ob.material_slots:
                if trim_dir_of(s.material):
                    s.link = "OBJECT"
                    s.material = ensure_material(s.material.name)
                    n += 1
        save_slot_map(current_entity()[0], context.scene)
        self.report({"INFO"}, f"{n} trim slot(s) now use this asset's own material")
        return {"FINISHED"}


def finish_tex_file(job):
    """steps.on_load_post: the new Texturing file is open (empty); build it, save it, ask about trim sheets."""
    trims = make_tex_scene(job["entity_dir"])
    bpy.ops.wm.save_as_mainfile(filepath=job["target"], check_existing=False)
    save_slot_map(job["entity_dir"], bpy.context.scene)
    set_task(job["entity_dir"], "TEX", "wip", job["target"])
    forget_current()
    root = project_root()
    if root and not bpy.app.background and \
            os.path.normcase(publish.library_file(job["entity_dir"])) == os.path.normcase(job["target"]):
        d, target = job["entity_dir"], job["target"]     # the textured entry is here now: the model's goes
        run_async(lambda: publish.update_library(root, d, log, skip=(target,)), lambda _r, _e: None)
    log(f"{os.path.basename(job['target'])}: linked the model" + (f"; trim sheets: {len(trims)} slot(s)"
                                                                 if trims else ""))
    if trims and not bpy.app.background:
        bpy.app.timers.register(lambda: (bpy.ops.gameart.confirm_trims("INVOKE_DEFAULT"), None)[1],
                                first_interval=0.3)


@bpy.app.handlers.persistent
def on_save_pre(*_args):
    """Model file: a Low mesh without a material gets the asset's own material, so the Texturing file and Painter
    have a slot named after the asset (never Painter's "DefaultMaterial"). Every asset file: materials in use lose
    the fake user they were made with."""
    task = current_task() if bpy.data.filepath else ""
    if task == "MDL":
        _model_materials()
        asset_dir, data = current_asset()
        if asset_dir:
            from .export import apply_export_collection_name, apply_object_names
            for old, new in apply_export_collection_name(asset_dir, data) + apply_object_names(asset_dir, data):
                log(f"Renamed {old} -> {new}")
    if task == "RIG":
        asset_dir, data = current_asset()
        if asset_dir:
            from .export import apply_rig_names
            for o, n in apply_rig_names(asset_dir, data):
                log(f"Renamed {o} -> {n}")
    if task in ("MDL", "TEX", "RIG"):
        tidy_fake_users()


def _model_materials():
    asset_dir, data = current_asset()
    exp = next((c for c in bpy.data.collections if c.name.startswith("EXPORT_") and c.library is None), None)
    if not asset_dir or exp is None:
        return
    mat = None
    for ob in exp.all_objects:
        if ob.type == "MESH" and not ob.material_slots and ob.get(CHECKER_PROP) is None:
            mat = mat or ensure_material(model.material_name(model.entity_name(asset_dir, data), data))
            ob.data.materials.append(mat)


@bpy.app.handlers.persistent
def on_save_post(*_args):
    if bpy.data.filepath and current_task() == "TEX":
        d = model.find_entity_dir(bpy.data.filepath)
        if d:
            try:
                save_slot_map(d, bpy.context.scene)
                from .painter import COLL_LOW, meshes_in, record_bake_opacity
                record_bake_opacity(d, meshes_in(tree_collection(bpy.context.scene, COLL_LOW)))
            except Exception as e:  # noqa: BLE001
                log(f"Could not record the Texturing file's materials: {e}")


# ---------------------------------------------------------------------------
# Maps for Publish (Texturing file)
# ---------------------------------------------------------------------------
def _upstream_image(socket, depth=0):
    """The first image texture feeding a socket (through Separate Color, Normal Map, Mix, Math, ...)."""
    if depth > 8 or not socket.is_linked:
        return None, []
    path = []
    for link in socket.links:
        node = link.from_node
        path.append(node.bl_idname)
        if node.bl_idname == "ShaderNodeTexImage":
            return node.image, path
        for inp in node.inputs:
            img, sub = _upstream_image(inp, depth + 1)
            if img is not None:
                return img, path + sub
    return None, path


def material_maps(mat):
    """{map: image or None} of a material's Principled BSDF: BC, N, E, and ORM (one packed image) or R / M / AO."""
    out = {}
    if not mat or not mat.use_nodes:
        return out
    bsdf = next((n for n in mat.node_tree.nodes if n.bl_idname == "ShaderNodeBsdfPrincipled"), None)
    if bsdf is None:
        return out
    for key, sock in (("BC", "Base Color"), ("N", "Normal"), ("E", "Emission Color")):
        img, _ = _upstream_image(bsdf.inputs[sock])
        if img is not None:
            out[key] = img
    rough, rpath = _upstream_image(bsdf.inputs["Roughness"])
    metal, _ = _upstream_image(bsdf.inputs["Metallic"])
    if rough is not None and (rough == metal or "ShaderNodeSeparateColor" in rpath):
        out["ORM"] = rough
    else:
        if rough is not None:
            out["R"] = rough
        if metal is not None:
            out["M"] = metal
        out["_rough"] = bsdf.inputs["Roughness"].default_value
        out["_metal"] = bsdf.inputs["Metallic"].default_value
    return out


def _image_file(img):
    if img.source != "FILE" or not img.filepath or img.packed_file:
        return ""
    p = bpy.path.abspath(img.filepath, library=img.library)
    return os.path.normpath(p) if os.path.isfile(p) else ""


def _write_image(img, path):
    """The image as path: copied when it is already a PNG / TGA file, else saved as PNG (no colour transform)."""
    src = _image_file(img)
    ext = os.path.splitext(src)[1].lower()
    if src and ext in (".png", ".tga"):
        path = os.path.splitext(path)[0] + ext
        if os.path.normcase(src) != os.path.normcase(path):
            shutil.copy2(src, path)
        return path, src
    cp = img.copy()
    try:
        cp.filepath_raw = path
        cp.file_format = "PNG"
        cp.save()
    finally:
        bpy.data.images.remove(cp)
    return path, src


def _pack_orm(maps, path):
    """ORM from separate roughness / metallic images, or their slider values (Unreal's master material needs an
    ORM for every set); AO = 1. Same size as the other maps."""
    import numpy as np
    imgs = [maps.get("R"), maps.get("M"), maps.get("BC")]
    sized = [i for i in imgs if i is not None and i.size[0]]
    w, h = sized[0].size if sized else (4, 4)
    chans = []
    for img, default in ((maps.get("R"), maps.get("_rough", 0.5)), (maps.get("M"), maps.get("_metal", 0.0))):
        if img is not None and tuple(img.size) == (w, h):
            px = np.empty(w * h * 4, dtype=np.float32)
            img.pixels.foreach_get(px)
            chans.append(px[0::4])
        else:
            chans.append(np.full(w * h, float(default), dtype=np.float32))
    out = np.ones(w * h * 4, dtype=np.float32)
    out[1::4], out[2::4] = chans[0], chans[1]
    return _save_pixels("GMS_ORM_pack", w, h, out, path)


def _flat_normal(like, path):
    """A flat normal map (0.5, 0.5, 1): sets without a normal map still get one in Unreal."""
    import numpy as np
    w, h = like.size if like is not None and like.size[0] else (4, 4)
    px = np.ones(w * h * 4, dtype=np.float32)
    px[0::4] = 0.5
    px[1::4] = 0.5
    return _save_pixels("GMS_flat_normal", w, h, px, path)


def _save_pixels(name, w, h, px, path):
    img = bpy.data.images.new(name, w, h, alpha=False, float_buffer=False, is_data=True)
    try:
        img.pixels.foreach_set(px)
        img.filepath_raw = path
        img.file_format = "PNG"
        img.save()
    finally:
        bpy.data.images.remove(img)
    return path


def export_maps(scene, out_dir):
    """Every map of this file's own materials as T_<Set>_<Map> in out_dir (trim sheets are skipped: they are
    the trim sheet's). Returns (files, sets {set: {map: path}}, inputs [image files read], warnings)."""
    os.makedirs(out_dir, exist_ok=True)
    files, sets, inputs, warnings = [], {}, [], []
    mats = []
    for ob in tex_objects(scene):
        for s in ob.material_slots:
            m = s.material
            if m is not None and m.library is None and m.name != CHECKER and m not in mats:
                mats.append(m)
    for m in mats:
        base = model.material_base(m.name)                   # M_Crate -> T_Crate_BC, MI_Crate
        maps = material_maps(m)
        got = {}
        for key in ("BC", "N", "ORM", "E"):
            img = maps.get(key)
            if img is None:
                continue
            p, src = _write_image(img, os.path.join(out_dir, f"T_{base}_{key}.png"))
            got[key] = p
            if src:
                inputs.append(src)
        if not got and "R" not in maps and "M" not in maps:
            warnings.append(f"Material {m.name} uses no image texture: nothing to send for it.")
            continue
        if "ORM" not in got:
            got["ORM"] = _pack_orm(maps, os.path.join(out_dir, f"T_{base}_ORM.png"))
            inputs += [f for f in (_image_file(maps[k]) for k in ("R", "M") if k in maps) if f]
        if "N" not in got:
            got["N"] = _flat_normal(maps.get("BC"), os.path.join(out_dir, f"T_{base}_N.png"))
        sets[base] = got
        files += list(got.values())
    return files, sets, sorted(set(inputs)), warnings


classes = (GAS_OT_uv_checker, GAS_OT_load_trim, GAS_OT_confirm_trims)


@bpy.app.handlers.persistent
def on_load_post(*_args):
    """A Texturing file whose model was renamed after the asset changed to skeletal (the model saved while the
    background update couldn't reach this file) links it again, materials kept. Background jobs do it themselves."""
    if bpy.app.background or not bpy.data.filepath or current_task() != "TEX":
        return
    asset_dir = model.find_entity_dir(bpy.data.filepath)
    data = model.entity_data(asset_dir) if asset_dir else {}
    if not asset_dir or not model.is_skeletal(data) or not data.get("changed_to_skeletal"):
        return
    try:
        relink_model(asset_dir, data)
    except Exception as e:  # noqa: BLE001
        log(f"Could not link the model again: {e}")


def register():
    if on_load_post not in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.append(on_load_post)
    if on_save_pre not in bpy.app.handlers.save_pre:
        bpy.app.handlers.save_pre.append(on_save_pre)
    if on_save_post not in bpy.app.handlers.save_post:
        bpy.app.handlers.save_post.append(on_save_post)


def unregister():
    if on_load_post in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.remove(on_load_post)
    if on_save_pre in bpy.app.handlers.save_pre:
        bpy.app.handlers.save_pre.remove(on_save_pre)
    if on_save_post in bpy.app.handlers.save_post:
        bpy.app.handlers.save_post.remove(on_save_post)
