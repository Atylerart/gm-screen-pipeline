bl_info = {
    "name": "Game Art Setup",
    "author": "Team6",
    "version": (1, 5, 0),
    "blender": (5, 3, 0),
    "location": "View3D > Sidebar > Pipeline",
    "description": "Game asset and environment folders, MDL/RIG/ANIM and Blockout/Layout files, refs, Substance Painter round-trip, UE5 preview material, export",
    "category": "Pipeline",
}

# ---------------------------------------------------------------------------
# Layout written by this add-on (all paths relative to the active Blender project root):
#
#   Assets/<Category>/<AssetName>/asset.json             <- one per asset, read by external tools
#   Assets/<Category>/<AssetName>/Ref|MDL|TEX|RIG|ANIM|Publish
#   Assets/<Category>/<AssetName>/MDL/<AssetName>_MDL.blend   (one work file per task; Plastic keeps history)
#   Assets/<Category>/<AssetName>/.local/                 <- per-person exports, never checked in
#   Environments/<EnvName>/environment.json              <- tasks Blockout, Layout (Blender), Set Dressing,
#                                                            Lighting, Polish (done in Unreal)
#   Environments/<EnvName>/Blockout/<EnvName>_Blockout.blend
#   Environments/<EnvName>/Layout/<EnvName>_Layout.blend      (links the Blockout as a wireframe guide)
#   Environments/<EnvName>/Assets/<AssetName>/asset.json  (same layout as a project asset)
#
# See README.md for the asset.json schema.
# ---------------------------------------------------------------------------

import base64
import json
import math
import os
import re
import shutil
import subprocess
import sys
import threading
import textwrap
import time
import urllib.request
from datetime import datetime, timezone

import bpy
from bpy.app.handlers import persistent
from bpy.props import (BoolProperty, EnumProperty, FloatProperty, IntProperty,
                       StringProperty)

# Shared pipeline rules. This file is a copy of GM's Screen's gmscreen/core/pipeline_core.py:
# GM's Screen owns it; update both together. Same for roundtrip.py, levelsync.py and ue_import.py.
from . import pipeline_core as pc

# ---------------------------------------------------------------------------
# CONFIG
# ---------------------------------------------------------------------------
LAST_ROOT_FILE = "game_art_setup_last_root.json"
PROJECT_MARKER = ".blender_project"
PROJECT_CONFIG = "project.toml"

ASSET_JSON = pc.ASSET_JSON
ENV_JSON = pc.ENV_JSON
SCHEMA_VERSION = pc.SCHEMA_VERSION

EXPORT_DIR = pc.EXPORT_DIR
TEX_BAKE_DIR = pc.TEX_BAKE_DIR          # TEX/Bake: low/high FBX sent to Painter
TEX_EXPORT_DIR = pc.TEX_EXPORT_DIR      # .local/Textures (relative to TEX): T_ textures written by Painter
TEX_DESIGNER_DIR = pc.TEX_DESIGNER_DIR  # TEX/Designer: .sbs / .sbsar (Material category)
PIPELINE_DIR = pc.PIPELINE_DIR          # TEX/.pipeline: Painter job + last export stamp
# Folder names that the project's folder layout can change (pc.LIBRARY_DIR, pc.ENV_DIR, pc.REF_DIR, ...) are
# read from pc when used, never copied here.

# Task id -> folder. File name = <Asset>_<Task>.blend
TASK_DIRS = pc.TASK_DIRS
CATEGORIES = pc.CATEGORIES

# The 8 statuses (ShotGrid set + Kitsu Retake), shared with GM's Screen.
TASK_STATUSES = [(sid, label, pc.STATUS_HELP.get(sid, "")) for sid, label, _code, _col in pc.STATUSES]

TEXTURE_SIZES = [(str(s), str(s), "") for s in pc.TEXTURE_SIZES]
TEXEL_DENSITY_TARGET = pc.TEXEL_DENSITY_TARGET

# Scene collections in a model file.
COLL_REF = "Ref"
COLL_BLOCKOUT = "Blockout"
COLL_HIGH = "High"
COLL_LOW = "Low"
COLL_COLLISION = "Collision"
# Environment files: the Blockout file keeps its greybox in "Blockout"; a Layout file instances that collection from
# the Blockout file in "Blockout_Guide" (wireframe, not rendered, not selectable).
COLL_ENV_GUIDE = "Blockout_Guide"
ENV_COLLECTIONS = {"BLOCKOUT": [COLL_BLOCKOUT], "LAYOUT": ["Library_Instances", "Unique_Instances"]}

LOW_SUFFIX = "_low"
HIGH_SUFFIX = "_high"

# View transforms in order of preference. UE5's default tonemapper is ACES-based ("Filmic"),
# so ACES 1.3 is the closest Blender 5.3 match. Exposure/lighting still differ.
VIEW_TRANSFORMS = ["ACES 1.3", "ACES 2.0", "AgX", "Khronos PBR Neutral", "Standard", "Filmic"]

ENGINE_PRESETS = [
    ("UE5",   "Unreal Engine 5", "FBX, FBX All scaling, -Z forward / Y up"),
    ("UNITY", "Unity",           "FBX, FBX Units Scale; enable Bake Axis Conversion in Unity"),
    ("GODOT", "Godot / glTF",    "glTF binary (.glb)"),
]

REF_IMAGE_EXT = (".png", ".jpg", ".jpeg", ".tga", ".tif", ".tiff", ".bmp", ".webp", ".exr")
VIEW_TOKEN_RE = re.compile(r"(?:^|[_\-\s.])(front|back|left|right|side|top|bottom)(?=$|[_\-\s.])", re.IGNORECASE)

TEX_FILE_RE = pc.TEX_FILE_RE

NAME_RE = pc.NAME_RE

PAINTER_EXE_DEFAULT = ("/Applications/Adobe Substance 3D Painter/Adobe Substance 3D Painter.app"
                       if sys.platform == "darwin" else
                       r"C:\Program Files\Adobe\Adobe Substance 3D Painter\Adobe Substance 3D Painter.exe")
PAINTER_REMOTE_URL = "http://localhost:60041/run.json"
PAINTER_PLUGIN_NAME = "pipeline_bridge.py"

ADDON_DIR = os.path.dirname(os.path.abspath(__file__))
PAINTER_PLUGIN_SRC = os.path.join(ADDON_DIR, "painter", PAINTER_PLUGIN_NAME)


def category(cat_id):
    return pc.category(cat_id)


def prefs():
    addon = bpy.context.preferences.addons.get(__package__ or __name__)
    return addon.preferences if addon else None


def now_iso():
    return pc.now_iso()


def user_name():
    return pc.os_user()


# ---------------------------------------------------------------------------
# Project root (same rules as Shot Setup)
# ---------------------------------------------------------------------------
def _last_root_path():
    return os.path.join(bpy.utils.user_resource("CONFIG", create=True), LAST_ROOT_FILE)


def load_last_root():
    try:
        with open(_last_root_path(), "r", encoding="utf-8") as f:
            return json.load(f).get("root", "")
    except (OSError, ValueError):
        return ""


def save_last_root(root):
    try:
        with open(_last_root_path(), "w", encoding="utf-8") as f:
            json.dump({"root": root}, f)
    except OSError:
        pass


def active_project_root():
    project = getattr(bpy.data, "project", None)
    if project is not None and project.root_path:
        return os.path.normpath(bpy.path.abspath(project.root_path)), project.name
    return None, None


def find_project_root(folder):
    folder = os.path.normpath(folder)
    while True:
        if os.path.isdir(os.path.join(folder, PROJECT_MARKER)):
            return folder
        parent = os.path.dirname(folder)
        if parent == folder:
            return None
        folder = parent


def create_project(root, name):
    marker = os.path.join(root, PROJECT_MARKER)
    os.makedirs(marker, exist_ok=True)
    cfg = os.path.join(marker, PROJECT_CONFIG)
    if not os.path.exists(cfg):
        safe = name.replace("\\", "\\\\").replace('"', '\\"')
        with open(cfg, "w", encoding="utf-8") as f:
            f.write(f'schema_version = 1\nname = "{safe}"\n')


def resolve_root(wm):
    """(root, how) or (None, None) when the user must choose/create a project."""
    root, name = active_project_root()
    if root:
        return root, f"Blender project '{name}'"
    if wm.gas_root_chosen:
        root = wm.gas_root_chosen
        wm.gas_root_chosen = ""
        return root, "chosen project (no active project)"
    last = load_last_root()
    if last and os.path.isdir(os.path.join(last, PROJECT_MARKER)):
        return last, "last project used (no active project)"
    return None, None


# ---------------------------------------------------------------------------
# JSON metadata (asset.json / environment.json)
# ---------------------------------------------------------------------------
def read_json(path):
    return pc.read_json(path)


def write_json(path, data):
    """Atomic write so an external reader never sees a half-written file."""
    pc.write_json(path, data)


def rel(path, start):
    return pc.rel(path, start)


def new_asset_json(name, cat_id, mesh_type, kind, env, tex_size):
    return pc.new_asset_json(name, cat_id, mesh_type, env if kind == "unique" else "", tex_size, user_name())


def engine_asset_name(name, mesh_type):
    return pc.engine_asset_name(name, mesh_type)


def find_asset_dir(path):
    """Walk up from a file/folder to the folder holding asset.json."""
    return pc.find_asset_dir(path)


def current_asset():
    """(asset_dir, data) for the open .blend, or (None, None)."""
    d = find_asset_dir(bpy.data.filepath)
    if not d:
        return None, None
    data = read_json(os.path.join(d, ASSET_JSON))
    return (d, data) if data else (None, None)


def update_asset_json(asset_dir, fn):
    try:
        pc.update_json(os.path.join(asset_dir, ASSET_JSON), fn)
    except OSError as e:
        print(f"[Game Art Setup] Could not write {asset_dir}/{ASSET_JSON}: {e}")


