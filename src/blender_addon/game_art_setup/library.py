"""The project's Blender asset library is the project folder itself, which mirrors Unreal's Content folder.

Each mesh asset has one library entry: a collection named after the asset (not in any scene; SM_<Asset> /
SK_<Asset>, or the bare name for older assets). It lives in the asset's library file (gms_core.publish.library_file):
- the model file (<Asset>.blend) while Unreal has the placeholder (the entry holds the Blockout) or the finished mesh
  has no Texturing file yet (the EXPORT_ collection);
- the Texturing file (<Asset>_Tex.blend) once it exists and the finished mesh is published: the entry holds the
  Texturing file's override of the model, so it carries the asset's materials and textures.
Layouts link that collection (from the Asset Browser or Link Asset), so placed copies follow the publish; a layout
that still links the entry from the other file is switched over when it opens (linking.refresh_entries). The
entry's catalog is the asset's folder (Props/Furniture/Crate), the same path as in Unreal.

The entry is made with the asset, refreshed by every mesh publish (gms_core.publish.update_library runs the
library_entry job) and kept in step whenever the model or Texturing file is saved; the file that is not the library
file loses its entry, so the Asset Browser never shows the asset twice."""
import os
import uuid

import bpy
from bpy.app.handlers import persistent
from mathutils import Vector

from .common import COLL_BLOCKOUT, COLL_LOW, log, project_root, run_async
from .gms_core import model, project, publish
from .gms_core.util import rel
from .scene import export_collection_name

CATS_FILE = "blender_assets.cats.txt"
ENTRY_PROP = "gms_library_entry"
PLACEHOLDER_TAG = "placeholder"


# ---------------------------------------------------------------------------
# The asset library (Preferences > File Paths > Asset Libraries)
# ---------------------------------------------------------------------------
def ensure_asset_library(root):
    """Register the project folder as an asset library named after the project (import method Link). A library of
    that name that points elsewhere is moved to the project folder."""
    if bpy.app.background or not root or not os.path.isdir(root):
        return
    name = project.name(root)
    libs = bpy.context.preferences.filepaths.asset_libraries
    norm = os.path.normcase(os.path.normpath(root))
    lib = next((lb for lb in libs if os.path.normcase(os.path.normpath(bpy.path.abspath(lb.path))) == norm), None)
    if lib is None:
        lib = next((lb for lb in libs if lb.name == name), None)
        if lib is not None:
            lib.path = root
        else:
            try:
                bpy.ops.preferences.asset_library_add(directory=root)
                lib = libs[-1]
            except Exception:  # noqa: BLE001
                return
        log(f"Asset library '{name}': {root}")
    elif lib.name == name and getattr(lib, "import_method", "LINK") == "LINK":
        return
    lib.name = name
    try:
        lib.import_method = "LINK"
    except (AttributeError, TypeError):
        pass
    if bpy.context.preferences.use_preferences_save:
        try:
            bpy.ops.wm.save_userpref()
        except Exception:  # noqa: BLE001
            pass


def catalog_uuid(path):
    return str(uuid.uuid5(uuid.NAMESPACE_URL, "gmscreen-catalog:" + path))


def ensure_catalog(root, path):
    """Add the catalog path (and its parents) to <project>/blender_assets.cats.txt; lines already there (also ones
    made in Blender) are kept. Returns the catalog's id."""
    f = os.path.join(root, CATS_FILE)
    try:
        with open(f, "r", encoding="utf-8") as fh:
            lines = fh.read().splitlines()
    except OSError:
        lines = ["# This is an Asset Catalog Definition file for Blender.", "#",
                 "# GM's Screen adds a catalog for every asset folder (the same folders as in Unreal).", "",
                 "VERSION 1", ""]
    have = {ln.split(":")[1] for ln in lines if ln.count(":") >= 2 and not ln.startswith("#")}
    parts = path.strip("/").split("/")
    new = ["/".join(parts[:i]) for i in range(1, len(parts) + 1)]
    add = [f"{catalog_uuid(p)}:{p}:{p.replace('/', '-')}" for p in new if p not in have]
    if add:
        with open(f, "w", encoding="utf-8", newline="\n") as fh:
            fh.write("\n".join(lines + add) + "\n")
    return catalog_uuid(path.strip("/"))


