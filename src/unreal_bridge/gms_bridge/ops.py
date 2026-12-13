"""GM's Screen bridge: everything that runs inside the Unreal Editor (rules come from gms_core, copied in at build).

Menu actions (Edit in Blender, Edit in Substance, Edit Level in Blender, Sync Blender Asset Library) and the
functions the Blender add-on and the Painter plugin call through remote execution (remote(func, params)).
"""
import json
import os
import re
import time
import traceback

import unreal

from .gms_core import apps, layout, model, project, ue_paths, unreal as ue
from .gms_core import levelsync as ls
from .gms_core import ue_level
from . import content
from .gms_core.util import cache_dir, os_user, rel, write_json

LOG = []
eal = unreal.EditorAssetLibrary


def log(msg):
    LOG.append(str(msg))
    unreal.log("[GM's Screen] " + str(msg))


def warn(msg):
    LOG.append(str(msg))
    unreal.log_warning("[GM's Screen] " + str(msg))


def message(text, title="GM's Screen"):
    try:
        unreal.EditorDialog.show_message(title, text, unreal.AppMsgType.OK)
    except Exception:
        warn(text)


def ask(text, title="GM's Screen"):
    try:
        r = unreal.EditorDialog.show_message(title, text, unreal.AppMsgType.YES_NO, unreal.AppReturnType.NO)
        return r == unreal.AppReturnType.YES
    except Exception:
        return False


def notify(text):
    """Short note in the Output Log and, where available, a toast."""
    log(text)
    try:
        unreal.EditorDialog  # noqa: B018  (toasts are not exposed to Python; the log is enough)
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Project
# ---------------------------------------------------------------------------
def uproject():
    p = unreal.Paths.get_project_file_path()
    return os.path.normpath(unreal.Paths.convert_relative_path_to_full(p))


def project_root(quiet=False):
    root = ue_paths.root_for_uproject(uproject())
    if not root and not quiet:
        message("This Unreal project is not linked to a GM's Screen project.\n\n"
                "In GM's Screen, open the project, go to Settings > Project, choose this .uproject and click "
                "'Set up Unreal project'. That writes GMScreen.json next to the .uproject (check it in).")
    return root


def current_level():
    try:
        world = unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem).get_editor_world()
        return str(world.get_outermost().get_name()) if world else ""
    except Exception:
        return ""


def pkg(path):
    return str(path).split(".")[0]


def asset_class(obj):
    try:
        return str(obj.get_class().get_name())
    except Exception:
        return ""


def tag_of(obj, key):
    try:
        return str(eal.get_metadata_tag(obj, key) or "")
    except Exception:
        return ""


def asset_dir_for(root, obj):
    """Pipeline asset folder of a mesh/anim/material/texture, or ""."""
    return ue_paths.asset_for_ue_path(root, pkg(obj.get_path_name()), tag_of(obj, ue_paths.ASSET_TAG))


def selected_assets():
    try:
        return list(unreal.EditorUtilityLibrary.get_selected_assets())
    except Exception:
        return []


def selected_actors():
    try:
        return list(unreal.get_editor_subsystem(unreal.EditorActorSubsystem).get_selected_level_actors())
    except Exception:
        return []


def _prop(obj, name):
    try:
        return obj.get_editor_property(name)
    except Exception:
        return getattr(obj, name, None)


def actor_mesh(actor):
    """(mesh asset, 'static'|'skeletal') shown by a StaticMeshActor / SkeletalMeshActor, or (None, '')."""
    try:
        if isinstance(actor, unreal.StaticMeshActor):
            comp = getattr(actor, "static_mesh_component", None) or \
                actor.get_component_by_class(unreal.StaticMeshComponent)
            m = _prop(comp, "static_mesh") if comp is not None else None
            return (m, "static") if m is not None else (None, "")
        if isinstance(actor, unreal.SkeletalMeshActor):
            comp = getattr(actor, "skeletal_mesh_component", None) or \
                actor.get_component_by_class(unreal.SkeletalMeshComponent)
            m = None
            for key in ("skeletal_mesh_asset", "skeletal_mesh"):
                try:
                    m = comp.get_editor_property(key)
                    if m is not None:
                        break
                except Exception:
                    continue
            return (m, "skeletal") if m is not None else (None, "")
    except Exception:
        pass
    return None, ""


def is_blueprint_actor(actor):
    try:
        return "_C" == str(actor.get_class().get_name())[-2:] and \
            str(actor.get_class().get_path_name()).startswith("/Game")
    except Exception:
        return False


def staging_dir(root, name):
    d = os.path.join(cache_dir(), "ue_export", f"{name}_{int(time.time())}")
    os.makedirs(d, exist_ok=True)
    return d