def set_task(asset_dir, task, status=None, file_path=None):
    """Update a task in asset.json / environment.json (keeps GM's Screen fields such as assignee)."""
    try:
        pc.set_task(asset_dir, task, status=status, file_path=file_path)
    except OSError as e:
        print(f"[Game Art Setup] Could not update {task} in {asset_dir}: {e}")


_env_cache = {}


def env_name(context, max_age=2.0):
    """Name of the environment the open file belongs to: the scene's gas_env (files made by the pipeline) or, for
    files made or moved by hand, the environment folder it sits in (<Env>/<Blockout|Layout>/file.blend)."""
    name = context.scene.get("gas_env", "") if context and context.scene else ""
    if name:
        return name
    env_dir, data = current_env(max_age=max_age)
    return (data.get("name") or os.path.basename(env_dir)) if data else ""


def current_env(max_age=0.0):
    """(env_dir, data) when the open file is an environment Blockout / Layout file, else (None, None).
    max_age > 0 reuses a read that is at most that many seconds old (panel drawing)."""
    if not bpy.data.filepath:
        return None, None
    d = os.path.dirname(os.path.dirname(bpy.data.filepath))
    hit = _env_cache.get(d)
    if max_age and hit and time.monotonic() - hit[0] < max_age:
        return hit[1]
    data = read_json(os.path.join(d, ENV_JSON))
    res = (d, data) if data else (None, None)
    _env_cache.clear()
    _env_cache[d] = (time.monotonic(), res, {})
    return res


def env_latest_files(env_dir, name, max_age=2.0):
    """{task: latest .blend} for the environment's Blender tasks (cached with current_env for panel drawing)."""
    hit = _env_cache.get(env_dir)
    if hit and hit[2] and time.monotonic() - hit[0] < max_age:
        return hit[2]
    files = {t: latest_task_file(env_dir, name, t) for t in pc.ENV_BLENDER_TASKS}
    if hit:
        hit[2].clear()
        hit[2].update(files)
    return files


def env_task_file(env_dir, name, task, version=1):
    return pc.env_task_file(env_dir, name, task, version)


def current_task():
    """Task id of the open file, from its folder name."""
    if not bpy.data.filepath:
        return None
    folder = os.path.basename(os.path.dirname(bpy.data.filepath))
    for task, d in TASK_DIRS.items():
        if folder == d:
            return task
    return None


def task_file(asset_dir, name, task, version=1):
    return pc.task_file(asset_dir, name, task, version)


def latest_task_file(asset_dir, name, task):
    return pc.latest_task_file(asset_dir, name, task)


def asset_dirs_for(cat_id, mesh_type="STATIC"):
    return pc.asset_folders(cat_id, mesh_type)


def build_asset_tree(asset_dir, cat_id, mesh_type):
    for f in pc.asset_folders(cat_id, mesh_type):
        os.makedirs(os.path.join(asset_dir, *f.split("/")), exist_ok=True)


def list_envs(root):
    d = os.path.join(root, pc.ENV_DIR)
    if not os.path.isdir(d):
        return []
    return sorted(n for n in os.listdir(d) if os.path.isfile(os.path.join(d, n, ENV_JSON)))


# ---------------------------------------------------------------------------
# Scene setup
# ---------------------------------------------------------------------------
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
    return "EXPORT_" + engine_asset_name(name, mesh_type)


def find_export_collection():
    for c in bpy.data.collections:
        if c.name.startswith("EXPORT_") and c.library is None:
            return c
    return None


def configure_exporter(coll, engine, out_dir_rel, asset_engine_name):
    """Replace the collection's exporters with one for the chosen engine. Paths are relative to the .blend."""
    with bpy.context.temp_override(collection=coll):
        while len(coll.exporters):
            bpy.ops.collection.exporter_remove(index=0)
        handler = "IO_FH_gltf2" if engine == "GODOT" else "IO_FH_fbx"
        bpy.ops.collection.exporter_add(name=handler)
    ex = coll.exporters[0]
    p = ex.export_properties
    if engine == "GODOT":
        ext = ".glb"
        _try_set(p, "export_format", "GLB")
        _try_set(p, "export_apply", True)
        _try_set(p, "export_yup", True)
        _try_set(p, "export_image_format", "NONE")
    else:
        ext = ".fbx"
        p.global_scale = 1.0
        p.apply_unit_scale = True
        if engine == "UE5":
            # Static meshes: cm baked into the file ("All Local"), so the size is right whether or not Unreal's
            # importer (legacy FBX or Interchange) applies the FBX unit scale. Skeletal meshes keep "FBX All".
            p.apply_scale_options = "FBX_SCALE_NONE" if not asset_engine_name.startswith("SK_") else "FBX_SCALE_ALL"
        else:
            p.apply_scale_options = "FBX_SCALE_UNITS"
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
        p.bake_anim = False          # animations are exported per action by "Export Animations"
        p.path_mode = "STRIP"
        p.embed_textures = False
    path = f"{out_dir_rel}/{asset_engine_name}{ext}"
    ex.filepath = path
    return path


def _try_set(obj, attr, value):
    try:
        setattr(obj, attr, value)
    except (AttributeError, TypeError, ValueError):
        pass


def ensure_material(name):
    mat = bpy.data.materials.get(name)
    if mat is None:
        mat = bpy.data.materials.new(name)
        mat.use_fake_user = True
    return mat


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
            print(f"[Game Art Setup] Mannequin import failed ({e}); using 1.8 m proxy")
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


def link_blockout_guide(blockout_file):
    """Instance the Blockout collection of an environment's Blockout file in Blockout_Guide: linked (it follows
    that file), drawn as wireframe, not selectable, not rendered. Replaces an earlier guide. Returns True if linked."""
    if not blockout_file or not os.path.isfile(blockout_file):
        return False
    with bpy.data.libraries.load(blockout_file, link=True, relative=True) as (data_from, data_to):
        data_to.collections = [COLL_BLOCKOUT] if COLL_BLOCKOUT in data_from.collections else []
    if not data_to.collections or data_to.collections[0] is None:
        return False
    guide = ensure_collection(COLL_ENV_GUIDE)
    guide.hide_render = True
    for ob in list(guide.objects):
        if ob.get("gas_blockout_guide"):
            bpy.data.objects.remove(ob)
    inst = bpy.data.objects.new("Blockout_Guide", None)
    inst.instance_type = "COLLECTION"
    inst.instance_collection = data_to.collections[0]
    inst.display_type = "WIRE"
    inst.hide_select = True
    inst.hide_render = True
    inst["gas_blockout_guide"] = True
    guide.objects.link(inst)
    return True


def setup_env_scene(context, name, task="BLOCKOUT", blockout_file=""):
    """Scene for an environment's Blender task (the open scene is kept): metric units, the preview look, Ref with the
    scale reference, and the task's collections. A Layout scene also gets the Blockout file as a guide.
    Returns notes for the report."""
    scene = context.scene
    set_units(scene)
    set_view_transform(scene)
    ref = ensure_collection(COLL_REF)
    ref.hide_render = True
    notes = [f"scale reference: {add_scale_reference(ref)}"]
    for c in ENV_COLLECTIONS.get(task, []):
        ensure_collection(c)
    if task == "LAYOUT":
        if link_blockout_guide(blockout_file):
            notes.append(f"blockout guide: {os.path.basename(blockout_file)}")
        elif blockout_file:
            notes.append(f"no {COLL_BLOCKOUT} collection in {os.path.basename(blockout_file)}")
    scene["gas_env"] = name
    scene["gas_task"] = task
    return notes


def clear_startup_objects(scene):
    """Blender's default Cube, Light and Camera (by name), as in a new file."""
    for ob in list(scene.objects):
        if ob.name in ("Cube", "Light", "Camera"):
            bpy.data.objects.remove(ob)


def setup_model_scene(name, mesh_type, engine):
    """Collections, units, view transform, exporter, placeholder material. Safe to run again."""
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
    configure_exporter(exp, engine, f"//../{EXPORT_DIR}", engine_asset_name(name, mesh_type))
    ensure_material(name)
    scene["gas_asset"] = name
    scene["gas_engine"] = engine
    return ref


# ---------------------------------------------------------------------------
# Reference images
# ---------------------------------------------------------------------------
def view_of(filename):
    m = VIEW_TOKEN_RE.search(os.path.splitext(filename)[0])
    if not m:
        return None
    v = m.group(1).lower()
    return "right" if v == "side" else v


# rotation (degrees) and location direction for each view; d = distance behind the model.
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
            print(f"[Game Art Setup] Could not load ref {f}: {e}")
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


# ---------------------------------------------------------------------------
# UE5 preview material (from Painter export)
# ---------------------------------------------------------------------------
def texture_sets(tex_export_dir):
    """{set_name: {map: path}} for T_<set>_<BC|N|ORM|E>.* files."""
    sets = {}
    if not os.path.isdir(tex_export_dir):
        return sets
    for f in sorted(os.listdir(tex_export_dir)):
        m = TEX_FILE_RE.match(f)
        if m:
            sets.setdefault(m.group("set"), {})[m.group("map").upper()] = os.path.join(tex_export_dir, f)
    return sets


def _image(path, colorspace):
    img = bpy.data.images.load(path, check_existing=True)
    try:
        img.colorspace_settings.name = colorspace
    except TypeError:
        img.colorspace_settings.is_data = colorspace != "sRGB"
    img["gas_mtime"] = os.path.getmtime(path)
    return img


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
    sets = texture_sets(pc.tex_export_dir(asset_dir))
    for name, maps in sets.items():
        build_ue_material(name, maps, use_ao)
    return list(sets)


# ---------------------------------------------------------------------------
# Live textures (timer)
# ---------------------------------------------------------------------------
_live_state = {"stamp": None, "last_check": 0.0}


