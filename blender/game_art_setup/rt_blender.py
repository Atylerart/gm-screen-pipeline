"""Round trip with Unreal Engine 5 and Substance Painter (Game Art Setup 1.3).

- A localhost command port (roundtrip.CommandServer): Unreal's "Edit in Blender" / "Edit Level in Blender" and
  GM's Screen send commands here (open an asset's task file, adopt an Unreal asset into the library, sync a level).
- Push to UE5: export and reimport in place in the open Unreal Editor (optionally on every save).
- Sync Level with UE5: three-way merge between this environment file and its Unreal level, with a review list.
- Blender asset library: <project>/.pipeline/BlenderAssetLibrary.blend mirrors the Unreal Content Browser (meshes, Blueprints).

Shared, app-neutral rules live in roundtrip.py and levelsync.py (copies of GM's Screen's files).
"""
import hashlib
import json
import math
import os
import re
import shutil
import sys
import tempfile
import threading
import time
import traceback
import uuid

import bpy
from bpy.app.handlers import persistent
from bpy.props import BoolProperty, CollectionProperty, EnumProperty, IntProperty, StringProperty
from mathutils import Matrix, Quaternion, Vector

from . import levelsync as ls
from . import pipeline_core as pc
from . import roundtrip as rt

TAG = "[Game Art Setup]"
PART_PROP = "gms_part"          # child objects that draw a proxy (not synced, not selectable)
PROXY_PROP = "gms_proxy"
UE_MESH_PREFIX = "UE:"          # mesh datablocks imported from Unreal (proxy geometry)
EXCLUDED_COLLECTIONS = {"Ref", "Blockout_Guide"}


def G():
    """The add-on package (helpers in __init__.py)."""
    return sys.modules[__package__]


def log(msg):
    print(f"{TAG} {msg}")


# ---------------------------------------------------------------------------
# Main-thread helpers
# ---------------------------------------------------------------------------
def any_window():
    wm = bpy.context.window_manager
    return wm.windows[0] if wm and wm.windows else None


def notify(text, icon="INFO", title="Unreal round trip"):
    log(text)
    if bpy.app.background:
        return
    win = any_window()
    if win is None:
        return
    lines = str(text).split("\n")

    def draw(self, _ctx):
        for line in lines[:20]:
            self.layout.label(text=line)
    try:
        with bpy.context.temp_override(window=win):
            bpy.context.window_manager.popup_menu(draw, title=title, icon=icon)
    except Exception:
        pass


def run_async(fn, done):
    """fn() in a worker thread (network only, no bpy); done(result, error) back on the main thread."""
    box = {}

    def work():
        try:
            box["result"] = fn()
        except Exception as e:  # noqa: BLE001
            box["error"] = e
            box["trace"] = traceback.format_exc()

    th = threading.Thread(target=work, daemon=True)
    th.start()

    def poll():
        if th.is_alive():
            return 0.25
        if "trace" in box:
            log(box["trace"])
        try:
            done(box.get("result"), box.get("error"))
        except Exception:
            log(traceback.format_exc())
        return None
    bpy.app.timers.register(poll, first_interval=0.25)


def project_root_of(path=""):
    path = path or bpy.data.filepath
    if path:
        r = G().find_project_root(os.path.dirname(path))
        if r:
            return r
    r = G().active_project_root()[0]
    return r or G().load_last_root() or ""


def win_ctx():
    """Context with a window (timers and handlers have none, and some operators need one)."""
    import contextlib
    if bpy.context.window is not None:
        return contextlib.nullcontext()
    win = any_window()
    if win is None:
        return contextlib.nullcontext()
    return bpy.context.temp_override(window=win, screen=win.screen, scene=bpy.context.scene,
                                     view_layer=bpy.context.view_layer)


def run_op(idname, *args, **kwargs):
    """Call an operator from a timer/handler with a window in the context."""
    mod, name = idname.split(".")
    op = getattr(getattr(bpy.ops, mod), name)
    win = any_window()
    if win is not None:
        with bpy.context.temp_override(window=win, screen=win.screen):
            return op(*args, **kwargs)
    return op(*args, **kwargs)


# ---------------------------------------------------------------------------
# Command port
# ---------------------------------------------------------------------------
_server = None
_after_load = []     # commands that continue once a file has loaded


def start_server():
    global _server
    if _server is not None or bpy.app.background:
        return
    srv = rt.CommandServer()
    if srv.start():
        _server = srv
        srv.info = {"blender": bpy.app.version_string}
        log(f"Listening for Unreal / GM's Screen on 127.0.0.1:{srv.port}")
    if not bpy.app.timers.is_registered(_drain):
        bpy.app.timers.register(_drain, first_interval=0.5, persistent=True)


def stop_server():
    global _server
    if _server is not None:
        _server.stop()
        _server = None
    if bpy.app.timers.is_registered(_drain):
        bpy.app.timers.unregister(_drain)


def _drain():
    """Blender timer on the main thread: run the commands the CommandServer thread queued (open a file, adopt an
    Unreal asset, start a level sync...). Returning 0.3 asks Blender to call it again in 0.3 s."""
    if _server is not None:
        for cmd in _server.pop_all():
            try:
                handle(cmd)
            except Exception as e:  # noqa: BLE001
                log(traceback.format_exc())
                notify(f"{cmd.get('op')}: {e}", "ERROR")
    return 0.3


def handle(cmd):
    op = cmd.get("op")
    root = cmd.get("root", "")
    if root and not os.path.isdir(os.path.join(root, pc.BLENDER_PROJECT_MARKER)) and \
            not os.path.isdir(os.path.join(root, rt.GMS_DIR)):
        raise RuntimeError(f"Not a pipeline project: {root}")
    rt.bring_to_front()
    if op == "open_asset":
        return cmd_open_asset(cmd)
    if op == "adopt":
        _pending_adopt.clear()
        _pending_adopt.update(cmd)
        return run_op("gameart.rt_adopt", "INVOKE_DEFAULT")
    if op == "level_sync":
        return cmd_level_sync(cmd)
    if op == "open_file":
        return open_file(cmd["path"])
    if op == "build_library":
        return build_library_async(root)
    raise RuntimeError(f"Unknown command {op}")


def _queue_after_load(fn):
    _after_load.append(fn)


@persistent
def on_load_post(*_a):
    fns = list(_after_load)
    _after_load.clear()
    for fn in fns:
        bpy.app.timers.register(lambda fn=fn: (fn(), None)[1], first_interval=0.2)
    root = project_root_of()
    if root:
        bpy.app.timers.register(lambda: (ensure_asset_library(root), None)[1], first_interval=1.0)


