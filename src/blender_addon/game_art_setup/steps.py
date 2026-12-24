"""Task files and moving between pipeline steps: open or make a task's work file, Next / Previous step, and
the guides an environment step file links from the steps before it."""
import os

import bpy
from bpy.app.handlers import persistent
from bpy.props import IntProperty, StringProperty

from .common import (COLL_REF, GUIDE_PREFIX, current_entity, step_collection_name, current_task, forget_current, log, project_root, same_file,
                     set_task)
from .gms_core import apps, model, ue_paths
from .gms_core import unreal as gue
from .scene import (clear_startup_objects, ensure_collection, export_collection_name, set_units, set_view_transform,
                    setup_env_scene, setup_rig_scene)



# ---------------------------------------------------------------------------
# Task files: open the task's one work file, or make it
# ---------------------------------------------------------------------------
_pending = {}   # setup to finish once Blender has loaded the new file


def _save_open_file():
    if bpy.data.filepath and bpy.data.is_dirty:
        bpy.ops.wm.save_mainfile()


class GAS_OT_task_file(bpy.types.Operator):
    """Open this task's work file, or make it if it doesn't exist yet (Sculpting: <Asset>_Sculpt.blend; Rigging:
    <Asset>_Rig.blend with a copy of the model's Low mesh; Texturing: <Asset>_Tex.blend linking the model;
    Animation: links the rig from the rig file; an environment
    step: <Env>_<Step>.blend showing the earlier steps as guides). Saves the open file first"""
    bl_idname = "gameart.task_file"
    bl_label = "Open Task File"

    task: StringProperty()
    entity_dir: StringProperty(default="", options={"HIDDEN"}, description="The asset / environment (default: the "
                               "open file's)")

    def execute(self, context):
        entity_dir, data = (self.entity_dir, model.entity_data(self.entity_dir)) if self.entity_dir \
            else current_entity()
        if not entity_dir:
            self.report({"ERROR"}, "Open an asset or environment file first")
            return {"CANCELLED"}
        name = model.entity_name(entity_dir, data)
        target = model.work_file(entity_dir, self.task)
        if not target or not target.endswith(".blend"):
            self.report({"ERROR"}, f"{self.task} has no Blender file")
            return {"CANCELLED"}
        if same_file(target, bpy.data.filepath):
            self.report({"INFO"}, "That file is already open")
            return {"CANCELLED"}
        _save_open_file()
        if os.path.isfile(target):
            bpy.ops.wm.open_mainfile(filepath=target)
            return {"FINISHED"}
        os.makedirs(os.path.dirname(target), exist_ok=True)
        if self.task == "CONCEPT":
            _pending.update(what="CONCEPT", name=name, entity_dir=entity_dir, target=target)
            bpy.ops.wm.read_homefile()
        elif model.entity_kind(entity_dir) == "environment":
            _pending.update(what="ENV", task=self.task, name=name, entity_dir=entity_dir, target=target)
            bpy.ops.wm.read_homefile()
        elif self.task == "TEX":
            data = model.entity_data(entity_dir)
            if model.category(data.get("category", ""))[4] and not model.existing_work_file(entity_dir, "MDL"):
                self.report({"ERROR"}, f"Make {os.path.basename(model.asset_file(entity_dir))} first: the "
                                       "Texturing file links the model")
                return {"CANCELLED"}
            _pending.update(what="TEX", entity_dir=entity_dir, target=target)
            bpy.ops.wm.read_homefile(use_empty=True)
        elif self.task == "SCULPT":
            _pending.update(what="SCULPT", name=name, entity_dir=entity_dir, target=target)
            bpy.ops.wm.read_homefile()
        elif self.task in ("RIG", "ANIM") and not model.is_skeletal(model.entity_data(entity_dir)):
            self.report({"ERROR"}, f"{name} is a static mesh: Rigging and Animation need a skeletal mesh. In GM's "
                                   "Screen, use Change to Skeletal Mesh on the asset first")
            return {"CANCELLED"}
        elif self.task == "RIG":
            mdl = model.existing_work_file(entity_dir, "MDL")
            if not mdl:
                self.report({"ERROR"}, f"Make {os.path.basename(model.asset_file(entity_dir))} first: the rig file "
                                       "starts from its Low mesh")
                return {"CANCELLED"}
            _pending.update(what="RIG", name=name, entity_dir=entity_dir, mdl=mdl, target=target)
            bpy.ops.wm.read_homefile(use_empty=True)
        elif self.task == "ANIM":
            rig = model.existing_work_file(entity_dir, "RIG")
            if not rig:
                self.report({"ERROR"}, f"Make {os.path.basename(model.rig_file(entity_dir))} first: animation "
                                       "links the rig from it")
                return {"CANCELLED"}
            _pending.update(what="ANIM", name=name, entity_dir=entity_dir, rig=rig, target=target)
            bpy.ops.wm.read_homefile(use_empty=True)
        else:
            self.report({"ERROR"}, f"Make {os.path.basename(target)} with New Asset (or Create Blender File in "
                                   "GM's Screen)")
            return {"CANCELLED"}
        return {"FINISHED"}


