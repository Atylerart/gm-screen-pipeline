bl_info = {
    "name": "Shot Setup",
    "author": "Team6",
    "version": (1, 2, 0),
    "blender": (5, 3, 0),
    "location": "View3D > Sidebar > Pipeline",
    "description": "Creates a shot/effect folder structure, saves the open scene as v001, copies source media, "
                   "imports the tracking",
    "category": "Pipeline",
}

import os
import json
import shutil
import subprocess
import threading

import bpy
from bpy.props import (BoolProperty, CollectionProperty, EnumProperty,
                       StringProperty)

# Shared pipeline rules. This file is a copy of GM's Screen's gmscreen/core/pipeline_core.py:
# shot code, folders, file names, statuses, shot.json / effect.json (the same files GM's Screen tracks).
from . import pipeline_core as pc

# ---------------------------------------------------------------------------
# CONFIG
# ---------------------------------------------------------------------------
# Shots root = root folder of the active Blender project (Blender 5.3+ Projects, bpy.data.project).
# With no active project (e.g. unsaved scene), the last project root used is reused.
# If there is none (or it's gone), you're asked to choose or create a project.
# Stored in a small file in Blender's config folder so a newly launched Blender sees it immediately.
LAST_ROOT_FILE = "shot_setup_last_root.json"
PROJECT_MARKER = ".blender_project"
PROJECT_CONFIG = "project.toml"

# Shot code, folders, tasks and tracking rules come from pipeline_core (shared with GM's Screen):
#   shot code = 3-5 letters + 3-5 digits (deepest match in the path), shot folder = shot code,
#   <Shot>/Source, <Shot>/[EffectName] placeholder, <Effect>/CG/<Task>/Output, Comp/Output, Delivery,
#   newest <SHOT>_<plate>_track_vNN per plate, <SHOT>_<plate>_ref_HD_vNN.mp4 as camera background.
SOURCE_DIR_NAME = pc.SOURCE_DIR
PLACEHOLDER_EFFECT = pc.PLACEHOLDER_EFFECT

# Task buttons: the Blender tasks of an effect, in pipeline order (Comp is done in Nuke).
# (id, label used in file name, folder relative to the effect folder). The .blend is saved in that folder.
TASKS = [(t[0], t[1], t[2]) for t in pc.SHOT_TASKS if t[4] == "blender"]
IMPORTABLE_EXT = pc.TRACK_IMPORT_EXT
TRACKING_COLLECTION = pc.TRACKING_COLLECTION


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
parse_shotcode = pc.parse_shotcode
build_effect_tree = pc.build_effect_tree
build_shot_tree = pc.build_shot_tree


def _last_root_path():
    return os.path.join(bpy.utils.user_resource("CONFIG", create=True), LAST_ROOT_FILE)


def load_last_root():
    try:
        with open(_last_root_path(), "r", encoding="utf-8") as f:
            return json.load(f).get("root", "")
    except (OSError, ValueError):
        return ""


def save_last_root(root):
    try:
        with open(_last_root_path(), "w", encoding="utf-8") as f:
            json.dump({"root": root}, f)
    except OSError:
        pass


def active_project_root():
    """Root of the active Blender project (5.3+), or None."""
    project = getattr(bpy.data, "project", None)
    if project is not None and project.root_path:
        return os.path.normpath(bpy.path.abspath(project.root_path)), project.name
    return None, None


def find_project_root(folder):
    """Walk up from folder to the first one containing .blender_project (same rule Blender uses)."""
    return pc.find_project_root(folder)


def create_project(root, name):
    """Create a Blender project marker in root, in the same format as the existing Shots_Work project."""
    pc.create_blender_project(root, name)


find_track_dirs = pc.find_track_dirs


def find_ref(source_dir, plate):
    return pc.find_ref(source_dir, plate)