def open_file(path, then=None):
    """Open a .blend (asks to save unsaved changes first), then run then()."""
    if bpy.data.filepath and os.path.normcase(os.path.abspath(bpy.data.filepath)) == \
            os.path.normcase(os.path.abspath(path)):
        if then:
            then()
        return
    if then:
        _queue_after_load(then)
    if bpy.data.is_dirty and bpy.data.filepath:
        _pending_switch["path"] = path
        return run_op("gameart.rt_switch_file", "INVOKE_DEFAULT")
    run_op("wm.open_mainfile", filepath=path)


_pending_switch = {}


class GAS_OT_rt_switch_file(bpy.types.Operator):
    """Save the open file, then open another one (asked for by GM's Screen or Unreal)"""
    bl_idname = "gameart.rt_switch_file"
    bl_label = "Open Another File"

    save: EnumProperty(name="Unsaved changes", items=[("SAVE", "Save", "Save your changes, then open the other file"),
                                                      ("DISCARD", "Don't Save", "Throw your changes away")],
                       description="What to do with the changes in the file you have open",
                       default="SAVE")

    def invoke(self, context, event):
        return G().props_dialog(context, self, 480, "Open another file", "Open")

    def draw(self, context):
        col = self.layout.column()
        col.label(text=f"Open {os.path.basename(_pending_switch.get('path', ''))}?")
        col.label(text=f"{os.path.basename(bpy.data.filepath)} has unsaved changes.")
        col.prop(self, "save", expand=True)

    def execute(self, context):
        path = _pending_switch.pop("path", "")
        if not path:
            return {"CANCELLED"}
        if self.save == "SAVE":
            bpy.ops.wm.save_mainfile()
        bpy.ops.wm.open_mainfile(filepath=path)
        return {"FINISHED"}

    def cancel(self, context):
        _pending_switch.clear()
        _after_load.clear()


# ---------------------------------------------------------------------------
# Open an asset's task file
# ---------------------------------------------------------------------------
def cmd_open_asset(cmd):
    asset_dir, task = cmd["asset_dir"], cmd.get("task", "MDL")
    target = rt.latest_task_file(asset_dir, task)

    def after():
        post_open(cmd)
    if target:
        return open_file(target, after)
    # No file for this task yet: open the MDL (or RIG) file and create it with the usual New RIG/ANIM File.
    src = rt.latest_task_file(asset_dir, "RIG" if task == "ANIM" else "MDL") or rt.latest_task_file(asset_dir, "MDL")
    if not src:
        raise RuntimeError(f"{os.path.basename(asset_dir)} has no {task} or MDL file")

    def make():
        _queue_after_load(after)
        if task == "ANIM" and not rt.latest_task_file(asset_dir, "RIG"):
            # Create the rig file first, then the animation file from it.
            def then_anim():
                _queue_after_load(after)
                run_op("gameart.new_task_file", task="ANIM")
            _after_load.insert(0, then_anim)
            _after_load.remove(after)
            return run_op("gameart.new_task_file", task="RIG")
        run_op("gameart.new_task_file", task=task)
    open_file(src, make)


def post_open(cmd):
    rt.bring_to_front()
    if cmd.get("import_anim"):
        try:
            act = import_action(cmd["import_anim"]["fbx"], cmd["import_anim"]["name"])
            asset_dir = cmd["asset_dir"]
            name = os.path.basename(cmd["import_anim"]["fbx"])
            G().update_asset_json(asset_dir, lambda d: d.setdefault("ue", {}).setdefault("anims", {}).__setitem__(
                re.sub(r"[^A-Za-z0-9_]", "_", act.name if act.name.startswith("AS_") else
                       f"AS_{d.get('name')}_{act.name}") + ".fbx", cmd["import_anim"]["ue_path"]))
            log(f"Imported animation {name}")
            if bpy.data.filepath:
                bpy.ops.wm.save_mainfile()
        except Exception as e:
            notify(f"Animation import failed: {e}", "ERROR")
    if cmd.get("action"):
        set_active_action(cmd["action"], cmd.get("asset_dir", ""))


def armature():
    arms = [ob for ob in bpy.context.scene.objects if ob.type == "ARMATURE"]
    local = [a for a in arms if a.library is None]
    return (local or arms or [None])[0]


def find_action(name, asset_name=""):
    cands = [name]
    if asset_name and name.startswith(f"AS_{asset_name}_"):
        cands.append(name[len(f"AS_{asset_name}_"):])
    for c in cands:
        a = bpy.data.actions.get(c)
        if a:
            return a
    low = name.lower()
    for a in bpy.data.actions:
        if a.name.lower() in (low, low.replace(f"as_{asset_name.lower()}_", "")):
            return a
    return None


def assign_action(arm, act):
    if arm.animation_data is None:
        arm.animation_data_create()
    ad = arm.animation_data
    ad.action = act
    try:
        if getattr(ad, "action_slot", None) is None and getattr(act, "slots", None):
            ad.action_slot = act.slots[0]
    except Exception:
        pass
    a, b = act.frame_range
    bpy.context.scene.frame_start, bpy.context.scene.frame_end = int(a), int(b)


def set_active_action(name, asset_dir=""):
    data = rt.asset_data(asset_dir) if asset_dir else {}
    act = find_action(name, data.get("name", ""))
    arm = armature()
    if act is None or arm is None:
        notify(f"Action {name} not found in this file", "ERROR")
        return
    act.use_fake_user = True
    assign_action(arm, act)
    log(f"Active action: {act.name}")


def root_layer_active():
    """Imports go to the scene's own collection (the active one may be linked or overridden)."""
    try:
        vl = bpy.context.view_layer
        vl.update()
        vl.active_layer_collection = vl.layer_collection
        if vl.objects.active is not None and vl.objects.active.mode != "OBJECT":
            with win_ctx():
                bpy.ops.object.mode_set(mode="OBJECT")
    except Exception:
        pass


def import_action(fbx, ue_name):
    """Import an animation FBX exported by Unreal and keep only its action (named like the Unreal asset)."""
    root_layer_active()
    before = set(bpy.data.objects)
    before_actions = set(bpy.data.actions)
    with win_ctx():
        bpy.ops.import_scene.fbx(filepath=fbx, use_anim=True, ignore_leaf_bones=True,
                                 automatic_bone_orientation=False)
    new_objs = [o for o in bpy.data.objects if o not in before]
    new_actions = [a for a in bpy.data.actions if a not in before_actions]
    if not new_actions:
        raise RuntimeError("The FBX has no animation")
    act = max(new_actions, key=lambda a: len(a.fcurves) if hasattr(a, "fcurves") else 0)
    act.name = ue_name
    act.use_fake_user = True
    for o in new_objs:
        bpy.data.objects.remove(o, do_unlink=True)
    arm = armature()
    if arm is not None:
        assign_action(arm, act)
    return act


# ---------------------------------------------------------------------------
# Adopt an Unreal asset into the library
# ---------------------------------------------------------------------------
_pending_adopt = {}