# ---------------------------------------------------------------------------
# Export from Unreal (adopting assets, proxies for Blender)
# ---------------------------------------------------------------------------
def export_asset(obj, filename, kind=None):
    kind = kind or asset_class(obj)
    task = unreal.AssetExportTask()
    task.set_editor_property("object", obj)
    task.set_editor_property("filename", filename)
    task.set_editor_property("automated", True)
    task.set_editor_property("prompt", False)
    task.set_editor_property("replace_identical", True)
    exporter = None
    if kind == "StaticMesh":
        exporter = unreal.StaticMeshExporterFBX()
    elif kind == "SkeletalMesh":
        exporter = unreal.SkeletalMeshExporterFBX()
    elif kind == "AnimSequence":
        exporter = unreal.AnimSequenceExporterFBX()
    if exporter is not None:
        task.set_editor_property("exporter", exporter)
        try:
            opt = unreal.FbxExportOption()
            opt.set_editor_property("ascii", False)
            opt.set_editor_property("collision", False)
            opt.set_editor_property("level_of_detail", False)
            task.set_editor_property("options", opt)
        except Exception:
            pass
    os.makedirs(os.path.dirname(filename), exist_ok=True)
    ok = unreal.Exporter.run_asset_export_task(task)
    if not ok or not os.path.isfile(filename):
        raise RuntimeError(f"Unreal could not export {obj.get_path_name()} to {filename}")
    return filename


def material_textures(mesh):
    """Textures used by a mesh's materials (for reference when adopting)."""
    out = []
    try:
        if asset_class(mesh) == "StaticMesh":
            mats = [m.get_editor_property("material_interface") for m in mesh.get_editor_property("static_materials")]
        else:
            mats = [m.get_editor_property("material_interface") for m in mesh.get_editor_property("materials")]
    except Exception:
        mats = []
    for mi in mats:
        if mi is None:
            continue
        try:
            for tex in unreal.MaterialEditingLibrary.get_used_textures(mi):
                if tex and tex not in out:
                    out.append(tex)
        except Exception:
            pass
    return out


def slot_names(mesh):
    try:
        if asset_class(mesh) == "StaticMesh":
            return [str(m.get_editor_property("material_slot_name")) for m in mesh.get_editor_property("static_materials")]
        return [str(m.get_editor_property("material_slot_name")) for m in mesh.get_editor_property("materials")]
    except Exception:
        return []


def guess_category(name, kind):
    n = name.lower()
    if kind == "SkeletalMesh":
        return "Character"
    for key, cat in (("rock", "Rock"), ("cliff", "Rock"), ("tree", "Foliage"), ("bush", "Foliage"),
                     ("grass", "Foliage"), ("plant", "Foliage"), ("wall", "Architecture"), ("floor", "Architecture"),
                     ("door", "Architecture"), ("window", "Architecture"), ("gun", "Weapon"), ("rifle", "Weapon"),
                     ("sword", "Weapon"), ("car", "Vehicle"), ("truck", "Vehicle"), ("decal", "Decal")):
        if key in n:
            return cat
    return "Prop"


def clean_name(ue_name):
    n = re.sub(r"^(SM|SK|S|SKM)_", "", ue_name)
    n = re.sub(r"[^A-Za-z0-9_]", "_", n)
    if not n or not n[0].isalpha():
        n = "Asset_" + n
    return n


def adopt_payload(root, mesh, then, anims=(), env=""):
    """Export a mesh that is not in the pipeline (plus its textures and animations) for Blender to adopt."""
    kind = asset_class(mesh)
    name = str(mesh.get_name())
    d = staging_dir(root, clean_name(name))
    fbx = export_asset(mesh, os.path.join(d, name + ".fbx"), kind)
    tex_files = []
    for tex in material_textures(mesh):
        try:
            tex_files.append(export_asset(tex, os.path.join(d, "textures", str(tex.get_name()) + ".png"), "Texture"))
        except Exception as e:
            warn(f"Texture {tex.get_name()} not exported: {e}")
    anim_items = []
    for a in anims:
        f = export_asset(a, os.path.join(d, "anims", str(a.get_name()) + ".fbx"), "AnimSequence")
        anim_items.append({"fbx": f, "ue_path": pkg(a.get_path_name()), "name": str(a.get_name())})
    skel = ""
    if kind == "SkeletalMesh":
        try:
            skel = pkg(mesh.get_editor_property("skeleton").get_path_name())
        except Exception:
            skel = ""
    return {"op": "adopt", "root": root, "fbx": fbx, "ue_path": pkg(mesh.get_path_name()),
            "kind": "skeletal" if kind == "SkeletalMesh" else "static", "name": clean_name(name),
            "category": guess_category(name, kind), "slots": slot_names(mesh), "textures": tex_files,
            "anims": anim_items, "skeleton": skel, "env": env, "then": then}


# ---------------------------------------------------------------------------
# Menu actions
# ---------------------------------------------------------------------------
def _send(cmd, blend_file=""):
    try:
        how = apps.blender_do(cmd, blend_file)
        log(f"{cmd.get('op')}: {how}")
    except Exception as e:
        message(f"Could not reach Blender: {e}")


