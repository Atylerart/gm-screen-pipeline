"""Sync Level: three-way merge between an environment's Blender file and its Unreal level, with a review list.
The merge rules are in gms_core.levelsync; this module reads and writes the Blender side."""
import hashlib
import json
import math
import os
import re
import traceback

import bpy
from bpy.props import BoolProperty, CollectionProperty, EnumProperty, IntProperty, StringProperty
from mathutils import Matrix, Quaternion, Vector

from . import assets, server
from .common import current_env, log, notify, project_root, props_dialog, root_layer_active, run_op, win_ctx
from .gms_core import apps, live, model, project, publish, ue_paths, unreal
from .gms_core import layout as glayout
from .gms_core import levelsync as ls
from .gms_core.util import rel
from .scene import export_collection_name

PART_PROP = "gms_part"          # child objects that draw a proxy (not synced, not selectable)
PROXY_PROP = "gms_proxy"
UE_MESH_PREFIX = "UE:"          # mesh datablocks imported from Unreal (proxy geometry)
EXCLUDED_COLLECTIONS = {"Ref", "Blockout_Guide"}



# ---------------------------------------------------------------------------
# Level sync: Blender side
# ---------------------------------------------------------------------------
def coll_paths(scene):
    """{collection: 'A/B'} for collections under the scene."""
    out = {}

    def walk(c, prefix):
        for ch in c.children:
            p = f"{prefix}/{ch.name}" if prefix else ch.name
            out[ch] = p
            walk(ch, p)
    walk(scene.collection, "")
    return out


def level_objects(scene):
    paths = coll_paths(scene)
    excluded = {c for c, p in paths.items() if p.split("/")[0] in EXCLUDED_COLLECTIONS}
    out = []
    for ob in scene.objects:
        if ob.get(PART_PROP) or ob.library is not None:
            continue
        if ob.type not in ("MESH", "EMPTY", "LIGHT", "CAMERA"):
            continue
        cols = list(ob.users_collection)
        if cols and all(c in excluded for c in cols):
            continue
        if ob.type == "MESH" and ob.data and ob.data.get("gms_scale_ref"):
            continue
        out.append(ob)
    return out, paths


def folder_of(ob, paths, scene):
    for c in ob.users_collection:
        if c == scene.collection:
            return ""
        if c in paths:
            return paths[c]
    return ""


def coll_ref(coll, root):
    r = coll.get(ls.REF_PROP)
    if r:
        return str(r)
    lib = coll.library
    if lib is not None and root:
        path = bpy.path.abspath(lib.filepath, library=lib.library) if lib.library else bpy.path.abspath(lib.filepath)
        d = model.find_asset_dir(os.path.normpath(path))
        if d:
            return "lib:" + rel(d, root)
    return ""


def env_mesh_name(mesh):
    return re.sub(r"[^A-Za-z0-9_]", "_", mesh.name)


def geom_hash(mesh, ob=None):
    h = hashlib.sha1()
    h.update(f"{len(mesh.vertices)}/{len(mesh.polygons)}/{len(mesh.materials)}".encode())
    co = [0.0] * (len(mesh.vertices) * 3)
    mesh.vertices.foreach_get("co", co)
    h.update(",".join(f"{c:.4f}" for c in co).encode())
    h.update(",".join(m.name if m else "" for m in mesh.materials).encode())
    if ob is not None:
        h.update(",".join(f"{m.type}:{m.name}:{m.show_viewport}" for m in ob.modifiers).encode())
    return h.hexdigest()[:16]


def q_color(c):
    return [ls.srgb_to_linear(round(ls.linear_to_srgb(x) * 255) / 255.0) for x in c[:3]]


def light_dict(L):
    kind = {"POINT": "point", "SPOT": "spot", "AREA": "rect", "SUN": "sun"}.get(L.type, "point")
    d = {"kind": kind, "color": q_color(L.color), "intensity": ls.watts_to_ue(kind, L.energy)}
    if kind != "sun":
        d["range"] = (L.cutoff_distance * 100.0) if getattr(L, "use_custom_distance", False) \
            else float(L.get("gms_range", 1000.0))
    if kind in ("point", "spot"):
        d["radius"] = L.shadow_soft_size * 100.0
    if kind == "spot":
        import math
        outer = math.degrees(L.spot_size) / 2.0
        d["spot"] = [outer * (1.0 - L.spot_blend), outer]
    if kind == "rect":
        sy = L.size_y if L.shape in ("RECTANGLE", "ELLIPSE") else L.size
        d["size"] = [L.size * 100.0, sy * 100.0]
    if kind == "sun":
        import math
        d["angle"] = math.degrees(L.angle)
    return d