def category_items(self, context):
    return [(c[0], c[1], "") for c in pc.CATEGORIES if pc.category(c[0])[4]]


def env_items(self, context):
    root = _pending_adopt.get("root", "")
    envs = G().list_envs(root) if root else []
    return [("", "(Shared)", "Shared asset in the Assets folder")] + [(e, e, f"Only in {e}") for e in envs]


class GAS_OT_rt_adopt(bpy.types.Operator):
    """Copy an Unreal asset into the GM's Screen library: folders, asset.json, an MDL file with the mesh"""
    bl_idname = "gameart.rt_adopt"
    bl_label = "Bring into Library"

    asset_name: StringProperty(name="Name", description="Name of the new pipeline asset (letters, numbers, _)")
    category: EnumProperty(name="Category", items=category_items, description="Category folder of the new asset")
    env: EnumProperty(name="Environment", items=env_items,
                      description="Leave on Shared for an asset any environment can use")
    save_current: BoolProperty(name="Save the open file first", default=True,
                               description="Save your open file before switching to the new asset")

    def invoke(self, context, event):
        c = _pending_adopt
        if not c:
            return {"CANCELLED"}
        self.asset_name = c.get("name", "")
        try:
            self.category = c.get("category", "Prop")
        except TypeError:
            pass
        if c.get("env"):
            try:
                self.env = c["env"]
            except TypeError:
                pass
        return G().props_dialog(context, self, 560, "Bring Unreal asset into the library", "Create")

    def draw(self, context):
        c = _pending_adopt
        col = self.layout.column()
        col.label(text=f"From Unreal: {c.get('ue_path', '')}")
        col.prop(self, "asset_name")
        col.prop(self, "category")
        col.prop(self, "env")
        if bpy.data.is_dirty and bpy.data.filepath:
            col.prop(self, "save_current")
        col.label(text="Pushes go back to the same Unreal asset, so levels keep their references.", icon="INFO")

    def execute(self, context):
        c = dict(_pending_adopt)
        _pending_adopt.clear()
        name = self.asset_name.strip()
        try:
            asset_dir = adopt(c, name, self.category, self.env, self.save_current)
        except Exception as e:  # noqa: BLE001
            log(traceback.format_exc())
            self.report({"ERROR"}, f"Could not bring {name} into the library: {e}")
            return {"CANCELLED"}
        self.report({"INFO"}, f"{name} is in the library: {asset_dir}")
        return {"FINISHED"}

    def cancel(self, context):
        _pending_adopt.clear()


def adopt(c, name, cat_id, env, save_current=True):
    root = c["root"]
    mesh_type = "SKELETAL" if c.get("kind") == "skeletal" else "STATIC"
    tex_size = 2048
    asset_dir = pc.create_asset_folders(root, name, cat_id, mesh_type.lower(), env, tex_size, pc.os_user())
    ue = {"mesh": c["ue_path"]}
    if c.get("skeleton"):
        ue["skeleton"] = c["skeleton"]
    if c.get("anims"):
        ue["anims"] = {}
        ue["anim_dir"] = c["anims"][0]["ue_path"].rsplit("/", 1)[0]
    G().update_asset_json(asset_dir, lambda d: (d.__setitem__("ue", ue), d.__setitem__(
        "adopted", {"from": c["ue_path"], "time": pc.now_iso(), "by": pc.os_user()}),
        d.__setitem__("engine_name", c["ue_path"].rsplit("/", 1)[-1])))
    ref_dir = os.path.join(pc.ref_dir(asset_dir), "ue_source")
    os.makedirs(ref_dir, exist_ok=True)
    shutil.copy2(c["fbx"], os.path.join(ref_dir, os.path.basename(c["fbx"])))
    for t in c.get("textures", []):
        try:
            shutil.copy2(t, os.path.join(ref_dir, os.path.basename(t)))
        except OSError:
            pass
    if save_current and bpy.data.is_dirty and bpy.data.filepath:
        bpy.ops.wm.save_mainfile()
    mdl = pc.task_file(asset_dir, name, "MDL", 1)
    os.makedirs(os.path.dirname(mdl), exist_ok=True)
    job = {"asset_dir": asset_dir, "name": name, "mesh_type": mesh_type, "fbx": c["fbx"], "mdl": mdl,
           "then": c.get("then", "MDL"), "anims": c.get("anims", []), "action": c.get("action", ""),
           "root": root}
    _queue_after_load(lambda: _finish_adopt(job))
    bpy.ops.wm.read_homefile(use_empty=False)
    return asset_dir


def _apply_import_transforms(objs):
    """Unreal's FBX comes in with object-level unit scale and axis rotation: bake them into the data."""
    for ob in bpy.context.selected_objects:
        ob.select_set(False)
    roots = [o for o in objs if o.parent is None or o.parent not in objs]
    for o in objs:
        o.select_set(True)
    bpy.context.view_layer.objects.active = roots[0] if roots else None
    try:
        with win_ctx():
            bpy.ops.object.transform_apply(location=False, rotation=True, scale=True)
    except RuntimeError as e:
        log(f"Apply transforms skipped: {e}")


def _finish_adopt(job):
    g = G()
    name, mesh_type = job["name"], job["mesh_type"]
    g.clear_startup_objects(bpy.context.scene)
    engine = "UE5"
    g.setup_model_scene(name, mesh_type, engine)
    exp = bpy.data.collections.get(g.export_collection_name(name, mesh_type))
    low = bpy.data.collections.get(g.COLL_LOW)
    root_layer_active()
    before = set(bpy.data.objects)
    with win_ctx():
        bpy.ops.import_scene.fbx(filepath=job["fbx"], use_anim=False, ignore_leaf_bones=True,
                                 automatic_bone_orientation=False)
    objs = [o for o in bpy.data.objects if o not in before]
    _apply_import_transforms(objs)
    for o in objs:
        for col in list(o.users_collection):
            col.objects.unlink(o)
        target = low if o.type == "MESH" and low is not None else exp
        target.objects.link(o)
        if o.type == "MESH" and not o.name.endswith(g.LOW_SUFFIX) and not re.match(r"^U(CX|BX|SP|CP)_", o.name):
            o.name = re.sub(r"[^A-Za-z0-9_]", "_", o.name) + g.LOW_SUFFIX
    bpy.ops.wm.save_as_mainfile(filepath=job["mdl"], check_existing=False)
    g.set_task(job["asset_dir"], "MDL", "wip", job["mdl"])
    if mesh_type == "SKELETAL":
        rig = pc.task_file(job["asset_dir"], name, "RIG", 1)
        os.makedirs(os.path.dirname(rig), exist_ok=True)
        shutil.copy2(job["mdl"], rig)
        g.set_task(job["asset_dir"], "RIG", "wip", rig)
    then = job.get("then", "MDL")
    log(f"Adopted {name}: {job['mdl']}")
    if then == "painter":
        bpy.ops.gameart.send_to_painter()
    elif then == "RIG" and mesh_type == "SKELETAL":
        bpy.ops.wm.open_mainfile(filepath=pc.task_file(job["asset_dir"], name, "RIG", 1))
    elif then == "ANIM" and job.get("anims"):
        first = job["anims"][0]
        cmd = {"op": "open_asset", "root": job["root"], "asset_dir": job["asset_dir"], "task": "ANIM",
               "action": first["name"], "import_anim": first}
        anim_rest = job["anims"][1:]

        def more():
            for a in anim_rest:
                try:
                    import_action(a["fbx"], a["name"])
                except Exception as e:
                    log(f"{a['name']}: {e}")
            if anim_rest:
                bpy.ops.wm.save_mainfile()
        _queue_after_load(more)
        cmd_open_asset(cmd)


