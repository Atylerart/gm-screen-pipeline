"""Menu actions: Edit in Blender / Substance, Show in GM's Screen, Edit Level in Blender, Sync Asset Library."""
import json
import os
import re

import unreal

from .gms_core import apps, model, project, ue_paths
from .gms_core import levelsync as ls
from .gms_core import ue_level
from . import content
from .gms_core.util import os_user
from .common import (LOG, _run, _send, actor_mesh, adopt_payload, ask, asset_class, asset_dir_for, current_level, eal,
                     export_asset, is_blueprint_actor, message, notify, pkg, project_root, selected_actors,
                     selected_assets, staging_dir, tag_of)
from .library import library_manifest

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
        d = ue_paths.env_for_level(root, level)[0] if level else ""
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





# ---------------------------------------------------------------------------
# Levels
# ---------------------------------------------------------------------------
def edit_level_in_blender(select=None):
    """Open the current step's Blender file (<Env>_<Step>.blend) and sync it with the step's sublevel. The step is
    Unreal's current level when it is a step sublevel, else the latest step that has a Blender file."""
    LOG.clear()
    root = project_root()
    if not root:
        return
    level = current_level()
    if not level or level.startswith("/Temp"):
        message("Save the level first.")
        return
    env_dir, task = ue_paths.env_for_level(root, ue_level.current_sublevel() or level)
    if not env_dir:
        env_dir, task = ue_paths.env_for_level(root, level)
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
    if not task:
        have = [t for t in model.ENV_TASK_IDS if os.path.isfile(model.env_file(env_dir, t))]
        task = have[-1] if have else model.ENV_TASK_IDS[0]
    try:
        unreal.EditorLoadingAndSavingUtils.save_dirty_packages(True, True)
    except Exception:
        pass
    ids = []
    for a in select or selected_actors():
        iid = ls.id_from_tags(a.tags)
        if iid:
            ids.append(iid)
    cmd = {"op": "level_sync", "root": root, "env_dir": env_dir, "task": task, "prefer": "ue", "select": ids,
           "level": ue_paths.env_level(root, env_dir), "source": "ue"}
    _send(cmd, ue_paths.env_layout_file(env_dir, task))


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
