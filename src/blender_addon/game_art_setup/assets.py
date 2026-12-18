"""New Asset, New Environment, linking assets into a layout, refs and status (task files: steps.py)."""
import os
import subprocess

import bpy
from bpy.props import BoolProperty, EnumProperty, FloatProperty, StringProperty

from .common import (COLL_REF, STATUS_ITEMS, current_asset, current_entity, current_task, forget_current, log, project_root, props_dialog, save_last_root, set_task, user_name)
from .gms_core import layout, model, project
from .refcopy import CopyJob, ref_files
from .gms_core.util import detached_kwargs
from .scene import (add_scale_reference, clear_startup_objects, ensure_collection, load_reference_images, setup_env_scene, setup_model_scene)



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
            ref = setup_model_scene(self.asset_name, self.mesh_type,
                                    model.material_name(self.asset_name, model.entity_data(asset_dir)))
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
            box.label(text="Save the open scene as " + model.env_file(env_dir, "BLOCKOUT", name))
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
        setup_env_scene(context, name, "BLOCKOUT")
        blockout = model.env_file(env_dir, "BLOCKOUT", name)
        bpy.ops.wm.save_as_mainfile(filepath=blockout, check_existing=False)
        set_task(env_dir, "BLOCKOUT", "wip", blockout)
        forget_current()
        self.report({"INFO"}, f"Saved {os.path.basename(blockout)}")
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


classes = (GAS_OT_start, GAS_OT_no_project, GAS_OT_project_folder, GAS_OT_begin,
           GAS_OT_new_asset, GAS_OT_confirm_asset, GAS_OT_new_env, GAS_OT_reload_refs, GAS_OT_set_status)


def register():
    register_state()


def unregister():
    unregister_state()