def _live_tick():
    scene = bpy.context.scene if bpy.context else None
    if scene is None or not scene.get("gas_live", False):
        return 2.0
    asset_dir, _ = current_asset()
    if not asset_dir:
        return 2.0
    changed = False
    # New/renamed texture sets: Painter writes TEX/.pipeline/last_export.json after each export.
    stamp_path = os.path.join(pc.task_dir(asset_dir, "TEX"), PIPELINE_DIR, "last_export.json")
    try:
        stamp = os.path.getmtime(stamp_path)
    except OSError:
        stamp = None
    if stamp and stamp != _live_state["stamp"]:
        first = _live_state["stamp"] is None
        _live_state["stamp"] = stamp
        if not first:
            build_materials_for_asset(asset_dir, scene.get("gas_use_ao", False))
            changed = True
    # Changed pixels: reload every image whose file is newer than when it was loaded.
    for img in bpy.data.images:
        if img.source != "FILE" or not img.filepath:
            continue
        path = bpy.path.abspath(img.filepath)
        try:
            mt = os.path.getmtime(path)
        except OSError:
            continue
        if img.get("gas_mtime") is None:
            img["gas_mtime"] = mt
        elif mt > img["gas_mtime"] + 0.01:
            try:
                img.reload()
                img["gas_mtime"] = mt
                changed = True
            except RuntimeError:
                pass  # file still being written; try next tick
    if changed:
        for window in bpy.context.window_manager.windows:
            for area in window.screen.areas:
                if area.type in ("VIEW_3D", "NODE_EDITOR", "IMAGE_EDITOR"):
                    area.tag_redraw()
    return 2.0


# ---------------------------------------------------------------------------
# Substance Painter
# ---------------------------------------------------------------------------
def painter_startup_dir():
    p = prefs()
    if p and p.painter_startup_dir:
        return bpy.path.abspath(p.painter_startup_dir)
    return pc.painter_startup_dir()   # follows OneDrive / redirected Documents, like Painter


def install_painter_plugin():
    """Copy pipeline_bridge.py to Painter's user startup folder if missing or different."""
    dst_dir = painter_startup_dir()
    dst = os.path.join(dst_dir, PAINTER_PLUGIN_NAME)
    with open(PAINTER_PLUGIN_SRC, "rb") as f:
        src_bytes = f.read()
    try:
        with open(dst, "rb") as f:
            if f.read() == src_bytes:
                return dst, False
    except OSError:
        pass
    os.makedirs(dst_dir, exist_ok=True)
    with open(dst, "wb") as f:
        f.write(src_bytes)
    return dst, True


def painter_remote(script, timeout=2.0):
    """Run Python in a running Painter (started with --enable-remote-scripting). Raises OSError if none."""
    body = json.dumps({"python": base64.b64encode(script.encode("utf-8")).decode("ascii")}).encode("utf-8")
    req = urllib.request.Request(PAINTER_REMOTE_URL, data=body, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "replace")


def launch_painter(job_path):
    from . import roundtrip as rt
    p = prefs()
    # One place to set it: GM's Screen > Settings. The add-on preference is only an override for people
    # who use the add-on without GM's Screen.
    candidates = [rt.tool("painter_exe"), bpy.path.abspath(p.painter_exe) if p and p.painter_exe else "",
                  PAINTER_EXE_DEFAULT]
    exe = ""
    for c in candidates:
        if c and os.path.isfile(rt.app_binary(c)):
            exe = rt.app_binary(c)
            break
    if not exe:
        raise OSError("Substance Painter was not found. Set its path in GM's Screen > Settings > Applications "
                      "(or in this add-on's preferences if you don't use GM's Screen).")
    env = dict(os.environ)
    env["PIPELINE_PAINTER_JOB"] = job_path
    kwargs = {}
    if os.name == "nt":
        kwargs["creationflags"] = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    subprocess.Popen([exe, "--enable-remote-scripting", "--disable-version-checking"], env=env,
                     close_fds=True, **kwargs)


def export_fbx_collection(coll, path, triangulate):
    bpy.ops.export_scene.fbx(
        filepath=path, collection=coll.name, use_selection=False,
        apply_unit_scale=True, apply_scale_options="FBX_SCALE_ALL",
        axis_forward="-Z", axis_up="Y", object_types={"MESH"},
        use_mesh_modifiers=True, mesh_smooth_type="FACE", use_triangles=triangulate,
        use_tspace=False, add_leaf_bones=False, bake_anim=False, path_mode="STRIP",
        embed_textures=False)


def meshes_in(coll):
    return [ob for ob in coll.all_objects if ob.type == "MESH"]


# ---------------------------------------------------------------------------
# Background copy (refs)
# ---------------------------------------------------------------------------
CHUNK = 8 * 1024 * 1024
_copy_job = None


class CopyCancelled(Exception):
    pass


class CopyJob:
    """Copies (src, dst) file pairs in a thread."""

    def __init__(self, pairs, on_done):
        self.pairs = pairs
        self.on_done = on_done
        self.failed = []
        self.total_bytes = sum(os.path.getsize(s) for s, _ in pairs)
        self.done_bytes = 0
        self.done_files = 0
        self.cancel = False
        self.finished = False
        self.thread = threading.Thread(target=self._run, daemon=True)

    def start(self):
        self.thread.start()

    def _copy_file(self, src, dst):
        part = dst + ".partial"
        try:
            with open(src, "rb") as fi, open(part, "wb") as fo:
                while True:
                    if self.cancel:
                        raise CopyCancelled()
                    buf = fi.read(CHUNK)
                    if not buf:
                        break
                    fo.write(buf)
                    self.done_bytes += len(buf)
            shutil.copystat(src, part)
            os.replace(part, dst)
        finally:
            if os.path.exists(part):
                try:
                    os.remove(part)
                except OSError:
                    pass

    def _run(self):
        try:
            for src, dst in self.pairs:
                try:
                    self._copy_file(src, dst)
                except CopyCancelled:
                    raise
                except OSError as e:
                    self.failed.append(f"{os.path.basename(src)} ({e})")
                self.done_files += 1
        except CopyCancelled:
            self.cancel = True
        finally:
            self.finished = True

    def status(self):
        mb = 1024 ** 2
        return (f"Game Art Setup: copying refs {self.done_files}/{len(self.pairs)} "
                f"({self.done_bytes / mb:.0f}/{self.total_bytes / mb:.0f} MB)  (Esc to cancel)")


class GAS_OT_copy_progress(bpy.types.Operator):
    """Watch the background ref copy; Esc cancels it"""
    bl_idname = "gameart.copy_progress"
    bl_label = "Game Art Setup: Copying"

    _timer = None

    def invoke(self, context, event):
        wm = context.window_manager
        self._timer = wm.event_timer_add(0.25, window=context.window)
        wm.modal_handler_add(self)
        return {"RUNNING_MODAL"}

    def modal(self, context, event):
        job = _copy_job
        if event.type == "ESC" and event.value == "PRESS" and not job.finished:
            job.cancel = True
        if event.type != "TIMER":
            return {"PASS_THROUGH"}
        if not job.finished:
            if context.workspace:
                context.workspace.status_text_set(job.status())
            return {"PASS_THROUGH"}
        context.window_manager.event_timer_remove(self._timer)
        if context.workspace:
            context.workspace.status_text_set(None)
        if job.failed:
            self.report({"WARNING"}, "Some refs failed to copy: " + "; ".join(job.failed[:5]))
        job.on_done(context, job)
        return {"FINISHED"}


# ---------------------------------------------------------------------------
# Dialog helpers and shared state
# ---------------------------------------------------------------------------
def props_dialog(context, op, width, title, confirm_text):
    wm = context.window_manager
    try:
        return wm.invoke_props_dialog(op, width=width, title=title, confirm_text=confirm_text)
    except TypeError:
        return wm.invoke_props_dialog(op, width=width)


def launch_new_blender():
    kwargs = {}
    if os.name == "nt":
        kwargs["creationflags"] = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    subprocess.Popen([bpy.app.binary_path], close_fds=True, **kwargs)


def register_state():
    wm = bpy.types.WindowManager
    wm.gas_root = StringProperty()
    wm.gas_root_how = StringProperty()
    wm.gas_root_chosen = StringProperty()
    wm.gas_next = StringProperty()  # "ASSET" | "ENV": what to start after the root is known
    bpy.types.Scene.gas_live_ui = BoolProperty(
        name="Live Textures", description="Reload textures when Painter re-exports them",
        get=lambda s: bool(s.get("gas_live", False)), set=lambda s, v: s.__setitem__("gas_live", v))
    bpy.types.Scene.gas_use_ao_ui = BoolProperty(
        name="Multiply AO into Base Color",
        description="Off matches UE5 (AO only affects indirect light there)",
        get=lambda s: bool(s.get("gas_use_ao", False)), set=lambda s, v: s.__setitem__("gas_use_ao", v))


def unregister_state():
    for name in ("gas_root", "gas_root_how", "gas_root_chosen", "gas_next"):
        if hasattr(bpy.types.WindowManager, name):
            delattr(bpy.types.WindowManager, name)
    for name in ("gas_live_ui", "gas_use_ao_ui"):
        if hasattr(bpy.types.Scene, name):
            delattr(bpy.types.Scene, name)


# ---------------------------------------------------------------------------
# Entry: resolve root, then asset or environment dialog
# ---------------------------------------------------------------------------
class GAS_OT_start(bpy.types.Operator):
    """Start New Asset / New Environment (warns if a saved scene is open)"""
    bl_idname = "gameart.start"
    bl_label = "Scene Already Exists"

    what: StringProperty(options={"HIDDEN"})
    mode: EnumProperty(
        name="Mode",
        items=[
            ("FRESH", "Open Fresh Blender", "Launch a second Blender with the startup scene; this one stays open"),
            ("CONTINUE", "Continue With Current Scene", "Set up the new file from this scene"),
        ],
        default="FRESH",
    )

    def invoke(self, context, event):
        context.window_manager.gas_next = self.what
        if not bpy.data.filepath:
            bpy.ops.gameart.begin("INVOKE_DEFAULT")
            return {"FINISHED"}
        return props_dialog(context, self, 460, "Scene Already Exists", "OK")

    def draw(self, context):
        col = self.layout.column()
        col.label(text="Scene already exists:", icon="ERROR")
        col.label(text=os.path.basename(bpy.data.filepath))
        col.label(text="Open Fresh Blender starts a new window; click the button again there.", icon="INFO")
        col.separator()
        col.prop(self, "mode", expand=True)
        col.label(text="Cancel = do nothing.")

    def execute(self, context):
        if self.mode == "CONTINUE":
            bpy.ops.gameart.begin("INVOKE_DEFAULT")
        else:
            try:
                launch_new_blender()
            except OSError as e:
                self.report({"ERROR"}, f"Could not launch Blender: {e}")
                return {"CANCELLED"}
            self.report({"INFO"}, "Launched a new Blender. Click the button again there.")
        return {"FINISHED"}


