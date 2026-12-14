"""New Asset, New Environment, task files (open or create), linking assets into a layout, refs and status."""
import os
import shutil
import subprocess
import threading

import bpy
from bpy.app.handlers import persistent
from bpy.props import BoolProperty, EnumProperty, FloatProperty, StringProperty

from .common import (COLL_BLOCKOUT, COLL_LOW, COLL_REF, STATUS_ITEMS, current_asset, current_env, current_entity, current_task,
                     forget_current, load_last_root, log, project_root, props_dialog, same_file, save_last_root,
                     set_task, user_name)
from .gms_core import layout, model, project
from .gms_core.util import detached_kwargs, rel
from .scene import (add_scale_reference, clear_startup_objects, ensure_collection,
                    export_collection_name, load_reference_images, set_units,
                    set_view_transform, setup_env_scene, setup_model_scene, setup_rig_scene,
                    append_model_meshes, find_export_collection)

CHUNK = 4 * 1024 * 1024
REF_EXT = model.IMAGE_EXT + (".pur",)


# ---------------------------------------------------------------------------
# Copying reference images in the background (Esc cancels)
# ---------------------------------------------------------------------------
class CopyCancelled(Exception):
    pass


class CopyJob:
    """Copies (src, dst) file pairs in a thread."""

    def __init__(self, pairs, on_done):
        self.pairs = pairs
        self.on_done = on_done
        self.failed = []
        self.total_bytes = sum(os.path.getsize(s) for s, _ in pairs)
        self.done_bytes = 0
        self.done_files = 0
        self.cancel = False
        self.finished = False
        self.thread = threading.Thread(target=self._run, daemon=True)

    def start(self):
        self.thread.start()

    def _copy_file(self, src, dst):
        part = dst + ".partial"
        try:
            with open(src, "rb") as fi, open(part, "wb") as fo:
                while True:
                    if self.cancel:
                        raise CopyCancelled()
                    buf = fi.read(CHUNK)
                    if not buf:
                        break
                    fo.write(buf)
                    self.done_bytes += len(buf)
            shutil.copystat(src, part)
            os.replace(part, dst)
        finally:
            if os.path.exists(part):
                try:
                    os.remove(part)
                except OSError:
                    pass

    def _run(self):
        try:
            for src, dst in self.pairs:
                try:
                    self._copy_file(src, dst)
                except CopyCancelled:
                    raise
                except OSError as e:
                    self.failed.append(f"{os.path.basename(src)} ({e})")
                self.done_files += 1
        except CopyCancelled:
            self.cancel = True
        finally:
            self.finished = True

    def status(self):
        mb = 1024 ** 2
        return (f"Game Art Setup: copying refs {self.done_files}/{len(self.pairs)} "
                f"({self.done_bytes / mb:.0f}/{self.total_bytes / mb:.0f} MB)  (Esc to cancel)")


_copy_job = None


class GAS_OT_copy_progress(bpy.types.Operator):
    """Shows the reference copy in the status bar. Esc cancels it"""
    bl_idname = "gameart.copy_progress"
    bl_label = "Copying References"

    _timer = None

    def invoke(self, context, event):
        wm = context.window_manager
        self._timer = wm.event_timer_add(0.25, window=context.window)
        wm.modal_handler_add(self)
        return {"RUNNING_MODAL"}

    def modal(self, context, event):
        job = _copy_job
        if event.type == "ESC" and event.value == "PRESS" and not job.finished:
            job.cancel = True
        if event.type != "TIMER":
            return {"PASS_THROUGH"}
        if not job.finished:
            if context.workspace:
                context.workspace.status_text_set(job.status())
            return {"PASS_THROUGH"}
        context.window_manager.event_timer_remove(self._timer)
        if context.workspace:
            context.workspace.status_text_set(None)
        if job.failed:
            self.report({"WARNING"}, "Some references failed to copy: " + "; ".join(job.failed[:5]))
        job.on_done(context, job)
        return {"FINISHED"}