# ---------------------------------------------------------------------------
# The entry in the model file
# ---------------------------------------------------------------------------
def is_mesh_asset(asset_dir, data=None):
    data = data if data is not None else model.entity_data(asset_dir)
    return model.entity_kind(asset_dir) == "asset" and bool(model.category(data.get("category", ""))[4])


def entry_name(asset_dir, data=None):
    return model.library_entry_name(asset_dir, data)


def _local(name):
    return next((c for c in bpy.data.collections if c.name == name and c.library is None), None)


def _has_mesh(coll):
    return coll is not None and any(o.type == "MESH" for o in coll.all_objects)


def entry_source(asset_dir, data):
    """(collection the entry shows, placeholder) in the open model file: the Blockout until a finished mesh is
    published (a character's model also counts once it has a Low mesh), then the EXPORT_ collection."""
    name = model.entity_name(asset_dir, data)
    exp = _local(export_collection_name(name, data.get("mesh_type", "static").upper()))
    if exp is None:
        exp = next((c for c in bpy.data.collections if c.name.startswith("EXPORT_") and c.library is None), None)
    blk = _local(COLL_BLOCKOUT)
    rec = publish.record(asset_dir, "mesh", data)
    placeholder = not rec or bool(rec.get("placeholder"))
    if placeholder and model.is_skeletal(data) and rec and _has_mesh(_local(COLL_LOW)):
        placeholder = False
    if exp is None or (placeholder and blk is not None):
        return blk, True
    return exp, False


def _same(a, b):
    return os.path.normcase(os.path.normpath(a)) == os.path.normcase(os.path.normpath(b))


def is_library_file(asset_dir, data=None):
    """True when the open file is the one that should hold the asset's entry."""
    return bool(bpy.data.filepath) and _same(bpy.data.filepath, publish.library_file(asset_dir, data))


def rename_entry(asset_dir, data=None):
    """After the asset changed to skeletal, its entry in the open file takes the new name (SM_<Asset> ->
    SK_<Asset>), so the library holds one entry. Returns (old, new) or None."""
    data = data if data is not None else model.entity_data(asset_dir)
    want = entry_name(asset_dir, data)
    if _local(want) is not None:
        return None
    old = model.engine_asset_name(model.entity_name(asset_dir, data), "STATIC")
    c = _local(old)
    if c is None or not c.get(ENTRY_PROP):
        return None
    c.name = want
    return old, want


def clear_entries(keep=None):
    """Remove the library mark from entries in the open file (all, or all but keep). Returns how many."""
    n = 0
    for c in bpy.data.collections:
        if c is not keep and c.library is None and c.get(ENTRY_PROP) and c.asset_data is not None:
            c.asset_clear()
            n += 1
    return n


def update_entry(root, asset_dir, preview=False):
    """Make or refresh the asset's library entry in the open model or Texturing file; in the one that is not the
    library file, remove it. preview: also make its thumbnail. Returns (entry collection or None, placeholder).
    Marks the file changed; the caller saves."""
    data = model.entity_data(asset_dir)
    if not is_mesh_asset(asset_dir, data):
        return None, False
    if not is_library_file(asset_dir, data):
        clear_entries()
        return None, False
    child, placeholder = entry_source(asset_dir, data)
    name = entry_name(asset_dir, data)
    entry = _local(name)
    if entry is not None and entry is child:          # never wrap a collection in itself
        return None, placeholder
    if child is not None:
        if entry is None:
            entry = bpy.data.collections.new(name)
        entry[ENTRY_PROP] = True
        for c in list(entry.children):
            if c != child:
                entry.children.unlink(c)
        if child.name not in entry.children:
            entry.children.link(child)
        for ob in list(entry.objects):
            entry.objects.unlink(ob)
        if entry.asset_data is None:
            entry.asset_mark()
        ad = entry.asset_data
        ad.catalog_id = ensure_catalog(root, rel(asset_dir, root))
        textured = _same(bpy.data.filepath, model.tex_file(asset_dir))
        ad.description = ("Placeholder (blockout): replaced by the finished mesh when it is published"
                          if placeholder else f"{name}: the published mesh"
                          + (" with its materials" if textured else " (not textured yet)"))
        for t in list(ad.tags):
            if t.name == PLACEHOLDER_TAG and not placeholder:
                ad.tags.remove(t)
        if placeholder and PLACEHOLDER_TAG not in ad.tags:
            ad.tags.new(PLACEHOLDER_TAG)
        if preview:
            make_preview(entry)
    clear_entries(keep=entry)                         # an entry left over from a rename
    return entry, placeholder


