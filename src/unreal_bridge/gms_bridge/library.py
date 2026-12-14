"""Asset checks and the Blender asset library manifest (Blender's Asset Browser mirrors the Content Browser)."""
import os
import time

import unreal

from .gms_core import layout, project, ue_paths
from .gms_core import levelsync as ls
from .gms_core.util import rel, write_json
from .common import LOG, eal, export_asset, log, pkg, tag_of, warn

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