def edit_in_blender(mode="mesh"):
    """Content Browser / viewport: open the selected asset's work file in Blender.
    mode: mesh (MDL file), rig (RIG file of a skeletal mesh)."""
    LOG.clear()
    root = project_root()
    if not root:
        return
    actors = selected_actors() if not selected_assets_focus() else []
    objs = selected_assets() if not actors else []
    target = None
    if actors:
        if len(actors) > 1:
            return edit_level_in_blender(select=actors)
        a = actors[0]
        mesh, _kind = actor_mesh(a)
        if mesh is None:
            if is_blueprint_actor(a):
                message("Blueprints are edited in Unreal. To edit a mesh it uses, select that mesh in the Content "
                        "Browser and use Edit in Blender.")
            else:
                return edit_level_in_blender(select=actors)
            return
        target = mesh
    elif objs:
        target = objs[0]
    if target is None:
        message("Select a Static Mesh, Skeletal Mesh or Animation Sequence first.")
        return
    cls = asset_class(target)
    if cls == "Blueprint":
        message("Blueprints are edited in Unreal. To edit a mesh it uses, select that mesh and use Edit in Blender.")
        return
    if cls == "AnimSequence":
        return _edit_anim(root, target)
    if cls not in ("StaticMesh", "SkeletalMesh"):
        message(f"Edit in Blender works on meshes and animations ({cls} selected).")
        return
    asset_dir = asset_dir_for(root, target)
    task = "RIG" if mode == "rig" else "MDL"
    if not asset_dir:
        if not ask(f"{target.get_name()} is not in the GM's Screen library yet.\n\nCopy it into the library "
                   "(exports the mesh and its textures) and open it in Blender?"):
            return
        with unreal.ScopedSlowTask(1, "Exporting for Blender...") as t:
            t.make_dialog(False)
            t.enter_progress_frame(1)
            cmd = adopt_payload(root, target, then=task)
        return _send(cmd)
    _send({"op": "open_asset", "root": root, "asset_dir": asset_dir, "task": task},
          model.existing_work_file(asset_dir, task) or model.existing_work_file(asset_dir, "MDL"))


def show_in_gmscreen():
    """Select the chosen asset (or the selected actor's asset, or this level's environment) in GM's Screen."""
    root = project_root()
    if not root:
        return
    target = None
    actors = selected_actors() if not selected_assets_focus() else []
    if actors:
        mesh, _kind = actor_mesh(actors[0])
        target = mesh
    else:
        objs = selected_assets()
        target = objs[0] if objs else None
    if target is not None and asset_class(target) in ("MaterialInstanceConstant", "Material", "Texture2D"):
        target = mesh_using(target) or target
    d = asset_dir_for(root, target) if target is not None else ""
    if not d:
        level = current_level()
        d = ue_paths.env_for_level(root, level) if level else ""
    if not d:
        message("This isn't part of a GM's Screen project yet (no pipeline asset or environment found).")
        return
    notify(apps.show_in_gmscreen(d))


def selected_assets_focus():
    """True when the Content Browser selection should win over the viewport selection (the menu that was
    clicked sets this before calling)."""
    return _focus.get("assets", False)


_focus = {"assets": False}


def from_content_browser(fn, *a, **k):
    _focus["assets"] = True
    try:
        return fn(*a, **k)
    finally:
        _focus["assets"] = False


def _edit_anim(root, anim):
    try:
        skeleton = anim.get_editor_property("skeleton")
    except Exception:
        skeleton = None
    asset_dir = asset_dir_for(root, anim)
    if not asset_dir and skeleton is not None:
        asset_dir = ue_paths.asset_for_ue_path(root, pkg(skeleton.get_path_name()), tag_of(skeleton, ue_paths.ASSET_TAG))
    anim_name = str(anim.get_name())
    if asset_dir:
        tagged = bool(tag_of(anim, ue_paths.ASSET_TAG)) or anim_name in json.dumps(model.entity_data(asset_dir).get("exports", {}))
        cmd = {"op": "open_asset", "root": root, "asset_dir": asset_dir, "task": "ANIM", "action": anim_name}
        if not tagged:
            f = export_asset(anim, os.path.join(staging_dir(root, anim_name), anim_name + ".fbx"), "AnimSequence")
            cmd["import_anim"] = {"fbx": f, "ue_path": pkg(anim.get_path_name()), "name": anim_name}
        return _send(cmd, model.existing_work_file(asset_dir, "ANIM"))
    # Neither the animation nor its skeleton is in the pipeline: adopt the skeletal mesh with this animation.
    mesh = None
    try:
        mesh = skeleton.get_editor_property("preview_mesh") if skeleton else None
    except Exception:
        mesh = None
    if mesh is None:
        reg = unreal.AssetRegistryHelpers.get_asset_registry()
        for ref in reg.get_referencers(pkg(skeleton.get_path_name()), unreal.AssetRegistryDependencyOptions()) \
                if skeleton else []:
            o = eal.load_asset(str(ref))
            if o is not None and asset_class(o) == "SkeletalMesh":
                mesh = o
                break
    if mesh is None:
        message("Could not find a skeletal mesh for this animation's skeleton.")
        return
    if not ask(f"{mesh.get_name()} and {anim_name} are not in the GM's Screen library yet.\n\nCopy them into the "
               "library and open the animation in Blender?"):
        return
    with unreal.ScopedSlowTask(1, "Exporting for Blender...") as t:
        t.make_dialog(False)
        t.enter_progress_frame(1)
        cmd = adopt_payload(root, mesh, then="ANIM", anims=[anim])
    cmd["action"] = anim_name
    _send(cmd)


