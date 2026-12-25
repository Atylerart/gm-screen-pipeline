"""Reading and writing level actors for Sync Level: ids, transforms, lights, cameras, mesh refs, proxies."""

import unreal

from .gms_core import ue_paths
from .gms_core import levelsync as ls
from .gms_core.util import rel
from .common import actor_mesh, is_blueprint_actor, pkg, tag_of, warn

SKIP_CLASSES = {"WorldSettings", "Brush", "DefaultPhysicsVolume", "AbstractNavData", "RecastNavMesh",
                "LevelBounds", "WorldDataLayers", "WorldPartitionMiniMap", "GameplayDebuggerPlayerManager",
                "LandscapeStreamingProxy", "InstancedFoliageActor", "WorldPartitionHLOD", "ChaosDebugDrawActor",
                "NavigationData", "LevelInstanceEditorInstanceActor"}
LIGHT_KINDS = {"PointLight": "point", "SpotLight": "spot", "RectLight": "rect", "DirectionalLight": "sun"}
KIND_CLASS = {"point": "PointLight", "spot": "SpotLight", "rect": "RectLight", "sun": "DirectionalLight"}


def _units_to_cd(comp, value, kind):
    if kind == "sun":
        return value
    try:
        units = comp.get_editor_property("intensity_units")
    except Exception:
        return value
    name = str(units).split(".")[-1].upper()
    if "CANDELA" in name:
        return value
    cos_half = -1.0
    if kind == "spot":
        try:
            import math
            cos_half = math.cos(math.radians(comp.get_editor_property("outer_cone_angle")))
        except Exception:
            pass
    elif kind == "rect":
        cos_half = 0.0
    try:
        f = unreal.LocalLightComponent.get_units_conversion_factor(units, unreal.LightUnits.CANDELAS, cos_half)
        return value * f
    except Exception:
        pass
    if "LUMEN" in name:
        return ls.lumens_to_candela(value, cos_half)
    if "EV" in name:
        return 2.0 ** value * 0.125   # EV100 -> cd (reference: 1 cd = EV 3)
    return ls.unitless_to_candela(value)


def _color(fc):
    try:
        return [ls.srgb_to_linear(fc.r / 255.0), ls.srgb_to_linear(fc.g / 255.0), ls.srgb_to_linear(fc.b / 255.0)]
    except Exception:
        return [1.0, 1.0, 1.0]


def _fcolor(lin):
    return unreal.Color(r=int(round(ls.linear_to_srgb(lin[0]) * 255)), g=int(round(ls.linear_to_srgb(lin[1]) * 255)),
                        b=int(round(ls.linear_to_srgb(lin[2]) * 255)), a=255)


def _light_comp(actor):
    try:
        return actor.get_component_by_class(unreal.LightComponent)
    except Exception:
        return None


def read_light(actor, kind):
    comp = _light_comp(actor)
    if comp is None:
        return {"kind": kind}
    d = {"kind": kind, "color": _color(comp.get_editor_property("light_color")),
         "intensity": _units_to_cd(comp, comp.get_editor_property("intensity"), kind)}
    try:
        if kind != "sun":
            d["range"] = float(comp.get_editor_property("attenuation_radius"))
        if kind in ("point", "spot"):
            d["radius"] = float(comp.get_editor_property("source_radius"))
        if kind == "spot":
            d["spot"] = [float(comp.get_editor_property("inner_cone_angle")),
                         float(comp.get_editor_property("outer_cone_angle"))]
        if kind == "rect":
            d["size"] = [float(comp.get_editor_property("source_width")), float(comp.get_editor_property("source_height"))]
        if kind == "sun":
            d["angle"] = float(comp.get_editor_property("light_source_angle"))
    except Exception:
        pass
    return d


def write_light(actor, d):
    comp = _light_comp(actor)
    if comp is None or not d:
        return
    kind = d.get("kind", "point")
    try:
        if kind != "sun":
            comp.set_editor_property("intensity_units", unreal.LightUnits.CANDELAS)
        comp.set_editor_property("intensity", float(d.get("intensity", 0.0)))
        if d.get("color"):
            comp.set_editor_property("light_color", _fcolor(d["color"]))
        if "range" in d and kind != "sun":
            comp.set_editor_property("attenuation_radius", float(d["range"]))
        if "radius" in d and kind in ("point", "spot"):
            comp.set_editor_property("source_radius", float(d["radius"]))
        if kind == "spot" and d.get("spot"):
            comp.set_editor_property("inner_cone_angle", float(d["spot"][0]))
            comp.set_editor_property("outer_cone_angle", float(d["spot"][1]))
        if kind == "rect" and d.get("size"):
            comp.set_editor_property("source_width", float(d["size"][0]))
            comp.set_editor_property("source_height", float(d["size"][1]))
        if kind == "sun" and "angle" in d:
            comp.set_editor_property("light_source_angle", float(d["angle"]))
    except Exception as e:
        warn(f"Light settings on {actor.get_actor_label()}: {e}")


def read_camera(actor):
    try:
        if isinstance(actor, unreal.CineCameraActor):
            comp = actor.get_cine_camera_component()
            fb = comp.get_editor_property("filmback")
            return {"focal": float(comp.get_editor_property("current_focal_length")),
                    "sensor": [float(fb.get_editor_property("sensor_width")), float(fb.get_editor_property("sensor_height"))]}
        comp = actor.get_editor_property("camera_component")
        fov = float(comp.get_editor_property("field_of_view"))
        aspect = float(comp.get_editor_property("aspect_ratio")) or 1.777778
        return {"focal": ls.fov_to_focal(fov, 36.0), "sensor": [36.0, 36.0 / aspect]}
    except Exception:
        return {"focal": 35.0, "sensor": [36.0, 24.0]}