def ref_files(folder):
    if not folder or not os.path.isdir(folder):
        return []
    return sorted(f for f in os.listdir(folder)
                  if os.path.isfile(os.path.join(folder, f)) and f.lower().endswith(REF_EXT))


# ---------------------------------------------------------------------------
# State kept on the window manager between the dialogs
# ---------------------------------------------------------------------------
def register_state():
    wm = bpy.types.WindowManager
    wm.gas_root = StringProperty()
    wm.gas_root_how = StringProperty()
    wm.gas_root_chosen = StringProperty()
    wm.gas_next = StringProperty()  # "ASSET" | "ENV": what to start once the project is known


def unregister_state():
    for name in ("gas_root", "gas_root_how", "gas_root_chosen", "gas_next"):
        if hasattr(bpy.types.WindowManager, name):
            delattr(bpy.types.WindowManager, name)


def resolve_root(wm):
    """(root, how) for a new asset / environment."""
    if wm.gas_root_chosen and layout.is_project_root(wm.gas_root_chosen):
        return wm.gas_root_chosen, "chosen"
    if bpy.data.filepath:
        root = project.find_root(bpy.data.filepath)
        if root:
            return root, "project of the open file"
    root = project_root()
    if root:
        return root, "Blender project" if project.find_root(root) == root else "last used"
    return "", ""


def launch_new_blender():
    subprocess.Popen([bpy.app.binary_path], **detached_kwargs())


# ---------------------------------------------------------------------------
# Entry: find the project, then the asset or environment dialog
# ---------------------------------------------------------------------------
class GAS_OT_start(bpy.types.Operator):
    """Start a new asset or environment. When a saved file is open, choose a fresh Blender or this scene"""
    bl_idname = "gameart.start"
    bl_label = "Scene Already Open"

    what: StringProperty(options={"HIDDEN"})
    mode: EnumProperty(name="Mode", default="FRESH", items=[
        ("FRESH", "Open a fresh Blender", "Start a second Blender with the startup scene; this one stays open"),
        ("CONTINUE", "Use this scene", "Build the new file from the scene that is open now"),
    ])

    def invoke(self, context, event):
        context.window_manager.gas_next = self.what
        if not bpy.data.filepath:
            bpy.ops.gameart.begin("INVOKE_DEFAULT")
            return {"FINISHED"}
        return props_dialog(context, self, 460, "Scene Already Open", "OK")

    def draw(self, context):
        col = self.layout.column()
        col.label(text=f"{os.path.basename(bpy.data.filepath)} is open.", icon="INFO")
        col.label(text="A fresh Blender starts in a new window: click the button again there.")
        col.separator()
        col.prop(self, "mode", expand=True)

    def execute(self, context):
        if self.mode == "CONTINUE":
            bpy.ops.gameart.begin("INVOKE_DEFAULT")
            return {"FINISHED"}
        try:
            launch_new_blender()
        except OSError as e:
            self.report({"ERROR"}, f"Could not start Blender: {e}")
            return {"CANCELLED"}
        self.report({"INFO"}, "Started a new Blender. Click the button again there.")
        return {"FINISHED"}


class GAS_OT_no_project(bpy.types.Operator):
    """No project found: choose an existing project folder or make a new one"""
    bl_idname = "gameart.no_project"
    bl_label = "No Project"

    mode: EnumProperty(name="Mode", default="CHOOSE", items=[
        ("CHOOSE", "Choose an existing project", "Pick a folder inside an existing GM's Screen project"),
        ("CREATE", "Create a new project", "Pick an empty folder to become a new project"),
    ])

    def invoke(self, context, event):
        return props_dialog(context, self, 420, "No Project", "Select Folder")

    def draw(self, context):
        col = self.layout.column()
        col.label(text="This scene isn't inside a project.", icon="ERROR")
        col.separator()
        col.prop(self, "mode", expand=True)

    def execute(self, context):
        bpy.ops.gameart.project_folder("INVOKE_DEFAULT", mode=self.mode)
        return {"FINISHED"}