def import_file(path):
    ext = os.path.splitext(path)[1].lower()
    if ext == ".abc":
        bpy.ops.wm.alembic_import(filepath=path, set_frame_range=True, as_background_job=False)
    elif ext == ".fbx":
        # anim_offset 0 keeps the file's frame numbers: Blender's default (1) puts the animation one frame late,
        # off the plate. The C++ importer (wm.fbx_import) also keeps 23.976 / 29.97 fps timing exact; the older
        # Python importer stretches it by 1.001, so it is only the fallback.
        try:
            bpy.ops.wm.fbx_import(filepath=path, anim_offset=0.0)
        except AttributeError:
            bpy.ops.import_scene.fbx(filepath=path, anim_offset=0.0)
    elif ext in (".usd", ".usda", ".usdc"):
        bpy.ops.wm.usd_import(filepath=path, set_frame_range=True)
    elif ext == ".obj":
        bpy.ops.wm.obj_import(filepath=path)
    else:
        raise ValueError(f"Unsupported file type: {ext}")


def action_frame_range(objs):
    lo, hi = None, None
    for ob in objs:
        for data in (ob, getattr(ob, "data", None)):
            ad = getattr(data, "animation_data", None) if data else None
            if ad and ad.action:
                a, b = ad.action.frame_range
                lo = a if lo is None else min(lo, a)
                hi = b if hi is None else max(hi, b)
    return (int(round(lo)), int(round(hi))) if lo is not None else None


def track_items(self, context):
    wm = context.window_manager
    items = [(t.path, t.name, t.path) for t in wm.shotsetup_track_files]
    items.append(("SKIP", "Skip (don't import)", ""))
    return items


def task_items(self, context):
    return [(t[0], t[1], "") for t in TASKS]


def plan_paths(wm):
    """Return (effect_dir, blend_path) for the choices stored on the window manager."""
    _, task_label, task_rel = task_by_id(wm.shotsetup_task)
    effect = wm.shotsetup_effect
    effect_dir = os.path.join(wm.shotsetup_shot_dir, effect)
    blend_path = os.path.join(effect_dir, *task_rel.split("/"),
                              f"{wm.shotsetup_shotcode}_{effect}_{task_label}_v001.blend")
    return effect_dir, blend_path


def task_by_id(task_id):
    for t in TASKS:
        if t[0] == task_id:
            return t
    return None


# ---------------------------------------------------------------------------
# Shared state between the dialogs
# ---------------------------------------------------------------------------
class SHOTSETUP_SourceItem(bpy.types.PropertyGroup):
    name: StringProperty()
    is_dir: BoolProperty()
    selected: BoolProperty(default=False)


class SHOTSETUP_TrackFile(bpy.types.PropertyGroup):
    name: StringProperty()
    path: StringProperty()
    plate: StringProperty()


def register_state():
    wm = bpy.types.WindowManager
    wm.shotsetup_source = StringProperty()
    wm.shotsetup_shotcode = StringProperty()
    wm.shotsetup_shot_dir = StringProperty()
    wm.shotsetup_root = StringProperty()
    wm.shotsetup_root_how = StringProperty()
    wm.shotsetup_root_chosen = StringProperty()
    wm.shotsetup_effect = StringProperty()
    wm.shotsetup_task = StringProperty()
    wm.shotsetup_items = CollectionProperty(type=SHOTSETUP_SourceItem)
    wm.shotsetup_track_files = CollectionProperty(type=SHOTSETUP_TrackFile)


def unregister_state():
    wm = bpy.types.WindowManager
    for name in ("shotsetup_source", "shotsetup_shotcode", "shotsetup_shot_dir", "shotsetup_root", "shotsetup_root_how", "shotsetup_root_chosen",
                 "shotsetup_effect", "shotsetup_task", "shotsetup_items", "shotsetup_track_files"):
        if hasattr(wm, name):
            delattr(wm, name)


# ---------------------------------------------------------------------------
# Step 1: popup with a "Select Source" button
# ---------------------------------------------------------------------------
def props_dialog(context, op, width, title, confirm_text):
    """invoke_props_dialog with custom title/button (Blender 4.1+), plain dialog on older versions."""
    wm = context.window_manager
    try:
        return wm.invoke_props_dialog(op, width=width, title=title, confirm_text=confirm_text)
    except TypeError:
        return wm.invoke_props_dialog(op, width=width)


