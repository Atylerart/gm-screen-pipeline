"""Scene setup: collections, units, the preview look, the exporter of the export collection, the scale reference,
reference images and Unreal-like preview materials."""
import math
import os
import re

import bpy

from .common import (COLL_BLOCKOUT, COLL_HIGH, COLL_LOW, COLL_COLLISION, COLL_REF, VIEW_TRANSFORMS, step_collection_name,
                     log, prefs)
from .gms_core import model
from .gms_core.util import image_has_alpha

REF_IMAGE_EXT = model.IMAGE_EXT
VIEW_TOKEN_RE = re.compile(r"(?:^|[_\-\s.])(front|back|left|right|side|top|bottom)(?=$|[_\-\s.])", re.IGNORECASE)
EXPORT_DIR_REL = "//Export"     # from <Asset>.blend to <asset>/Export (File > Export > Export All Collections)


def ensure_collection(name, parent=None):
    scene = bpy.context.scene
    parent = parent or scene.collection
    coll = bpy.data.collections.get(name)
    if coll is None or coll.library is not None:
        coll = bpy.data.collections.new(name)
    if coll.name not in parent.children:
        parent.children.link(coll)
    return coll


def layer_collection(coll, lc=None):
    lc = lc or bpy.context.view_layer.layer_collection
    if lc.collection == coll:
        return lc
    for child in lc.children:
        found = layer_collection(coll, child)
        if found:
            return found
    return None


def set_units(scene):
    us = scene.unit_settings
    us.system = "METRIC"
    us.scale_length = 1.0
    us.length_unit = "METERS"


def set_view_transform(scene, name=None):
    name = name or (prefs().view_transform if prefs() else VIEW_TRANSFORMS[0])
    for candidate in [name] + VIEW_TRANSFORMS:
        try:
            scene.view_settings.view_transform = candidate
            scene.view_settings.look = "None"
            scene.view_settings.exposure = 0.0
            scene.view_settings.gamma = 1.0
            return candidate
        except TypeError:
            continue
    return None


def export_collection_name(name, mesh_type):
    return "EXPORT_" + model.engine_asset_name(name, mesh_type)


def find_export_collection():
    for c in bpy.data.collections:
        if c.name.startswith("EXPORT_") and c.library is None:
            return c
    return None


def configure_exporter(coll, asset_engine_name, out_dir_rel=EXPORT_DIR_REL):
    """One FBX exporter on the export collection, with Unreal's settings (File > Export > Export All Collections
    then works without the add-on). Paths are relative to the .blend."""
    with bpy.context.temp_override(collection=coll):
        while len(coll.exporters):
            bpy.ops.collection.exporter_remove(index=0)
        bpy.ops.collection.exporter_add(name="IO_FH_fbx")
    p = coll.exporters[0].export_properties
    p.global_scale = 1.0
    p.apply_unit_scale = True
    # Static meshes: centimetres baked into the file, so the size is right whether Unreal's importer (classic FBX or
    # Interchange) applies the FBX unit scale or not. Skeletal meshes keep "FBX All" (the skeleton needs it).
    p.apply_scale_options = "FBX_SCALE_ALL" if asset_engine_name.startswith("SK_") else "FBX_SCALE_NONE"
    p.axis_forward = "-Z"
    p.axis_up = "Y"
    p.use_space_transform = True
    p.bake_space_transform = False
    p.object_types = {"MESH", "ARMATURE"}
    p.use_mesh_modifiers = True
    p.mesh_smooth_type = "FACE"
    p.use_triangles = True       # same triangulation as the Painter bake mesh
    p.use_tspace = False
    p.add_leaf_bones = False
    p.use_armature_deform_only = True
    p.bake_anim = False          # animations are exported per action (Publish)
    p.path_mode = "STRIP"
    p.embed_textures = False
    path = f"{out_dir_rel}/{asset_engine_name}.fbx"
    coll.exporters[0].filepath = path
    return path


def ensure_material(name):
    """This file's own material of that name (never a linked one: a model's or a trim sheet's), made if needed.
    A new one is kept by a fake user until a mesh uses it (tidy_fake_users takes it off then)."""
    mat = next((m for m in bpy.data.materials if m.name == name and m.library is None), None)
    if mat is None:
        mat = bpy.data.materials.new(name)
        mat.use_fake_user = True
    return mat