class GAS_OT_project_folder(bpy.types.Operator):
    """Pick the project folder"""
    bl_idname = "gameart.project_folder"
    bl_label = "Use as Project Folder"

    directory: StringProperty(subtype="DIR_PATH")
    filter_folder: BoolProperty(default=True, options={"HIDDEN"})
    mode: StringProperty(options={"HIDDEN"})

    def invoke(self, context, event):
        context.window_manager.fileselect_add(self)
        return {"RUNNING_MODAL"}

    def execute(self, context):
        folder = os.path.normpath(self.directory)
        if not os.path.isdir(folder):
            self.report({"ERROR"}, f"Not a folder: {folder}")
            return {"CANCELLED"}
        existing = project.find_root(folder)
        if self.mode == "CHOOSE":
            if not existing:
                self.report({"ERROR"}, f"No project found at or above {folder}")
                return {"CANCELLED"}
            root = existing
        else:
            if existing:
                self.report({"ERROR"}, f"Already inside the project {existing}")
                return {"CANCELLED"}
            try:
                project.create(folder, os.path.basename(folder))
            except OSError as e:
                self.report({"ERROR"}, f"Could not create the project: {e}")
                return {"CANCELLED"}
            root = folder
            self.report({"INFO"}, f"Created a project in {root}")
        context.window_manager.gas_root_chosen = root
        bpy.ops.gameart.begin("INVOKE_DEFAULT")
        return {"FINISHED"}


class GAS_OT_begin(bpy.types.Operator):
    """Find the project, then open the New Asset or New Environment dialog"""
    bl_idname = "gameart.begin"
    bl_label = "Game Art Setup"

    def invoke(self, context, event):
        wm = context.window_manager
        root, how = resolve_root(wm)
        if not root:
            bpy.ops.gameart.no_project("INVOKE_DEFAULT")
            return {"CANCELLED"}
        if not os.path.isdir(root):
            self.report({"ERROR"}, f"Project folder not reachable: {root}")
            return {"CANCELLED"}
        wm.gas_root, wm.gas_root_how = root, how
        save_last_root(root)
        if wm.gas_next == "ENV":
            bpy.ops.gameart.new_env("INVOKE_DEFAULT")
        else:
            bpy.ops.gameart.new_asset("INVOKE_DEFAULT")
        return {"FINISHED"}


# ---------------------------------------------------------------------------
# New Asset
# ---------------------------------------------------------------------------
def category_items(self, context):
    return [(c[0], c[1], "") for c in model.CATEGORIES]


def env_items(self, context):
    root = context.window_manager.gas_root
    envs = [os.path.basename(d) for d in model.iter_envs(root)] if root else []
    return [(e, e, "") for e in envs] or [("", "(no environments yet)", "")]


TEXTURE_SIZE_ITEMS = [(str(s), f"{s} px", "") for s in model.TEXTURE_SIZES]