@persistent
def on_load_post(*_args):
    job = dict(_pending)
    _pending.clear()
    if not job:
        return
    try:
        {"ANIM": _finish_anim, "CONCEPT": _finish_concept, "ENV": _finish_env, "RIG": _finish_rig,
         "SCULPT": _finish_sculpt, "TEX": _finish_tex}[job["what"]](job)
    except Exception as e:  # noqa: BLE001  (the file is open either way)
        log(f"Setting up the new file failed: {e}")
    forget_current()


def _finish_env(job):
    clear_startup_objects(bpy.context.scene)
    setup_env_scene(bpy.context, job["name"], job["task"])
    link_step_guides(job["entity_dir"], job["task"])
    bpy.ops.wm.save_as_mainfile(filepath=job["target"], check_existing=False)
    set_task(job["entity_dir"], job["task"], "wip", job["target"])


def _finish_tex(job):
    from .texturing import finish_tex_file
    finish_tex_file(job)


def _finish_sculpt(job):
    clear_startup_objects(bpy.context.scene)
    scene = bpy.context.scene
    set_units(scene)
    set_view_transform(scene)
    ensure_collection(COLL_REF).hide_render = True
    ensure_collection("Sculpt")
    bpy.ops.wm.save_as_mainfile(filepath=job["target"], check_existing=False)
    set_task(job["entity_dir"], "SCULPT", "wip", job["target"])


def _finish_concept(job):
    """<Name>_Concept.blend: a 3D base to paint concept art over. Metric units, the Ref collection (not rendered),
    an empty Concept collection to block shapes in, saved. Never published."""
    clear_startup_objects(bpy.context.scene)
    scene = bpy.context.scene
    set_units(scene)
    set_view_transform(scene)
    ensure_collection(COLL_REF).hide_render = True
    ensure_collection("Concept")
    bpy.ops.wm.save_as_mainfile(filepath=job["target"], check_existing=False)
    set_task(job["entity_dir"], "CONCEPT", "wip", job["target"])


def link_step_guides(env_dir, task):
    """Bring every earlier step file that exists into this step's file as a read-only, unselectable GUIDE_<Step>
    collection, so a step is built on what came before. The Blockout guide shows as wireframe; later steps show
    solid. They are linked, not copied: Sync Level and Publish skip them, and they update whenever the earlier file
    is saved. Returns the steps linked."""
    order = model.ENV_TASK_IDS
    if task not in order:
        return []
    done = []
    for prev in order[:order.index(task)]:
        f = model.env_file(env_dir, prev)
        if not os.path.isfile(f) or GUIDE_PREFIX + model.ENV_STEP[prev] in bpy.data.collections:
            continue
        if _link_guide(f, prev):
            done.append(prev)
    return done


def _link_guide(path, step):
    """Link the step file's own collection (older files: all its top collections) under GUIDE_<Step>."""
    own = step_collection_name(step)
    with bpy.data.libraries.load(path, link=True, relative=True) as (src, dst):
        names = [c for c in src.collections if not c.startswith(GUIDE_PREFIX) and c != COLL_REF]
        dst.collections = [own] if own in names else names
    linked = [c for c in dst.collections if c is not None]
    if not linked:
        return False
    scene = bpy.context.scene
    guide = bpy.data.collections.new(GUIDE_PREFIX + model.ENV_STEP[step])
    scene.collection.children.link(guide)
    nested = {ch for c in linked for ch in c.children_recursive}
    for c in linked:
        if c not in nested:
            guide.children.link(c)
    guide.hide_select = True
    guide.hide_render = True
    guide.color_tag = "COLOR_08"
    if step == "BLOCKOUT":
        _wireframe(guide)
    return True


def _wireframe(guide):
    """Show a linked guide as wireframe. Linked objects can't be changed, so the guide gets a library override
    (kept in sync with the blockout file on every load) whose objects are set to display as wire."""
    scene, view_layer = bpy.context.scene, bpy.context.view_layer
    for c in list(guide.children):
        if c.library is None:
            continue
        try:
            over = c.override_hierarchy_create(scene, view_layer, do_fully_editable=True)
        except Exception as e:  # noqa: BLE001  (stays a solid guide)
            log(f"Wireframe guide: library override failed ({e}); the blockout shows solid")
            continue
        if over is None:
            continue
        if c is not over and any(ch is c for ch in guide.children):
            guide.children.unlink(c)
        if not any(ch is over for ch in guide.children):
            guide.children.link(over)
        for parent in [scene.collection] + list(bpy.data.collections):
            if parent is not guide and parent.library is None and any(ch is over for ch in parent.children):
                parent.children.unlink(over)
        for ob in over.all_objects:
            ob.display_type = "WIRE"
            ob.hide_render = True