def tidy_fake_users():
    """Fake users only on this file's materials that nothing uses yet (so they are saved); a material a mesh uses
    doesn't need one. Called before each save of a pipeline file."""
    for m in bpy.data.materials:
        if m.library is None and m.use_fake_user and m.users > 1:
            m.use_fake_user = False


def add_scale_reference(ref_coll):
    """Mannequin from preferences, else a 1.8 m proxy. Never rendered or exported (lives in Ref)."""
    for ob in ref_coll.objects:
        if ob.get("gas_scale_ref"):
            return ob.name
    p = prefs()
    path = bpy.path.abspath(p.mannequin_path) if p and p.mannequin_path else ""
    if path and os.path.isfile(path):
        before = set(bpy.data.objects)
        lc = layer_collection(ref_coll)
        if lc:
            bpy.context.view_layer.active_layer_collection = lc
        ext = os.path.splitext(path)[1].lower()
        try:
            if ext == ".fbx":
                bpy.ops.import_scene.fbx(filepath=path)
            elif ext in (".glb", ".gltf"):
                bpy.ops.import_scene.gltf(filepath=path)
            elif ext == ".obj":
                bpy.ops.wm.obj_import(filepath=path)
            else:
                raise ValueError(ext)
            new = [ob for ob in bpy.data.objects if ob not in before]
            for ob in new:
                for c in list(ob.users_collection):
                    if c != ref_coll:
                        c.objects.unlink(ob)
                if ref_coll not in ob.users_collection:
                    ref_coll.objects.link(ob)
                ob.hide_render = True
                ob.hide_select = True
                ob["gas_scale_ref"] = True
            if new:
                return os.path.basename(path)
        except Exception as e:  # import failure falls back to the proxy
            log(f"Mannequin import failed ({e}); using the 1.8 m proxy")
    # Proxy: 0.5 x 0.3 x 1.8 m box standing on the origin, wireframe.
    import bmesh
    me = bpy.data.meshes.new("ScaleRef_1.8m")
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=1.0)
    for v in bm.verts:
        v.co.x *= 0.5
        v.co.y *= 0.3
        v.co.z = (v.co.z + 0.5) * 1.8
    bm.to_mesh(me)
    bm.free()
    ob = bpy.data.objects.new("ScaleRef_1.8m", me)
    ob.display_type = "WIRE"
    ob.location.x = -1.0
    ob.hide_render = True
    ob.hide_select = True
    ob["gas_scale_ref"] = True
    ref_coll.objects.link(ob)
    return "1.8 m proxy"


def setup_env_scene(context, name, task="BLOCKOUT"):
    """Scene for one environment step file <Env>_<Step>.blend (the open scene is kept): metric units, the preview
    look, Ref with the scale reference, and the step's own collection (Blockout, Layout, Dressing, ...). Earlier
    steps come in as guides (steps.link_step_guides). Returns notes for the report."""
    scene = context.scene
    set_units(scene)
    set_view_transform(scene)
    ref = ensure_collection(COLL_REF)
    ref.hide_render = True
    notes = [f"scale reference: {add_scale_reference(ref)}"]
    ensure_collection(step_collection_name(task))
    scene["gas_env"] = name
    return notes


def clear_startup_objects(scene):
    """Blender's default Cube, Light and Camera (by name), as in a new file, and the startup "Collection" once it
    is empty."""
    for ob in list(scene.objects):
        if ob.name in ("Cube", "Light", "Camera"):
            bpy.data.objects.remove(ob)
    coll = bpy.data.collections.get("Collection")
    if coll is not None and coll.library is None and not coll.objects and not coll.children:
        bpy.data.collections.remove(coll)