class GAS_OT_no_project(bpy.types.Operator):
    """No active Blender project: choose an existing one or create a new one"""
    bl_idname = "gameart.no_project"
    bl_label = "No Blender Project"

    mode: EnumProperty(
        name="Mode",
        items=[
            ("CHOOSE", "Choose Existing Project", "Pick a folder inside an existing Blender project"),
            ("CREATE", "Create New Project", "Pick a folder to become a new Blender project root"),
        ],
        default="CHOOSE",
    )

    def invoke(self, context, event):
        return props_dialog(context, self, 420, "No Blender Project", "Select Folder")

    def draw(self, context):
        col = self.layout.column()
        col.label(text="This scene isn't inside a Blender project.", icon="ERROR")
        col.separator()
        col.prop(self, "mode", expand=True)

    def execute(self, context):
        bpy.ops.gameart.project_folder("INVOKE_DEFAULT", mode=self.mode)
        return {"FINISHED"}


class GAS_OT_project_folder(bpy.types.Operator):
    """Pick the project folder"""
    bl_idname = "gameart.project_folder"
    bl_label = "Use as Project Folder"

    directory: StringProperty(subtype="DIR_PATH")
    filter_folder: BoolProperty(default=True, options={"HIDDEN"})
    mode: StringProperty(options={"HIDDEN"})

    def invoke(self, context, event):
        context.window_manager.fileselect_add(self)
        return {"RUNNING_MODAL"}

    def execute(self, context):
        folder = os.path.normpath(self.directory)
        if not os.path.isdir(folder):
            self.report({"ERROR"}, f"Not a folder: {folder}")
            return {"CANCELLED"}
        existing = find_project_root(folder)
        if self.mode == "CHOOSE":
            if not existing:
                self.report({"ERROR"}, f"No Blender project found at or above: {folder}")
                return {"CANCELLED"}
            root = existing
        else:
            if existing:
                self.report({"ERROR"}, f"Already inside a Blender project: {existing}")
                return {"CANCELLED"}
            try:
                create_project(folder, os.path.basename(folder))
            except OSError as e:
                self.report({"ERROR"}, f"Could not create project: {e}")
                return {"CANCELLED"}
            root = folder
            self.report({"INFO"}, f"Created Blender project in {root}")
        context.window_manager.gas_root_chosen = root
        bpy.ops.gameart.begin("INVOKE_DEFAULT")
        return {"FINISHED"}


class GAS_OT_begin(bpy.types.Operator):
    """Resolve the project root, then open the asset or environment dialog"""
    bl_idname = "gameart.begin"
    bl_label = "Game Art Setup"

    def invoke(self, context, event):
        wm = context.window_manager
        root, how = resolve_root(wm)
        if not root:
            bpy.ops.gameart.no_project("INVOKE_DEFAULT")
            return {"CANCELLED"}
        if not os.path.isdir(root):
            self.report({"ERROR"}, f"Project root not reachable: {root}")
            return {"CANCELLED"}
        wm.gas_root, wm.gas_root_how = root, how
        save_last_root(root)
        if wm.gas_next == "ENV":
            bpy.ops.gameart.new_env("INVOKE_DEFAULT")
        else:
            bpy.ops.gameart.new_asset("INVOKE_DEFAULT")
        return {"FINISHED"}


# ---------------------------------------------------------------------------
# New Asset
# ---------------------------------------------------------------------------
def category_items(self, context):
    return [(c[0], c[1], "") for c in CATEGORIES]


def env_items(self, context):
    envs = list_envs(context.window_manager.gas_root)
    return [(e, e, "") for e in envs] or [("", "(no environments yet)", "")]


def asset_dir_for(root, dest, env, cat_id, name):
    if dest == "UNIQUE":
        return os.path.join(root, pc.ENV_DIR, env, pc.ENV_UNIQUE_DIR, name)
    return os.path.join(root, pc.LIBRARY_DIR, cat_id, name)


class GAS_OT_new_asset(bpy.types.Operator):
    """Create a game asset: folders, asset.json, MDL file, refs"""
    bl_idname = "gameart.new_asset"
    bl_label = "New Asset"

    dest: EnumProperty(name="Destination", items=[
        ("LIBRARY", "Shared asset", "Reusable asset under Assets/<Category>, usable in any environment"),
        ("UNIQUE", "Only in one environment", "Asset used only by one environment: <Env>/Assets/<Asset>"),
    ], default="LIBRARY")
    env: EnumProperty(name="Environment", items=env_items,
                      description="The environment this asset belongs to (only for 'Only in one environment')")
    category: EnumProperty(name="Category", items=category_items, default=3,
                           update=lambda s, c: setattr(s, "mesh_type", category(s.category)[2]))
    asset_name: StringProperty(name="Asset Name", description="PascalCase, letters/digits/_ e.g. Crate_Wood_A")
    mesh_type: EnumProperty(name="Mesh", items=[("STATIC", "Static", "No bones: props, weapons, buildings (SM_)"),
                                                 ("SKELETAL", "Skeletal", "Has bones: characters, creatures (SK_)")],
                            description="Static meshes have no bones; skeletal meshes get RIG and ANIM tasks")
    texture_size: EnumProperty(name="Texture Size", items=TEXTURE_SIZES, default="2048",
                               description="Texture resolution Painter starts with (512 px per meter is the target)")
    approx_height: FloatProperty(name="Approx Height (m)", default=1.0, min=0.01, soft_max=50,
                                 description="Used to scale front/side/top reference images")
    ref_source: StringProperty(name="Ref Images (optional)", subtype="DIR_PATH",
                               description="Folder whose images are copied into Ref")
    engine: EnumProperty(name="Engine Preset", items=ENGINE_PRESETS, default="UE5",
                         description="Export settings and naming for this game engine")
    clear_startup: BoolProperty(name="Remove startup Cube/Light/Camera", default=True,
                                description="Start the new file without Blender's default cube, light and camera")

    def invoke(self, context, event):
        p = prefs()
        if p:
            self.engine = p.engine_preset
        return props_dialog(context, self, 520, "New Asset", "Next")

    def draw(self, context):
        wm = context.window_manager
        col = self.layout.column()
        col.label(text=f"Project: {wm.gas_root}  ({wm.gas_root_how})")
        col.separator()
        col.row().prop(self, "dest", expand=True)
        if self.dest == "UNIQUE":
            col.prop(self, "env")
        col.prop(self, "category")
        col.prop(self, "asset_name")
        cat = category(self.category)
        if cat[4]:
            col.row().prop(self, "mesh_type", expand=True)
            col.prop(self, "approx_height")
            col.prop(self, "engine")
        if "TEX" in cat[3]:
            col.prop(self, "texture_size")
        col.prop(self, "ref_source")
        if cat[4] and not bpy.data.filepath:
            col.prop(self, "clear_startup")

    def execute(self, context):
        wm = context.window_manager
        name = self.asset_name.strip()
        if not NAME_RE.match(name):
            self.report({"ERROR"}, "Asset name: start with a letter; letters, digits and _ only (e.g. Crate_Wood_A)")
            return {"CANCELLED"}
        if self.dest == "UNIQUE" and not self.env:
            self.report({"ERROR"}, "No environment selected (create one with New Environment)")
            return {"CANCELLED"}
        asset_dir = asset_dir_for(wm.gas_root, self.dest, self.env, self.category, name)
        if os.path.exists(asset_dir):
            self.report({"ERROR"}, f"Asset already exists: {asset_dir}")
            return {"CANCELLED"}
        src = bpy.path.abspath(self.ref_source) if self.ref_source else ""
        if src and not os.path.isdir(src):
            self.report({"ERROR"}, f"Ref folder not found: {src}")
            return {"CANCELLED"}
        bpy.ops.gameart.confirm_asset(
            "INVOKE_DEFAULT", asset_dir=asset_dir, asset_name=name, category=self.category,
            mesh_type=self.mesh_type if category(self.category)[4] else "STATIC",
            kind="unique" if self.dest == "UNIQUE" else "library",
            env=self.env if self.dest == "UNIQUE" else "", texture_size=self.texture_size,
            approx_height=self.approx_height, ref_source=src, engine=self.engine,
            clear_startup=self.clear_startup)
        return {"FINISHED"}


