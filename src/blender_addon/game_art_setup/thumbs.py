"""Task thumbnails: every save of a task file (model, Texturing, rig, animation, environment step) draws a small
picture of what is in it into <entity>/.pipeline/thumbs/<TASK>.png. GM's Screen shows the latest task's picture as
the asset's or environment's thumbnail (so a textured asset shows its textures).

The picture is the open 3D view drawn off screen from a three-quarter angle that frames every visible mesh: no render
engine, nothing added to the file, a fraction of a second. Solid shading (material colours while modeling, textures from
Texturing on), no overlays. Only with a window (background Blender has no 3D view): files saved in the background keep the
last picture until someone saves them in Blender.
"""
import math
import os
import struct
import zlib

import bpy
from bpy.app.handlers import persistent
from mathutils import Matrix, Vector

from .common import log
from .gms_core import model

SIZE = 256
VIEW_DIR = Vector((1.0, -1.25, 0.8)).normalized()     # from the front right, a little above
FOV = math.radians(35.0)


def _color_type(task):
    """Solid colour of the picture: material colours while modeling (no textures yet), textures from Texturing on
    and in the later environment steps (placed assets are textured)."""
    return "MATERIAL" if task in ("MDL", "SCULPT", "RIG", "ANIM", "BLOCKOUT") else "TEXTURE"


def _view3d():
    """(window, area, space, region) of the largest 3D view, or None."""
    best = None
    for win in bpy.context.window_manager.windows:
        for area in win.screen.areas:
            if area.type != "VIEW_3D":
                continue
            region = next((r for r in area.regions if r.type == "WINDOW"), None)
            if region and (best is None or area.width * area.height > best[1].width * best[1].height):
                best = (win, area, area.spaces.active, region)
    return best


def _helper(ob):
    """Objects that aren't the work itself: the scale reference, wireframe / bounds guides, never-rendered ones."""
    src = ob.original if ob.original else ob
    return bool(src.get("gas_scale_ref")) or ob.display_type in ("WIRE", "BOUNDS") or src.hide_render


def _bounds(view_layer):
    """(center, radius) of the visible meshes of the scene, scale reference and wireframe guides left out, or None
    (a new file with only the scale reference has nothing to picture yet)."""
    lo, hi = Vector((1e18, 1e18, 1e18)), Vector((-1e18, -1e18, -1e18))
    found = False
    dg = view_layer.depsgraph
    for inst in dg.object_instances:
        ob = inst.object
        if ob.type != "MESH" or ob.name.startswith("__"):
            continue
        # A mesh inside a collection instance (an asset placed in an environment) isn't in the view layer itself:
        # its instancer's visibility counts.
        owner = inst.parent if inst.is_instance and inst.parent else ob
        try:
            if not owner.original.visible_get(view_layer=view_layer):
                continue
        except (ReferenceError, TypeError, RuntimeError):
            pass
        if _helper(ob) or (owner is not ob and _helper(owner)):
            continue
        mw = inst.matrix_world
        for c in ob.bound_box:
            w = mw @ Vector(c)
            lo = Vector(map(min, lo, w))
            hi = Vector(map(max, hi, w))
            found = True
    if not found:
        return None
    return (lo + hi) / 2, max((hi - lo).length / 2, 0.01)


def _matrices(center, radius):
    dist = radius / math.sin(FOV / 2) * 1.05
    eye = center + VIEW_DIR * dist
    rot = (-VIEW_DIR).to_track_quat("-Z", "Y").to_matrix().to_4x4()
    view = (Matrix.Translation(eye) @ rot).inverted()
    near, far = max(dist - radius * 2, dist * 0.01), dist + radius * 2
    f = 1.0 / math.tan(FOV / 2)
    proj = Matrix(((f, 0, 0, 0), (0, f, 0, 0),
                   (0, 0, (far + near) / (near - far), 2 * far * near / (near - far)), (0, 0, -1, 0)))
    return view, proj


def _png(path, w, h, rgba_rows):
    """Write an RGBA PNG (rows top to bottom, bytes) without making a Blender image (that would change the file)."""
    raw = b"".join(b"\x00" + r for r in rgba_rows)

    def chunk(tag, data):
        c = tag + data
        return struct.pack(">I", len(data)) + c + struct.pack(">I", zlib.crc32(c) & 0xFFFFFFFF)
    data = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 6)) + chunk(b"IEND", b""))
    tmp = path + ".tmp"
    with open(tmp, "wb") as f:
        f.write(data)
    os.replace(tmp, path)


def _drop(path):
    """Nothing to picture: an older picture of this task (of something no longer there) is removed."""
    try:
        os.remove(path)
    except OSError:
        pass


def draw(path, size=SIZE, task=""):
    """Draw the scene's visible meshes into a png. False when there is no 3D view or nothing to draw (then no
    picture is left for this task)."""
    import gpu
    found = _view3d()
    if not found:
        return False
    _win, _area, space, region = found
    scene, view_layer = bpy.context.scene, bpy.context.view_layer
    b = _bounds(view_layer)
    if not b:
        _drop(path)
        return False
    view, proj = _matrices(*b)
    sh, ov = space.shading, space.overlay
    saved = (sh.type, sh.color_type, sh.light, ov.show_overlays)
    try:
        sh.type = "SOLID"
        sh.color_type = _color_type(task)
        sh.light = "STUDIO"
        ov.show_overlays = False
        off = gpu.types.GPUOffScreen(size, size)
        try:
            off.draw_view3d(scene, view_layer, space, region, view, proj, do_color_management=True)
            buf = off.texture_color.read()
            buf.dimensions = size * size * 4
            px = buf.to_list() if hasattr(buf, "to_list") else list(buf)
        finally:
            off.free()
    finally:
        sh.type, sh.color_type, sh.light, ov.show_overlays = saved
    if px and isinstance(px[0], float):
        px = [max(0, min(255, int(v * 255 + 0.5))) for v in px]
    data = bytes(px)
    stride = size * 4
    rows = [data[y * stride:(y + 1) * stride] for y in range(size - 1, -1, -1)]   # GPU rows are bottom-up
    os.makedirs(os.path.dirname(path), exist_ok=True)
    _png(path, size, size, rows)
    return True