# ---------------------------------------------------------------------------
# Push to UE5
# ---------------------------------------------------------------------------
_push_state = {"busy": False, "last": ""}


def push_current(context, report, quiet=False):
    """Export the open asset file's output and reimport it in Unreal (in a worker thread)."""
    g = G()
    asset_dir, data = g.current_asset()
    if not asset_dir:
        report({"ERROR"}, "Open an asset's MDL, RIG or ANIM file first")
        return False
    if _push_state["busy"]:
        report({"WARNING"}, "A push is already running")
        return False
    from . import publish_blender
    if publish_blender.read_only():
        report({"WARNING"}, f"Read only: {publish_blender.LOCK_STATE['locked_by']} has this file; nothing was pushed")
        return False
    root = project_root_of()
    task = g.current_task() or "MDL"
    what = ("mesh", "textures")
    anim_files = None
    if bpy.data.is_dirty and bpy.data.filepath:
        bpy.ops.wm.save_mainfile()
    if task == "ANIM":
        if "FINISHED" not in bpy.ops.gameart.export_anims():
            return False
        what = ("anims",)
        anim_files = rt.asset_data(asset_dir).get("exports", {}).get("anims", {}).get("files", [])
    else:
        if "FINISHED" not in bpy.ops.gameart.export_mesh():
            return False
    _push_state["busy"] = True
    name = data.get("name")
    lines = []

    def work():
        if quiet:   # live push on save: no editor open is not an error
            try:
                rt.load_remote_execution()
            except Exception:  # noqa: BLE001
                return {"ok": False, "silent": True}
        if task != "ANIM":
            mesh = rt.asset_ue_mesh(root, asset_dir)
            try:
                ch = rt.ue_call("asset_changed_since_import", {"paths": [mesh]}, root, log=lambda m: None)
                if ch.get("changed", {}).get(mesh):
                    lines.append(f"Note: {mesh} was changed in Unreal since the last push; Blender's version won.")
            except Exception:
                pass
        try:
            res = rt.push_asset(root, asset_dir, what, log=lines.append, anim_files=anim_files)
        except rt.NoEditor:
            if quiet:
                return {"ok": False, "silent": True}
            raise
        if res.get("ok"):
            record_live_push(asset_dir, task)
        return res

    def done(res, err):
        _push_state["busy"] = False
        if res and res.get("silent"):
            _push_state["last"] = "Unreal not open: not pushed"
            return
        if err is not None:
            notify(f"Push to UE5 failed: {err}", "ERROR")
            _push_state["last"] = f"failed: {err}"
            return
        if res.get("ok"):
            _push_state["last"] = f"{name} pushed {time.strftime('%H:%M:%S')}"
            if not quiet or any(x.startswith("Note:") for x in lines):
                notify(f"{name} is updated in Unreal.\n" + "\n".join(lines[-8:]))
            else:
                log(_push_state["last"])
        else:
            _push_state["last"] = "failed"
            notify(f"Push to UE5 failed: {res.get('error')}\n" + "\n".join(lines[-8:]), "ERROR")
    run_async(work, done)
    report({"INFO"}, f"Pushing {name} to Unreal...")
    return True


def record_live_push(asset_dir, task):
    """GM's Screen puts your Unreal back to the publish if these changes are later undone in Plastic."""
    try:
        from . import plastic
        if not plastic.enabled(asset_dir):
            return
        p = os.path.join(rt.app_data_dir(), "live_pushes.json")
        data = rt.read_json(p, {}) or {}
        data[os.path.normpath(asset_dir)] = {"time": pc.now_iso(), "task": task}
        rt.write_json(p, data)
    except Exception as e:  # noqa: BLE001
        log(f"Could not record the live push: {e}")


class GAS_OT_rt_push(bpy.types.Operator):
    """Save, export and reimport this asset in the open Unreal Editor (same Unreal path, references kept).
    MDL/RIG: mesh and textures. ANIM: the animations"""
    bl_idname = "gameart.rt_push"
    bl_label = "Push to Unreal Now"

    def execute(self, context):
        return {"FINISHED"} if push_current(context, self.report) else {"CANCELLED"}


@persistent
def on_save_post(*_a):
    if bpy.app.background or _push_state["busy"]:
        return
    scene = bpy.context.scene
    if not scene.get("gms_push_on_save", True):     # live in your own Unreal is on unless switched off
        return
    if G().current_asset()[0] is None:
        return
    from . import publish_blender
    if publish_blender.read_only():
        return
    bpy.app.timers.register(lambda: (push_current(bpy.context, lambda *_a: None, quiet=True), None)[1],
                            first_interval=0.3)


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
        d = pc.find_asset_dir(os.path.normpath(path))
        if d:
            return "lib:" + rt.asset_rel(root, d)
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
    path = os.path.join(env_dir, pc.PIPELINE_DIR, "level_sync_report.json")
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
    return os.path.join(rt.library_dir(root), ".cache")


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
        _apply_import_transforms(meshes)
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