class GAS_OT_confirm_asset(bpy.types.Operator):
    """Review and confirm: everything is written here"""
    bl_idname = "gameart.confirm_asset"
    bl_label = "New Asset: Review and Confirm"

    asset_dir: StringProperty(options={"HIDDEN"})
    asset_name: StringProperty(options={"HIDDEN"})
    category: StringProperty(options={"HIDDEN"})
    mesh_type: StringProperty(options={"HIDDEN"})
    kind: StringProperty(options={"HIDDEN"})
    env: StringProperty(options={"HIDDEN"})
    texture_size: StringProperty(options={"HIDDEN"})
    approx_height: FloatProperty(options={"HIDDEN"})
    ref_source: StringProperty(options={"HIDDEN"})
    engine: StringProperty(options={"HIDDEN"})
    clear_startup: BoolProperty(options={"HIDDEN"})

    def invoke(self, context, event):
        return props_dialog(context, self, 640, "New Asset: Review", "Create")

    def _refs(self):
        if not self.ref_source:
            return []
        return sorted(f for f in os.listdir(self.ref_source)
                      if os.path.isfile(os.path.join(self.ref_source, f))
                      and f.lower().endswith(REF_IMAGE_EXT + (".pur",)))

    def draw(self, context):
        cat = category(self.category)
        col = self.layout.column()
        col.label(text="On Create:")
        box = col.box()
        box.label(text=f"Create folder: {self.asset_dir}")
        box.label(text="Subfolders: " + ", ".join(asset_dirs_for(self.category, self.mesh_type)))
        box.label(text=f"Write {ASSET_JSON} ({cat[1]}, {self.mesh_type.lower()}, {self.kind})")
        if cat[4]:
            box.label(text="Save open scene as: " + task_file(self.asset_dir, self.asset_name, "MDL"))
            box.label(text=f"Live export: {EXPORT_DIR}/{engine_asset_name(self.asset_name, self.mesh_type)} "
                           f"({self.engine})")
        refs = self._refs()
        if refs:
            box.label(text=f"Copy {len(refs)} ref file(s) to {pc.REF_DIR} and load them on image planes")
        col.label(text="Cancel = nothing is created or saved.", icon="INFO")

    def execute(self, context):
        if os.path.exists(self.asset_dir):
            self.report({"ERROR"}, f"Asset already exists: {self.asset_dir}")
            return {"CANCELLED"}
        cat = category(self.category)
        try:
            build_asset_tree(self.asset_dir, self.category, self.mesh_type)
            data = new_asset_json(self.asset_name, self.category, self.mesh_type, self.kind, self.env,
                                  self.texture_size)
            write_json(os.path.join(self.asset_dir, ASSET_JSON), data)
        except OSError as e:
            self.report({"ERROR"}, f"Folder creation failed: {e}")
            return {"CANCELLED"}

        blend = None
        if cat[4]:
            if self.clear_startup and not bpy.data.filepath:
                for ob in list(context.scene.objects):
                    if ob.name in ("Cube", "Light", "Camera"):
                        bpy.data.objects.remove(ob)
            ref = setup_model_scene(self.asset_name, self.mesh_type, self.engine)
            context.scene["gas_ref_height"] = self.approx_height
            scale_ref = add_scale_reference(ref)
            blend = task_file(self.asset_dir, self.asset_name, "MDL")
            bpy.ops.wm.save_as_mainfile(filepath=blend, check_existing=False)
            set_task(self.asset_dir, "MDL", "wip", blend)
            self.report({"INFO"}, f"Saved {os.path.basename(blend)} (scale ref: {scale_ref})")
        else:
            self.report({"INFO"}, f"Created {cat[1]} asset folders in {self.asset_dir}")

        pairs = [(os.path.join(self.ref_source, f), os.path.join(pc.ref_dir(self.asset_dir), f))
                 for f in self._refs()]
        if pairs:
            asset_dir, height, has_blend = self.asset_dir, self.approx_height, blend is not None

            def on_done(ctx, job):
                if has_blend and not job.cancel:
                    o, g = load_reference_images(bpy.data.collections[COLL_REF],
                                                 pc.ref_dir(asset_dir), height)
                    bpy.ops.wm.save_mainfile()
                    print(f"[Game Art Setup] Refs loaded: {o} ortho, {g} grid")

            global _copy_job
            _copy_job = CopyJob(pairs, on_done)
            _copy_job.start()
            bpy.ops.gameart.copy_progress("INVOKE_DEFAULT")
        return {"FINISHED"}


# ---------------------------------------------------------------------------
# New Environment
# ---------------------------------------------------------------------------
class GAS_OT_new_env(bpy.types.Operator):
    """Create an environment: folders, environment.json with its tasks, and the Blockout file from the open scene"""
    bl_idname = "gameart.new_env"
    bl_label = "New Environment"

    env_name: StringProperty(name="Environment Name", description="PascalCase, e.g. DesertOutpost")
    clear_startup: BoolProperty(name="Remove startup Cube/Light/Camera", default=True,
                                description="Start the new file without Blender's default cube, light and camera")

    def invoke(self, context, event):
        return props_dialog(context, self, 520, "New Environment", "Create")

    def draw(self, context):
        wm = context.window_manager
        col = self.layout.column()
        col.label(text=f"Project: {wm.gas_root}  ({wm.gas_root_how})")
        col.prop(self, "env_name")
        if self.env_name.strip():
            d = os.path.join(wm.gas_root, pc.ENV_DIR, self.env_name.strip())
            box = col.box()
            box.label(text=f"Create: {d}")
            box.label(text=f"Save open scene as: {pc.ENV_BLOCKOUT_DIR}/{self.env_name.strip()}_Blockout.blend")
            box.label(text="Tasks: " + ", ".join(t[1] for t in pc.ENV_TASKS))
        if not bpy.data.filepath:
            col.prop(self, "clear_startup")

    def execute(self, context):
        wm = context.window_manager
        name = self.env_name.strip()
        if not NAME_RE.match(name):
            self.report({"ERROR"}, "Environment name: start with a letter; letters, digits and _ only")
            return {"CANCELLED"}
        env_dir = os.path.join(wm.gas_root, pc.ENV_DIR, name)
        if os.path.exists(env_dir):
            self.report({"ERROR"}, f"Environment already exists: {env_dir}")
            return {"CANCELLED"}
        blockout = env_task_file(env_dir, name, "BLOCKOUT", 1)
        try:
            pc.create_env_folders(wm.gas_root, name, user_name())
        except (OSError, ValueError) as e:
            self.report({"ERROR"}, f"Folder creation failed: {e}")
            return {"CANCELLED"}
        if self.clear_startup and not bpy.data.filepath:
            clear_startup_objects(context.scene)
        setup_env_scene(context, name, "BLOCKOUT")
        bpy.ops.wm.save_as_mainfile(filepath=blockout, check_existing=False)
        set_task(env_dir, "BLOCKOUT", "wip", blockout)
        self.report({"INFO"}, f"Saved {os.path.basename(blockout)}")
        return {"FINISHED"}


class GAS_OT_env_task_file(bpy.types.Operator):
    """Open the latest file of this environment task, or create its first file (Layout: links the latest Blockout
    as a guide). Saves the open file first"""
    bl_idname = "gameart.env_task_file"
    bl_label = "Environment Task File"

    task: StringProperty()

    def invoke(self, context, event):
        if bpy.data.is_dirty and bpy.data.filepath:
            try:
                return context.window_manager.invoke_confirm(
                    self, event, title="Save and switch file", confirm_text="Save and Continue",
                    message=f"Save {os.path.basename(bpy.data.filepath)} first?")
            except TypeError:
                return context.window_manager.invoke_confirm(self, event)
        return self.execute(context)

    def execute(self, context):
        env_dir, data = current_env()
        if not env_dir or self.task not in pc.ENV_BLENDER_TASKS:
            self.report({"ERROR"}, "Open an environment's Blockout or Layout file first")
            return {"CANCELLED"}
        name = data.get("name") or os.path.basename(env_dir)
        latest = latest_task_file(env_dir, name, self.task)
        if latest and os.path.normcase(latest) == os.path.normcase(bpy.data.filepath):
            self.report({"INFO"}, "That is the open file")
            return {"CANCELLED"}
        if bpy.data.filepath and bpy.data.is_dirty:
            bpy.ops.wm.save_mainfile()
        if latest:
            bpy.ops.wm.open_mainfile(filepath=latest)
            return {"FINISHED"}
        target = env_task_file(env_dir, name, self.task)
        os.makedirs(os.path.dirname(target), exist_ok=True)
        _pending.update(what="ENV", task=self.task, name=name, env_dir=env_dir, target=target,
                        blockout=latest_task_file(env_dir, name, "BLOCKOUT") or "")
        bpy.ops.wm.read_homefile()
        return {"FINISHED"}


class GAS_OT_update_blockout_guide(bpy.types.Operator):
    """Point the Blockout guide at the latest Blockout file (after a Version Up of the blockout)"""
    bl_idname = "gameart.update_blockout_guide"
    bl_label = "Update Blockout Guide"

    def execute(self, context):
        env_dir, data = current_env()
        if not env_dir:
            self.report({"ERROR"}, "Open an environment's Layout file first")
            return {"CANCELLED"}
        latest = latest_task_file(env_dir, data.get("name") or os.path.basename(env_dir), "BLOCKOUT")
        if not latest:
            self.report({"ERROR"}, "No Blockout file yet")
            return {"CANCELLED"}
        def norm(path):
            return os.path.normcase(os.path.normpath(bpy.path.abspath(path)))

        for lib in bpy.data.libraries:
            if os.path.dirname(norm(lib.filepath)) == os.path.dirname(norm(latest)):
                if norm(lib.filepath) != norm(latest):
                    lib.filepath = bpy.path.relpath(latest) if bpy.data.filepath else latest
                    lib.reload()
                self.report({"INFO"}, f"Blockout guide: {os.path.basename(latest)}")
                return {"FINISHED"}
        if link_blockout_guide(latest):
            self.report({"INFO"}, f"Linked {os.path.basename(latest)} as the Blockout guide")
            return {"FINISHED"}
        self.report({"ERROR"}, f"No {COLL_BLOCKOUT} collection in {os.path.basename(latest)}")
        return {"CANCELLED"}


def library_asset_items(self, context):
    root = find_project_root(os.path.dirname(bpy.data.filepath)) if bpy.data.filepath else None
    root = root or active_project_root()[0] or load_last_root()
    items = []
    if not root:
        return [("", "(no project)", "")]
    env = env_name(context)
    patterns = [os.path.join(root, pc.LIBRARY_DIR)]
    if env:
        patterns.append(os.path.join(root, pc.ENV_DIR, env, pc.ENV_UNIQUE_DIR))
    for base in patterns:
        if not os.path.isdir(base):
            continue
        for dirpath, dirnames, filenames in os.walk(base):
            if ASSET_JSON in filenames:
                data = read_json(os.path.join(dirpath, ASSET_JSON)) or {}
                if category(data.get("category", ""))[4]:
                    label = f"{data.get('category', '?')} / {data.get('name', os.path.basename(dirpath))}"
                    items.append((dirpath, label, dirpath))
                dirnames[:] = []
    return sorted(items, key=lambda i: i[1].lower()) or [("", "(no model assets found)", "")]