class GAS_OT_new_asset(bpy.types.Operator):
    """Create a game asset: its folders, asset.json and (for meshes) its <Asset>.blend from the open scene"""
    bl_idname = "gameart.new_asset"
    bl_label = "New Asset"

    dest: EnumProperty(name="Where", default="SHARED", items=[
        ("SHARED", "Shared asset", "Reusable asset under Props / Characters / Materials, usable in any environment"),
        ("ENV", "Only in one environment", "Asset that belongs to one environment: Environments/<Env>/<Asset>"),
    ])
    env: EnumProperty(name="Environment", items=env_items, description="The environment this asset belongs to")
    category: EnumProperty(name="Category", items=category_items, default=3,
                           update=lambda s, c: setattr(s, "mesh_type", model.category(s.category)[2]))
    asset_name: StringProperty(name="Asset Name", description="Letters, digits and _, starting with a letter. "
                                                              "Example: Crate_Wood_A")
    mesh_type: EnumProperty(name="Mesh", items=[
        ("STATIC", "Static", "No bones: props, weapons, buildings (SM_ in Unreal)"),
        ("SKELETAL", "Skeletal", "Has bones: characters, creatures (SK_ in Unreal). Adds Rigging and Animation")])
    texture_size: EnumProperty(name="Texture Size", items=TEXTURE_SIZE_ITEMS, default="2048",
                               description="Resolution Painter starts with (aim for 512 px per metre)")
    approx_height: FloatProperty(name="Approx. Height (m)", default=1.0, min=0.01, soft_max=50,
                                 description="Scales the front / side / top reference images")
    ref_source: StringProperty(name="Reference Images", subtype="DIR_PATH",
                               description="Optional folder whose images are copied into Ref and shown on planes")
    clear_startup: BoolProperty(name="Remove startup Cube, Light, Camera", default=True,
                                description="Start without Blender's default cube, light and camera")

    def invoke(self, context, event):
        return props_dialog(context, self, 520, "New Asset", "Next")

    def draw(self, context):
        wm = context.window_manager
        col = self.layout.column()
        col.label(text=f"Project: {wm.gas_root}  ({wm.gas_root_how})")
        col.separator()
        col.row().prop(self, "dest", expand=True)
        if self.dest == "ENV":
            col.prop(self, "env")
        col.prop(self, "category")
        col.prop(self, "asset_name")
        cat = model.category(self.category)
        if cat[4]:
            col.row().prop(self, "mesh_type", expand=True)
            col.prop(self, "approx_height")
        if "TEX" in cat[3]:
            col.prop(self, "texture_size")
        col.prop(self, "ref_source")
        if cat[4] and not bpy.data.filepath:
            col.prop(self, "clear_startup")

    def execute(self, context):
        wm = context.window_manager
        name = self.asset_name.strip()
        err = model.validate_name(name)
        if err:
            self.report({"ERROR"}, err)
            return {"CANCELLED"}
        env = self.env if self.dest == "ENV" else ""
        if self.dest == "ENV" and not env:
            self.report({"ERROR"}, "No environment chosen (make one with New Environment first)")
            return {"CANCELLED"}
        asset_dir = model.asset_dir_for(wm.gas_root, name, self.category, env)
        if os.path.exists(asset_dir):
            self.report({"ERROR"}, f"The asset already exists: {asset_dir}")
            return {"CANCELLED"}
        src = bpy.path.abspath(self.ref_source) if self.ref_source else ""
        if src and not os.path.isdir(src):
            self.report({"ERROR"}, f"Reference folder not found: {src}")
            return {"CANCELLED"}
        bpy.ops.gameart.confirm_asset(
            "INVOKE_DEFAULT", asset_dir=asset_dir, asset_name=name, category=self.category,
            mesh_type=self.mesh_type if model.category(self.category)[4] else "STATIC", env=env,
            texture_size=self.texture_size, approx_height=self.approx_height, ref_source=src,
            clear_startup=self.clear_startup)
        return {"FINISHED"}