def link_asset_collection(root, rel_dir):
    """The EXPORT_ collection of a library asset (its published RIG for skeletal, else MDL), linked."""
    from . import publish_blender
    asset_dir = os.path.normpath(os.path.join(root, rel_dir))
    data = rt.asset_data(asset_dir)
    name = data.get("name") or os.path.basename(asset_dir)
    mesh_type = data.get("mesh_type", "static").upper()
    src, _published = publish_blender.link_source(root, asset_dir)   # the publish, else the work file
    if not src:
        return None
    coll_name = G().export_collection_name(name, mesh_type)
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
    """Library assets used in the layout must exist in Unreal before actors can use them: push missing ones
    (their export FBX must exist; if not, Blender exports it in the background)."""
    dirs = {}
    for r in refs:
        d = os.path.normpath(os.path.join(root, r[4:]))
        dirs[rt.asset_ue_mesh(root, d)] = d
    if not dirs:
        return []
    res = rt.ue_call("assets_exist", {"paths": list(dirs)}, root, log=lambda m: None)
    missing = [p for p, ok in (res.get("exists") or {}).items() if not ok]
    errors = []
    for p in missing:
        d = dirs[p]
        if not rt.asset_data(d).get("exports", {}).get("mesh"):
            mdl = rt.latest_task_file(d, "MDL")
            if mdl:
                proc = subprocess_export(mdl)
                if proc:
                    errors.append(proc)
        try:
            r = rt.push_asset(root, d, ("mesh", "textures"), log=log_lines.append)
            if not r.get("ok"):
                errors.append(f"{os.path.basename(d)}: {r.get('error')}")
        except Exception as e:  # noqa: BLE001
            errors.append(f"{os.path.basename(d)}: {e}")
    return errors


def subprocess_export(mdl):
    import subprocess
    try:
        out = subprocess.run([bpy.app.binary_path, "-b", "-noaudio", mdl, "--python-expr",
                              "import bpy; bpy.ops.gameart.export_mesh()"],
                             capture_output=True, text=True, timeout=600, creationflags=rt.no_window_flags(), stdin=subprocess.DEVNULL)
        if out.returncode != 0:
            return f"{os.path.basename(mdl)}: background export failed"
    except Exception as e:  # noqa: BLE001
        return f"{os.path.basename(mdl)}: {e}"
    return ""


class GMS_RT_Change(bpy.types.PropertyGroup):
    key: StringProperty()
    label: StringProperty()
    detail: StringProperty()
    apply: BoolProperty(name="Apply", default=True, description="Tick to apply this change, untick to skip it")
    conflict: BoolProperty()
    winner: EnumProperty(name="Keep", items=[("blender", "Blender", "Keep Blender's version"),
                                              ("ue", "Unreal", "Keep Unreal's version")],
                          description="Both sides changed this: which version to keep")


class GMS_UL_rt_changes(bpy.types.UIList):
    def draw_item(self, context, layout, data, item, icon, active_data, active_propname, index=0):
        row = layout.row(align=True)
        row.prop(item, "apply", text="")
        row.label(text=item.label, icon="ERROR" if item.conflict else "BLANK1")
        row.label(text=item.detail)
        if item.conflict:
            row.prop(item, "winner", text="")


_sync = {}


def cmd_level_sync(cmd):
    env_dir = cmd["env_dir"]
    path = rt.env_layout_file(env_dir)

    def go():
        run_op("gameart.rt_level_sync", "INVOKE_DEFAULT", prefer=cmd.get("prefer", "ue"),
               select=json.dumps(cmd.get("select", [])))
    if path:
        return open_file(path, go)
    # No Blender file yet for this environment: start its Blockout file, then sync.
    name = os.path.basename(env_dir)
    target = pc.env_task_file(env_dir, name, "BLOCKOUT", 1)
    os.makedirs(os.path.dirname(target), exist_ok=True)
    G()._pending.update(what="ENV", task="BLOCKOUT", name=name, env_dir=env_dir, target=target, blockout="")
    _queue_after_load(lambda: bpy.app.timers.register(lambda: (go(), None)[1], first_interval=0.5))
    if bpy.data.is_dirty and bpy.data.filepath:
        bpy.ops.wm.save_mainfile()
    run_op("wm.read_homefile")


def prepare_sync(context, prefer, create=False):
    """Read both sides and compute the changes. Returns (status, message): error | in_sync | review."""
    g = G()
    env_dir, data = g.current_env()
    if not env_dir:
        return "error", "Open an environment's Blockout or Layout file first"
    root = project_root_of()
    if bpy.data.is_dirty and bpy.data.filepath:
        bpy.ops.wm.save_mainfile()
    scene = context.scene
    env_name = os.path.basename(env_dir)
    _cursor(context, "WAIT")
    try:
        bstate, env_meshes = blender_state(scene, root, env_name)
        ue = rt.ue_call("level_state", {"root": root, "env_dir": env_dir, "create": create}, root, log=log,
                        wait=3.0)
        if not ue.get("ok") and ue.get("code") == "no_level":
            _level_pick.clear()
            _level_pick.update(env_dir=env_dir, level=ue.get("level", ""), current=ue.get("current", ""))
            return "no_level", ue.get("error", "")
        if not ue.get("ok"):
            raise RuntimeError(ue.get("error", "Unreal did not answer"))
        missing = [p for p in ue.get("ue_meshes", []) if bpy.data.meshes.get(UE_MESH_PREFIX + p) is None]
        if missing:
            ex = rt.ue_call("export_meshes", {"paths": missing, "cache_dir": cache_dir(root)}, root, log=log)
            for e in ex.get("errors", []):
                log(e)
    except Exception as e:  # noqa: BLE001
        log(traceback.format_exc())
        return "error", f"Sync: {e}"
    finally:
        _cursor(context, "DEFAULT")
    ue_state = {"items": ue.get("items", {})}
    base = ls.load_base(env_dir)
    prefs = rt.prefs(root)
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
    rows = context.window_manager.gms_rt_changes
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
                      "Link this environment to the level you have open in Unreal now"))
    items.append(("path", "Another level (type its path)", "Link this environment to an existing level, e.g. "
                  "/Game/Elixir/Maps/Harbor"))
    return items


class GAS_OT_rt_level_pick(bpy.types.Operator):
    """This environment's Unreal level doesn't exist yet: create it, or link the environment to another level"""
    bl_idname = "gameart.rt_level_pick"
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
        col.label(text="The choice is saved in the environment, so GM's Screen and Sync use the same level.")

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
        pc.update_json(os.path.join(env_dir, pc.ENV_JSON), lambda d: d.__setitem__("ue_level", lvl))
        self.report({"INFO"}, f"This environment now uses {lvl}")
        return self._sync()

    def _sync(self):
        try:
            bpy.ops.gameart.rt_level_sync("INVOKE_DEFAULT", prefer=self.prefer)
        except RuntimeError as e:          # the sync reports its own errors; don't fail the level choice
            self.report({"WARNING"}, str(e).replace("Error: ", ""))
        return {"FINISHED"}