def entry_in(path, asset_dir):
    """True when the .blend on disk holds the asset's library entry (an asset-marked collection)."""
    if not path or not os.path.isfile(path):
        return False
    if bpy.data.filepath and _same(path, bpy.data.filepath):        # the open file: as it is in memory
        c = _local(entry_name(asset_dir))
        return c is not None and c.asset_data is not None
    try:
        with bpy.data.libraries.load(path, link=True, assets_only=True) as (data_from, _data_to):
            return entry_name(asset_dir) in data_from.collections
    except (OSError, RuntimeError):
        return False


def has_entry(asset_dir):
    """True when the asset's library file on disk holds its entry."""
    return entry_in(publish.library_file(asset_dir), asset_dir)


def needs_update(asset_dir, skip=()):
    """The library file lacks the entry, or the other work file still has one."""
    lib = publish.library_file(asset_dir)
    if not any(_same(lib, s) for s in skip) and not entry_in(lib, asset_dir):
        return True
    return any(entry_in(f, asset_dir) for f in publish.library_candidates(asset_dir)
               if not _same(f, lib) and not any(_same(f, s) for s in skip))


def make_preview(entry):
    """Thumbnail: Blender's own preview with a window, a small Cycles render in background Blender."""
    if not _has_mesh(entry):
        return False
    if not bpy.app.background:
        try:
            entry.asset_generate_preview()
            return True
        except Exception:  # noqa: BLE001
            return False
    png = os.path.join(bpy.app.tempdir or os.environ.get("TEMP", "/tmp"), f"gms_preview_{os.getpid()}.png")
    try:
        render_preview(entry, png)
        return _set_preview(entry, png)
    except Exception as e:  # noqa: BLE001
        log(f"No thumbnail for {entry.name}: {e}")
        return False
    finally:
        if os.path.isfile(png):
            os.remove(png)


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
    except Exception:  # noqa: BLE001
        return False


def render_preview(coll, png):
    """128 px Cycles CPU render of a collection (background Blender has no GPU for the usual previews). Everything
    it makes is removed again, so nothing extra is saved into the file."""
    made = []                                         # (bpy.data collection, datablock), removed in reverse order

    def new(data, *args):
        idb = data.new(*args)
        made.append((data, idb))
        return idb
    try:
        sc = new(bpy.data.scenes, "__gms_preview__")
        world = new(bpy.data.worlds, "__gms_world__")
        cam_data = new(bpy.data.cameras, "__gms_cam__")
        sun_data = new(bpy.data.lights, "__gms_sun__", "SUN")
        cam = new(bpy.data.objects, "__gms_cam__", cam_data)
        sun = new(bpy.data.objects, "__gms_sun__", sun_data)
        inst = new(bpy.data.objects, "__gms_inst__", None)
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
        sun_data.energy = 3.0
        sun.rotation_euler = (0.8, 0.2, 0.6)
        world.color = (0.35, 0.35, 0.37)
        sc.world = world
        inst.instance_type = "COLLECTION"
        inst.instance_collection = coll
        for ob in (cam, sun, inst):
            sc.collection.objects.link(ob)
        sc.camera = cam
        vl = sc.view_layers[0]
        vl.update()
        lo, hi = Vector((1e9, 1e9, 1e9)), Vector((-1e9, -1e9, -1e9))
        for oi in vl.depsgraph.object_instances:
            if oi.object.type != "MESH":
                continue
            for c in oi.object.bound_box:
                w = oi.matrix_world @ Vector(c)
                lo = Vector(map(min, lo, w))
                hi = Vector(map(max, hi, w))
        if lo.x > hi.x:
            raise RuntimeError("nothing to draw")
        center = (lo + hi) / 2
        radius = max((hi - lo).length / 2, 0.01)
        d = Vector((1.0, -1.2, 0.8)).normalized()
        cam_data.lens = 50
        cam.location = center + d * radius * 3.2
        cam.rotation_euler = (-d).to_track_quat("-Z", "Y").to_euler()
        cam_data.clip_start = radius * 0.05
        cam_data.clip_end = radius * 20
        sc.render.filepath = png
        with bpy.context.temp_override(scene=sc):
            bpy.ops.render.render(write_still=True, scene=sc.name)
    finally:
        for data, idb in reversed(made):
            data.remove(idb)