class GAS_OT_confirm_asset(bpy.types.Operator):
    """Check what will be made. Nothing is written until you press Create"""
    bl_idname = "gameart.confirm_asset"
    bl_label = "New Asset: Review"

    asset_dir: StringProperty(options={"HIDDEN"})
    asset_name: StringProperty(options={"HIDDEN"})
    category: StringProperty(options={"HIDDEN"})
    mesh_type: StringProperty(options={"HIDDEN"})
    env: StringProperty(options={"HIDDEN"})
    texture_size: StringProperty(options={"HIDDEN"})
    approx_height: FloatProperty(options={"HIDDEN"})
    ref_source: StringProperty(options={"HIDDEN"})
    clear_startup: BoolProperty(options={"HIDDEN"})

    def invoke(self, context, event):
        return props_dialog(context, self, 640, "New Asset: Review", "Create")

    def draw(self, context):
        cat = model.category(self.category)
        root = context.window_manager.gas_root
        col = self.layout.column()
        col.label(text="Create will:")
        box = col.box()
        box.label(text=f"Make the folder {self.asset_dir}")
        box.label(text="with " + ", ".join(model.asset_folders(root, self.category, self.mesh_type)))
        box.label(text=f"Write {model.ASSET_JSON} ({cat[1]}, {self.mesh_type.lower()})")
        if cat[4]:
            box.label(text="Save the open scene as " + model.asset_file(self.asset_dir, self.asset_name))
            box.label(text=f"Unreal name: {model.engine_asset_name(self.asset_name, self.mesh_type)}")
        refs = ref_files(self.ref_source)
        if refs:
            box.label(text=f"Copy {len(refs)} reference file(s) into Ref and show them on image planes")
        col.label(text="Cancel = nothing is made or saved.", icon="INFO")

    def execute(self, context):
        root = context.window_manager.gas_root
        cat = model.category(self.category)
        try:
            asset_dir = model.create_asset(root, self.asset_name, self.category, self.mesh_type, self.env,
                                           int(self.texture_size), user_name(root))
        except FileExistsError:
            self.report({"ERROR"}, f"The asset already exists: {self.asset_dir}")
            return {"CANCELLED"}
        except (OSError, ValueError) as e:
            self.report({"ERROR"}, f"Could not create the asset: {e}")
            return {"CANCELLED"}
        blend = ""
        if cat[4]:
            if self.clear_startup and not bpy.data.filepath:
                clear_startup_objects(context.scene)
            ref = setup_model_scene(self.asset_name, self.mesh_type)
            context.scene["gas_ref_height"] = self.approx_height
            scale_ref = add_scale_reference(ref)
            blend = model.asset_file(asset_dir, self.asset_name)
            bpy.ops.wm.save_as_mainfile(filepath=blend, check_existing=False)
            set_task(asset_dir, "MDL", "wip", blend)
            self.report({"INFO"}, f"Saved {os.path.basename(blend)} (scale reference: {scale_ref})")
        else:
            self.report({"INFO"}, f"Created the {cat[1]} asset {self.asset_name}")
        forget_current()
        refs = ref_files(self.ref_source)
        if refs:
            dst = model.ref_dir(asset_dir)
            os.makedirs(dst, exist_ok=True)
            pairs = [(os.path.join(self.ref_source, f), os.path.join(dst, f)) for f in refs]
            height = self.approx_height

            def on_done(ctx, job):
                if blend and not job.cancel:
                    o, g = load_reference_images(bpy.data.collections[COLL_REF], dst, height)
                    bpy.ops.wm.save_mainfile()
                    log(f"References loaded: {o} ortho, {g} grid")

            global _copy_job
            _copy_job = CopyJob(pairs, on_done)
            _copy_job.start()
            bpy.ops.gameart.copy_progress("INVOKE_DEFAULT")
        return {"FINISHED"}


# ---------------------------------------------------------------------------
# New Environment
# ---------------------------------------------------------------------------
class GAS_OT_new_env(bpy.types.Operator):
    """Create an environment: folders, environment.json with its tasks, and the Blockout file from the open scene"""
    bl_idname = "gameart.new_env"
    bl_label = "New Environment"

    env_name: StringProperty(name="Environment Name", description="Letters, digits and _. Example: DesertOutpost")
    clear_startup: BoolProperty(name="Remove startup Cube, Light, Camera", default=True,
                                description="Start without Blender's default cube, light and camera")

    def invoke(self, context, event):
        return props_dialog(context, self, 520, "New Environment", "Create")

    def draw(self, context):
        wm = context.window_manager
        col = self.layout.column()
        col.label(text=f"Project: {wm.gas_root}  ({wm.gas_root_how})")
        col.prop(self, "env_name")
        name = self.env_name.strip()
        if name and not model.validate_name(name):
            env_dir = model.env_dir_for(wm.gas_root, name)
            box = col.box()
            box.label(text=f"Make: {env_dir}")
            box.label(text="Save the open scene as " + model.env_file(env_dir, name))
            box.label(text="Tasks: " + ", ".join(t[1] for t in model.ENV_TASKS))
        if not bpy.data.filepath:
            col.prop(self, "clear_startup")

    def execute(self, context):
        root = context.window_manager.gas_root
        name = self.env_name.strip()
        try:
            env_dir = model.create_env(root, name, user_name(root))
        except FileExistsError:
            self.report({"ERROR"}, f"The environment {name} already exists")
            return {"CANCELLED"}
        except (OSError, ValueError) as e:
            self.report({"ERROR"}, f"Could not create the environment: {e}")
            return {"CANCELLED"}
        if self.clear_startup and not bpy.data.filepath:
            clear_startup_objects(context.scene)
        setup_env_scene(context, name)
        blockout = model.env_file(env_dir, name)
        bpy.ops.wm.save_as_mainfile(filepath=blockout, check_existing=False)
        set_task(env_dir, "BLOCKOUT", "wip", blockout)
        forget_current()
        self.report({"INFO"}, f"Saved {os.path.basename(blockout)}")
        return {"FINISHED"}