def edit_in_substance():
    """Material instance / material / texture / mesh: open the asset's Painter project (Designer for Material
    assets). Creates the Painter project from the mesh when there is none."""
    LOG.clear()
    root = project_root()
    if not root:
        return
    objs = selected_assets()
    if not objs:
        for a in selected_actors():
            m, _k = actor_mesh(a)
            if m is not None:
                objs = [m]
                break
    if not objs:
        message("Select a Material Instance, Material, Texture or mesh first.")
        return
    obj = objs[0]
    asset_dir = asset_dir_for(root, obj)
    mesh = obj if asset_class(obj) in ("StaticMesh", "SkeletalMesh") else None
    if not asset_dir and mesh is None:
        mesh = mesh_using(obj)
        if mesh is not None:
            asset_dir = asset_dir_for(root, mesh)
    if asset_dir:
        data = model.entity_data(asset_dir)
        if data.get("category") == "Material":
            sbs = model.latest_sbs(asset_dir)
            if not sbs:
                message(f"{data.get('name')} has no Designer graph in its Designer folder yet.")
                return
            return _run(lambda: apps.designer_open(sbs))
        if os.path.isfile(model.painter_project(asset_dir)):
            job = apps.write_painter_job(root, asset_dir, "open")
            return _run(lambda: apps.painter_run_job(job))
        # No Painter project yet: Blender exports low/high in the background and starts Painter.
        mdl = model.existing_work_file(asset_dir, "MDL")
        if not mdl:
            message(f"{data.get('name')} has no Blender file to bake from.")
            return
        return _run(lambda: apps.launch_blender({"op": "send_to_painter"}, mdl, background=True) and "Blender is exporting for Painter")
    if mesh is None:
        message(f"{obj.get_name()} is not used by any mesh, so there is nothing to texture.")
        return
    if not ask(f"{mesh.get_name()} is not in the GM's Screen library yet.\n\nCopy it into the library and create "
               "its Substance Painter project?"):
        return
    with unreal.ScopedSlowTask(1, "Exporting for Blender...") as t:
        t.make_dialog(False)
        t.enter_progress_frame(1)
        cmd = adopt_payload(root, mesh, then="painter")
    _send(cmd)


def mesh_using(obj):
    """First static or skeletal mesh that references a material/texture (through material instances)."""
    reg = unreal.AssetRegistryHelpers.get_asset_registry()
    opts = unreal.AssetRegistryDependencyOptions()
    seen, todo = set(), [pkg(obj.get_path_name())]
    while todo and len(seen) < 200:
        p = todo.pop(0)
        if p in seen:
            continue
        seen.add(p)
        for ref in reg.get_referencers(p, opts) or []:
            ref = str(ref)
            o = eal.load_asset(ref)
            c = asset_class(o) if o is not None else ""
            if c in ("StaticMesh", "SkeletalMesh"):
                return o
            if c.startswith("Material"):
                todo.append(ref)
    return None


def _run(fn):
    try:
        res = fn()
        if res:
            log(str(res))
    except Exception as e:
        message(str(e))


# ---------------------------------------------------------------------------
# Levels
# ---------------------------------------------------------------------------
def edit_level_in_blender(select=None):
    """Open the current level's environment file in Blender and sync it (the review list shows in Blender)."""
    LOG.clear()
    root = project_root()
    if not root:
        return
    level = current_level()
    if not level or level.startswith("/Temp"):
        message("Save the level first.")
        return
    env_dir = ue_paths.env_for_level(root, level)
    if not env_dir:
        name = re.sub(r"[^A-Za-z0-9_]", "_", level.rsplit("/", 1)[-1])
        env_dir = model.env_dir_for(root, name)
        want = ue_paths.env_level(root, env_dir)
        if not ask(f"This level is not a GM's Screen environment yet.\n\nCreate environment '{name}', move the "
                   f"level to {want} (everything that uses it keeps working) and open it in Blender?"):
            return
        if not os.path.isdir(env_dir):
            model.create_env(root, name, user=os_user())
        res = content.move({"moves": [[level, want.rsplit("/", 1)[0], want.rsplit("/", 1)[1]]]})
        if res.get("errors"):
            message("Could not move the level: " + "; ".join(res["errors"]))
            return
        unreal.get_editor_subsystem(unreal.LevelEditorSubsystem).load_level(want)
        level = want
    try:
        unreal.EditorLoadingAndSavingUtils.save_current_level()
    except Exception:
        pass
    ids = []
    for a in select or selected_actors():
        iid = ls.id_from_tags(a.tags)
        if iid:
            ids.append(iid)
    cmd = {"op": "level_sync", "root": root, "env_dir": env_dir, "prefer": "ue", "select": ids,
           "level": level, "source": "ue"}
    _send(cmd, ue_paths.env_layout_file(env_dir))


def sync_asset_library():
    LOG.clear()
    root = project_root()
    if not root:
        return
    try:
        res = library_manifest({"root": root, "progress": True})
    except Exception as e:
        message(f"Could not list the content: {e}")
        return
    try:
        apps.launch_blender({"op": "build_library", "root": root}, background=True)
        message(f"Listed {res['count']} assets ({res['exported']} exported for Blender).\n\nBlender is building "
                "the asset library in the background. It appears in Blender's Asset Browser as "
                f"'{project.name(root)}'.")
    except Exception as e:
        message(f"Listed the content, but could not start Blender: {e}")


# ---------------------------------------------------------------------------
# Level state (read) and operations (write)
# ---------------------------------------------------------------------------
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