class GAS_OT_rt_level_sync(bpy.types.Operator):
    """Sync this environment file with its Unreal level both ways: a review list shows what changes where"""
    bl_idname = "gameart.rt_level_sync"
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
            bpy.ops.gameart.rt_level_pick("INVOKE_DEFAULT", prefer=self.prefer)
            return {"CANCELLED"}
        if status == "error":
            self.report({"ERROR"}, msg)
            return {"CANCELLED"}
        if status == "in_sync":
            _select_ids(self.select)
            self.report({"INFO"}, msg)
            return {"FINISHED"}
        return G().props_dialog(context, self, 760, msg, "Apply")

    def draw(self, context):
        col = self.layout.column()
        rows = context.window_manager.gms_rt_changes
        n_c = sum(1 for r in rows if r.conflict)
        col.label(text=f"{len(rows)} change(s)" + (f", {n_c} conflict(s)" if n_c else "") +
                  ". Unticked changes stay pending for the next sync.")
        col.template_list("GMS_UL_rt_changes", "", context.window_manager, "gms_rt_changes", self, "index",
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
        rows = {r.key: r for r in context.window_manager.gms_rt_changes}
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
                env_fbx[n] = {"fbx": export_env_mesh(ob, os.path.join(env_dir, pc.EXPORT_DIR, "Layout",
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
                res = rt.ue_call("level_apply", {"root": root, "env_dir": env_dir, "level": S["level"],
                                                 "ops": p["ue"], "env_meshes": env_fbx, "expect": expect},
                                 root, log=lines.append)
                if not res.get("ok"):
                    errors += res.get("failed") or [res.get("error", "Unreal reported an error")]
            else:
                res = rt.ue_call("level_verify", {"expect": expect}, root, log=lines.append)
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
def library_dir(root):
    return rt.library_dir(root)


def library_file(root):
    """<project>/.pipeline/BlenderAssetLibrary.blend (generated; never edit it by hand)."""
    return rt.library_file(root)


def ensure_asset_library(root):
    """Register <project>/.pipeline (the generated asset library) in Blender's Preferences > File Paths > Asset Libraries (Link)."""
    if bpy.app.background or not root:
        return
    d = library_dir(root)
    if not os.path.isdir(d):
        return
    libs = bpy.context.preferences.filepaths.asset_libraries
    old = os.path.normcase(os.path.normpath(os.path.join(root, rt.OLD_LIBRARY_DIR)))
    for lib in list(libs):         # layout 1 library folder (moved by Upgrade project): drop its entry
        if os.path.normcase(os.path.normpath(bpy.path.abspath(lib.path))) == old and not os.path.isdir(old):
            try:
                libs.remove(lib)
            except Exception:
                pass
    for lib in libs:
        if os.path.normcase(os.path.normpath(bpy.path.abspath(lib.path))) == os.path.normcase(os.path.normpath(d)):
            return
    try:
        bpy.ops.preferences.asset_library_add(directory=d)
        lib = libs[-1]
    except Exception:
        lib = libs.new(name=rt.project_name(root), directory=d) if hasattr(libs, "new") else None
    if lib is None:
        return
    lib.name = rt.project_name(root)
    try:
        lib.import_method = "LINK"
    except (AttributeError, TypeError):
        pass
    if bpy.context.preferences.use_preferences_save:
        try:
            bpy.ops.wm.save_userpref()
        except Exception:
            pass
    log(f"Asset library '{lib.name}' added: {d}")


def catalog_uuid(path):
    return str(uuid.uuid5(uuid.NAMESPACE_URL, "gmscreen-catalog:" + path))


def write_catalogs(root, folders):
    lines = ["# This is an Asset Catalog Definition file for Blender.", "#",
             "# Written by GM's Screen (mirrors the Unreal Content Browser). Edits are overwritten.", "",
             "VERSION 1", ""]
    allp = set()
    for f in folders:
        parts = f.strip("/").split("/")
        for i in range(1, len(parts) + 1):
            allp.add("/".join(parts[:i]))
    for p in sorted(allp):
        lines.append(f"{catalog_uuid(p)}:{p}:{p.replace('/', '-')}")
    with open(os.path.join(library_dir(root), "blender_assets.cats.txt"), "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(lines) + "\n")


def _set_preview(idb, image_path):
    try:
        img = bpy.data.images.load(image_path, check_existing=False)
        img.scale(128, 128)
        px = list(img.pixels)
        prev = idb.preview_ensure()
        prev.image_size = (128, 128)
        prev.image_pixels_float = px
        bpy.data.images.remove(img)
        return True
    except Exception:
        return False


def _entry_time(root, it):
    files = []
    if it.get("fbx"):
        files.append(os.path.join(library_dir(root), it["fbx"]))
    if it.get("asset"):
        d = os.path.join(root, it["asset"])
        files.append(rt.latest_task_file(d, "MDL") or "")
    for p in it.get("parts") or []:
        if p.get("mesh"):
            files.append(os.path.join(cache_dir(root), p["mesh"].strip("/").replace("/", os.sep) + ".fbx"))
    return max([os.path.getmtime(f) for f in files if f and os.path.isfile(f)] or [0])


_preview_scene = {}


def render_preview(coll, png):
    """128 px preview rendered with Cycles on the CPU (background Blender has no GPU for the usual previews)."""
    sc = _preview_scene.get("scene")
    if sc is None or sc.name not in bpy.data.scenes:
        sc = bpy.data.scenes.new("__gms_preview__")
        sc.render.engine = "CYCLES"
        sc.cycles.device = "CPU"
        sc.cycles.samples = 12
        try:
            sc.cycles.use_denoising = False
        except AttributeError:
            pass
        sc.render.resolution_x = sc.render.resolution_y = 128
        sc.render.film_transparent = True
        sc.render.image_settings.file_format = "PNG"
        sc.render.image_settings.color_mode = "RGBA"
        cam = bpy.data.objects.new("__gms_cam__", bpy.data.cameras.new("__gms_cam__"))
        sc.collection.objects.link(cam)
        sc.camera = cam
        sun = bpy.data.objects.new("__gms_sun__", bpy.data.lights.new("__gms_sun__", "SUN"))
        sun.data.energy = 3.0
        sun.rotation_euler = (0.8, 0.2, 0.6)
        sc.collection.objects.link(sun)
        world = bpy.data.worlds.new("__gms_world__")
        world.color = (0.35, 0.35, 0.37)
        sc.world = world
        _preview_scene["scene"] = sc
    inst = bpy.data.objects.new("__gms_inst__", None)
    inst.instance_type = "COLLECTION"
    inst.instance_collection = coll
    sc.collection.objects.link(inst)
    try:
        dg = bpy.context.evaluated_depsgraph_get() if bpy.context.scene == sc else None
        vl = sc.view_layers[0]
        dg = sc.view_layers[0].depsgraph if dg is None else dg
        vl.update()
        dg = vl.depsgraph
        dg.update()
        lo, hi = Vector((1e9, 1e9, 1e9)), Vector((-1e9, -1e9, -1e9))
        for oi in dg.object_instances:
            ob = oi.object
            if ob.type != "MESH":
                continue
            for c in ob.bound_box:
                w = oi.matrix_world @ Vector(c)
                lo = Vector(map(min, lo, w))
                hi = Vector(map(max, hi, w))
        if lo.x > hi.x:
            raise RuntimeError("nothing to draw")
        center = (lo + hi) / 2
        radius = max((hi - lo).length / 2, 0.01)
        cam = sc.camera
        cam.data.lens = 50
        d = Vector((1.0, -1.2, 0.8)).normalized()
        cam.location = center + d * radius * 3.2
        cam.rotation_euler = (-d).to_track_quat("-Z", "Y").to_euler()
        cam.data.clip_start = radius * 0.05
        cam.data.clip_end = radius * 20
        os.makedirs(os.path.dirname(png), exist_ok=True)
        sc.render.filepath = png
        with bpy.context.temp_override(scene=sc):
            bpy.ops.render.render(write_still=True, scene=sc.name)
    finally:
        bpy.data.objects.remove(inst, do_unlink=True)


def build_library(root):
    """Background job: (re)build <project>/.pipeline/BlenderAssetLibrary.blend from the manifest Unreal wrote.
    Every asset is a collection marked as asset, in a catalog named after its Content Browser folder; it holds
    gms_ref so level sync knows which Unreal asset an instance is."""
    lib_dir = library_dir(root)
    manifest = rt.read_json(os.path.join(lib_dir, ".pipeline", "ue_manifest.json"), {}) or {}
    items = manifest.get("items", [])
    out = library_file(root)
    old_meshes = {}
    bpy.ops.wm.read_homefile(use_empty=True)
    if os.path.isfile(out):
        # Reuse proxy meshes whose FBX did not change (importing hundreds of FBX is slow).
        with bpy.data.libraries.load(out, link=False) as (data_from, data_to):
            data_to.meshes = [m for m in data_from.meshes if m.startswith(UE_MESH_PREFIX)]
        for m in data_to.meshes:
            if m is not None:
                old_meshes[m.name] = m
        for lib in list(bpy.data.libraries):   # the appended meshes are local now; drop the library entry
            if os.path.normcase(os.path.abspath(bpy.path.abspath(lib.filepath))) == os.path.normcase(os.path.abspath(out)):
                bpy.data.libraries.remove(lib)
    for m in old_meshes.values():
        fbx = os.path.join(cache_dir(root), m.name[len(UE_MESH_PREFIX):].strip("/").replace("/", os.sep) + ".fbx")
        if not os.path.isfile(fbx) or abs(os.path.getmtime(fbx) - float(m.get("gms_fbx_mtime", 0))) > 1:
            bpy.data.meshes.remove(m)
    scene = bpy.context.scene
    folders = set()
    made = 0
    for it in items:
        try:
            coll = _library_entry(root, scene, it)
        except Exception as e:  # noqa: BLE001
            log(f"{it.get('path')}: {e}")
            continue
        if coll is None:
            continue
        folder = it["folder"].strip("/")
        folders.add(folder)
        coll.asset_mark()
        coll.asset_data.catalog_id = catalog_uuid(folder)
        coll.asset_data.description = it["path"]
        try:
            coll.asset_data.tags.new(it["class"], skip_if_exists=True)
        except Exception:
            pass
        thumb = ""
        if it.get("asset"):
            thumb = os.path.join(root, it["asset"], pc.THUMBNAIL_FILE)
        if not (thumb and os.path.isfile(thumb) and _set_preview(coll, thumb)):
            png = os.path.join(cache_dir(root), "previews", it["path"].strip("/").replace("/", os.sep) + ".png")
            src_time = _entry_time(root, it)
            if not (os.path.isfile(png) and os.path.getmtime(png) >= src_time):
                try:
                    render_preview(coll, png)
                except Exception as e:  # noqa: BLE001
                    log(f"Preview of {it['path']}: {e}")
            if os.path.isfile(png):
                _set_preview(coll, png)
        made += 1
    os.makedirs(lib_dir, exist_ok=True)
    write_catalogs(root, folders)
    tmp = out[:-6] + "_tmp.blend"
    bpy.ops.wm.save_as_mainfile(filepath=tmp, check_existing=False, relative_remap=True, compress=True)
    os.replace(tmp, out)
    log(f"Asset library: {made} assets in {out}")
    return made


def _library_entry(root, scene, it):
    name = it["name"]
    path = it["path"]
    coll = bpy.data.collections.new(name)
    scene.collection.children.link(coll)
    if it.get("asset"):
        src = link_asset_collection(root, it["asset"])
        if src is None:
            bpy.data.collections.remove(coll)
            return None
        inst = bpy.data.objects.new(name, None)
        inst.instance_type = "COLLECTION"
        inst.instance_collection = src
        coll.objects.link(inst)
        coll[ls.REF_PROP] = "lib:" + it["asset"]
    elif it.get("fbx"):
        me = ue_mesh_data(root, path)
        if me is None:
            bpy.data.collections.remove(coll)
            return None
        ob = bpy.data.objects.new(name, me)
        ob[ls.REF_PROP] = "ue:" + path
        coll.objects.link(ob)
        coll[ls.REF_PROP] = "ue:" + path
    elif it.get("parts") is not None:
        root_ob = bpy.data.objects.new(name, None)
        root_ob.empty_display_type = "ARROWS"
        coll.objects.link(root_ob)
        for i, part in enumerate(it["parts"]):
            child = None
            if part.get("asset"):
                c = link_asset_collection(root, part["asset"])
                if c is not None:
                    child = bpy.data.objects.new(f"{name}_part{i}", None)
                    child.instance_type = "COLLECTION"
                    child.instance_collection = c
            else:
                me = ue_mesh_data(root, part["mesh"])
                if me is not None:
                    child = bpy.data.objects.new(f"{name}_part{i}", me)
            if child is None:
                continue
            child[PART_PROP] = True
            child.parent = root_ob
            loc, q, s = ls.u2b_xf(part["xf"], "mesh")
            child.matrix_basis = Matrix.LocRotScale(Vector(loc), Quaternion(q), Vector(s))
            coll.objects.link(child)
        bp = path.split(".")[0]
        coll[ls.REF_PROP] = "bp:" + bp
    else:
        bpy.data.collections.remove(coll)
        return None
    return coll


def build_library_async(root):
    """Ask Unreal for the manifest (it exports what Blender needs), then build the library in a background
    Blender so the open file is not touched."""
    if not root:
        notify("No project", "ERROR")
        return

    def work():
        res = rt.ue_call("library_manifest", {"root": root}, root, log=log)
        if not res.get("ok"):
            raise RuntimeError(res.get("error"))
        import subprocess
        proc = rt.launch_blender({"op": "build_library", "root": root}, background=True, capture=True)
        out, _ = proc.communicate(timeout=3600)
        if proc.returncode != 0:
            raise RuntimeError("Library build failed:\n" + (out or b"").decode("utf-8", "replace")[-800:])
        return res

    def done(res, err):
        if err is not None:
            notify(f"Asset library: {err}", "ERROR")
            return
        ensure_asset_library(root)
        notify(f"Asset library updated: {res.get('count')} assets from Unreal.\n"
               f"Asset Browser > {rt.project_name(root)}")
        try:
            bpy.ops.asset.library_refresh()
        except Exception:
            pass
    run_async(work, done)


class GAS_OT_rt_library_sync(bpy.types.Operator):
    """Mirror the Unreal Content Browser (static/skeletal meshes, Blueprints) into this project's Blender asset
    library. Drag assets from the Asset Browser into a layout; Sync Level places the same assets in Unreal"""
    bl_idname = "gameart.rt_library_sync"
    bl_label = "Sync Asset Library"

    def execute(self, context):
        root = project_root_of()
        if not root:
            self.report({"ERROR"}, "No project: open a file inside a project first")
            return {"CANCELLED"}
        build_library_async(root)
        self.report({"INFO"}, "Updating the asset library from Unreal...")
        return {"FINISHED"}


# ---------------------------------------------------------------------------
# Background jobs (blender -b ... GMS_BLENDER_JOB=<json>)
# ---------------------------------------------------------------------------
def run_env_job():
    path = os.environ.pop(rt.BLENDER_JOB_ENV, "")
    if not path:
        return
    cmd = rt.read_json(path, {}) or {}
    try:
        os.remove(path)
    except OSError:
        pass
    op = cmd.get("op")
    try:
        if op == "build_library":
            build_library(cmd["root"])
        elif op == "send_to_painter":
            bpy.ops.gameart.send_to_painter()
        elif op == "export_mesh":
            bpy.ops.gameart.export_mesh()
        else:
            raise RuntimeError(f"Unknown background job {op}")
    except Exception:
        log(traceback.format_exc())
        sys.exit(1)


def startup_job():
    """Foreground Blender started by Unreal/GM's Screen with a command: run it once the file has loaded."""
    path = os.environ.pop(rt.BLENDER_JOB_ENV, "")
    if not path or bpy.app.background:
        return
    cmd = rt.read_json(path, {}) or {}
    try:
        os.remove(path)
    except OSError:
        pass
    if not cmd:
        return

    def go():
        try:
            if cmd.get("op") == "open_asset" and bpy.data.filepath and not cmd.get("create"):
                post_open(cmd)
            elif cmd.get("op") == "level_sync" and bpy.data.filepath:
                run_op("gameart.rt_level_sync", "INVOKE_DEFAULT", prefer=cmd.get("prefer", "ue"),
                       select=json.dumps(cmd.get("select", [])))
            else:
                handle(cmd)
        except Exception as e:  # noqa: BLE001
            log(traceback.format_exc())
            notify(str(e), "ERROR")
    bpy.app.timers.register(lambda: (go(), None)[1], first_interval=2.0)


# ---------------------------------------------------------------------------
# UI
# ---------------------------------------------------------------------------
class GAS_OT_show_in_gmscreen(bpy.types.Operator):
    """Select this file's asset or environment in GM's Screen (statuses, notes, versions). Starts GM's Screen if
    it is closed"""
    bl_idname = "gameart.show_in_gmscreen"
    bl_label = "Show in GM's Screen"

    @classmethod
    def poll(cls, context):
        return bool(bpy.data.filepath)

    def execute(self, context):
        try:
            self.report({"INFO"}, rt.show_in_gmscreen(bpy.data.filepath))
        except Exception as e:  # noqa: BLE001
            self.report({"ERROR"}, str(e))
            return {"CANCELLED"}
        return {"FINISHED"}


class GAS_PT_unreal(bpy.types.Panel):
    """Everything Unreal in one place: live updates, push, level / library sync."""
    bl_label = "Unreal"
    bl_idname = "GAS_PT_unreal"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Pipeline"
    bl_parent_id = "GAS_PT_panel"

    @classmethod
    def poll(cls, context):
        g = G()
        return g.project_mode_of_open_file() != pc.MODE_VFX

    def draw_header(self, context):
        self.layout.label(icon="LINKED" if _server else "UNLINKED")

    def draw(self, context):
        g = G()
        layout = self.layout
        scene = context.scene
        if g.env_name(context):
            col = layout.column(align=True)
            col.operator("gameart.rt_level_sync", icon="UV_SYNC_SELECT").prefer = "blender"
            col.label(text="Sends your layout to the Unreal level and brings", icon="INFO")
            col.label(text="Unreal's changes back. You review every change first.")
        else:
            asset_dir, data = g.current_asset()
            if data:
                col = layout.column(align=True)
                col.prop(scene, "gms_push_on_save_ui")
                col.operator("gameart.rt_push", icon="EXPORT")
                if _push_state["last"]:
                    col.label(text=_push_state["last"])
        layout.operator("gameart.rt_library_sync", icon="ASSET_MANAGER")
        layout.label(text=("Unreal can reach this Blender" if _server
                           else "Unreal is talking to another open Blender"),
                     icon="CHECKMARK" if _server else "INFO")


classes = (GAS_OT_show_in_gmscreen, GMS_RT_Change, GMS_UL_rt_changes, GAS_OT_rt_switch_file, GAS_OT_rt_adopt, GAS_OT_rt_push,
           GAS_OT_rt_level_pick, GAS_OT_rt_level_sync, GAS_OT_rt_library_sync, GAS_PT_unreal)


def register():
    for c in classes:
        bpy.utils.register_class(c)
    bpy.types.WindowManager.gms_rt_changes = CollectionProperty(type=GMS_RT_Change)
    bpy.types.Scene.gms_push_on_save_ui = BoolProperty(
        name="Live in Unreal", description="Every save updates the asset in YOUR open Unreal Editor (only you see "
        "it; the team gets it when you check in)",
        get=lambda s: bool(s.get("gms_push_on_save", True)),
        set=lambda s, v: s.__setitem__("gms_push_on_save", v))
    if on_load_post not in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.append(on_load_post)
    if on_save_post not in bpy.app.handlers.save_post:
        bpy.app.handlers.save_post.append(on_save_post)
    if not bpy.app.background:
        bpy.app.timers.register(lambda: (start_server(), startup_job(), None)[2], first_interval=0.5)


def unregister():
    stop_server()
    for h, lst in ((on_load_post, bpy.app.handlers.load_post), (on_save_post, bpy.app.handlers.save_post)):
        if h in lst:
            lst.remove(h)
    for name in ("gms_rt_changes",):
        if hasattr(bpy.types.WindowManager, name):
            delattr(bpy.types.WindowManager, name)
    if hasattr(bpy.types.Scene, "gms_push_on_save_ui"):
        delattr(bpy.types.Scene, "gms_push_on_save_ui")
    for c in reversed(classes):
        bpy.utils.unregister_class(c)