# ---------------------------------------------------------------------------
# Task files: open the task's one work file, or make it
# ---------------------------------------------------------------------------
_pending = {}   # setup to finish once Blender has loaded the new file


def _save_open_file():
    if bpy.data.filepath and bpy.data.is_dirty:
        bpy.ops.wm.save_mainfile()


class GAS_OT_task_file(bpy.types.Operator):
    """Open this task's work file, or make it if it doesn't exist yet (Rigging: <Asset>_Rig.blend with a copy of the
    model's Low mesh; Animation: links the rig from the rig file; an environment's Blockout and Layout share
    <Env>.blend). Saves the open file first"""
    bl_idname = "gameart.task_file"
    bl_label = "Open Task File"

    task: StringProperty()

    def execute(self, context):
        entity_dir, data = current_entity()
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
        if model.entity_kind(entity_dir) == "environment":
            _pending.update(what="ENV", task=self.task, name=name, entity_dir=entity_dir, target=target)
            bpy.ops.wm.read_homefile()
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
        {"ANIM": _finish_anim, "ENV": _finish_env, "RIG": _finish_rig}[job["what"]](job)
    except Exception as e:  # noqa: BLE001  (the file is open either way)
        log(f"Setting up the new file failed: {e}")
    forget_current()


def _finish_env(job):
    clear_startup_objects(bpy.context.scene)
    setup_env_scene(bpy.context, job["name"])
    bpy.ops.wm.save_as_mainfile(filepath=job["target"], check_existing=False)
    set_task(job["entity_dir"], job["task"], "wip", job["target"])


def _finish_rig(job):
    copied = setup_rig_scene(job["name"], job["mdl"])
    ensure_collection(COLL_REF).hide_render = True
    bpy.ops.wm.save_as_mainfile(filepath=job["target"], check_existing=False)
    set_task(job["entity_dir"], "RIG", "wip", job["target"])
    log(f"{os.path.basename(job['target'])}: copied {len(copied)} mesh(es) from the model. Add the armature to the "
        "Rig collection.")


class GAS_OT_update_rig_mesh(bpy.types.Operator):
    """Bring the model's current Low mesh into this rig file: each new mesh gets the skin weights, armature and
    parent of the old mesh with the same name (closest surface), then the old mesh is removed. Saves first"""
    bl_idname = "gameart.update_rig_mesh"
    bl_label = "Update Mesh from Model"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return bool(bpy.data.filepath) and model.file_tasks(bpy.data.filepath)[1] == ["RIG"]

    def execute(self, context):
        asset_dir = model.find_entity_dir(bpy.data.filepath)
        mdl = model.existing_work_file(asset_dir, "MDL")
        exp = find_export_collection()
        low = exp and next((c for c in exp.children_recursive if c.name.split(".")[0] == COLL_LOW), None)
        if not mdl or low is None:
            self.report({"ERROR"}, "Needs the model file and this file's Low collection")
            return {"CANCELLED"}
        _save_open_file()
        old = {o.name: o for o in low.objects if o.type == "MESH"}
        new = append_model_meshes(mdl, low)
        done, added = 0, 0
        for o in new:
            base = o.name.rsplit(".", 1)[0] if o.name not in old and "." in o.name else o.name
            src = old.get(base)
            if src is None:
                added += 1
                continue
            transfer_skin(src, o)
            bpy.data.objects.remove(src)
            o.name = base
            done += 1
        msg = f"Updated {done} mesh(es) from the model" + (f"; {added} new mesh(es) need skinning" if added else "")
        gone = [n for n in old if n not in {o.name for o in new}]
        if gone:
            msg += f"; kept {len(gone)} mesh(es) the model no longer has: {', '.join(gone[:4])}"
        self.report({"INFO"}, msg)
        return {"FINISHED"}