def apply_light(L, d):
    import math
    kind = d.get("kind", "point")
    want = {"point": "POINT", "spot": "SPOT", "rect": "AREA", "sun": "SUN"}[kind]
    if L.type != want:
        L.type = want
    L.color = d.get("color", [1, 1, 1])[:3]
    L.energy = ls.ue_to_watts(kind, float(d.get("intensity", 0.0)))
    if "range" in d and kind != "sun":
        L["gms_range"] = float(d["range"])
        try:
            L.use_custom_distance = True
            L.cutoff_distance = float(d["range"]) / 100.0
        except AttributeError:
            pass
    if "radius" in d and kind in ("point", "spot"):
        L.shadow_soft_size = float(d["radius"]) / 100.0
    if kind == "spot" and d.get("spot"):
        inner, outer = d["spot"]
        L.spot_size = math.radians(min(180.0, 2 * outer))
        L.spot_blend = max(0.0, min(1.0, 1.0 - inner / outer)) if outer else 0.0
    if kind == "rect" and d.get("size"):
        L.shape = "RECTANGLE"
        L.size, L.size_y = d["size"][0] / 100.0, d["size"][1] / 100.0
    if kind == "sun" and "angle" in d:
        L.angle = math.radians(float(d["angle"]))


def camera_dict(cam):
    return {"focal": float(cam.lens), "sensor": [float(cam.sensor_width), float(cam.sensor_height)]}


def apply_camera(cam, d):
    cam.lens = float(d.get("focal", 35.0))
    s = d.get("sensor") or [36.0, 24.0]
    cam.sensor_width, cam.sensor_height = float(s[0]), float(s[1])
    cam.sensor_fit = "HORIZONTAL"


def world_xf(ob, kind):
    mw = ob.matrix_world.copy()
    if ob.type == "EMPTY" and ob.instance_type == "COLLECTION" and ob.instance_collection is not None:
        off = ob.instance_collection.instance_offset
        if off.length > 1e-9:
            mw = mw @ Matrix.Translation(-off)
    loc, rot, sca = mw.decompose()
    u = _unit_scale()
    return ls.b2u_xf(tuple(c * u for c in loc), (rot.w, rot.x, rot.y, rot.z), tuple(sca), kind)


def _unit_scale():
    """Metres per Blender unit (Scene > Units > Unit Scale); FBX export already applies it to geometry."""
    try:
        return float(bpy.context.scene.unit_settings.scale_length) or 1.0
    except Exception:
        return 1.0


_coll_box_cache = {}


def _verts_box(ob_eval, matrix):
    """AABB (Blender coords) of an evaluated mesh object's vertices transformed by matrix, or None."""
    try:
        import numpy as np
        me = ob_eval.data
        n = len(me.vertices)
        if n == 0:
            return None
        co = np.empty(n * 3, dtype=np.float64)
        me.vertices.foreach_get("co", co)
        co = co.reshape(n, 3)
        m = np.array(matrix, dtype=np.float64)
        w = co @ m[:3, :3].T + m[:3, 3]
        return w.min(axis=0).tolist(), w.max(axis=0).tolist()
    except Exception:
        pts = [matrix @ Vector(c) for c in ob_eval.bound_box]
        return [min(p[i] for p in pts) for i in range(3)], [max(p[i] for p in pts) for i in range(3)]


def _collection_box(coll, dg):
    """Vertex AABB of a collection's meshes in collection space (= the Unreal mesh's local box)."""
    key = coll.name_full
    if key in _coll_box_cache:
        return _coll_box_cache[key]
    lo, hi = [1e30] * 3, [-1e30] * 3
    for o in coll.all_objects:
        if o.type != "MESH" or o.name.upper().startswith(("UCX_", "UBX_", "USP_", "UCP_")):
            continue
        try:
            oe = o.evaluated_get(dg)
        except Exception:
            oe = o
        b = _verts_box(oe, o.matrix_world)
        if b:
            lo = [min(lo[i], b[0][i]) for i in range(3)]
            hi = [max(hi[i], b[1][i]) for i in range(3)]
    box = (lo, hi) if lo[0] < 1e29 else None
    _coll_box_cache[key] = box
    return box


def expected_bounds(scene, items):
    """{id: Unreal-space AABB} of each mesh item, computed the way Unreal does (local box -> actor transform)."""
    _coll_box_cache.clear()
    dg = bpy.context.evaluated_depsgraph_get()
    u = _unit_scale()
    by_id = objects_by_id(scene)
    out = {}
    for iid, it in items.items():
        if it.get("type") != "mesh":
            continue
        ob = by_id.get(iid)
        if ob is None:
            continue
        try:
            if ob.type == "MESH":
                oe = ob.evaluated_get(dg)
                local = _verts_box(oe, Matrix.Identity(4))
                mw = ob.matrix_world
            elif ob.instance_type == "COLLECTION" and ob.instance_collection is not None:
                local = _collection_box(ob.instance_collection, dg)
                mw = ob.matrix_world @ Matrix.Translation(-ob.instance_collection.instance_offset)
            else:
                continue
            if not local:
                continue
            lo, hi = local
            corners = [mw @ Vector((x, y, z)) for x in (lo[0], hi[0]) for y in (lo[1], hi[1]) for z in (lo[2], hi[2])]
            out[iid] = ls.aabb_of([ls.b2u_point(c, u) for c in corners])
        except Exception as e:  # noqa: BLE001
            log(f"Bounds of {ob.name}: {e}")
    return out


