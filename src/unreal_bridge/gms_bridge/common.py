"""Shared helpers for the bridge: messages, the open project and level, selections, asset export."""
import os
import re
import time

import unreal

from .gms_core import apps, ue_paths
from .gms_core.util import cache_dir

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
def which_blender():
    """Asked when a Blender is already running and a file is to be opened: "this", "new" or None (cancel)."""
    try:
        r = unreal.EditorDialog.show_message(
            "Blender is already open",
            "Open this in the Blender that is already open?\n\nYes: the open Blender (it asks to save its current "
            "file first)\nNo: a new Blender\nCancel: don't open it",
            unreal.AppMsgType.YES_NO_CANCEL, unreal.AppReturnType.YES)
    except Exception:
        return "this"
    return {unreal.AppReturnType.YES: "this", unreal.AppReturnType.NO: "new"}.get(r)


def _send(cmd, blend_file=""):
    try:
        how = apps.blender_do(cmd, blend_file, choose=which_blender)
        log(f"{cmd.get('op')}: {how}")
    except Exception as e:
        message(f"Could not reach Blender: {e}")



def _run(fn):
    try:
        res = fn()
        if res:
            log(str(res))
    except Exception as e:
        message(str(e))


def browse_to(p):
    """Show a /Game/... folder in the Content Browser (made if missing): Implementation and Show in Unreal."""
    path = p["path"].rstrip("/")
    if not eal.does_directory_exist(path):
        eal.make_directory(path)
    eal.sync_browser_to_objects([path])      # takes folders as well as assets
    return {"ok": True, "path": path}