@persistent
def on_save_pre(filepath="", *_args):
    """Before every save of a task file with a window: its picture for GM's Screen (written before the .blend, so
    GM's Screen, which notices the saved .blend, finds the new picture with it). Never stops the save."""
    if bpy.app.background:
        return
    path = filepath if isinstance(filepath, str) and filepath else bpy.data.filepath
    if not path:
        return
    try:
        ed, tasks = model.file_tasks(path)
        if not ed or not tasks:
            return
        draw(model.task_thumb(ed, tasks[0]), task=tasks[0])
    except Exception as e:  # noqa: BLE001 (a thumbnail must never get in the way of saving)
        log(f"No thumbnail for GM's Screen: {e}")


def publish_picture():
    """At Publish: the open task file's picture, made again whatever saved the file last. With a window it is drawn
    from the 3D view; in background Blender (publish run from GM's Screen) it is rendered, which changes the open scene,
    so this comes last and the file is not saved afterwards. True when a picture was made."""
    path = bpy.data.filepath
    ed, tasks = model.file_tasks(path) if path else (None, [])
    if not ed or not tasks:
        return False
    png = model.task_thumb(ed, tasks[0])
    try:
        if bpy.app.background:
            return bool(render_open_file(png, task=tasks[0]))
        return bool(draw(png, task=tasks[0]))
    except Exception as e:  # noqa: BLE001  (a picture must never fail a publish)
        log(f"No thumbnail for GM's Screen: {e}")
        return False


def register():
    if on_save_pre not in bpy.app.handlers.save_pre:
        bpy.app.handlers.save_pre.append(on_save_pre)


def unregister():
    if on_save_pre in bpy.app.handlers.save_pre:
        bpy.app.handlers.save_pre.remove(on_save_pre)


# ---------------------------------------------------------------------------
# Background Blender (no window): pictures for files nobody has saved with this add-on yet (GM's Screen job)
# ---------------------------------------------------------------------------
def render_open_file(path, size=SIZE, task=""):
    """Picture of the open file, rendered without a window (Workbench, else a small Cycles render): the same
    framing and look as the picture made on save. Changes the open scene: the caller must not save the file.
    False (and no picture left) when there is nothing to draw: only the scale reference or guides."""
    scene, view_layer = bpy.context.scene, bpy.context.view_layer
    view_layer.update()
    b = _bounds(view_layer)
    if not b:
        _drop(path)
        return False
    center, radius = b
    for ob in scene.objects:                       # the scale reference and wireframe guides stay out of it
        if ob.type == "MESH" and _helper(ob):
            try:
                ob.hide_render = True
            except (AttributeError, RuntimeError):   # linked, read-only
                pass
    cam_data = bpy.data.cameras.new("__gms_thumb_cam__")
    cam_data.angle = FOV
    cam = bpy.data.objects.new("__gms_thumb_cam__", cam_data)
    scene.collection.objects.link(cam)
    dist = radius / math.sin(FOV / 2) * 1.05
    cam.location = center + VIEW_DIR * dist
    cam.rotation_euler = (-VIEW_DIR).to_track_quat("-Z", "Y").to_euler()
    cam_data.clip_start = max(dist - radius * 2, dist * 0.01)
    cam_data.clip_end = dist + radius * 2
    scene.camera = cam
    r = scene.render
    for attr in ("use_compositing", "use_sequencer"):   # the plain render: a compositor (File Output nodes write
        try:                                             # files of their own) or sequencer must not change it
            setattr(r, attr, False)
        except (AttributeError, TypeError):
            pass
    r.resolution_x = r.resolution_y = size
    r.resolution_percentage = 100
    r.film_transparent = False
    r.image_settings.file_format = "PNG"
    r.image_settings.color_mode = "RGBA"
    r.filepath = path
    os.makedirs(os.path.dirname(path), exist_ok=True)
    try:
        r.engine = "BLENDER_WORKBENCH"
        sh = scene.display.shading
        sh.light = "STUDIO"
        sh.color_type = _color_type(task)
        bpy.ops.render.render(write_still=True)
    except Exception as e:  # noqa: BLE001  (no GPU for Workbench here: Cycles on the CPU)
        log(f"Workbench render failed ({e}); using Cycles")
        r.engine = "CYCLES"
        scene.cycles.device = "CPU"
        scene.cycles.samples = 16
        try:
            scene.cycles.use_denoising = False
        except AttributeError:
            pass
        if scene.world is None:
            scene.world = bpy.data.worlds.new("__gms_thumb_world__")
        sun = bpy.data.objects.new("__gms_thumb_sun__", bpy.data.lights.new("__gms_thumb_sun__", "SUN"))
        sun.data.energy = 3.0
        sun.rotation_euler = (0.8, 0.2, 0.6)
        scene.collection.objects.link(sun)
        bpy.ops.render.render(write_still=True)
    return os.path.isfile(path)