def write_sync_report(env_dir, mismatch, blender_items):
    """Saves <Env>/.pipeline/level_sync_report.json with what Blender sent and what Unreal shows."""
    path = os.path.join(env_dir, glayout.PIPELINE_DIR, "level_sync_report.json")
    rows = []
    for m in mismatch:
        it = blender_items.get(m["id"], {})
        row = dict(m)
        row["blender_ref"] = it.get("ref", "")
        row["sent_xf"] = it.get("xf")
        ob = objects_by_id(bpy.context.scene).get(m["id"])
        if ob is not None:
            row["blender_object"] = ob.name
            row["blender_location"] = list(ob.location)
            row["blender_rotation_euler_deg"] = [math.degrees(a) for a in ob.matrix_world.to_euler()]
            row["blender_scale"] = list(ob.scale)
            row["blender_parent"] = ob.parent.name if ob.parent else ""
            row["unit_scale"] = _unit_scale()
        rows.append(row)
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"blender": bpy.app.version_string, "file": bpy.data.filepath, "mismatch": rows}, f, indent=1)
    except OSError:
        return ""
    return path


def set_world_xf(ob, xf, kind):
    loc, q, s = ls.u2b_xf(xf, kind)
    u = _unit_scale()
    m = Matrix.LocRotScale(Vector(loc) / u, Quaternion(q), Vector(s))
    if ob.type == "EMPTY" and ob.instance_type == "COLLECTION" and ob.instance_collection is not None:
        off = ob.instance_collection.instance_offset
        if off.length > 1e-9:
            m = m @ Matrix.Translation(off)
    ob.matrix_world = m


def blender_state(scene, root, env_name):
    """{"items": {...}} for this file; gives every object an id (copies made by Duplicate get new ids)."""
    try:
        bpy.context.view_layer.update()
    except Exception:
        pass
    objs, paths = level_objects(scene)
    items, seen, env_meshes = {}, set(), {}
    for ob in objs:
        iid = ob.get(ls.ID_PROP)
        if not iid or iid in seen:
            iid = ls.new_id()
            ob[ls.ID_PROP] = iid
        seen.add(iid)
    for ob in objs:
        iid = ob[ls.ID_PROP]
        it = {"id": iid, "name": ob.name, "folder": folder_of(ob, paths, scene),
              "parent": (ob.parent.get(ls.ID_PROP, "") if ob.parent is not None else "")}
        kind = "mesh"
        if ob.type == "LIGHT":
            kind = "light"
            it["type"] = "light"
            it["light"] = light_dict(ob.data)
        elif ob.type == "CAMERA":
            kind = "camera"
            it["type"] = "camera"
            it["camera"] = camera_dict(ob.data)
        elif ob.type == "EMPTY":
            if ob.get(PROXY_PROP):
                it["type"] = "proxy"
                it["ref"] = str(ob.get(ls.REF_PROP, ""))
            elif ob.instance_type == "COLLECTION" and ob.instance_collection is not None:
                ref = coll_ref(ob.instance_collection, root)
                if ref.startswith("bp:"):
                    it["type"], it["ref"] = "proxy", ref
                elif ref:
                    it["type"], it["ref"] = "mesh", ref
                else:
                    it["type"] = "empty"
            else:
                it["type"] = "empty"
        else:  # MESH
            it["type"] = "mesh"
            ref = ob.get(ls.REF_PROP) or (ob.data.get(ls.REF_PROP) if ob.data else None)
            if ref:
                it["ref"] = str(ref)
            else:
                n = env_mesh_name(ob.data)
                it["ref"] = "env:" + n
                if n not in env_meshes:
                    env_meshes[n] = ob
                it["geom"] = geom_hash(ob.data, env_meshes[n])
        it["xf"] = world_xf(ob, kind)
        items[iid] = it
    return {"items": items}, env_meshes


def objects_by_id(scene):
    out = {}
    for ob in scene.objects:
        iid = ob.get(ls.ID_PROP)
        if iid and not ob.get(PART_PROP):
            out[str(iid)] = ob
    return out


def ensure_collection_path(scene, path):
    parent = scene.collection
    if not path:
        return parent
    for name in path.split("/"):
        c = next((ch for ch in parent.children if ch.name == name), None)
        if c is None:
            c = bpy.data.collections.get(name)
            if c is None or c.library is not None:
                c = bpy.data.collections.new(name)
            if c.name not in parent.children:
                parent.children.link(c)
        parent = c
    return parent


def move_to_folder(scene, ob, folder):
    target = ensure_collection_path(scene, folder)
    for c in list(ob.users_collection):
        if c != target:
            c.objects.unlink(ob)
    if ob.name not in target.objects:
        target.objects.link(ob)


def cache_dir(root):
    return os.path.join(os.path.dirname(glayout.load(root).library_file(root)), ".cache")


def ue_mesh_data(root, ue_path):
    """Mesh datablock for an Unreal mesh (imported once from the FBX that Unreal exported to the cache)."""
    name = UE_MESH_PREFIX + ue_path
    me = bpy.data.meshes.get(name)
    if me is not None:
        return me
    fbx = os.path.join(cache_dir(root), ue_path.strip("/").replace("/", os.sep) + ".fbx")
    if not os.path.isfile(fbx):
        return None
    root_layer_active()
    before = set(bpy.data.objects)
    with win_ctx():
        bpy.ops.import_scene.fbx(filepath=fbx, use_anim=False)
    objs = [o for o in bpy.data.objects if o not in before]
    meshes = [o for o in objs if o.type == "MESH"]
    me = None
    if meshes:
        server._apply_import_transforms(meshes)
        if len(meshes) > 1:
            with bpy.context.temp_override(active_object=meshes[0], selected_editable_objects=meshes,
                                           selected_objects=meshes):
                bpy.ops.object.join()
        me = meshes[0].data
        me.name = name
        me[ls.REF_PROP] = "ue:" + ue_path
        me["gms_fbx_mtime"] = os.path.getmtime(fbx)
        me.use_fake_user = True
    for o in [o for o in bpy.data.objects if o not in before]:
        bpy.data.objects.remove(o, do_unlink=True)
    return me


