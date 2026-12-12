"""The project's Blender asset library: <project>/.pipeline/BlenderAssetLibrary.blend, generated from the Unreal
Content Browser (meshes and Blueprints). Pipeline assets link their publishes; other Unreal assets are proxies built
from FBX that Unreal exports. Built in a background Blender so the open file is not touched."""
import os
import uuid

import bpy
from bpy.app.handlers import persistent
from mathutils import Matrix, Quaternion, Vector

from .common import log, notify, project_root, run_async
from .gms_core import apps, layout, model, project, unreal
from .gms_core import levelsync as ls
from .gms_core.util import read_json
from .levelsync_ops import PART_PROP, UE_MESH_PREFIX, cache_dir, link_asset_collection, ue_mesh_data


def library_file(root):
    """Generated; never edit it by hand."""
    return layout.load(root).library_file(root)


def library_dir(root):
    return os.path.dirname(library_file(root))


def ensure_asset_library(root):
    """Register the library folder in Preferences > File Paths > Asset Libraries (import method Link)."""
    if bpy.app.background or not root:
        return
    d = library_dir(root)
    if not os.path.isdir(d):
        return
    libs = bpy.context.preferences.filepaths.asset_libraries
    for lib in libs:
        if os.path.normcase(os.path.normpath(bpy.path.abspath(lib.path))) == os.path.normcase(os.path.normpath(d)):
            return
    try:
        bpy.ops.preferences.asset_library_add(directory=d)
        lib = libs[-1]
    except Exception:  # noqa: BLE001
        lib = libs.new(name=project.name(root), directory=d) if hasattr(libs, "new") else None
    if lib is None:
        return
    lib.name = project.name(root)
    try:
        lib.import_method = "LINK"
    except (AttributeError, TypeError):
        pass
    if bpy.context.preferences.use_preferences_save:
        try:
            bpy.ops.wm.save_userpref()
        except Exception:  # noqa: BLE001
            pass
    log(f"Asset library '{lib.name}' added: {d}")


def catalog_uuid(path):
    return str(uuid.uuid5(uuid.NAMESPACE_URL, "gmscreen-catalog:" + path))