def setup_model_scene(name, mesh_type, material=""):
    """Collections, units, view transform, exporter, the asset's material (material: its name, default name).
    Safe to run again."""
    scene = bpy.context.scene
    set_units(scene)
    set_view_transform(scene)
    ref = ensure_collection(COLL_REF)
    ensure_collection(COLL_BLOCKOUT)
    high = ensure_collection(COLL_HIGH)
    exp = bpy.data.collections.get(export_collection_name(name, mesh_type))
    if exp is None:
        exp = ensure_collection(export_collection_name(name, mesh_type))
    elif exp.name not in scene.collection.children:
        scene.collection.children.link(exp)
    ensure_collection(COLL_LOW, exp)
    ensure_collection(COLL_COLLISION, exp)
    ref.hide_render = True
    high.hide_render = True
    for coll in (ref, high):
        lc = layer_collection(coll)
        if lc:
            lc.exclude = False
    configure_exporter(exp, model.engine_asset_name(name, mesh_type))
    ensure_material(material or name)
    scene["gas_asset"] = name
    return ref


def setup_rig_scene(name, model_file):
    """<Asset>_Rig.blend: EXPORT_SK_<Asset> with Low (a copy of the model's Low meshes) and Rig (for the armature),
    the SK_ exporter, units and look. The model file itself never holds the rig. Returns the copied meshes."""
    scene = bpy.context.scene
    set_units(scene)
    set_view_transform(scene)
    exp = ensure_collection(export_collection_name(name, "SKELETAL"))
    low = ensure_collection(COLL_LOW, exp)
    ensure_collection("Rig", exp)
    configure_exporter(exp, model.engine_asset_name(name, "SKELETAL"))
    copied = append_model_meshes(model_file, low)
    scene["gas_asset"] = name
    return copied


def append_model_meshes(model_file, into):
    """Copy (append) the model file's Low meshes into a collection; returns the new objects."""
    with bpy.data.libraries.load(model_file, link=False) as (data_from, data_to):
        data_to.collections = [COLL_LOW] if COLL_LOW in data_from.collections else []
    got = []
    for c in data_to.collections:
        if c is None:
            continue
        for o in list(c.all_objects):
            if o.type == "MESH":
                for uc in list(o.users_collection):
                    uc.objects.unlink(o)
                into.objects.link(o)
                got.append(o)
        bpy.data.collections.remove(c)
    return got


def view_of(filename):
    m = VIEW_TOKEN_RE.search(os.path.splitext(filename)[0])
    if not m:
        return None
    v = m.group(1).lower()
    return "right" if v == "side" else v


VIEW_PLACEMENT = {
    "front":  ((90, 0, 0),    (0, 1, 0)),
    "back":   ((90, 0, 180),  (0, -1, 0)),
    "right":  ((90, 0, 90),   (-1, 0, 0)),
    "left":   ((90, 0, -90),  (1, 0, 0)),
    "top":    ((0, 0, 0),     (0, 0, -1)),
    "bottom": ((180, 0, 0),   (0, 0, 1)),
}