def launch_new_blender():
    """Start a separate Blender process with the startup scene; the current one stays open."""
    kwargs = {}
    if os.name == "nt":
        kwargs["creationflags"] = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    subprocess.Popen([bpy.app.binary_path], close_fds=True, **kwargs)


class SHOTSETUP_OT_new_shot(bpy.types.Operator):
    """Start shot setup (warns if a saved scene is already open)"""
    bl_idname = "shotsetup.new_shot"
    bl_label = "Scene Already Exists"

    mode: EnumProperty(
        name="Mode",
        items=[
            ("FRESH", "Open Fresh Blender", "Launch a second Blender with the startup scene; this one stays open"),
            ("CONTINUE", "Continue With Current Scene", "Reuse this scene's setup for the new shot"),
        ],
        default="FRESH",
    )

    def invoke(self, context, event):
        if not bpy.data.filepath:
            bpy.ops.shotsetup.begin("INVOKE_DEFAULT")
            return {"FINISHED"}
        return props_dialog(context, self, 460, "Scene Already Exists", "OK")

    def draw(self, context):
        col = self.layout.column()
        col.label(text="Scene already exists:", icon="ERROR")
        col.label(text=os.path.basename(bpy.data.filepath))
        col.label(text="Open Fresh Blender starts a new window; click New Shot there.", icon="INFO")
        col.separator()
        col.prop(self, "mode", expand=True)
        col.label(text="Cancel = do nothing.")

    def execute(self, context):
        if self.mode == "CONTINUE":
            bpy.ops.shotsetup.begin("INVOKE_DEFAULT")
        else:
            try:
                launch_new_blender()
            except OSError as e:
                self.report({"ERROR"}, f"Could not launch Blender: {e}")
                return {"CANCELLED"}
            self.report({"INFO"}, "Launched a new Blender. Click New Shot / Effect there.")
        return {"FINISHED"}


class SHOTSETUP_OT_no_project(bpy.types.Operator):
    """No active Blender project: choose an existing one or create a new one"""
    bl_idname = "shotsetup.no_project"
    bl_label = "No Blender Project"

    mode: EnumProperty(
        name="Mode",
        items=[
            ("CHOOSE", "Choose Existing Project", "Pick a folder inside an existing Blender project"),
            ("CREATE", "Create New Project", "Pick a folder to become a new Blender project root"),
        ],
        default="CHOOSE",
    )

    def invoke(self, context, event):
        return props_dialog(context, self, 420, "No Blender Project", "Select Folder")

    def draw(self, context):
        col = self.layout.column()
        col.label(text="This scene isn't inside a Blender project.", icon="ERROR")
        col.separator()
        col.prop(self, "mode", expand=True)

    def execute(self, context):
        bpy.ops.shotsetup.project_folder("INVOKE_DEFAULT", mode=self.mode)
        return {"FINISHED"}


class SHOTSETUP_OT_project_folder(bpy.types.Operator):
    """Pick the project folder"""
    bl_idname = "shotsetup.project_folder"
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
        existing = find_project_root(folder)
        if self.mode == "CHOOSE":
            if not existing:
                self.report({"ERROR"}, f"No Blender project found at or above: {folder}")
                return {"CANCELLED"}
            root = existing
        else:
            if existing:
                self.report({"ERROR"}, f"Already inside a Blender project: {existing}")
                return {"CANCELLED"}
            try:
                create_project(folder, os.path.basename(folder))
            except OSError as e:
                self.report({"ERROR"}, f"Could not create project: {e}")
                return {"CANCELLED"}
            root = folder
            self.report({"INFO"}, f"Created Blender project in {root}")
        context.window_manager.shotsetup_root_chosen = root
        bpy.ops.shotsetup.begin("INVOKE_DEFAULT")
        return {"FINISHED"}