def level_state(p):
    """State of the current level (it must be the environment's level; it is loaded if not)."""
    root, env_dir = p["root"], p["env_dir"]
    want = p.get("level") or ue_paths.env_level(root, env_dir)
    if current_level() != want:
        if not eal.does_asset_exist(want):
            if not p.get("create"):
                return {"ok": False, "code": "no_level", "level": want, "current": current_level(),
                        "error": f"The level {want} does not exist in Unreal yet."}
            made = ue_level.create_level(want)     # saves unsaved work first (Unreal's dialog)
            if not made.get("ok"):
                return {"ok": False, "code": "create_failed", "level": want, "error": made.get("error", ""),
                        "details": made.get("details", [])}
    if current_level() != want:     # it existed already (or was made but not opened)
        if not ue_level.save_changes_first():
            return {"ok": False, "error": "Cancelled in Unreal (unsaved changes)"}
        if not unreal.get_editor_subsystem(unreal.LevelEditorSubsystem).load_level(want):
            return {"ok": False, "error": f"Unreal could not load {want}"}
    env_name = os.path.basename(env_dir)
    eas = unreal.get_editor_subsystem(unreal.EditorActorSubsystem)
    actors = list(eas.get_all_level_actors())
    ids, items, seen = {}, {}, set()
    for a in actors:
        iid = ensure_id(a)
        if iid in seen:       # duplicated in Unreal (Alt-drag copies tags): give the copy its own id
            tags = [t for t in a.tags if not str(t).startswith(ls.TAG_PREFIX)]
            iid = ls.new_id()
            tags.append(unreal.Name(ls.tag_for(iid)))
            a.set_editor_property("tags", tags)
        seen.add(iid)
        ids[a.get_path_name()] = iid
    for a in actors:
        it = actor_item(root, a, env_name, ids)
        if it:
            items[it["id"]] = it
    meshes = sorted({it["ref"][3:] for it in items.values() if it.get("ref", "").startswith("ue:")} |
                    {pt["ref"][3:] for it in items.values() for pt in (it.get("proxy") or {}).get("parts", [])
                     if pt["ref"].startswith("ue:")})
    return {"ok": True, "level": want, "items": items, "ue_meshes": meshes, "log": list(LOG)}


def _find_actors():
    eas = unreal.get_editor_subsystem(unreal.EditorActorSubsystem)
    out = {}
    for a in eas.get_all_level_actors():
        iid = ls.id_from_tags(a.tags)
        if iid:
            out[iid] = a
    return out


def _load_mesh(root, ref, env_meshes, env_name):
    if ref.startswith("lib:"):
        d = os.path.normpath(os.path.join(root, ref[4:]))
        path = ue_paths.asset_ue_mesh(root, d)
    elif ref.startswith("env:"):
        path = env_mesh_path(root, env_name, ref[4:])
        if ref[4:] in env_meshes:
            import_env_mesh(root, env_name, ref[4:], env_meshes[ref[4:]])
    elif ref.startswith("ue:"):
        path = ref[3:]
    else:
        return None
    if not eal.does_asset_exist(path):
        warn(f"Mesh {path} does not exist in Unreal")
        return None
    return eal.load_asset(path)


def env_mesh_path(root, env_name, mesh_name):
    return f"{ue_paths.env_mesh_dir(root, env_name)}/SM_{env_name}_{mesh_name}"


_imported_env = set()


def import_env_mesh(root, env_name, mesh_name, fbx):
    """Import (or reimport in place) a mesh made in the layout file. fbx: path, or {"fbx", "geom"}."""
    geom = ""
    if isinstance(fbx, dict):
        geom, fbx = fbx.get("geom", ""), fbx["fbx"]
    key = (env_name, mesh_name, fbx, geom)
    if key in _imported_env:
        return
    path = env_mesh_path(root, env_name, mesh_name)
    folder, name = path.rsplit("/", 1)
    t = unreal.AssetImportTask()
    t.set_editor_property("filename", fbx)
    t.set_editor_property("destination_path", folder)
    t.set_editor_property("destination_name", name)
    t.set_editor_property("automated", True)
    t.set_editor_property("replace_existing", True)
    t.set_editor_property("save", True)
    ui = unreal.FbxImportUI()
    ui.set_editor_property("import_materials", False)
    ui.set_editor_property("import_textures", False)
    ui.set_editor_property("import_as_skeletal", False)
    ui.set_editor_property("automated_import_should_detect_type", False)
    ui.set_editor_property("mesh_type_to_import", unreal.FBXImportType.FBXIT_STATIC_MESH)
    d = ui.get_editor_property("static_mesh_import_data")
    d.set_editor_property("combine_meshes", True)
    d.set_editor_property("auto_generate_collision", True)
    t.set_editor_property("options", ui)
    cvar = "Interchange.FeatureFlags.Import.FBX"
    old = None
    try:
        old = unreal.SystemLibrary.get_console_variable_bool_value(cvar)
        if old:
            unreal.SystemLibrary.execute_console_command(None, f"{cvar} 0")
    except Exception:
        old = None
    try:
        unreal.AssetToolsHelpers.get_asset_tools().import_asset_tasks([t])
    finally:
        if old:
            unreal.SystemLibrary.execute_console_command(None, f"{cvar} 1")
    if eal.does_asset_exist(path):
        m = eal.load_asset(path)
        eal.set_metadata_tag(m, "gms.envmesh", mesh_name)
        eal.set_metadata_tag(m, "gms.env", env_name)
        eal.set_metadata_tag(m, ue_paths.IMPORTED_TAG, str(int(time.time())))
        if geom:
            eal.set_metadata_tag(m, "gms.geom", geom)
        assign_layout_materials(root, m)
        eal.save_asset(path)
        log(f"Imported layout mesh {name}")
    _imported_env.add(key)