def link_asset_collection(root, rel_dir, live_on=None):
    """The EXPORT_ collection of a library asset (its published RIG for skeletal, else MDL), linked."""
    asset_dir = os.path.normpath(os.path.join(root, rel_dir))
    data = model.entity_data(asset_dir)
    name = data.get("name") or os.path.basename(asset_dir)
    mesh_type = data.get("mesh_type", "static").upper()
    src, _published = live.link_source(asset_dir, live_on)   # the publish (the work file while Live update UE is on)
    if not src:
        return None
    coll_name = export_collection_name(name, mesh_type)
    for c in bpy.data.collections:
        if c.library is not None and c.name == coll_name and \
                os.path.normcase(bpy.path.abspath(c.library.filepath)) == os.path.normcase(src):
            return c
    with bpy.data.libraries.load(src, link=True, relative=True) as (data_from, data_to):
        if coll_name not in data_from.collections:
            coll_name = next((c for c in data_from.collections if c.startswith("EXPORT_")), None)
        data_to.collections = [coll_name] if coll_name else []
    return data_to.collections[0] if data_to.collections and data_to.collections[0] else None


def make_object(scene, root, item, env_dir):
    """New Blender object for an item that Unreal added."""
    t, ref, name = item.get("type"), item.get("ref", ""), item.get("name") or item["id"]
    ob = None
    if t == "mesh":
        if ref.startswith("lib:"):
            coll = link_asset_collection(root, ref[4:])
            if coll is not None:
                ob = bpy.data.objects.new(name, None)
                ob.instance_type = "COLLECTION"
                ob.instance_collection = coll
        elif ref.startswith("ue:"):
            me = ue_mesh_data(root, ref[3:])
            if me is not None:
                ob = bpy.data.objects.new(name, me)
                ob[ls.REF_PROP] = ref
        elif ref.startswith("env:"):
            me = next((m for m in bpy.data.meshes if env_mesh_name(m) == ref[4:]), None)
            if me is not None:
                ob = bpy.data.objects.new(name, me)
        if ob is None:   # unknown mesh: keep its place with a proxy
            ob = make_proxy(root, name, item)
    elif t == "light":
        kind = (item.get("light") or {}).get("kind", "point")
        L = bpy.data.lights.new(name, {"point": "POINT", "spot": "SPOT", "rect": "AREA", "sun": "SUN"}[kind])
        apply_light(L, item.get("light") or {})
        ob = bpy.data.objects.new(name, L)
    elif t == "camera":
        cam = bpy.data.cameras.new(name)
        apply_camera(cam, item.get("camera") or {})
        ob = bpy.data.objects.new(name, cam)
    elif t == "proxy":
        ob = make_proxy(root, name, item)
    else:
        ob = bpy.data.objects.new(name, None)
        ob.empty_display_type = "PLAIN_AXES"
    ob[ls.ID_PROP] = item["id"]
    target = ensure_collection_path(scene, item.get("folder", ""))
    target.objects.link(ob)
    for ch in ob.children:
        if ch.name not in target.objects:
            target.objects.link(ch)
    kind = "light" if t == "light" else "camera" if t == "camera" else "mesh"
    set_world_xf(ob, item["xf"], kind)
    return ob


def make_proxy(root, name, item):
    """Empty that stands for an Unreal actor Blender cannot edit (Blueprint, volume, sky...). It moves like any
    object; what it contains stays in Unreal. Its static mesh components are drawn as locked children."""
    ob = bpy.data.objects.new(name, None)
    ob.empty_display_type = "ARROWS"
    ob.empty_display_size = 0.5
    ob[PROXY_PROP] = True
    ob[ls.REF_PROP] = item.get("ref", "")
    proxy = item.get("proxy") or {}
    for i, part in enumerate(proxy.get("parts", [])):
        pref = part.get("ref", "")
        child = None
        if pref.startswith("lib:"):
            coll = link_asset_collection(root, pref[4:])
            if coll is not None:
                child = bpy.data.objects.new(f"{name}_part{i}", None)
                child.instance_type = "COLLECTION"
                child.instance_collection = coll
        elif pref.startswith("ue:"):
            me = ue_mesh_data(root, pref[3:])
            if me is not None:
                child = bpy.data.objects.new(f"{name}_part{i}", me)
        if child is None:
            continue
        child[PART_PROP] = True
        child.hide_select = True
        child.parent = ob
        loc, q, s = ls.u2b_xf(part["xf"], "mesh")
        child.matrix_parent_inverse = Matrix.Identity(4)
        child.matrix_basis = Matrix.LocRotScale(Vector(loc), Quaternion(q), Vector(s))
        for c in ob.users_collection:
            c.objects.link(child)
    if not proxy.get("parts") and proxy.get("bounds"):
        ext = proxy["bounds"]["extent"]
        ob.empty_display_type = "CUBE"
        ob.empty_display_size = max(0.05, max(ext) / 100.0)
    return ob