def write_catalogs(root, folders):
    lines = ["# This is an Asset Catalog Definition file for Blender.", "#",
             "# Written by GM's Screen (mirrors the Unreal Content Browser). Edits are overwritten.", "",
             "VERSION 1", ""]
    allp = set()
    for f in folders:
        parts = f.strip("/").split("/")
        for i in range(1, len(parts) + 1):
            allp.add("/".join(parts[:i]))
    for p in sorted(allp):
        lines.append(f"{catalog_uuid(p)}:{p}:{p.replace('/', '-')}")
    with open(os.path.join(library_dir(root), "blender_assets.cats.txt"), "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(lines) + "\n")


def _set_preview(idb, image_path):
    try:
        img = bpy.data.images.load(image_path, check_existing=False)
        img.scale(128, 128)
        px = list(img.pixels)
        prev = idb.preview_ensure()
        prev.image_size = (128, 128)
        prev.image_pixels_float = px
        bpy.data.images.remove(img)
        return True
    except Exception:
        return False


def _entry_time(root, it):
    files = []
    if it.get("fbx"):
        files.append(os.path.join(library_dir(root), it["fbx"]))
    if it.get("asset"):
        d = os.path.join(root, it["asset"])
        files.append(model.existing_work_file(d, "MDL"))
    for p in it.get("parts") or []:
        if p.get("mesh"):
            files.append(os.path.join(cache_dir(root), p["mesh"].strip("/").replace("/", os.sep) + ".fbx"))
    return max([os.path.getmtime(f) for f in files if f and os.path.isfile(f)] or [0])


_preview_scene = {}


def render_preview(coll, png):
    """128 px preview rendered with Cycles on the CPU (background Blender has no GPU for the usual previews)."""
    sc = _preview_scene.get("scene")
    if sc is None or sc.name not in bpy.data.scenes:
        sc = bpy.data.scenes.new("__gms_preview__")
        sc.render.engine = "CYCLES"
        sc.cycles.device = "CPU"
        sc.cycles.samples = 12
        try:
            sc.cycles.use_denoising = False
        except AttributeError:
            pass
        sc.render.resolution_x = sc.render.resolution_y = 128
        sc.render.film_transparent = True
        sc.render.image_settings.file_format = "PNG"
        sc.render.image_settings.color_mode = "RGBA"
        cam = bpy.data.objects.new("__gms_cam__", bpy.data.cameras.new("__gms_cam__"))
        sc.collection.objects.link(cam)
        sc.camera = cam
        sun = bpy.data.objects.new("__gms_sun__", bpy.data.lights.new("__gms_sun__", "SUN"))
        sun.data.energy = 3.0
        sun.rotation_euler = (0.8, 0.2, 0.6)
        sc.collection.objects.link(sun)
        world = bpy.data.worlds.new("__gms_world__")
        world.color = (0.35, 0.35, 0.37)
        sc.world = world
        _preview_scene["scene"] = sc
    inst = bpy.data.objects.new("__gms_inst__", None)
    inst.instance_type = "COLLECTION"
    inst.instance_collection = coll
    sc.collection.objects.link(inst)
    try:
        dg = bpy.context.evaluated_depsgraph_get() if bpy.context.scene == sc else None
        vl = sc.view_layers[0]
        dg = sc.view_layers[0].depsgraph if dg is None else dg
        vl.update()
        dg = vl.depsgraph
        dg.update()
        lo, hi = Vector((1e9, 1e9, 1e9)), Vector((-1e9, -1e9, -1e9))
        for oi in dg.object_instances:
            ob = oi.object
            if ob.type != "MESH":
                continue
            for c in ob.bound_box:
                w = oi.matrix_world @ Vector(c)
                lo = Vector(map(min, lo, w))
                hi = Vector(map(max, hi, w))
        if lo.x > hi.x:
            raise RuntimeError("nothing to draw")
        center = (lo + hi) / 2
        radius = max((hi - lo).length / 2, 0.01)
        cam = sc.camera
        cam.data.lens = 50
        d = Vector((1.0, -1.2, 0.8)).normalized()
        cam.location = center + d * radius * 3.2
        cam.rotation_euler = (-d).to_track_quat("-Z", "Y").to_euler()
        cam.data.clip_start = radius * 0.05
        cam.data.clip_end = radius * 20
        os.makedirs(os.path.dirname(png), exist_ok=True)
        sc.render.filepath = png
        with bpy.context.temp_override(scene=sc):
            bpy.ops.render.render(write_still=True, scene=sc.name)
    finally:
        bpy.data.objects.remove(inst, do_unlink=True)


def build_library(root):
    """Background job: (re)build <project>/.pipeline/BlenderAssetLibrary.blend from the manifest Unreal wrote.
    Every asset is a collection marked as asset, in a catalog named after its Content Browser folder; it holds
    gms_ref so level sync knows which Unreal asset an instance is."""
    lib_dir = library_dir(root)
    manifest = read_json(os.path.join(lib_dir, ".pipeline", "ue_manifest.json"), {}) or {}
    items = manifest.get("items", [])
    out = library_file(root)
    old_meshes = {}
    bpy.ops.wm.read_homefile(use_empty=True)
    if os.path.isfile(out):
        # Reuse proxy meshes whose FBX did not change (importing hundreds of FBX is slow).
        with bpy.data.libraries.load(out, link=False) as (data_from, data_to):
            data_to.meshes = [m for m in data_from.meshes if m.startswith(UE_MESH_PREFIX)]
        for m in data_to.meshes:
            if m is not None:
                old_meshes[m.name] = m
        for lib in list(bpy.data.libraries):   # the appended meshes are local now; drop the library entry
            if os.path.normcase(os.path.abspath(bpy.path.abspath(lib.filepath))) == os.path.normcase(os.path.abspath(out)):
                bpy.data.libraries.remove(lib)
    for m in old_meshes.values():
        fbx = os.path.join(cache_dir(root), m.name[len(UE_MESH_PREFIX):].strip("/").replace("/", os.sep) + ".fbx")
        if not os.path.isfile(fbx) or abs(os.path.getmtime(fbx) - float(m.get("gms_fbx_mtime", 0))) > 1:
            bpy.data.meshes.remove(m)
    scene = bpy.context.scene
    folders = set()
    made = 0
    for it in items:
        try:
            coll = _library_entry(root, scene, it)
        except Exception as e:  # noqa: BLE001
            log(f"{it.get('path')}: {e}")
            continue
        if coll is None:
            continue
        folder = it["folder"].strip("/")
        folders.add(folder)
        coll.asset_mark()
        coll.asset_data.catalog_id = catalog_uuid(folder)
        coll.asset_data.description = it["path"]
        try:
            coll.asset_data.tags.new(it["class"], skip_if_exists=True)
        except Exception:
            pass
        thumb = ""
        if it.get("asset"):
            thumb = os.path.join(root, it["asset"], model.THUMBNAIL_FILE)
        if not (thumb and os.path.isfile(thumb) and _set_preview(coll, thumb)):
            png = os.path.join(cache_dir(root), "previews", it["path"].strip("/").replace("/", os.sep) + ".png")
            src_time = _entry_time(root, it)
            if not (os.path.isfile(png) and os.path.getmtime(png) >= src_time):
                try:
                    render_preview(coll, png)
                except Exception as e:  # noqa: BLE001
                    log(f"Preview of {it['path']}: {e}")
            if os.path.isfile(png):
                _set_preview(coll, png)
        made += 1
    os.makedirs(lib_dir, exist_ok=True)
    write_catalogs(root, folders)
    tmp = out[:-6] + "_tmp.blend"
    bpy.ops.wm.save_as_mainfile(filepath=tmp, check_existing=False, relative_remap=True, compress=True)
    os.replace(tmp, out)
    log(f"Asset library: {made} assets in {out}")
    return made


def _library_entry(root, scene, it):
    name = it["name"]
    path = it["path"]
    coll = bpy.data.collections.new(name)
    scene.collection.children.link(coll)
    if it.get("asset"):
        src = link_asset_collection(root, it["asset"], live_on=False)
        if src is None:
            bpy.data.collections.remove(coll)
            return None
        inst = bpy.data.objects.new(name, None)
        inst.instance_type = "COLLECTION"
        inst.instance_collection = src
        coll.objects.link(inst)
        coll[ls.REF_PROP] = "lib:" + it["asset"]
    elif it.get("fbx"):
        me = ue_mesh_data(root, path)
        if me is None:
            bpy.data.collections.remove(coll)
            return None
        ob = bpy.data.objects.new(name, me)
        ob[ls.REF_PROP] = "ue:" + path
        coll.objects.link(ob)
        coll[ls.REF_PROP] = "ue:" + path
    elif it.get("parts") is not None:
        root_ob = bpy.data.objects.new(name, None)
        root_ob.empty_display_type = "ARROWS"
        coll.objects.link(root_ob)
        for i, part in enumerate(it["parts"]):
            child = None
            if part.get("asset"):
                c = link_asset_collection(root, part["asset"], live_on=False)
                if c is not None:
                    child = bpy.data.objects.new(f"{name}_part{i}", None)
                    child.instance_type = "COLLECTION"
                    child.instance_collection = c
            else:
                me = ue_mesh_data(root, part["mesh"])
                if me is not None:
                    child = bpy.data.objects.new(f"{name}_part{i}", me)
            if child is None:
                continue
            child[PART_PROP] = True
            child.parent = root_ob
            loc, q, s = ls.u2b_xf(part["xf"], "mesh")
            child.matrix_basis = Matrix.LocRotScale(Vector(loc), Quaternion(q), Vector(s))
            coll.objects.link(child)
        bp = path.split(".")[0]
        coll[ls.REF_PROP] = "bp:" + bp
    else:
        bpy.data.collections.remove(coll)
        return None
    return coll


def build_async(root):
    """Ask Unreal for the manifest (it exports what Blender needs), then build the library in a background
    Blender so the open file is not touched."""
    if not root:
        notify("No project", "ERROR")
        return

    def work():
        res = unreal.bridge_call("library_manifest", {"root": root}, root, log=log)
        if not res.get("ok"):
            raise RuntimeError(res.get("error"))
        job, tail = apps.run_blender_job({"op": "build_library", "root": root}, factory_startup=False)
        if not job or not job.get("ok"):
            raise RuntimeError("Library build failed:\n" + "\n".join(tail[-8:]))
        return res

    def done(res, err):
        if err is not None:
            notify(f"Asset library: {err}", "ERROR")
            return
        ensure_asset_library(root)
        notify(f"Asset library updated: {res.get('count')} assets from Unreal.\n"
               f"Asset Browser > {project.name(root)}")
        try:
            bpy.ops.asset.library_refresh()
        except Exception:
            pass
    run_async(work, done)


class GAS_OT_library_sync(bpy.types.Operator):
    """Mirror the Unreal Content Browser (static/skeletal meshes, Blueprints) into this project's Blender asset
    library. Drag assets from the Asset Browser into a layout; Sync Level places the same assets in Unreal"""
    bl_idname = "gameart.library_sync"
    bl_label = "Sync Asset Library"

    def execute(self, context):
        root = project_root()
        if not root:
            self.report({"ERROR"}, "No project: open a file inside a project first")
            return {"CANCELLED"}
        build_async(root)
        self.report({"INFO"}, "Updating the asset library from Unreal...")
        return {"FINISHED"}


classes = (GAS_OT_library_sync,)


@persistent
def on_load_post(*_a):
    root = project_root()
    if root:
        bpy.app.timers.register(lambda: (ensure_asset_library(root), None)[1], first_interval=1.0)


def register():
    bpy.app.handlers.load_post.append(on_load_post)


def unregister():
    if on_load_post in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.remove(on_load_post)