class SHOTSETUP_OT_begin(bpy.types.Operator):
    """Start shot setup"""
    bl_idname = "shotsetup.begin"
    bl_label = "Shot Setup"

    def invoke(self, context, event):
        wm = context.window_manager
        root, name = active_project_root()
        if root:
            how = f"Blender project '{name}'"
        elif wm.shotsetup_root_chosen:
            root, how = wm.shotsetup_root_chosen, "chosen project (no active project)"
            wm.shotsetup_root_chosen = ""
        else:
            last = load_last_root()
            if last and os.path.isdir(os.path.join(last, PROJECT_MARKER)):
                root, how = last, "last project used (no active project)"
            else:
                bpy.ops.shotsetup.no_project("INVOKE_DEFAULT")
                return {"CANCELLED"}
        if not os.path.isdir(root):
            self.report({"ERROR"}, f"Project root not reachable: {root}")
            return {"CANCELLED"}
        wm.shotsetup_root = root
        wm.shotsetup_root_how = how
        save_last_root(root)
        # The confirm button is the "Select Source" button, so the popup closes when it's clicked.
        return props_dialog(context, self, 420, "Shot Setup", "Select Source")

    def draw(self, context):
        wm = context.window_manager
        col = self.layout.column()
        col.label(text=f"Shots go to: {wm.shotsetup_root}")
        col.label(text=f"({wm.shotsetup_root_how})")
        col.separator()
        col.label(text="Select the source folder for this shot.", icon="FILE_FOLDER")

    def execute(self, context):
        bpy.ops.shotsetup.start("INVOKE_DEFAULT")
        return {"FINISHED"}


# ---------------------------------------------------------------------------
# Step 2: pick source folder
# ---------------------------------------------------------------------------
class SHOTSETUP_OT_start(bpy.types.Operator):
    """Pick the source folder and start shot setup"""
    bl_idname = "shotsetup.start"
    bl_label = "Use as Source Folder"

    directory: StringProperty(subtype="DIR_PATH")
    filter_folder: BoolProperty(default=True, options={"HIDDEN"})

    def invoke(self, context, event):
        context.window_manager.fileselect_add(self)
        return {"RUNNING_MODAL"}

    def execute(self, context):
        src = os.path.normpath(self.directory)
        if not os.path.isdir(src):
            self.report({"ERROR"}, f"Not a folder: {src}")
            return {"CANCELLED"}

        shot = parse_shotcode(src)
        if not shot:
            self.report({"ERROR"}, f"No shot code (e.g. SHOT0001) found in path: {src}")
            return {"CANCELLED"}

        wm = context.window_manager
        wm.shotsetup_source = src
        wm.shotsetup_shotcode = shot
        wm.shotsetup_shot_dir = os.path.join(wm.shotsetup_root, shot)
        bpy.ops.shotsetup.effect("INVOKE_DEFAULT")
        return {"FINISHED"}


# ---------------------------------------------------------------------------
# Step 3-4: effect name + task (validation only)
# ---------------------------------------------------------------------------
class SHOTSETUP_OT_effect(bpy.types.Operator):
    """Choose effect name and task (nothing is written yet)"""
    bl_idname = "shotsetup.effect"
    bl_label = "Shot Setup: Effect"

    effect_name: StringProperty(name="Effect Name", description="Name of the effect in this shot (e.g. Fire, Smoke)")
    task: EnumProperty(name="Task", items=task_items, description="Which task's file to create first")

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self, width=420)

    def draw(self, context):
        wm = context.window_manager
        col = self.layout.column()
        col.label(text=f"Shot: {wm.shotsetup_shotcode}")
        col.label(text=f"Source: {wm.shotsetup_source}")
        exists = os.path.isdir(wm.shotsetup_shot_dir)
        col.label(text="Shot folder exists, will be reused" if exists else "New shot folder will be created",
                  icon="INFO")
        col.separator()
        col.prop(self, "effect_name")
        col.label(text="Task:")
        col.row().prop(self, "task", expand=True)

    def execute(self, context):
        wm = context.window_manager
        shot_dir = wm.shotsetup_shot_dir
        effect = self.effect_name.strip()

        err = pc.validate_effect_name(effect)
        if err:
            self.report({"ERROR"}, err)
            return {"CANCELLED"}
        if not os.path.isdir(wm.shotsetup_root):
            self.report({"ERROR"}, f"Project root not reachable: {wm.shotsetup_root}")
            return {"CANCELLED"}

        effect_dir = os.path.join(shot_dir, effect)
        if os.path.exists(effect_dir):
            self.report({"ERROR"}, f"Effect already exists: {effect_dir}")
            return {"CANCELLED"}

        # Nothing is written here. Store choices and list source items for the final step.
        wm.shotsetup_effect = effect
        wm.shotsetup_task = self.task
        wm.shotsetup_items.clear()
        src = wm.shotsetup_source
        for name in sorted(os.listdir(src), key=str.lower):
            item = wm.shotsetup_items.add()
            item.name = name
            item.is_dir = os.path.isdir(os.path.join(src, name))

        bpy.ops.shotsetup.copy_source("INVOKE_DEFAULT")
        return {"FINISHED"}