def apply_blender_ops(scene, root, env_dir, ops, ue_items):
    objs = objects_by_id(scene)
    errors = []
    for op in [o for o in ops if o["op"] == "add"]:
        try:
            objs[op["id"]] = make_object(scene, root, op["item"], env_dir)
        except Exception as e:  # noqa: BLE001
            errors.append(f"{op['item'].get('name')}: {e}")
    for op in [o for o in ops if o["op"] == "add" and o["item"].get("parent")]:
        ob, par = objs.get(op["id"]), objs.get(op["item"]["parent"])
        if ob is not None and par is not None:
            mw = ob.matrix_world.copy()
            ob.parent = par
            ob.matrix_world = mw
    for op in [o for o in ops if o["op"] == "modify"]:
        ob = objs.get(op["id"])
        if ob is None:
            continue
        g, v = op["group"], op["value"]
        try:
            kind = "light" if ob.type == "LIGHT" else "camera" if ob.type == "CAMERA" else "mesh"
            if g == "xf":
                set_world_xf(ob, v, kind)
            elif g == "folder":
                move_to_folder(scene, ob, v)
            elif g == "parent":
                mw = ob.matrix_world.copy()
                ob.parent = objs.get(v) if v else None
                ob.matrix_world = mw
            elif g == "ref":
                if ob.type == "EMPTY" and v.startswith("lib:"):
                    coll = link_asset_collection(root, v[4:])
                    if coll is not None:
                        ob.instance_type, ob.instance_collection = "COLLECTION", coll
                elif ob.type == "MESH" and v.startswith("ue:"):
                    me = ue_mesh_data(root, v[3:])
                    if me is not None:
                        ob.data = me
                        ob[ls.REF_PROP] = v
                elif ob.type == "EMPTY" and ob.get(PROXY_PROP):
                    ob[ls.REF_PROP] = v
                else:
                    errors.append(f"{ob.name}: mesh changed in Unreal to {v} (replace it by hand)")
            elif g == "props":
                if v.get("name") and v["name"] != ob.name:
                    ob.name = v["name"]
                if v.get("light") and ob.type == "LIGHT":
                    apply_light(ob.data, v["light"])
                if v.get("camera") and ob.type == "CAMERA":
                    apply_camera(ob.data, v["camera"])
            elif g == "geom":
                errors.append(f"{ob.name}: geometry changed in Unreal (layout meshes are edited in Blender)")
        except Exception as e:  # noqa: BLE001
            errors.append(f"{ob.name}: {e}")
    for op in [o for o in ops if o["op"] == "delete"]:
        ob = objs.get(op["id"])
        if ob is not None:
            for ch in list(ob.children):
                if ch.get(PART_PROP):
                    bpy.data.objects.remove(ch, do_unlink=True)
            bpy.data.objects.remove(ob, do_unlink=True)
    return errors


def export_env_mesh(ob, path):
    """Export one layout mesh at the origin (its object transform lives on the Unreal actor)."""
    tmp = bpy.data.objects.new("__gms_export__", ob.data)
    for m in ob.modifiers:
        try:
            nm = tmp.modifiers.new(m.name, m.type)
            for prop in m.bl_rna.properties:
                if not prop.is_readonly and prop.identifier not in ("name", "type"):
                    try:
                        setattr(nm, prop.identifier, getattr(m, prop.identifier))
                    except (AttributeError, TypeError):
                        pass
        except RuntimeError:
            pass
    bpy.context.scene.collection.objects.link(tmp)
    try:
        for o in bpy.context.selected_objects:
            o.select_set(False)
        tmp.select_set(True)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with win_ctx(), bpy.context.temp_override(active_object=tmp, selected_objects=[tmp]):
            bpy.ops.export_scene.fbx(
                filepath=path, use_selection=True, object_types={"MESH"}, apply_unit_scale=True,
                apply_scale_options="FBX_SCALE_NONE", axis_forward="-Z", axis_up="Y", use_mesh_modifiers=True,
                mesh_smooth_type="FACE", use_tspace=False, add_leaf_bones=False, bake_anim=False,
                path_mode="STRIP", embed_textures=False)
    finally:
        bpy.data.objects.remove(tmp, do_unlink=True)
    return path


def ensure_assets_in_ue(root, refs, log_lines):
    """Assets used in the layout must exist in Unreal before actors can use them: send the missing ones (their
    publish; their work file while Live update UE is on or when there is no publish yet)."""
    dirs = {}
    for r in refs:
        d = os.path.normpath(os.path.join(root, r[4:]))
        dirs[ue_paths.asset_ue_mesh(root, d)] = d
    if not dirs:
        return []
    res = unreal.bridge_call("assets_exist", {"paths": list(dirs)}, root, log=lambda m: None)
    missing = [p for p, ok in (res.get("exists") or {}).items() if not ok]
    errors = []
    for p in missing:
        d = dirs[p]
        try:
            if not live.enabled() and (publish.record(d, "MDL") or publish.record(d, "RIG")):
                r = publish.update_unreal(root, d, "MDL", log=log_lines.append, offline=False)
            else:
                mdl = model.existing_work_file(d, "MDL")
                if mdl and not (model.entity_data(d).get("exports") or {}).get("mesh"):
                    apps.run_blender_job({"op": "export_mesh"}, mdl, timeout=600)
                r = live.push_work(root, d, ("mesh", "textures"), log=log_lines.append)
            if not r.get("ok"):
                errors.append(f"{os.path.basename(d)}: {r.get('error') or r.get('message')}")
        except Exception as e:  # noqa: BLE001
            errors.append(f"{os.path.basename(d)}: {e}")
    return errors