class GAS_OT_link_asset(bpy.types.Operator):
    """Link an asset's published export collection (RIG for skeletal, else MDL) as an instance at the 3D cursor"""
    bl_idname = "gameart.link_asset"
    bl_label = "Link Asset"
    bl_property = "asset"

    asset: EnumProperty(name="Asset", items=library_asset_items,
                        description="The asset to link into this layout (its published version when there is one)")

    def invoke(self, context, event):
        context.window_manager.invoke_search_popup(self)
        return {"RUNNING_MODAL"}

    def execute(self, context):
        if not self.asset:
            return {"CANCELLED"}
        from . import publish_blender
        data = read_json(os.path.join(self.asset, ASSET_JSON)) or {}
        name = data.get("name", "")
        mesh_type = data.get("mesh_type", "static").upper()
        root = publish_blender.project_root(self.asset + os.sep + "x") or os.path.dirname(self.asset)
        src, published = publish_blender.link_source(root, self.asset)
        if not src:
            self.report({"ERROR"}, f"No MDL/RIG file found for {name}")
            return {"CANCELLED"}
        if not published:
            self.report({"WARNING"}, f"{name} has no publish yet: linked its work file")
        coll_name = export_collection_name(name, mesh_type)
        with bpy.data.libraries.load(src, link=True, relative=True) as (data_from, data_to):
            if coll_name not in data_from.collections:
                coll_name = next((c for c in data_from.collections if c.startswith("EXPORT_")), None)
            data_to.collections = [coll_name] if coll_name else []
        if not data_to.collections or data_to.collections[0] is None:
            self.report({"ERROR"}, f"No EXPORT_ collection in {os.path.basename(src)}")
            return {"CANCELLED"}
        coll = data_to.collections[0]
        inst = bpy.data.objects.new(name, None)
        inst.instance_type = "COLLECTION"
        inst.instance_collection = coll
        inst.location = context.scene.cursor.location
        target_name = "Unique_Instances" if data.get("kind") == "unique" else "Library_Instances"
        target = bpy.data.collections.get(target_name) or context.scene.collection
        target.objects.link(inst)
        self.report({"INFO"}, f"Linked {coll.name} from {os.path.basename(src)}")
        return {"FINISHED"}


# ---------------------------------------------------------------------------
# Asset file actions
# ---------------------------------------------------------------------------
class GAS_OT_reload_refs(bpy.types.Operator):
    """Load new images from Ref onto image planes (existing ones are kept)"""
    bl_idname = "gameart.reload_refs"
    bl_label = "Reload Refs"

    def execute(self, context):
        asset_dir, _ = current_asset()
        if not asset_dir:
            self.report({"ERROR"}, "Open an asset file first")
            return {"CANCELLED"}
        ref = ensure_collection(COLL_REF)
        ref.hide_render = True
        o, g = load_reference_images(ref, pc.ref_dir(asset_dir),
                                     float(context.scene.get("gas_ref_height", 1.0)))
        self.report({"INFO"}, f"Refs added: {o} ortho, {g} grid")
        return {"FINISHED"}


class GAS_OT_set_status(bpy.types.Operator):
    """Set a task status in asset.json"""
    bl_idname = "gameart.set_status"
    bl_label = "Set Status"

    task: StringProperty()
    status: EnumProperty(items=TASK_STATUSES)

    def execute(self, context):
        asset_dir, _ = current_asset()
        if not asset_dir:
            asset_dir, _ = current_env()
        if not asset_dir:
            return {"CANCELLED"}
        set_task(asset_dir, self.task, self.status)
        return {"FINISHED"}


class GAS_OT_apply_engine(bpy.types.Operator):
    """Reconfigure the export collection for an engine"""
    bl_idname = "gameart.apply_engine"
    bl_label = "Apply Engine Preset"

    engine: EnumProperty(name="Engine", items=ENGINE_PRESETS,
                         description="Export settings and naming for this game engine")

    def execute(self, context):
        coll = find_export_collection()
        if not coll:
            self.report({"ERROR"}, "No EXPORT_ collection in this file")
            return {"CANCELLED"}
        name = coll.name[len("EXPORT_"):]
        out = configure_exporter(coll, self.engine, f"//../{EXPORT_DIR}", name)
        context.scene["gas_engine"] = self.engine
        self.report({"INFO"}, f"Exporter set to {self.engine}: {out}")
        return {"FINISHED"}


class GAS_OT_export_mesh(bpy.types.Operator):
    """Run the export collection's exporter (same as Collection > Export)"""
    bl_idname = "gameart.export_mesh"
    bl_label = "Export Mesh"

    def execute(self, context):
        coll = find_export_collection()
        if not coll or not len(coll.exporters):
            self.report({"ERROR"}, "No EXPORT_ collection with an exporter in this file")
            return {"CANCELLED"}
        if not bpy.data.filepath:
            self.report({"ERROR"}, "Save the file first")
            return {"CANCELLED"}
        problems = check_collision_names(coll)
        ep = coll.exporters[0].export_properties
        # Files set up before 1.3.1 used "FBX All" for UE5 static meshes; bake cm into the file instead.
        if (coll.name.startswith("EXPORT_SM_") and getattr(ep, "apply_scale_options", "") == "FBX_SCALE_ALL"):
            ep.apply_scale_options = "FBX_SCALE_NONE"
        out = bpy.path.abspath(coll.exporters[0].filepath)
        os.makedirs(os.path.dirname(out), exist_ok=True)
        with context.temp_override(collection=coll):
            bpy.ops.collection.export_all()
        asset_dir, _ = current_asset()
        if asset_dir:
            def fn(data):
                data.setdefault("exports", {})["mesh"] = {"file": rel(out, asset_dir), "time": now_iso()}
            update_asset_json(asset_dir, fn)
        msg = f"Exported {os.path.basename(out)}"
        if problems:
            self.report({"WARNING"}, msg + ". Collision names: " + "; ".join(problems[:4]))
        else:
            self.report({"INFO"}, msg)
        return {"FINISHED"}


def check_collision_names(export_coll):
    """UCX_/UBX_/USP_/UCP_ must be <prefix>_<render mesh name>_## (Unreal rule)."""
    meshes = {ob.name for ob in export_coll.all_objects if ob.type == "MESH"
              and not re.match(r"^U(CX|BX|SP|CP)_", ob.name)}
    problems = []
    for ob in export_coll.all_objects:
        m = re.match(r"^U(CX|BX|SP|CP)_(.+?)(_\d+)?$", ob.name)
        if m and m.group(2) not in meshes:
            problems.append(f"{ob.name} matches no render mesh")
    return problems


class GAS_OT_export_anims(bpy.types.Operator):
    """Export each action as its own FBX (AS_<Asset>_<Clip>.fbx) into Export/Anim"""
    bl_idname = "gameart.export_anims"
    bl_label = "Export Animations"

    def execute(self, context):
        asset_dir, data = current_asset()
        if not asset_dir:
            self.report({"ERROR"}, "Open an asset file first")
            return {"CANCELLED"}
        arm = context.active_object if context.active_object and context.active_object.type == "ARMATURE" else None
        if arm is None:
            arms = [ob for ob in context.scene.objects if ob.type == "ARMATURE" and ob.library is None]
            if len(arms) != 1:
                self.report({"ERROR"}, "Select the armature to export (found %d)" % len(arms))
                return {"CANCELLED"}
            arm = arms[0]
        actions = [a for a in bpy.data.actions if a.library is None and (a.users or a.use_fake_user)]
        if not actions:
            self.report({"ERROR"}, "No actions to export")
            return {"CANCELLED"}
        name = data["name"]
        out_dir = os.path.join(asset_dir, EXPORT_DIR, "Anim")
        os.makedirs(out_dir, exist_ok=True)
        if arm.animation_data is None:
            arm.animation_data_create()
        ad = arm.animation_data
        old_action, old_range = ad.action, (context.scene.frame_start, context.scene.frame_end)
        old_sel = [ob for ob in context.selected_objects]
        written = []
        try:
            for ob in context.selected_objects:
                ob.select_set(False)
            arm.select_set(True)
            context.view_layer.objects.active = arm
            for act in actions:
                ad.action = act
                a, b = act.frame_range
                context.scene.frame_start, context.scene.frame_end = int(a), int(b)
                clip = act.name if act.name.startswith("AS_") else f"AS_{name}_{act.name}"
                clip = re.sub(r"[^A-Za-z0-9_]", "_", clip)
                path = os.path.join(out_dir, clip + ".fbx")
                bpy.ops.export_scene.fbx(
                    filepath=path, use_selection=True, object_types={"ARMATURE"},
                    apply_unit_scale=True, apply_scale_options="FBX_SCALE_ALL",
                    axis_forward="-Z", axis_up="Y", add_leaf_bones=False,
                    use_armature_deform_only=True, bake_anim=True, bake_anim_use_all_bones=True,
                    bake_anim_use_nla_strips=False, bake_anim_use_all_actions=False,
                    bake_anim_force_startend_keying=True, bake_anim_step=1.0,
                    bake_anim_simplify_factor=0.0)
                written.append(clip)
        finally:
            ad.action = old_action
            context.scene.frame_start, context.scene.frame_end = old_range
            for ob in context.selected_objects:
                ob.select_set(False)
            for ob in old_sel:
                ob.select_set(True)

        def fn(d):
            d.setdefault("exports", {})["anims"] = {"files": [f"{EXPORT_DIR}/Anim/{c}.fbx" for c in written],
                                                     "time": now_iso()}
        update_asset_json(asset_dir, fn)
        self.report({"INFO"}, f"Exported {len(written)} animation(s) to {out_dir}")
        return {"FINISHED"}


# Pending setup to run after Blender loads a file (new RIG / ANIM file).
_pending = {}


@persistent
def _on_load_post(*_args):
    job = dict(_pending)
    _pending.clear()
    if not job:
        return
    try:
        if job["what"] == "RIG":
            _finish_rig(job)
        elif job["what"] == "ANIM":
            _finish_anim(job)
        elif job["what"] == "ENV":
            _finish_env(job)
    except Exception as e:  # report in the console; the file is still open
        print(f"[Game Art Setup] Setup after load failed: {e}")