def load_reference_images(ref_coll, ref_dir, height):
    """Add an image empty for every image in Ref not loaded yet. Returns (ortho, grid) counts."""
    if not os.path.isdir(ref_dir):
        return 0, 0
    loaded = {ob.get("gas_ref") for ob in ref_coll.objects if ob.get("gas_ref")}
    files = sorted(f for f in os.listdir(ref_dir)
                   if f.lower().endswith(REF_IMAGE_EXT) and os.path.isfile(os.path.join(ref_dir, f)))
    grid_index = sum(1 for ob in ref_coll.objects if ob.get("gas_ref") and not ob.get("gas_view"))
    n_ortho = n_grid = 0
    height = max(height, 0.01)
    cols = 4
    for f in files:
        if f in loaded:
            continue
        try:
            img = bpy.data.images.load(os.path.join(ref_dir, f), check_existing=True)
        except RuntimeError as e:
            log(f"Could not load ref {f}: {e}")
            continue
        w, h = img.size[:] if img.size[0] else (1, 1)
        aspect = w / h if h else 1.0
        ob = bpy.data.objects.new(f"REF_{os.path.splitext(f)[0]}", None)
        ob.empty_display_type = "IMAGE"
        ob.data = img
        ob.empty_image_depth = "BACK"
        ob.show_empty_image_orthographic = True
        ob.show_empty_image_perspective = True
        ob.show_empty_image_only_axis_aligned = False
        ob.use_empty_image_alpha = True
        ob.color[3] = 0.6
        ob.hide_render = True
        ob["gas_ref"] = f
        # empty_display_size is the size of the image's longer side.
        size_for_height = height if aspect <= 1 else height * aspect
        view = view_of(f)
        if view:
            rot, direction = VIEW_PLACEMENT[view]
            ob.empty_display_size = size_for_height
            d = height * 0.75
            if view in ("top", "bottom"):
                ob.empty_image_offset = (-0.5, -0.5)
                z = -0.001 if view == "top" else height + 0.001
                ob.location = (0, 0, z)
            else:
                ob.empty_image_offset = (-0.5, 0.0)   # bottom edge on the ground
                ob.location = (direction[0] * d, direction[1] * d, 0)
            ob.rotation_euler = tuple(math.radians(a) for a in rot)
            ob["gas_view"] = view
            n_ortho += 1
        else:
            ob.empty_display_size = size_for_height
            ob.empty_image_offset = (-0.5, 0.0)
            col, row = grid_index % cols, grid_index // cols
            step = height * 1.15
            ob.location = (height * 1.5 + col * step, height * 2.0, row * step)
            ob.rotation_euler = (math.radians(90), 0, 0)
            grid_index += 1
            n_grid += 1
        ref_coll.objects.link(ob)
    return n_ortho, n_grid


def _image(path, colorspace):
    img = bpy.data.images.load(path, check_existing=True)
    try:
        img.colorspace_settings.name = colorspace
    except TypeError:
        img.colorspace_settings.is_data = colorspace != "sRGB"
    img["gas_mtime"] = os.path.getmtime(path)
    return img


OPACITY_CLIP = 0.33       # as Unreal's masked instances (ue_import.MASK_CLIP)


def build_ue_material(mat_name, maps, use_ao=False):
    """Principled BSDF wired like UE5: BC sRGB, ORM split (R AO, G rough, B metal), DirectX normal -> OpenGL."""
    mat = ensure_material(mat_name)
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()
    N, L = nt.nodes, nt.links
    out = N.new("ShaderNodeOutputMaterial")
    out.location = (600, 0)
    bsdf = N.new("ShaderNodeBsdfPrincipled")
    bsdf.location = (300, 0)
    L.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
    x = -700

    bc = None
    if "BC" in maps:
        bc = N.new("ShaderNodeTexImage")
        bc.label = "BC (sRGB)"
        bc.image = _image(maps["BC"], "sRGB")
        bc.location = (x, 300)
        L.new(bc.outputs["Color"], bsdf.inputs["Base Color"])
        if image_has_alpha(maps["BC"]):          # opacity in the BaseColor alpha: cut out at Unreal's clip value
            clip = N.new("ShaderNodeMath")
            clip.operation = "GREATER_THAN"
            clip.inputs[1].default_value = OPACITY_CLIP
            clip.label = f"Opacity clip ({OPACITY_CLIP})"
            clip.location = (x + 300, 450)
            L.new(bc.outputs["Alpha"], clip.inputs[0])
            L.new(clip.outputs["Value"], bsdf.inputs["Alpha"])

    if "ORM" in maps:
        orm = N.new("ShaderNodeTexImage")
        orm.label = "ORM (Non-Color)"
        orm.image = _image(maps["ORM"], "Non-Color")
        orm.location = (x, 0)
        sep = N.new("ShaderNodeSeparateColor")
        sep.location = (x + 300, 0)
        L.new(orm.outputs["Color"], sep.inputs["Color"])
        L.new(sep.outputs["Green"], bsdf.inputs["Roughness"])
        L.new(sep.outputs["Blue"], bsdf.inputs["Metallic"])
        if use_ao and bc is not None:
            mix = N.new("ShaderNodeMix")
            mix.data_type = "RGBA"
            mix.blend_type = "MULTIPLY"
            mix.inputs["Factor"].default_value = 1.0
            mix.location = (x + 450, 300)
            L.new(bc.outputs["Color"], mix.inputs["A"])
            L.new(sep.outputs["Red"], mix.inputs["B"])
            L.new(mix.outputs["Result"], bsdf.inputs["Base Color"])

    if "N" in maps:
        nrm = N.new("ShaderNodeTexImage")
        nrm.label = "N (DirectX, Non-Color)"
        nrm.image = _image(maps["N"], "Non-Color")
        nrm.location = (x, -300)
        sep = N.new("ShaderNodeSeparateColor")
        sep.location = (x + 300, -300)
        inv = N.new("ShaderNodeMath")
        inv.operation = "SUBTRACT"
        inv.inputs[0].default_value = 1.0
        inv.label = "Flip Y (DX -> GL)"
        inv.location = (x + 450, -380)
        comb = N.new("ShaderNodeCombineColor")
        comb.location = (x + 600, -300)
        nmap = N.new("ShaderNodeNormalMap")
        nmap.location = (x + 800, -300)
        L.new(nrm.outputs["Color"], sep.inputs["Color"])
        L.new(sep.outputs["Red"], comb.inputs["Red"])
        L.new(sep.outputs["Green"], inv.inputs[1])
        L.new(inv.outputs["Value"], comb.inputs["Green"])
        L.new(sep.outputs["Blue"], comb.inputs["Blue"])
        L.new(comb.outputs["Color"], nmap.inputs["Color"])
        L.new(nmap.outputs["Normal"], bsdf.inputs["Normal"])

    if "E" in maps:
        em = N.new("ShaderNodeTexImage")
        em.label = "E (sRGB)"
        em.image = _image(maps["E"], "sRGB")
        em.location = (x, -600)
        L.new(em.outputs["Color"], bsdf.inputs["Emission Color"])
        bsdf.inputs["Emission Strength"].default_value = 1.0
    mat["gas_ue_material"] = True
    return mat