class GMS_LevelChange(bpy.types.PropertyGroup):
    key: StringProperty()
    label: StringProperty()
    detail: StringProperty()
    apply: BoolProperty(name="Apply", default=True, description="Tick to apply this change, untick to skip it")
    conflict: BoolProperty()
    winner: EnumProperty(name="Keep", items=[("blender", "Blender", "Keep Blender's version"),
                                              ("ue", "Unreal", "Keep Unreal's version")],
                          description="Both sides changed this: which version to keep")


class GMS_UL_level_changes(bpy.types.UIList):
    def draw_item(self, context, layout, data, item, icon, active_data, active_propname, index=0):
        row = layout.row(align=True)
        row.prop(item, "apply", text="")
        row.label(text=item.label, icon="ERROR" if item.conflict else "BLANK1")
        row.label(text=item.detail)
        if item.conflict:
            row.prop(item, "winner", text="")


_sync = {}


def from_command(cmd):
    env_dir = cmd["env_dir"]
    path = ue_paths.env_layout_file(env_dir)

    def go():
        run_op("gameart.level_sync", "INVOKE_DEFAULT", prefer=cmd.get("prefer", "ue"),
               select=json.dumps(cmd.get("select", [])))
    if path:
        return server.open_file(path, go)
    # No Blender file yet for this environment: start its Blockout file, then sync.
    name = os.path.basename(env_dir)
    target = model.env_task_file(env_dir, "BLOCKOUT", name)
    os.makedirs(os.path.dirname(target), exist_ok=True)
    assets._pending.update(what="ENV", task="BLOCKOUT", name=name, entity_dir=env_dir, target=target, blockout="")
    server.after_load(lambda: bpy.app.timers.register(lambda: (go(), None)[1], first_interval=0.5))
    if bpy.data.is_dirty and bpy.data.filepath:
        bpy.ops.wm.save_mainfile()
    run_op("wm.read_homefile")


def prepare_sync(context, prefer, create=False):
    """Read both sides and compute the changes. Returns (status, message): error | in_sync | review."""
    env_dir, data = current_env()
    if not env_dir:
        return "error", "Open an environment's Blockout or Layout file first"
    root = project_root()
    if bpy.data.is_dirty and bpy.data.filepath:
        bpy.ops.wm.save_mainfile()
    scene = context.scene
    env_name = os.path.basename(env_dir)
    _cursor(context, "WAIT")
    try:
        bstate, env_meshes = blender_state(scene, root, env_name)
        # attended: switching or creating the level may need Unreal's Save dialog for unsaved work
        ue = unreal.bridge_call("level_state", {"root": root, "env_dir": env_dir, "create": create}, root, log=log,
                                wait=3.0, unattended=False)
        if not ue.get("ok") and ue.get("code") == "no_level":
            _level_pick.clear()
            _level_pick.update(env_dir=env_dir, level=ue.get("level", ""), current=ue.get("current", ""))
            return "no_level", ue.get("error", "")
        if not ue.get("ok"):
            raise RuntimeError(ue.get("error", "Unreal did not answer"))
        missing = [p for p in ue.get("ue_meshes", []) if bpy.data.meshes.get(UE_MESH_PREFIX + p) is None]
        if missing:
            ex = unreal.bridge_call("export_meshes", {"paths": missing, "cache_dir": cache_dir(root)}, root, log=log)
            for e in ex.get("errors", []):
                log(e)
    except Exception as e:  # noqa: BLE001
        log(traceback.format_exc())
        return "error", f"Sync: {e}"
    finally:
        _cursor(context, "DEFAULT")
    ue_state = {"items": ue.get("items", {})}
    base = ls.load_base(env_dir)
    prefs = project.roundtrip_prefs(root)
    all_changes = ls.merge(base, bstate, ue_state, prefer, prefs.get("sync_deletes", False))
    changes = [c for c in all_changes if not c.get("silent")]
    _sync.clear()
    _sync.update(root=root, env_dir=env_dir, blender=bstate, ue=ue_state, base=base, changes=changes,
                 level=ue.get("level", ""), env_meshes=env_meshes, all_changes=all_changes)
    if not changes:
        ls.save_base(env_dir, ls.new_base(base, all_changes, bstate, ue_state), ue.get("level", ""),
                     bpy.data.filepath)
        if bpy.data.filepath:
            bpy.ops.wm.save_mainfile()
        _sync.clear()
        return "in_sync", "Blender and Unreal are in sync"
    rows = context.window_manager.gms_level_changes
    rows.clear()
    for c in changes:
        r = rows.add()
        r.key = c["key"]
        r.label = c["name"]
        r.detail = ls.summary(c)
        r.apply = bool(c["apply"])
        r.conflict = bool(c.get("conflict"))
        if r.conflict:
            r.winner = "ue" if c["to"] == "blender" else "blender"
    return "review", f"Sync {env_name} with Unreal"