def _finish_env(job):
    """New Blockout / Layout file from the startup scene (its default Cube, Light and Camera removed)."""
    clear_startup_objects(bpy.context.scene)
    setup_env_scene(bpy.context, job["name"], job["task"], job.get("blockout", ""))
    bpy.ops.wm.save_as_mainfile(filepath=job["target"], check_existing=False)
    set_task(job["env_dir"], job["task"], "wip", job["target"])


def _finish_rig(job):
    name = job["name"]
    old = bpy.data.collections.get(export_collection_name(name, "STATIC"))
    if old:
        old.name = export_collection_name(name, "SKELETAL")
    coll = bpy.data.collections.get(export_collection_name(name, "SKELETAL"))
    if coll is None:
        setup_model_scene(name, "SKELETAL", job["engine"])
        coll = bpy.data.collections.get(export_collection_name(name, "SKELETAL"))
    ensure_collection("Rig", coll)
    configure_exporter(coll, job["engine"], f"//../{EXPORT_DIR}", engine_asset_name(name, "SKELETAL"))
    bpy.ops.wm.save_mainfile()
    set_task(job["asset_dir"], "RIG", "wip", bpy.data.filepath)


def _finish_anim(job):
    name = job["name"]
    scene = bpy.context.scene
    set_units(scene)
    set_view_transform(scene)
    coll_name = export_collection_name(name, "SKELETAL")
    with bpy.data.libraries.load(job["rig"], link=True, relative=True) as (data_from, data_to):
        data_to.collections = [coll_name] if coll_name in data_from.collections else []
    if data_to.collections and data_to.collections[0]:
        linked = data_to.collections[0]
        scene.collection.children.link(linked)
        try:
            linked.override_hierarchy_create(scene, bpy.context.view_layer, do_fully_editable=True)
            if linked.name in scene.collection.children and linked.library is not None:
                scene.collection.children.unlink(linked)
        except Exception as e:
            print(f"[Game Art Setup] Library override failed ({e}); rig is linked without override")
    ref = ensure_collection(COLL_REF)
    ref.hide_render = True
    bpy.ops.wm.save_as_mainfile(filepath=job["target"], check_existing=False)
    set_task(job["asset_dir"], "ANIM", "wip", job["target"])


class GAS_OT_new_task_file(bpy.types.Operator):
    """Open the task's work file, or create it: RIG starts as a copy of the MDL file, ANIM links the RIG"""
    bl_idname = "gameart.new_task_file"
    bl_label = "New Task File"

    task: StringProperty()

    def execute(self, context):
        asset_dir, data = current_asset()
        if not asset_dir:
            self.report({"ERROR"}, "Open an asset file first")
            return {"CANCELLED"}
        name = data["name"]
        engine = context.scene.get("gas_engine", "UE5")
        existing = latest_task_file(asset_dir, name, self.task)
        if existing:                   # one file per task: open it instead of making another
            if bpy.data.filepath and bpy.data.is_dirty:
                bpy.ops.wm.save_mainfile()
            if os.path.normcase(existing) != os.path.normcase(bpy.data.filepath):
                bpy.ops.wm.open_mainfile(filepath=existing)
            return {"FINISHED"}
        target = task_file(asset_dir, name, self.task)
        os.makedirs(os.path.dirname(target), exist_ok=True)
        if bpy.data.filepath:
            bpy.ops.wm.save_mainfile()
        if self.task == "RIG":
            src = bpy.data.filepath
            if current_task() != "MDL":
                src = latest_task_file(asset_dir, name, "MDL")
            if not src:
                self.report({"ERROR"}, "No MDL file to start the rig from")
                return {"CANCELLED"}
            shutil.copy2(src, target)
            _pending.update(what="RIG", name=name, engine=engine, asset_dir=asset_dir)
            bpy.ops.wm.open_mainfile(filepath=target)
        elif self.task == "ANIM":
            rig = latest_task_file(asset_dir, name, "RIG")
            if not rig:
                self.report({"ERROR"}, "Create the RIG file first")
                return {"CANCELLED"}
            _pending.update(what="ANIM", name=name, engine=engine, asset_dir=asset_dir, rig=rig,
                            target=target)
            bpy.ops.wm.read_homefile(use_empty=True)
        return {"FINISHED"}


class GAS_OT_send_to_painter(bpy.types.Operator):
    """Export low/high for baking and open (or update) the Painter project"""
    bl_idname = "gameart.send_to_painter"
    bl_label = "Send to Painter"

    def execute(self, context):
        asset_dir, data = current_asset()
        if not asset_dir:
            self.report({"ERROR"}, "Open an asset file first")
            return {"CANCELLED"}
        bpy.ops.wm.save_mainfile()
        name = data["name"]
        low = bpy.data.collections.get(COLL_LOW)
        high = bpy.data.collections.get(COLL_HIGH)
        low_meshes = meshes_in(low) if low else []
        if not low_meshes:
            self.report({"ERROR"}, f"No meshes in the '{COLL_LOW}' collection")
            return {"CANCELLED"}
        warnings = []
        unassigned = [ob.name for ob in low_meshes if not any(s.material for s in ob.material_slots)]
        if unassigned:
            mat = ensure_material(name)
            for ob in low_meshes:
                if not any(s.material for s in ob.material_slots):
                    ob.data.materials.append(mat)
            warnings.append(f"assigned material '{name}' to {len(unassigned)} mesh(es)")
        bad_low = [ob.name for ob in low_meshes if not ob.name.endswith(LOW_SUFFIX)]
        high_meshes = meshes_in(high) if high else []
        bad_high = [ob.name for ob in high_meshes if not ob.name.endswith(HIGH_SUFFIX)
                    and HIGH_SUFFIX + "_" not in ob.name]
        if bad_low or bad_high:
            warnings.append("bake matching needs _low/_high names: " + ", ".join((bad_low + bad_high)[:4]))

        tex = pc.task_dir(asset_dir, "TEX")
        bake_dir = os.path.join(tex, TEX_BAKE_DIR)
        pipe_dir = os.path.join(tex, PIPELINE_DIR)
        exp_dir = pc.tex_export_dir(asset_dir)
        for d in (bake_dir, pipe_dir, exp_dir):
            os.makedirs(d, exist_ok=True)
        low_fbx = os.path.join(bake_dir, f"{name}_low.fbx")
        high_fbx = os.path.join(bake_dir, f"{name}_high.fbx")
        export_fbx_collection(low, low_fbx, triangulate=True)
        if high_meshes:
            export_fbx_collection(high, high_fbx, triangulate=False)
        else:
            high_fbx = ""

        job = {
            "schema": SCHEMA_VERSION,
            "asset": name,
            "spp": pc.painter_project(asset_dir, name),
            "low": low_fbx,
            "high": high_fbx,
            "export_dir": exp_dir,
            "pipeline_dir": pipe_dir,
            "texture_size": int(data.get("texture_size", 2048)),
            "normal_format": "DirectX",
            "auto_export_on_save": True,
            "sent": now_iso(),
        }
        job_path = os.path.join(pipe_dir, "painter_job.json")
        write_json(job_path, job)
        set_task(asset_dir, "TEX", "wip")
        context.scene["gas_live"] = True

        try:
            plugin, updated = install_painter_plugin()
            if updated:
                warnings.append(f"Painter plugin installed to {os.path.dirname(plugin)} "
                                "(restart Painter if it was open)")
        except OSError as e:
            self.report({"ERROR"}, f"Could not install the Painter plugin: {e}")
            return {"CANCELLED"}

        script = f"import pipeline_bridge\npipeline_bridge.run_job({job_path!r})\n"
        try:
            painter_remote(script)
            how = "sent to running Painter"
        except Exception:
            try:
                launch_painter(job_path)
                how = "launching Painter"
            except OSError as e:
                self.report({"ERROR"}, str(e))
                return {"CANCELLED"}
        msg = f"{name}: exported low{'/high' if high_fbx else ''}, {how}"
        if warnings:
            self.report({"WARNING"}, msg + ". " + "; ".join(warnings))
        else:
            self.report({"INFO"}, msg)
        return {"FINISHED"}


class GAS_OT_build_material(bpy.types.Operator):
    """Build UE5-matching materials from the textures Painter exported (T_<Set>_BC/_N/_ORM/_E)"""
    bl_idname = "gameart.build_material"
    bl_label = "Build Materials"

    def execute(self, context):
        asset_dir, _ = current_asset()
        if not asset_dir:
            self.report({"ERROR"}, "Open an asset file first")
            return {"CANCELLED"}
        sets = build_materials_for_asset(asset_dir, context.scene.get("gas_use_ao", False))
        if not sets:
            self.report({"WARNING"}, "No T_<Set>_BC/_N/_ORM textures exported from Painter yet (save in Painter)")
            return {"CANCELLED"}
        self.report({"INFO"}, "Materials built: " + ", ".join(sets))
        return {"FINISHED"}


class GAS_OT_preview_look(bpy.types.Operator):
    """Set the viewport/render view transform used to preview the UE5 look"""
    bl_idname = "gameart.preview_look"
    bl_label = "Set Preview Look"

    view: EnumProperty(name="View Transform", items=[(v, v, "") for v in VIEW_TRANSFORMS],
                       description="How colors look in the viewport. ACES 1.3 is closest to Unreal's default")

    def execute(self, context):
        got = set_view_transform(context.scene, self.view)
        self.report({"INFO"}, f"View transform: {got}")
        return {"FINISHED"}


# ---------------------------------------------------------------------------
# UI
# ---------------------------------------------------------------------------
_team_cache = {}


def team_info(entity_dir, task, max_age=3.0):
    """Status / assignee / latest note from GM's Screen (cached: the panel redraws often, drives can be slow)."""
    key = (entity_dir, task)
    hit = _team_cache.get(key)
    if hit and time.monotonic() - hit[0] < max_age:
        return hit[1]
    root = find_project_root(entity_dir) or os.path.dirname(os.path.dirname(os.path.dirname(entity_dir)))
    info = pc.team_info(root, entity_dir, task)
    _team_cache.clear()
    _team_cache[key] = (time.monotonic(), info)
    return info