# ---------------------------------------------------------------------------
# Keeping entries in step
# ---------------------------------------------------------------------------
def _open_model_asset():
    """The asset whose model or Texturing file is open, or ""."""
    if not bpy.data.filepath or not bpy.data.filepath.lower().endswith(".blend"):
        return ""
    d, tasks = model.file_tasks(bpy.data.filepath)
    return d if tasks in (["MDL"], ["TEX"]) else ""


@persistent
def on_save_pre(*_a):
    """Saving a model or Texturing file keeps the entry in step with the publish record (and gives it a thumbnail
    once)."""
    asset_dir = _open_model_asset()
    root = project_root() if asset_dir else ""
    if not root:
        return
    try:
        entry, _p = update_entry(root, asset_dir)
        if entry is not None and entry.preview is None:
            make_preview(entry)
    except Exception as e:  # noqa: BLE001
        log(f"Asset library entry not updated: {e}")


_healed = set()


def heal(root):
    """Once per project and session: mesh assets whose library file has no entry on disk, or whose other work file
    still has one, are fixed (background Blender; the open model / Texturing file is updated here and saved, when it
    has no unsaved changes of its own)."""
    if root in _healed:
        return
    _healed.add(root)
    open_asset = _open_model_asset()
    todo = []
    for d in model.iter_assets(root):
        if not is_mesh_asset(d) or not model.existing_work_file(d, "MDL"):
            continue
        skip = ()
        if open_asset and _same(d, open_asset):
            skip = (bpy.data.filepath,)
            dirty = bpy.data.is_dirty
            fresh = publish.fresh_parts(d)
            had = any(c.get(ENTRY_PROP) and c.asset_data is not None for c in bpy.data.collections
                      if c.library is None)
            entry = update_entry(root, d)[0]
            if (entry is not None) != had and not dirty:      # only when the entry was added or removed
                bpy.ops.wm.save_mainfile()
                publish.refresh_fingerprints(d, fresh)
        if needs_update(d, skip):
            todo.append((d, skip))
    if todo:
        log(f"Asset library: updating {len(todo)} asset(s) in the background")
        run_async(lambda: sum(bool(publish.update_library(root, d, log, skip)) for d, skip in todo),
                  lambda n, err: log(f"Asset library: {n} of {len(todo)} updated" if err is None else str(err)))


@persistent
def on_load_post(*_a):
    root = project_root()
    if root and not bpy.app.background:
        bpy.app.timers.register(lambda: (ensure_asset_library(root), heal(root), None)[2], first_interval=1.0)


def register():
    bpy.app.handlers.load_post.append(on_load_post)
    bpy.app.handlers.save_pre.append(on_save_pre)


def unregister():
    if on_load_post in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.remove(on_load_post)
    if on_save_pre in bpy.app.handlers.save_pre:
        bpy.app.handlers.save_pre.remove(on_save_pre)