def transfer_skin(src, dst):
    """Give dst the skin weights (nearest surface), armature modifier and parent of src."""
    dst.parent = src.parent
    dst.matrix_parent_inverse = src.matrix_parent_inverse.copy()
    for g in src.vertex_groups:
        if g.name not in dst.vertex_groups:
            dst.vertex_groups.new(name=g.name)
    dt = dst.modifiers.new("GMS_Weights", "DATA_TRANSFER")
    dt.object = src
    dt.use_vert_data = True
    dt.data_types_verts = {"VGROUP_WEIGHTS"}
    dt.vert_mapping = "POLYINTERP_NEAREST"
    dt.layers_vgroup_select_src = "ALL"
    dt.layers_vgroup_select_dst = "NAME"
    with bpy.context.temp_override(object=dst, active_object=dst):
        bpy.ops.object.modifier_apply(modifier=dt.name)
    for m in src.modifiers:
        if m.type == "ARMATURE":
            am = dst.modifiers.new(m.name, "ARMATURE")
            am.object = m.object
            am.use_vertex_groups = True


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
# Link Asset (layouts)
# ---------------------------------------------------------------------------
def library_asset_items(self, context):
    root = project_root() or load_last_root()
    if not root:
        return [("", "(no project)", "")]
    env_dir, _ = current_env()
    items = []
    for d in model.iter_assets(root):
        data = model.entity_data(d)
        if not model.category(data.get("category", ""))[4]:
            continue
        if data.get("environment") and (not env_dir or data["environment"] != os.path.basename(env_dir)):
            continue
        label = f"{data.get('category', '?')} / {data.get('name', os.path.basename(d))}"
        items.append((d, label, d))
    return sorted(items, key=lambda i: i[1].lower()) or [("", "(no mesh assets found)", "")]


def placed_collection(src, name, mesh_type):
    """(collection name, is_placeholder) to link from an asset's Blender file: its EXPORT_ collection, or the
    Blockout collection while Low is still empty (the same rule Publish uses for Unreal's placeholder)."""
    exp = export_collection_name(name, mesh_type.upper())
    with bpy.data.libraries.load(src, link=False) as (data_from, _data_to):
        colls = list(data_from.collections)
    if exp not in colls:
        exp = next((c for c in colls if c.startswith("EXPORT_")), None)
    if COLL_BLOCKOUT in colls and asset_low_empty(src):
        return COLL_BLOCKOUT, True
    return exp, False


def asset_low_empty(src):
    """True when the asset file's Low collection has no mesh (read from the file's own asset.json record)."""
    d = model.find_asset_dir(src)
    pub = (model.entity_data(d).get("publish") or {}).get("mesh") or {} if d else {}
    if pub:
        return bool(pub.get("placeholder"))
    return not os.path.isfile(src) or _low_count(src) == 0


def _low_count(src):
    try:
        with bpy.data.libraries.load(src, link=False) as (data_from, data_to):
            data_to.collections = [COLL_LOW] if COLL_LOW in data_from.collections else []
        coll = data_to.collections[0] if data_to.collections else None
        n = len([o for o in coll.all_objects if o.type == "MESH"]) if coll else 0
        if coll:
            bpy.data.collections.remove(coll)
        return n
    except Exception:  # noqa: BLE001
        return 1