# ---------------------------------------------------------------------------
# Step 5: choose source items, review, confirm -> everything is written here
# ---------------------------------------------------------------------------
class SHOTSETUP_OT_copy_source(bpy.types.Operator):
    """Review and confirm: create folders, save .blend, copy checked source items"""
    bl_idname = "shotsetup.copy_source"
    bl_label = "Shot Setup: Review and Confirm"

    overwrite: BoolProperty(name="Overwrite existing?", default=False,
                            description="Replace files that are already there with the source's copies")

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self, width=600)

    def draw(self, context):
        wm = context.window_manager
        shot_dir = wm.shotsetup_shot_dir
        effect_dir, blend_path = plan_paths(wm)
        col = self.layout.column()

        col.label(text="Source items to copy:")
        box = col.box()
        if not wm.shotsetup_items:
            box.label(text="Source folder is empty")
        for item in wm.shotsetup_items:
            box.prop(item, "selected", text=item.name,
                     icon="FILE_FOLDER" if item.is_dir else "FILE")
        col.prop(self, "overwrite")

        col.separator()
        col.label(text="On OK:")
        box = col.box()
        if os.path.isdir(shot_dir):
            box.label(text=f"Reuse shot folder: {shot_dir}")
        else:
            box.label(text=f"Create shot folder: {shot_dir}")
        box.label(text=f"Create effect folder: {effect_dir}")
        box.label(text=f"Save open scene as: {blend_path}")
        n = sum(1 for i in wm.shotsetup_items if i.selected)
        mode = "overwrite" if self.overwrite else "skip"
        box.label(text=f"Copy {n} item(s) to {os.path.join(shot_dir, SOURCE_DIR_NAME)} ({mode} existing)")
        col.label(text="Cancel = nothing is created or saved.", icon="INFO")

    def execute(self, context):
        wm = context.window_manager
        shot_dir = wm.shotsetup_shot_dir
        effect_dir, blend_path = plan_paths(wm)

        # Re-check in case something changed while the dialogs were open.
        if os.path.exists(effect_dir):
            self.report({"ERROR"}, f"Effect already exists: {effect_dir}")
            return {"CANCELLED"}

        try:
            # Shot folder (new or reused) + effect folder + shot.json / effect.json (GM's Screen reads them).
            pc.create_shot_effect(wm.shotsetup_root, wm.shotsetup_shotcode, wm.shotsetup_effect, pc.os_user(),
                                  shot_fields={"source": wm.shotsetup_source})
            os.makedirs(os.path.dirname(blend_path), exist_ok=True)
        except (OSError, ValueError) as e:
            self.report({"ERROR"}, f"Folder creation failed: {e}")
            return {"CANCELLED"}

        # Save the open scene first; Blender stays on the new file.
        bpy.ops.wm.save_as_mainfile(filepath=blend_path, check_existing=False)
        try:
            pc.set_shot_task(effect_dir, wm.shotsetup_task, status="wip", file_path=blend_path)
        except OSError as e:
            self.report({"WARNING"}, f"Saved, but could not update effect.json: {e}")

        # Build the copy list; the copy itself runs in a background thread.
        src_root = wm.shotsetup_source
        dst_root = os.path.join(shot_dir, SOURCE_DIR_NAME)
        os.makedirs(dst_root, exist_ok=True)
        pairs, skipped = [], []
        for item in wm.shotsetup_items:
            if not item.selected:
                continue
            src = os.path.join(src_root, item.name)
            dst = os.path.join(dst_root, item.name)
            if os.path.normcase(os.path.abspath(src)) == os.path.normcase(os.path.abspath(dst)):
                skipped.append(item.name)
                continue
            if os.path.exists(dst) and not self.overwrite:
                skipped.append(item.name)
                continue
            pairs.append((src, dst))

        global _copy_job
        _copy_job = CopyJob(pairs, skipped, os.path.basename(blend_path), dst_root)
        _copy_job.start()
        bpy.ops.shotsetup.copy_progress("INVOKE_DEFAULT")
        return {"FINISHED"}