def build_materials_for_asset(asset_dir, use_ao=False):
    """Wire Painter's texture sets into this file's materials and make sure the meshes use them. A set goes into the
    material of the same name; a set that matches none (Painter's "DefaultMaterial", from a mesh that had no
    material) goes into the asset's own material when it is the only unmatched one and Painter exported no set of
    the asset's own name (a leftover export never replaces the current one). Meshes without a material get
    the asset's material. Returns the materials built."""
    sets = model.texture_sets(asset_dir)
    asset = model.entity_name(asset_dir)
    meshes = [o for o in bpy.context.scene.objects if o.type == "MESH" and o.library is None and
              not o.get("gas_scale_ref") and not any(c.name == COLL_REF for c in o.users_collection)]
    mdl = os.path.normcase(model.asset_file(asset_dir))
    for o in meshes:        # Texturing file: a slot still showing the model's (linked) material gets this file's own
        if o.override_library is None:
            continue
        for s in o.material_slots:
            m = s.material
            if m is not None and m.library is not None and \
                    os.path.normcase(os.path.normpath(bpy.path.abspath(m.library.filepath))) == mdl:
                s.link = "OBJECT"
                s.material = ensure_material(m.name)
    # texture sets are material names without M_ (M_Crate paints the set Crate: T_Crate_BC)
    used = {model.material_base(s.material.name): s.material.name for o in meshes for s in o.material_slots
            if s.material is not None and s.material.library is None}
    data = model.entity_data(asset_dir)
    own = model.material_name(asset, data)
    unmatched = [n for n in sets if n not in used]
    built = []
    for name, maps in sets.items():
        target = used.get(name) or model.material_name(name, data)
        if name in unmatched and len(unmatched) == 1 and asset not in sets and \
                (asset in used or not used or name.lower().startswith("default")):
            target = used.get(asset, own)     # e.g. Painter's DefaultMaterial -> the asset's material
        build_ue_material(target, maps, use_ao)
        built.append(target)
    if built:
        fallback = ensure_material(used.get(asset, own) if used.get(asset, own) in built else built[0])
        for o in meshes:
            if not o.material_slots and o.override_library is None:
                o.data.materials.append(fallback)
            for s in o.material_slots:
                if s.material is None:
                    if o.override_library is not None:
                        s.link = "OBJECT"
                    s.material = fallback
    return built