def _select_ids(select_json):
    try:
        ids = json.loads(select_json or "[]")
    except ValueError:
        ids = []
    if not ids:
        return
    objs = objects_by_id(bpy.context.scene)
    for o in bpy.context.selected_objects:
        o.select_set(False)
    sel = [objs[i] for i in ids if i in objs]
    for o in sel:
        try:
            o.select_set(True)
        except RuntimeError:
            pass
    if sel:
        bpy.context.view_layer.objects.active = sel[0]


def _cursor(context, kind):
    if context.window is not None:
        context.window.cursor_set(kind)


_level_pick = {}


def _level_choices(self, context):
    lvl, cur = _level_pick.get("level", ""), _level_pick.get("current", "")
    items = [("create", f"Create {lvl}", "Make a new level at this path in Unreal (sun, sky, fog and a floor) and "
              "send the layout into it")]
    if cur and cur != lvl and not cur.startswith("/Temp/"):
        items.append(("current", f"Use the level open in Unreal: {cur}",
                      "Unreal moves the level you have open now to this environment's level path (actors and "
                      "references kept)"))
    items.append(("path", "Another level (type its path)", "Unreal moves that level to this environment's level "
                  "path (actors and references kept), e.g. /Game/Elixir/Maps/Harbor"))
    return items


class GAS_OT_level_pick(bpy.types.Operator):
    """This environment's Unreal level doesn't exist yet: create it, or move an existing level into place"""
    bl_idname = "gameart.level_pick"
    bl_label = "Which Unreal level?"

    choice: EnumProperty(name="Level", items=_level_choices)
    path: StringProperty(name="Level path", description="Unreal path of the level, e.g. /Game/Elixir/Maps/Harbor "
                         "(right-click the level in Unreal's Content Browser > Copy Reference also works)")
    prefer: StringProperty(default="blender", options={"HIDDEN"})

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self, width=560)

    def draw(self, context):
        col = self.layout.column()
        col.label(text=f"Unreal has no level at {_level_pick.get('level', '?')}.", icon="INFO")
        col.prop(self, "choice", expand=True)
        if self.choice == "path":
            col.prop(self, "path")
        col.label(text="Levels live in the environment's folder in Unreal, mirroring Explorer.")

    def execute(self, context):
        env_dir = _level_pick.get("env_dir")
        if not env_dir:
            return {"CANCELLED"}
        if self.choice == "create":
            status, msg = prepare_sync(context, self.prefer, create=True)
            if status == "error":
                self.report({"ERROR"}, msg)
                return {"CANCELLED"}
            return self._sync()
        lvl = _level_pick.get("current", "") if self.choice == "current" else self.path.strip()
        lvl = lvl.split("'")[1] if "'" in lvl else lvl            # pasted "World'/Game/Maps/X.X'"
        lvl = lvl.split(".")[0].rstrip("/")
        if not lvl.startswith("/"):
            self.report({"ERROR"}, "Type the level's Unreal path, starting with /Game/")
            return {"CANCELLED"}
        want = _level_pick.get("level", "")
        root = project_root()
        res = unreal.bridge_call("content_move", {"moves": [[lvl, want.rsplit("/", 1)[0], want.rsplit("/", 1)[1]]]},
                                 root, log=log, wait=3.0, unattended=False)
        errs = res.get("errors") or ([] if res.get("ok") else [res.get("error", "Unreal did not answer")])
        if errs:
            self.report({"ERROR"}, "Could not move the level: " + "; ".join(errs))
            return {"CANCELLED"}
        self.report({"INFO"}, f"Moved {lvl} to {want}")
        return self._sync()

    def _sync(self):
        try:
            bpy.ops.gameart.level_sync("INVOKE_DEFAULT", prefer=self.prefer)
        except RuntimeError as e:          # the sync reports its own errors; don't fail the level choice
            self.report({"WARNING"}, str(e).replace("Error: ", ""))
        return {"FINISHED"}