def assign_layout_materials(root, mesh):
    """Slots named like an existing material instance (MI_<slot> or <slot>) get it."""
    reg = unreal.AssetRegistryHelpers.get_asset_registry()
    try:
        mats = mesh.get_editor_property("static_materials")
    except Exception:
        return
    for i, sm in enumerate(mats):
        slot = str(sm.get_editor_property("material_slot_name"))
        for cand in (f"MI_{slot}", slot):
            hits = [a for a in reg.get_assets_by_class(unreal.TopLevelAssetPath("/Script/Engine",
                                                                                "MaterialInstanceConstant"))
                    if str(a.asset_name) == cand] if hasattr(unreal, "TopLevelAssetPath") else []
            if hits:
                mesh.set_material(i, hits[0].get_asset())
                break


def _spawn(root, item, env_meshes, env_name):
    eas = unreal.get_editor_subsystem(unreal.EditorActorSubsystem)
    t = item.get("type")
    ref = item.get("ref", "")
    loc = unreal.Vector(*item["xf"]["t"])
    actor = None
    if t == "mesh":
        mesh = _load_mesh(root, ref, env_meshes, env_name)
        if mesh is None:
            return None
        actor = eas.spawn_actor_from_object(mesh, loc)
    elif t == "light":
        cls = getattr(unreal, KIND_CLASS.get((item.get("light") or {}).get("kind", "point"), "PointLight"))
        actor = eas.spawn_actor_from_class(cls, loc)
    elif t == "camera":
        actor = eas.spawn_actor_from_class(unreal.CineCameraActor, loc)
    elif t == "empty":
        actor = eas.spawn_actor_from_class(unreal.TargetPoint, loc)
        if actor:
            actor.set_editor_property("tags", list(actor.tags) + [unreal.Name("gms_empty")])
    elif t == "proxy":
        if ref.startswith("bp:"):
            cls = unreal.EditorAssetLibrary.load_blueprint_class(ref[3:])
        else:
            cls = getattr(unreal, ref[4:], None) if ref.startswith("cls:") else None
        if cls is None:
            warn(f"Cannot place {item.get('name')}: {ref} not found")
            return None
        actor = eas.spawn_actor_from_class(cls, loc)
    if actor is None:
        return None
    actor.set_editor_property("tags", [x for x in actor.tags if not str(x).startswith(ls.TAG_PREFIX)]
                              + [unreal.Name(ls.tag_for(item["id"]))])
    return actor


def _modify(root, actor, group, value, env_meshes, env_name, actors):
    if group == "xf":
        write_xf(actor, value)
    elif group == "folder":
        actor.set_folder_path(value or "")
    elif group == "parent":
        if value and value in actors:
            rule = unreal.AttachmentRule.KEEP_WORLD
            actor.attach_to_actor(actors[value], "", rule, rule, rule, False)
        else:
            rule = unreal.DetachmentRule.KEEP_WORLD
            actor.detach_from_actor(rule, rule, rule)
    elif group in ("ref", "geom"):
        ref = value if group == "ref" else None
        if ref is None:
            m, _k = actor_mesh(actor)
            ref = mesh_ref(root, m, env_name) if m is not None else ""
        if isinstance(actor, unreal.StaticMeshActor):
            mesh = _load_mesh(root, ref, env_meshes, env_name)
            comp = getattr(actor, "static_mesh_component", None) or \
                actor.get_component_by_class(unreal.StaticMeshComponent)
            if mesh is not None and comp is not None:
                comp.set_static_mesh(mesh)
    elif group == "props":
        if value.get("name"):
            actor.set_actor_label(value["name"])
        if value.get("light"):
            write_light(actor, value["light"])
        if value.get("camera"):
            write_camera(actor, value["camera"])


def _vec(v):
    return [float(v.x), float(v.y), float(v.z)]


def _mesh_local_box(actor):
    m, _k = actor_mesh(actor)
    if m is None:
        return None
    try:
        b = m.get_bounding_box()
        return {"min": _vec(b.min), "max": _vec(b.max)}
    except Exception:
        return None


def verify_bounds(actors, expect):
    """Compare each actor's world bounds with the box Blender expects (UE cm). Returns the mismatches."""
    out = []
    for iid, ex in (expect or {}).items():
        a = actors.get(iid)
        if a is None:
            continue
        try:
            origin, extent = a.get_actor_bounds(False)
        except Exception:
            continue
        c, e = _vec(origin), _vec(extent)
        ec = [(ex["min"][i] + ex["max"][i]) / 2 for i in range(3)]
        ee = [(ex["max"][i] - ex["min"][i]) / 2 for i in range(3)]
        size = max(max(ee), 1.0)
        tol = max(2.0, 0.02 * size)
        if all(abs(c[i] - ec[i]) <= tol and abs(e[i] - ee[i]) <= tol for i in range(3)):
            continue
        out.append({"id": iid, "name": a.get_actor_label(), "expected_center": ec, "expected_extent": ee,
                    "ue_center": c, "ue_extent": e, "ue_xf": read_xf(a), "mesh_local_box": _mesh_local_box(a),
                    "hint": ls.bounds_hint(ec, ee, c, e)})
    return out


def level_verify(p):
    """Bounds check only (no changes)."""
    return {"ok": True, "mismatch": verify_bounds(_find_actors(), p.get("expect"))}