def write_camera(actor, d):
    if not d:
        return
    try:
        if isinstance(actor, unreal.CineCameraActor):
            comp = actor.get_cine_camera_component()
            fb = comp.get_editor_property("filmback")
            fb.set_editor_property("sensor_width", float(d["sensor"][0]))
            fb.set_editor_property("sensor_height", float(d["sensor"][1]))
            comp.set_editor_property("filmback", fb)
            comp.set_editor_property("current_focal_length", float(d["focal"]))
        else:
            import math
            comp = actor.get_editor_property("camera_component")
            comp.set_editor_property("field_of_view", math.degrees(2 * math.atan(36.0 / (2 * float(d["focal"])))))
    except Exception as e:
        warn(f"Camera settings on {actor.get_actor_label()}: {e}")


def read_xf(actor):
    t = actor.get_actor_transform()
    loc, q, s = t.translation, t.rotation, t.scale3d
    return {"t": [loc.x, loc.y, loc.z], "q": ls.q_norm([q.x, q.y, q.z, q.w]), "s": [s.x, s.y, s.z]}


def write_xf(actor, xf):
    q = unreal.Quat(xf["q"][0], xf["q"][1], xf["q"][2], xf["q"][3])
    t = unreal.Transform(unreal.Vector(*xf["t"]), q.rotator(), unreal.Vector(*xf["s"]))
    actor.set_actor_transform(t, False, True)


def mesh_ref(root, mesh, env_name):
    """Level-sync ref for a mesh asset."""
    p = pkg(mesh.get_path_name())
    env_mesh = tag_of(mesh, "gms.envmesh")
    if env_mesh and tag_of(mesh, "gms.env") == env_name:
        return "env:" + env_mesh
    tag = tag_of(mesh, ue_paths.ASSET_TAG)
    if tag:
        return "lib:" + tag
    d = ue_paths.asset_for_ue_path(root, p) if root else ""
    if d:
        return "lib:" + rel(d, root)
    return "ue:" + p


def ensure_id(actor, assign=True):
    tags = list(actor.tags)
    iid = ls.id_from_tags(tags)
    if iid or not assign:
        return iid
    iid = ls.new_id()
    tags.append(unreal.Name(ls.tag_for(iid)))
    actor.set_editor_property("tags", tags)
    return iid


def actor_item(root, actor, env_name, ids):
    cls = str(actor.get_class().get_name())
    if cls in SKIP_CLASSES:
        return None
    iid = ensure_id(actor)
    item = {"id": iid, "name": str(actor.get_actor_label()), "xf": read_xf(actor), "parent": "",
            "folder": str(actor.get_folder_path()) if str(actor.get_folder_path()) != "None" else ""}
    try:
        p = actor.get_attach_parent_actor()
        if p is not None:
            item["parent"] = ids.get(p.get_path_name()) or ensure_id(p)
    except Exception:
        pass
    mesh, kind = actor_mesh(actor)
    if mesh is not None:
        item["type"] = "mesh"
        item["ref"] = mesh_ref(root, mesh, env_name)
        if item["ref"].startswith("env:"):
            item["geom"] = tag_of(mesh, "gms.geom")
        if kind == "skeletal":
            item["skeletal"] = True
    elif cls in LIGHT_KINDS:
        item["type"] = "light"
        item["light"] = read_light(actor, LIGHT_KINDS[cls])
    elif cls in ("CameraActor", "CineCameraActor"):
        item["type"] = "camera"
        item["camera"] = read_camera(actor)
    elif cls == "TargetPoint" and "gms_empty" in [str(t) for t in actor.tags]:
        item["type"] = "empty"
    else:
        item["type"] = "proxy"
        if is_blueprint_actor(actor):
            bp_path = str(actor.get_class().get_path_name())
            item["ref"] = "bp:" + (bp_path[:-2] if bp_path.endswith("_C") else bp_path).split(".")[0]
        else:
            item["ref"] = "cls:" + cls
        item["proxy"] = proxy_parts(root, actor, env_name)
    return item


def proxy_parts(root, actor, env_name):
    """What a proxy looks like in Blender: its static mesh components (mesh ref + transform relative to the
    actor), plus bounds."""
    parts = []
    try:
        base = actor.get_actor_transform()
        for comp in actor.get_components_by_class(unreal.StaticMeshComponent):
            m = comp.get_editor_property("static_mesh")
            if m is None:
                continue
            xf = comp.get_world_transform().make_relative(base)
            loc, q, s = xf.translation, xf.rotation, xf.scale3d
            parts.append({"ref": mesh_ref(root, m, env_name),
                          "xf": {"t": [loc.x, loc.y, loc.z], "q": ls.q_norm([q.x, q.y, q.z, q.w]),
                                 "s": [s.x, s.y, s.z]}})
    except Exception:
        pass
    out = {"parts": parts[:64]}
    try:
        origin, extent = actor.get_actor_bounds(False)
        out["bounds"] = {"origin": [origin.x, origin.y, origin.z], "extent": [extent.x, extent.y, extent.z]}
    except Exception:
        pass
    return out