class GAS_OT_level_sync(bpy.types.Operator):
    """Sync this environment file with its Unreal level both ways: a review list shows what changes where"""
    bl_idname = "gameart.level_sync"
    bl_label = "Sync Level with UE5"

    prefer: EnumProperty(name="Conflicts", description="When both sides changed the same object, which wins by default "
                         "(you can still pick per object in the review list)",
                         items=[("blender", "Blender wins", ""), ("ue", "Unreal wins", "")],
                         default="blender")
    select: StringProperty(default="[]", options={"HIDDEN"})
    index: IntProperty(options={"HIDDEN"})

    def invoke(self, context, event):
        status, msg = prepare_sync(context, self.prefer)
        if status == "no_level":
            bpy.ops.gameart.level_pick("INVOKE_DEFAULT", prefer=self.prefer)
            return {"CANCELLED"}
        if status == "error":
            self.report({"ERROR"}, msg)
            return {"CANCELLED"}
        if status == "in_sync":
            _select_ids(self.select)
            self.report({"INFO"}, msg)
            return {"FINISHED"}
        return props_dialog(context, self, 760, msg, "Apply")

    def draw(self, context):
        col = self.layout.column()
        rows = context.window_manager.gms_level_changes
        n_c = sum(1 for r in rows if r.conflict)
        col.label(text=f"{len(rows)} change(s)" + (f", {n_c} conflict(s)" if n_c else "") +
                  ". Unticked changes stay pending for the next sync.")
        col.template_list("GMS_UL_level_changes", "", context.window_manager, "gms_level_changes", self, "index",
                          rows=min(14, max(4, len(rows))))
        r = col.row()
        r.label(text="Deletes are off by default; tick them to delete on the other side too.", icon="INFO")

    def execute(self, context):
        if not _sync:   # scripted call without the review list: apply the default choices
            status, msg = prepare_sync(context, self.prefer)
            if status != "review":
                bad = status in ("error", "no_level")
                self.report({"ERROR"} if bad else {"INFO"}, msg)
                return {"CANCELLED"} if bad else {"FINISHED"}
        rows = {r.key: r for r in context.window_manager.gms_level_changes}
        changes = _sync["all_changes"]
        for c in changes:
            r = rows.get(c["key"])
            if r is None:
                continue
            c["apply"] = r.apply
            if c.get("conflict") and c.get("choices"):
                ls.choose(c, r.winner)
        S = _sync
        p = ls.plan(changes, S["blender"], S["ue"])
        root, env_dir = S["root"], S["env_dir"]
        scene = context.scene
        errors = apply_blender_ops(scene, root, env_dir, p["blender"], S["ue"]["items"])
        # Layout meshes Unreal needs: new ones, and ones whose geometry changed in Blender.
        env_name = os.path.basename(env_dir)
        need = set()
        for op in p["ue"]:
            ref = (op.get("item") or {}).get("ref") if op["op"] == "add" else \
                (op["value"] if op.get("group") == "ref" else None)
            if isinstance(ref, str) and ref.startswith("env:"):
                need.add(ref[4:])
            if op.get("group") == "geom":
                it = S["blender"]["items"].get(op["id"], {})
                if it.get("ref", "").startswith("env:"):
                    need.add(it["ref"][4:])
        env_fbx = {}
        for n in need:
            ob = S["env_meshes"].get(n)
            if ob is not None:
                env_fbx[n] = {"fbx": export_env_mesh(ob, os.path.join(model.export_dir(env_dir), "Layout",
                                                                       f"SM_{env_name}_{n}.fbx")),
                              "geom": geom_hash(ob.data, ob)}
        lib_refs = {(op.get("item") or {}).get("ref") if op["op"] == "add" else op.get("value")
                    for op in p["ue"] if op["op"] == "add" or op.get("group") == "ref"}
        lib_refs = {r for r in lib_refs if isinstance(r, str) and r.startswith("lib:")}
        lines = []
        try:
            errors += ensure_assets_in_ue(root, lib_refs, lines)
            expect = expected_bounds(scene, blender_state(scene, root, env_name)[0]["items"])
            if p["ue"] or env_fbx:
                res = unreal.bridge_call("level_apply", {"root": root, "env_dir": env_dir, "level": S["level"],
                                                 "ops": p["ue"], "env_meshes": env_fbx, "expect": expect},
                                 root, log=lines.append)
                if not res.get("ok"):
                    errors += res.get("failed") or [res.get("error", "Unreal reported an error")]
            else:
                res = unreal.bridge_call("level_verify", {"expect": expect}, root, log=lines.append)
            mismatch = res.get("mismatch") or []
            if mismatch:
                rep = write_sync_report(env_dir, mismatch, S["blender"]["items"])
                hints = sorted({m.get("hint", "") for m in mismatch})
                errors.append(f"{len(mismatch)} object(s) don't line up in Unreal: "
                              + ", ".join(m["name"] for m in mismatch[:6]) + ". " + " ".join(hints[:3])
                              + (f" Details: {rep}" if rep else ""))
        except Exception as e:  # noqa: BLE001
            errors.append(f"Unreal: {e}")
        nb = ls.new_base(S["base"], changes, S["blender"], S["ue"])
        ls.save_base(env_dir, nb, S["level"], bpy.data.filepath)
        bpy.ops.wm.save_mainfile()
        _select_ids(self.select)
        _sync.clear()
        n = sum(1 for c in changes if c.get("apply") and c["op"] != "same")
        if errors:
            notify(f"Applied {n} change(s); {len(errors)} problem(s):\n" + "\n".join(errors[:12]), "ERROR")
        else:
            self.report({"INFO"}, f"Synced: {n} change(s) applied in Blender and Unreal")
        return {"FINISHED"}

    def cancel(self, context):
        _sync.clear()


# ---------------------------------------------------------------------------
# Blender asset library mirroring the Unreal Content Browser
# ---------------------------------------------------------------------------


classes = (GMS_LevelChange, GMS_UL_level_changes, GAS_OT_level_pick, GAS_OT_level_sync)


def register():
    bpy.types.WindowManager.gms_level_changes = CollectionProperty(type=GMS_LevelChange)


def unregister():
    if hasattr(bpy.types.WindowManager, "gms_level_changes"):
        del bpy.types.WindowManager.gms_level_changes