def level_apply(p):
    """Apply level-sync operations to the current level, then save it."""
    root, env_dir = p["root"], p["env_dir"]
    env_name = os.path.basename(env_dir)
    want = p.get("level") or ue_paths.env_level(root, env_dir)
    if current_level() != want:
        return {"ok": False, "error": f"The open level changed (expected {want})."}
    env_meshes = p.get("env_meshes", {})
    ops = p.get("ops", [])
    actors = _find_actors()
    done, failed = 0, []
    with unreal.ScopedEditorTransaction("GM's Screen: sync from Blender"):
        # Reimport changed layout meshes first (their actors pick the new geometry up).
        for name, fbx in env_meshes.items():
            try:
                import_env_mesh(root, env_name, name, fbx)
            except Exception as e:
                failed.append(f"{name}: {e}")
        for op in [o for o in ops if o["op"] == "add"]:
            try:
                a = _spawn(root, op["item"], env_meshes, env_name)
                if a is None:
                    failed.append(op["item"].get("name", op["id"]))
                    continue
                actors[op["id"]] = a
                it = op["item"]
                write_xf(a, it["xf"])
                _modify(root, a, "props", {"name": it.get("name"), "light": it.get("light"),
                                           "camera": it.get("camera")}, env_meshes, env_name, actors)
                if it.get("folder"):
                    a.set_folder_path(it["folder"])
                done += 1
            except Exception as e:
                failed.append(f"{op['item'].get('name')}: {e}")
        for op in [o for o in ops if o["op"] == "add" and o["item"].get("parent")]:
            if op["id"] in actors:
                _modify(root, actors[op["id"]], "parent", op["item"]["parent"], env_meshes, env_name, actors)
        for op in [o for o in ops if o["op"] == "modify"]:
            a = actors.get(op["id"])
            if a is None:
                failed.append(f"{op['id']}: not in the level")
                continue
            try:
                _modify(root, a, op["group"], op["value"], env_meshes, env_name, actors)
                done += 1
            except Exception as e:
                failed.append(f"{a.get_actor_label()}: {e}")
        eas = unreal.get_editor_subsystem(unreal.EditorActorSubsystem)
        for op in [o for o in ops if o["op"] == "delete"]:
            a = actors.get(op["id"])
            if a is not None:
                eas.destroy_actor(a)
                done += 1
    try:
        unreal.EditorLoadingAndSavingUtils.save_dirty_packages(True, True)
    except Exception as e:
        warn(f"Saving: {e}")
    for f in failed:
        warn("Not applied: " + f)
    log(f"Applied {done} change(s) to {want}")
    mismatch = verify_bounds(_find_actors(), p.get("expect"))
    return {"ok": not failed, "applied": done, "failed": failed, "log": list(LOG), "mismatch": mismatch,
            "error": "; ".join(failed[:5]) if failed else ""}


def export_meshes(p):
    """Export Unreal meshes (not in the pipeline) as FBX for Blender proxies. Skips up-to-date files."""
    out, errors = {}, []
    cache = p["cache_dir"]
    for path in p.get("paths", []):
        f = os.path.join(cache, path.strip("/").replace("/", os.sep) + ".fbx")
        try:
            obj = eal.load_asset(path)
            if obj is None:
                errors.append(f"{path}: not found")
                continue
            if not (os.path.isfile(f) and not p.get("force") and _fresh(obj, f)):
                export_asset(obj, f)
            out[path] = f
        except Exception as e:
            errors.append(f"{path}: {e}")
    return {"ok": True, "files": out, "errors": errors, "log": list(LOG)}


def _package_file(obj):
    try:
        path = pkg(obj.get_path_name())
        if path.startswith("/Game/"):
            content = unreal.Paths.convert_relative_path_to_full(unreal.Paths.project_content_dir())
            return os.path.join(content, path[len("/Game/"):].replace("/", os.sep) + ".uasset")
    except Exception:
        pass
    return ""


def _fresh(obj, exported):
    src = _package_file(obj)
    try:
        return bool(src) and os.path.getmtime(exported) >= os.path.getmtime(src)
    except OSError:
        return False


def assets_exist(p):
    return {"ok": True, "exists": {x: bool(eal.does_asset_exist(x)) for x in p.get("paths", [])}}


def asset_changed_since_import(p):
    """For each mesh path: True if its package was saved in Unreal after the last pipeline import."""
    out = {}
    for path in p.get("paths", []):
        try:
            obj = eal.load_asset(path)
            stamp = float(tag_of(obj, ue_paths.IMPORTED_TAG) or 0)
            src = _package_file(obj)
            out[path] = bool(stamp and src and os.path.getmtime(src) > stamp + 120)
        except Exception:
            out[path] = False
    return {"ok": True, "changed": out}


# ---------------------------------------------------------------------------
# Asset library manifest (Blender's Asset Browser mirrors the Content Browser)
# ---------------------------------------------------------------------------
LIB_CLASSES = ("StaticMesh", "SkeletalMesh", "Blueprint")