def _finish_rig(job):
    copied = setup_rig_scene(job["name"], job["mdl"])
    from .texturing import apply_tex_materials
    apply_tex_materials(copied, job["entity_dir"])          # the Texturing file's materials (linked)
    ensure_collection(COLL_REF).hide_render = True
    bpy.ops.wm.save_as_mainfile(filepath=job["target"], check_existing=False)
    set_task(job["entity_dir"], "RIG", "wip", job["target"])
    log(f"{os.path.basename(job['target'])}: copied {len(copied)} mesh(es) from the model. Add the armature to the "
        "Rig collection.")


def _finish_anim(job):
    scene = bpy.context.scene
    set_units(scene)
    set_view_transform(scene)
    coll_name = export_collection_name(job["name"], "SKELETAL")
    with bpy.data.libraries.load(job["rig"], link=True, relative=True) as (data_from, data_to):
        data_to.collections = [coll_name] if coll_name in data_from.collections else []
    if data_to.collections and data_to.collections[0]:
        linked = data_to.collections[0]
        scene.collection.children.link(linked)
        try:
            linked.override_hierarchy_create(scene, bpy.context.view_layer, do_fully_editable=True)
            if linked.name in scene.collection.children and linked.library is not None:
                scene.collection.children.unlink(linked)
        except Exception as e:  # noqa: BLE001
            log(f"Library override failed ({e}); the rig is linked without one")
    ensure_collection(COLL_REF).hide_render = True
    bpy.ops.wm.save_as_mainfile(filepath=job["target"], check_existing=False)
    set_task(job["entity_dir"], "ANIM", "wip", job["target"])


# ---------------------------------------------------------------------------
# Next step / Previous step
# ---------------------------------------------------------------------------
def go_to_task(entity_dir, task, report):
    """Open a task the way its app does it: a Blender file (made if needed), Painter, Unreal, or the Ref folder."""
    app = model.TASK_APPS.get(task, "blender")
    label = model.TASK_LABELS.get(task, task)
    if app == "blender":
        return bpy.ops.gameart.task_file(task=task)
    _save_open_file()
    root = project_root()
    if app == "painter":
        if os.path.isfile(model.painter_project(entity_dir)):
            how = apps.painter_run_job(apps.write_painter_job(root, entity_dir, "open"))
            report({"INFO"}, f"{label}: {how}")
            return {"FINISHED"}
        # Painter's texture sets are the Texturing file's materials once it exists, else the model's
        model_file = model.existing_work_file(entity_dir, "TEX") or model.existing_work_file(entity_dir, "MDL")
        if not model_file:
            report({"ERROR"}, "Painting starts from the model file: make it first")
            return {"CANCELLED"}
        if not same_file(model_file, bpy.data.filepath):
            bpy.ops.wm.open_mainfile(filepath=model_file)
        return bpy.ops.gameart.open_in_painter()
    if app == "unreal":
        folder = ue_paths.ue_dir_for(root, entity_dir)
        try:
            if gue.editor_running():
                gue.bridge_call("browse_to", {"path": folder}, root, log=log)
                report({"INFO"}, f"{label}: Unreal shows {folder}")
            else:
                gue.launch_editor(ue_paths.uproject_for_root(root))
                report({"INFO"}, f"{label}: starting Unreal (the asset is in {folder})")
        except Exception as e:  # noqa: BLE001
            report({"ERROR"}, f"Could not reach Unreal: {e}")
            return {"CANCELLED"}
        set_task(entity_dir, task, "wip")
        return {"FINISHED"}
    ref = model.ref_dir(entity_dir)
    os.makedirs(ref, exist_ok=True)
    bpy.ops.wm.path_open(filepath=ref)
    report({"INFO"}, f"{label}: opened {ref}")
    return {"FINISHED"}


class GAS_OT_step(bpy.types.Operator):
    """Move to the next (or previous) pipeline step of this asset or environment: saves this file, then opens or
    makes that step's file. Texturing opens Painter, Implementation opens Unreal, Concept opens the Ref folder.
    Omitted tasks are skipped"""
    bl_idname = "gameart.step"
    bl_label = "Go to Step"

    direction: IntProperty(default=1, options={"HIDDEN"})
    task: StringProperty(default="", options={"HIDDEN"})

    @classmethod
    def description(cls, context, props):
        entity_dir, data = current_entity()
        task = props.task or (model.next_step(entity_dir, current_task(), props.direction, data, ("unreal",)) if entity_dir else "")
        if not task:
            return cls.__doc__
        what = "Next step" if props.direction > 0 else "Previous step"
        return f"{what}: {model.TASK_LABELS.get(task, task)}. Saves this file, then opens or makes that step's file"

    def execute(self, context):
        entity_dir, data = current_entity()
        if not entity_dir:
            self.report({"ERROR"}, "Open an asset or environment file first")
            return {"CANCELLED"}
        task = self.task or model.next_step(entity_dir, current_task(), self.direction, data, ("unreal",))
        if not task:
            self.report({"INFO"}, "This is the " + ("last" if self.direction > 0 else "first") + " step")
            return {"CANCELLED"}
        return go_to_task(entity_dir, task, self.report)


classes = (GAS_OT_task_file, GAS_OT_step)


def register():
    bpy.app.handlers.load_post.append(on_load_post)


def unregister():
    if on_load_post in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.remove(on_load_post)