def offer_tracking(context, dst_root):
    """Offer tracking import if the shot's Source has a track folder with importable files."""
    wm = context.window_manager
    wm.shotsetup_track_files.clear()
    for plate, full in pc.track_files(dst_root):
        t = wm.shotsetup_track_files.add()
        t.name = f"{os.path.basename(os.path.dirname(full))} / {os.path.basename(full)}"
        t.path = full
        t.plate = plate
    if len(wm.shotsetup_track_files):
        bpy.ops.shotsetup.import_tracking("INVOKE_DEFAULT")


# ---------------------------------------------------------------------------
# Background copy
# ---------------------------------------------------------------------------
CHUNK = 8 * 1024 * 1024
_copy_job = None


class CopyCancelled(Exception):
    pass


class CopyJob:
    """Copies (src, dst) pairs in a thread. Folders merge into existing ones, replacing same-name files."""

    def __init__(self, pairs, skipped, blend_name, dst_root):
        self.pairs = pairs
        self.skipped = list(skipped)
        self.blend_name = blend_name
        self.dst_root = dst_root
        self.copied, self.failed = [], []
        self.total_bytes = 0
        self.done_bytes = 0
        self.total_files = 0
        self.done_files = 0
        self.scanning = True
        self.cancel = False
        self.finished = False
        self.thread = threading.Thread(target=self._run, daemon=True)

    def start(self):
        self.thread.start()

    def _plan(self):
        files = []  # (src_file, dst_file, top_item_name)
        for src, dst in self.pairs:
            name = os.path.basename(src)
            if os.path.isdir(src):
                for root, _dirs, fnames in os.walk(src):
                    rel = os.path.relpath(root, src)
                    droot = dst if rel == "." else os.path.join(dst, rel)
                    os.makedirs(droot, exist_ok=True)
                    for f in fnames:
                        files.append((os.path.join(root, f), os.path.join(droot, f), name))
                os.makedirs(dst, exist_ok=True)
            else:
                files.append((src, dst, name))
            if self.cancel:
                raise CopyCancelled()
        return files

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
            files = self._plan()
            self.total_files = len(files)
            self.total_bytes = sum(os.path.getsize(f[0]) for f in files)
            self.scanning = False
            item_failed = set()
            for src, dst, name in files:
                try:
                    self._copy_file(src, dst)
                except CopyCancelled:
                    raise
                except OSError as e:
                    item_failed.add(name)
                    self.failed.append(f"{os.path.basename(src)} ({e})")
                self.done_files += 1
            self.copied = [os.path.basename(s) for s, _ in self.pairs
                           if os.path.basename(s) not in item_failed]
        except CopyCancelled:
            self.cancel = True
        except OSError as e:
            self.failed.append(str(e))
        finally:
            self.scanning = False
            self.finished = True

    def status(self):
        if self.scanning:
            return "Shot Setup: scanning source files...  (Esc to cancel)"
        gb = 1024 ** 3
        pct = (100 * self.done_bytes / self.total_bytes) if self.total_bytes else 100
        return (f"Shot Setup: copying {self.done_files}/{self.total_files} files, "
                f"{self.done_bytes / gb:.2f}/{self.total_bytes / gb:.2f} GB ({pct:.0f}%)  (Esc to cancel)")