def library_manifest(p):
    root = p["root"]
    prefs = project.roundtrip_prefs(root)
    reg = unreal.AssetRegistryHelpers.get_asset_registry()
    paths = ["/Game", "/Engine/BasicShapes"] + (["/Engine"] if prefs.get("library_engine_content") else [])
    data = []
    for base in paths:
        try:
            data += list(reg.get_assets_by_path(base, recursive=True))
        except Exception:
            pass
    lib_dir = os.path.dirname(layout.load(root).library_file(root))
    cache = os.path.join(lib_dir, ".cache")
    items, exported = [], 0
    todo = []
    for ad in data:
        cls = str(ad.asset_class_path.asset_name) if hasattr(ad, "asset_class_path") else str(ad.asset_class)
        if cls not in LIB_CLASSES:
            continue
        path = str(ad.package_name)
        if (path, cls) not in todo:
            todo.append((path, cls))
    task = None
    if p.get("progress"):
        task = unreal.ScopedSlowTask(max(1, len(todo)), "Listing content for Blender's asset library...")
        task.make_dialog(True)
        task.__enter__()
    try:
        for path, cls in todo:
            if task:
                if task.should_cancel():
                    break
                task.enter_progress_frame(1, path)
            obj = eal.load_asset(path)
            if obj is None:
                continue
            entry = {"path": path, "class": cls, "name": path.rsplit("/", 1)[-1],
                     "folder": path.rsplit("/", 1)[0]}
            if cls in ("StaticMesh", "SkeletalMesh"):
                tag = tag_of(obj, ue_paths.ASSET_TAG)
                d = ue_paths.asset_for_ue_path(root, path, tag)
                if d:
                    entry["asset"] = rel(d, root)
                elif tag_of(obj, "gms.envmesh"):
                    entry["env_mesh"] = [tag_of(obj, "gms.env"), tag_of(obj, "gms.envmesh")]
                    continue    # layout meshes belong to their level, not the library
                else:
                    f = os.path.join(cache, path.strip("/").replace("/", os.sep) + ".fbx")
                    if not (os.path.isfile(f) and _fresh(obj, f)):
                        try:
                            export_asset(obj, f, cls)
                            exported += 1
                        except Exception as e:
                            warn(str(e))
                            continue
                    entry["fbx"] = os.path.relpath(f, lib_dir).replace("\\", "/")
            else:   # Blueprint: placeable; Blender shows its static mesh components
                parts = blueprint_parts(obj, root, cache)
                if parts is None:
                    continue
                entry["parts"] = parts
            items.append(entry)
    finally:
        if task:
            task.__exit__(None, None, None)
    manifest = {"version": 1, "project": project.name(root), "time": time.time(), "items": items}
    write_json(os.path.join(lib_dir, "ue_manifest.json"), manifest)
    log(f"Asset library manifest: {len(items)} assets")
    return {"ok": True, "count": len(items), "exported": exported, "log": list(LOG)}


def blueprint_parts(bp, root, cache):
    """Static mesh components of a Blueprint actor class (spawned briefly in the editor world), or None if the
    Blueprint is not an actor."""
    try:
        cls = bp.generated_class()
    except Exception:
        try:
            cls = unreal.EditorAssetLibrary.load_blueprint_class(pkg(bp.get_path_name()))
        except Exception:
            return None
    if cls is None:
        return None
    eas = unreal.get_editor_subsystem(unreal.EditorActorSubsystem)
    try:
        a = eas.spawn_actor_from_class(cls, unreal.Vector(0, 0, -100000), transient=True)
    except TypeError:
        a = eas.spawn_actor_from_class(cls, unreal.Vector(0, 0, -100000))
    except Exception:
        return None
    if a is None:
        return None
    parts = []
    try:
        base = a.get_actor_transform()
        for comp in a.get_components_by_class(unreal.StaticMeshComponent):
            m = comp.get_editor_property("static_mesh")
            if m is None:
                continue
            mp = pkg(m.get_path_name())
            f = os.path.join(cache, mp.strip("/").replace("/", os.sep) + ".fbx")
            d = ue_paths.asset_for_ue_path(root, mp, tag_of(m, ue_paths.ASSET_TAG))
            part = {"mesh": mp}
            if d:
                part["asset"] = rel(d, root)
            else:
                if not (os.path.isfile(f) and _fresh(m, f)):
                    export_asset(m, f, "StaticMesh")
                part["fbx"] = os.path.relpath(f, os.path.dirname(layout.load(root).library_file(root))).replace("\\", "/")
            xf = comp.get_world_transform().make_relative(base)
            loc, q, s = xf.translation, xf.rotation, xf.scale3d
            part["xf"] = {"t": [loc.x, loc.y, loc.z], "q": ls.q_norm([q.x, q.y, q.z, q.w]), "s": [s.x, s.y, s.z]}
            parts.append(part)
    finally:
        eas.destroy_actor(a)
    return parts


def library_build(p):
    return library_manifest(p)


# ---------------------------------------------------------------------------
# Remote entry point
# ---------------------------------------------------------------------------
FUNCS = {"level_state": level_state, "level_apply": level_apply, "level_verify": level_verify, "export_meshes": export_meshes,
         "assets_exist": assets_exist, "asset_changed_since_import": asset_changed_since_import,
         "library_manifest": library_manifest, "ping": lambda p: {"ok": True, "level": current_level(),
                                                                  "uproject": uproject()}}
FUNCS.update(content.FUNCS)


def remote(func, params_json):
    LOG.clear()
    try:
        res = FUNCS[func](json.loads(params_json))
        res.setdefault("ok", True)
        res.setdefault("log", list(LOG))
    except Exception as e:  # reported to the caller
        res = {"ok": False, "error": f"{type(e).__name__}: {e}", "trace": traceback.format_exc(), "log": list(LOG)}
    print(ue.RESULT_TAG + json.dumps(res))
    return res