_mode_cache = {}


def project_mode_of_open_file():
    """"game", "vfx" or None (not in a GM's Screen project / nothing saved yet). Cached per folder."""
    path = bpy.data.filepath
    root = find_project_root(os.path.dirname(path)) if path else active_project_root()[0]
    if not root:
        return None
    hit = _mode_cache.get(root)
    if hit and time.monotonic() - hit[0] < 10.0:
        return hit[1]
    mode = pc.project_mode(root)
    _mode_cache[root] = (time.monotonic(), mode)
    return mode


def draw_team(layout, entity_dir, task):
    """"Status · Assigned to" and the latest note for the open task (what GM's Screen shows)."""
    if not task:
        return
    info = team_info(entity_dir, task)
    labels = dict((k, v) for k, v, _ in TASK_STATUSES)
    col = layout.column(align=True)
    r = col.row(align=True)
    st = info.get("status") or "not_started"
    r.label(text=f"{pc.TASK_LABELS.get(task, task)} (this file)", icon="FILE_BLEND")
    r.operator_menu_enum("gameart.set_status", "status", text=labels.get(st, st)).task = task
    col.label(text=f"Assigned to: {info.get('assignee') or 'nobody yet'}", icon="USER")
    note = info.get("note")
    if note:
        text = " ".join(note.get("text", "").split())
        col.label(text=f"Latest note, {note.get('author') or '?'} ({note.get('time', '')[:10]}):", icon="TEXT")
        for line in textwrap.wrap(text, 52)[:3]:
            col.label(text="    " + line)
        if len(textwrap.wrap(text, 52)) > 3:
            col.label(text="    … (full note in GM's Screen)")


class GAS_PT_panel(bpy.types.Panel):
    bl_label = "Game Art"
    bl_idname = "GAS_PT_panel"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Pipeline"

    @classmethod
    def poll(cls, context):
        return project_mode_of_open_file() != pc.MODE_VFX       # VFX projects use Shot Setup

    def draw(self, context):
        from . import publish_blender
        layout = self.layout
        row = layout.row(align=True)
        row.operator("gameart.start", text="New Asset", icon="FILE_NEW").what = "ASSET"
        row.operator("gameart.start", text="New Environment", icon="WORLD").what = "ENV"
        if bpy.data.filepath:
            layout.operator("gameart.show_in_gmscreen", icon="WINDOW")

        scene = context.scene
        labels = dict((k, v) for k, v, _ in TASK_STATUSES)
        if env_name(context):
            env_dir, env_data = current_env(max_age=2.0)
            this_task = current_task()
            box = layout.box()
            box.label(text=f"Environment: {env_name(context)}", icon="WORLD")
            if env_data:
                draw_team(box, env_dir, this_task)
                publish_blender.draw_status(box)
                publish_blender.draw_checkin(box)
                tb = layout.box()
                tb.label(text="Tasks", icon="CHECKBOX_HLT")
                files = env_latest_files(env_dir, env_data.get("name") or os.path.basename(env_dir))
                col = tb.column(align=True)
                for tid, t in pc.env_task_entries(env_data):
                    if tid == this_task:
                        continue
                    info = pc.env_task(tid)
                    st = t.get("status", "not_started")
                    r = col.row(align=True)
                    r.label(text=info[1], icon="BLENDER" if info[4] == "blender" else "WORLD_DATA")
                    r.operator_menu_enum("gameart.set_status", "status", text=labels.get(st, st)).task = tid
                    if info[4] == "blender":
                        r.operator("gameart.env_task_file", text="Open" if files.get(tid) else "Create",
                                   icon="FILE_FOLDER" if files.get(tid) else "FILE_NEW").task = tid
                tb.label(text="Set Dressing, Lighting, Polish happen in Unreal.", icon="INFO")
                tb.label(text="Open them from GM's Screen (it opens the level).")
            tools = layout.box()
            tools.label(text="Layout tools", icon="TOOL_SETTINGS")
            tools.operator("gameart.link_asset", icon="LINKED")
            if this_task == "LAYOUT":
                tools.operator("gameart.update_blockout_guide", icon="FILE_REFRESH")
            return

        asset_dir, data = current_asset()
        if not data:
            layout.label(text="Open an asset or environment file", icon="INFO")
            layout.label(text="(from GM's Screen), or make a new one above.")
            return
        task = current_task()
        box = layout.box()
        box.label(text=f"{data.get('name')}  ({data.get('category')}, {data.get('mesh_type')})", icon="OBJECT_DATA")
        draw_team(box, asset_dir, task)
        publish_blender.draw_status(box)
        publish_blender.draw_checkin(box)

        tb = layout.box()
        tb.label(text="Other tasks", icon="CHECKBOX_HLT")
        col = tb.column(align=True)
        name = data.get("name")
        for t, info in data.get("tasks", {}).items():
            if t == task:
                continue
            r = col.row(align=True)
            r.label(text=f"{t}  {pc.TASK_LABELS.get(t, t)}")
            st = info.get("status", "not_started")
            r.operator_menu_enum("gameart.set_status", "status", text=labels.get(st, st)).task = t
            if t == "TEX":
                spp = os.path.isfile(pc.painter_project(asset_dir, name))
                sub = r.row(align=True)
                sub.enabled = task == "MDL"
                sub.operator("gameart.send_to_painter", text="Painter" if spp else "Start",
                             icon="BRUSH_DATA")
            else:
                exists = bool(latest_task_file(asset_dir, name, t))
                sub = r.row(align=True)
                sub.enabled = exists or t != "ANIM" or bool(latest_task_file(asset_dir, name, "RIG"))
                sub.operator("gameart.new_task_file", text="Open" if exists else "Create",
                             icon="FILE_FOLDER" if exists else "FILE_NEW").task = t
        if "TEX" in data.get("tasks", {}) and task != "MDL":
            tb.label(text="Texturing starts from the MDL file.", icon="INFO")

        cat = category(data.get("category", ""))
        if cat[4] and task in ("MDL", None):
            b = layout.box()
            b.label(text="Model", icon="MESH_DATA")
            b.operator("gameart.reload_refs", icon="IMAGE_REFERENCE")
            b.operator("gameart.send_to_painter", icon="BRUSH_DATA")
            b.operator("gameart.build_material", icon="MATERIAL")
            b.prop(scene, "gas_live_ui")
            b.prop(scene, "gas_use_ao_ui")
            b.operator_menu_enum("gameart.preview_look", "view",
                                 text=f"Look: {scene.view_settings.view_transform}")
        if cat[4]:
            b = layout.box()
            b.label(text="Export (files for any engine)", icon="EXPORT")
            b.operator_menu_enum("gameart.apply_engine", "engine",
                                 text=f"Engine: {scene.get('gas_engine', 'UE5')}")
            b.operator("gameart.export_mesh", icon="EXPORT")
            if data.get("mesh_type") == "skeletal":
                b.operator("gameart.export_anims", icon="ACTION")


class GAS_Preferences(bpy.types.AddonPreferences):
    bl_idname = __package__ or __name__

    painter_exe: StringProperty(
        name="Painter executable (override)", subtype="FILE_PATH", default="",
        description="Leave empty: the path set in GM's Screen > Settings is used. Only fill this in if you use "
        "the add-on without GM's Screen")
    painter_startup_dir: StringProperty(
        name="Painter startup plugins folder", subtype="DIR_PATH",
        description="Leave empty for Documents/Adobe/Adobe Substance 3D Painter/python/startup")
    mannequin_path: StringProperty(
        name="Mannequin (FBX/glTF/OBJ)", subtype="FILE_PATH",
        description="e.g. SKM_Manny exported from UE5. Empty = 1.8 m proxy box")
    engine_preset: EnumProperty(name="Default engine", items=ENGINE_PRESETS, default="UE5",
                                description="Engine preset new assets start with")
    view_transform: EnumProperty(name="Preview look", items=[(v, v, "") for v in VIEW_TRANSFORMS],
                                 default=VIEW_TRANSFORMS[0],
                                 description="ACES 1.3 is the closest to UE5's default ACES-based tonemapper")

    def draw(self, context):
        col = self.layout.column()
        for p in ("painter_exe", "painter_startup_dir", "mannequin_path", "engine_preset", "view_transform"):
            col.prop(self, p)


classes = (
    GAS_Preferences,
    GAS_OT_copy_progress,
    GAS_OT_start,
    GAS_OT_no_project,
    GAS_OT_project_folder,
    GAS_OT_begin,
    GAS_OT_new_asset,
    GAS_OT_confirm_asset,
    GAS_OT_new_env,
    GAS_OT_env_task_file,
    GAS_OT_update_blockout_guide,
    GAS_OT_link_asset,
    GAS_OT_reload_refs,
    GAS_OT_set_status,
    GAS_OT_apply_engine,
    GAS_OT_export_mesh,
    GAS_OT_export_anims,
    GAS_OT_new_task_file,
    GAS_OT_send_to_painter,
    GAS_OT_build_material,
    GAS_OT_preview_look,
    GAS_PT_panel,
)


def register():
    for c in classes:
        bpy.utils.register_class(c)
    register_state()
    from . import rt_blender, publish_blender
    rt_blender.register()
    publish_blender.register()
    if _on_load_post not in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.append(_on_load_post)
    if not bpy.app.timers.is_registered(_live_tick):
        bpy.app.timers.register(_live_tick, first_interval=2.0, persistent=True)


def unregister():
    from . import rt_blender, publish_blender
    publish_blender.unregister()
    rt_blender.unregister()
    if bpy.app.timers.is_registered(_live_tick):
        bpy.app.timers.unregister(_live_tick)
    if _on_load_post in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.remove(_on_load_post)
    unregister_state()
    for c in reversed(classes):
        bpy.utils.unregister_class(c)