class GAS_OT_link_asset(bpy.types.Operator):
    """Place an asset at the 3D cursor, linked from its Blender file (its blockout while the finished mesh isn't
    there yet). Linked = it updates when the asset file changes"""
    bl_idname = "gameart.link_asset"
    bl_label = "Link Asset"
    bl_property = "asset"

    asset: EnumProperty(name="Asset", items=library_asset_items)

    def invoke(self, context, event):
        context.window_manager.invoke_search_popup(self)
        return {"RUNNING_MODAL"}

    def execute(self, context):
        if not self.asset:
            return {"CANCELLED"}
        data = model.entity_data(self.asset)
        name = data.get("name", os.path.basename(self.asset))
        src = model.existing_work_file(self.asset, "MDL")
        if not src:
            self.report({"ERROR"}, f"{name} has no Blender file yet")
            return {"CANCELLED"}
        coll_name, placeholder = placed_collection(src, name, data.get("mesh_type", "static"))
        with bpy.data.libraries.load(src, link=True, relative=True) as (data_from, data_to):
            data_to.collections = [coll_name] if coll_name in data_from.collections else []
        if not data_to.collections or data_to.collections[0] is None:
            self.report({"ERROR"}, f"No EXPORT_ or Blockout collection in {os.path.basename(src)}")
            return {"CANCELLED"}
        inst = bpy.data.objects.new(name, None)
        inst.instance_type = "COLLECTION"
        inst.instance_collection = data_to.collections[0]
        inst.location = context.scene.cursor.location
        inst["gms_asset"] = rel(self.asset, project_root()) if project_root() else ""
        target = bpy.data.collections.get("Unique_Instances" if data.get("environment") else "Library_Instances")
        (target or context.scene.collection).objects.link(inst)
        self.report({"INFO"}, f"Linked {name} from {os.path.basename(src)}"
                    + (" (its blockout: the finished mesh isn't there yet)" if placeholder else ""))
        return {"FINISHED"}


# ---------------------------------------------------------------------------
# Refs and status
# ---------------------------------------------------------------------------
class GAS_OT_reload_refs(bpy.types.Operator):
    """Put new images from the asset's Ref folder on image planes (existing planes are kept)"""
    bl_idname = "gameart.reload_refs"
    bl_label = "Reload References"

    def execute(self, context):
        asset_dir, _ = current_asset()
        if not asset_dir:
            self.report({"ERROR"}, "Open an asset file first")
            return {"CANCELLED"}
        ref = ensure_collection(COLL_REF)
        ref.hide_render = True
        o, g = load_reference_images(ref, model.ref_dir(asset_dir), float(context.scene.get("gas_ref_height", 1.0)))
        self.report({"INFO"}, f"References added: {o} ortho, {g} grid")
        return {"FINISHED"}


class GAS_OT_set_status(bpy.types.Operator):
    """Set this task's status (shown in GM's Screen and the Dev Tracker)"""
    bl_idname = "gameart.set_status"
    bl_label = "Set Status"

    task: StringProperty()
    status: EnumProperty(items=STATUS_ITEMS)

    def execute(self, context):
        entity_dir, _ = current_entity()
        if not entity_dir:
            return {"CANCELLED"}
        set_task(entity_dir, self.task or current_task(), self.status)
        return {"FINISHED"}


classes = (GAS_OT_copy_progress, GAS_OT_start, GAS_OT_no_project, GAS_OT_project_folder, GAS_OT_begin,
           GAS_OT_new_asset, GAS_OT_confirm_asset, GAS_OT_new_env, GAS_OT_task_file, GAS_OT_update_rig_mesh,
           GAS_OT_link_asset, GAS_OT_reload_refs, GAS_OT_set_status)


def register():
    register_state()
    bpy.app.handlers.load_post.append(on_load_post)


def unregister():
    if on_load_post in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.remove(on_load_post)
    unregister_state()