class SHOTSETUP_OT_copy_progress(bpy.types.Operator):
    """Watch the background copy; Esc cancels it"""
    bl_idname = "shotsetup.copy_progress"
    bl_label = "Shot Setup: Copying"

    _timer = None

    def invoke(self, context, event):
        wm = context.window_manager
        self._timer = wm.event_timer_add(0.25, window=context.window)
        wm.modal_handler_add(self)
        wm.progress_begin(0, 100)
        return {"RUNNING_MODAL"}

    def _cleanup(self, context):
        wm = context.window_manager
        wm.event_timer_remove(self._timer)
        wm.progress_end()
        if context.workspace:
            context.workspace.status_text_set(None)

    def modal(self, context, event):
        job = _copy_job
        if event.type == "ESC" and event.value == "PRESS" and not job.finished:
            job.cancel = True
        if event.type != "TIMER":
            return {"PASS_THROUGH"}

        if not job.finished:
            if context.workspace:
                context.workspace.status_text_set(job.status())
            if job.total_bytes:
                context.window_manager.progress_update(int(100 * job.done_bytes / job.total_bytes))
            return {"PASS_THROUGH"}

        self._cleanup(context)
        if job.cancel:
            self.report({"WARNING"}, f"Saved {job.blend_name}. Copy cancelled after {job.done_files} file(s); "
                                     "the partly copied item is left in Source. Tracking import skipped.")
            return {"CANCELLED"}

        msg = f"Saved {job.blend_name}. Copied {len(job.copied)}, skipped {len(job.skipped)}"
        if job.failed:
            self.report({"ERROR"}, msg + f", failed {len(job.failed)}: " + "; ".join(job.failed[:5]))
        else:
            self.report({"INFO"}, msg)
        offer_tracking(context, job.dst_root)
        return {"FINISHED"}


# ---------------------------------------------------------------------------
# Step 6: optional tracking import
# ---------------------------------------------------------------------------
class SHOTSETUP_OT_import_tracking(bpy.types.Operator):
    """Import a tracking file, set it up as the scene camera, and save"""
    bl_idname = "shotsetup.import_tracking"
    bl_label = "Shot Setup: Import Tracking"

    choice: EnumProperty(name="File", items=track_items, description="The camera tracking file to import")

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self, width=600)

    def draw(self, context):
        col = self.layout.column()
        col.label(text="Tracking found. Select a file to import, or Skip:")
        col.prop(self, "choice", expand=True)

    def execute(self, context):
        if self.choice == "SKIP":
            self.report({"INFO"}, "Tracking import skipped")
            return {"FINISHED"}

        wm = context.window_manager
        path = self.choice
        plate = next((t.plate for t in wm.shotsetup_track_files if t.path == path), "")
        try:
            notes = import_tracking_file(context, path, os.path.join(wm.shotsetup_shot_dir, SOURCE_DIR_NAME), plate)
        except Exception as e:
            self.report({"ERROR"}, f"Import failed: {e}")
            return {"CANCELLED"}
        bpy.ops.wm.save_mainfile()
        msg = f"Imported {os.path.basename(path)}, saved"
        if notes:
            msg += " (" + "; ".join(notes) + ")"
        self.report({"INFO"}, msg)
        return {"FINISHED"}


def set_scene_fps(scene, fps):
    """Scene frame rate from the plate's (23.976 -> 24 / 1.001). Returns True if it changed."""
    if not fps or fps <= 0:
        return False
    if abs(fps - round(fps)) < 0.01:
        rate, base = int(round(fps)), 1.0
    else:
        rate, base = int(round(fps * 1.001)), 1.001
    r = scene.render
    if r.fps == rate and abs(r.fps_base - base) < 1e-6:
        return False
    r.fps, r.fps_base = rate, base
    return True


def import_tracking_file(context, path, source_dir="", plate=""):
    """Import a tracking file into the "Tracking" collection, make its camera the scene camera, set the frame
    range, the scene frame rate (from the ref movie) and the ref movie as camera background.
    Used by the import dialog and by GM's Screen's background Blender. Returns notes (empty = all done).
    Raises on an import error."""
    scene = context.scene
    view_layer = context.view_layer
    notes = []

    # Ref movie first: its frame rate must be the scene's before the camera animation comes in.
    ref = find_ref(source_dir, plate) if source_dir and os.path.isdir(source_dir) else None
    clip = bpy.data.movieclips.load(ref, check_existing=True) if ref else None
    if clip is not None and set_scene_fps(scene, getattr(clip, "fps", 0)):
        notes.append(f"scene frame rate set to {clip.fps:g} fps (ref movie)")

    # Import into a "Tracking" collection.
    coll = bpy.data.collections.get(TRACKING_COLLECTION)
    if coll is None:
        coll = bpy.data.collections.new(TRACKING_COLLECTION)
    if coll.name not in scene.collection.children:
        scene.collection.children.link(coll)
    layer_coll = next((lc for lc in view_layer.layer_collection.children if lc.collection == coll), None)
    if layer_coll:
        view_layer.active_layer_collection = layer_coll

    before = set(bpy.data.objects)
    import_file(path)
    new_objs = [ob for ob in bpy.data.objects if ob not in before]
    # Importers can set the scene rate from the file (FBX does). The plate's rate wins; keys stay on their frames.
    if clip is not None and set_scene_fps(scene, getattr(clip, "fps", 0)):
        note = f"scene frame rate set to {clip.fps:g} fps (ref movie)"
        if note not in notes:
            notes.append(note)

    for ob in new_objs:
        if coll not in ob.users_collection:
            for c in list(ob.users_collection):
                c.objects.unlink(ob)
            coll.objects.link(ob)

    cams = [ob for ob in new_objs if ob.type == "CAMERA"]
    cam = cams[0] if cams else None
    if cam:
        scene.camera = cam
    else:
        notes.append("no camera in file")

    # Frame range: .abc/.usd importers set it themselves; for others use the animation range.
    if not path.lower().endswith((".abc", ".usd", ".usda", ".usdc")):
        rng = action_frame_range(new_objs)
        if rng:
            scene.frame_start, scene.frame_end = rng
        else:
            notes.append("no animation found for frame range")

    # Camera background: ref_HD movie from <Shot>\Source.
    if cam:
        if clip is not None:
            clip.frame_start = scene.frame_start
            cam.data.show_background_images = True
            bg = cam.data.background_images.new()
            bg.source = "MOVIE_CLIP"
            bg.clip = clip
            bg.alpha = 1.0
        else:
            notes.append("no ref_HD file found")
    return notes


# ---------------------------------------------------------------------------
# UI
# ---------------------------------------------------------------------------
_mode_cache = {}


def _project_mode():
    """"game" / "vfx" of the open file's project (GM's Screen project.json), None if unknown. Cached."""
    import time
    path = bpy.data.filepath
    root = pc.find_project_root(os.path.dirname(path)) if path else active_project_root()[0]
    if not root:
        return None
    hit = _mode_cache.get(root)
    if hit and time.monotonic() - hit[0] < 10.0:
        return hit[1]
    mode = pc.project_mode(root)
    _mode_cache[root] = (time.monotonic(), mode)
    return mode


class SHOTSETUP_PT_panel(bpy.types.Panel):
    bl_label = "Shot Setup"
    bl_idname = "SHOTSETUP_PT_panel"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Pipeline"

    @classmethod
    def poll(cls, context):
        return _project_mode() != pc.MODE_GAME          # game projects use the Game Art panel

    def draw(self, context):
        self.layout.operator("shotsetup.new_shot", text="New Shot / Effect", icon="FILE_NEW")


classes = (
    SHOTSETUP_SourceItem,
    SHOTSETUP_TrackFile,
    SHOTSETUP_OT_new_shot,
    SHOTSETUP_OT_no_project,
    SHOTSETUP_OT_project_folder,
    SHOTSETUP_OT_begin,
    SHOTSETUP_OT_start,
    SHOTSETUP_OT_effect,
    SHOTSETUP_OT_copy_source,
    SHOTSETUP_OT_copy_progress,
    SHOTSETUP_OT_import_tracking,
    SHOTSETUP_PT_panel,
)


def register():
    for c in classes:
        bpy.utils.register_class(c)
    register_state()


def unregister():
    unregister_state()
    for c in reversed(classes):
        bpy.utils.unregister_class(c)


if __name__ == "__main__":
    register()
