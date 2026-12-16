"""Blender's command port: Unreal ("Edit in Blender", "Edit Level in Blender", "Bring into Library") and GM's Screen
send commands here. Commands run on Blender's main thread. Also: opening files on request, bringing an Unreal asset
into the library (adopt), and importing Unreal animations."""
import json
import os
import re
import shutil
import traceback

import bpy
from bpy.app.handlers import persistent
from bpy.props import BoolProperty, EnumProperty, StringProperty

from .common import (COLL_LOW, LOW_SUFFIX, log, notify, props_dialog, root_layer_active, run_op,
                     same_file, set_task, ui_ctx, update_entity, win_ctx)
from .gms_core import apps, layout, model, ue_paths, unreal
from .gms_core.util import now_iso, os_user, read_json
from .scene import clear_startup_objects, ensure_collection, export_collection_name, setup_model_scene

_server = None
_after_load = []      # functions to run once the file being opened has loaded


def running():
    return _server is not None


def start():
    global _server
    if _server is not None or bpy.app.background:
        return
    srv = apps.CommandServer()
    if srv.start():
        _server = srv
        srv.info = {"blender": bpy.app.version_string}
        log(f"Listening for Unreal and GM's Screen on 127.0.0.1:{srv.port}")
    if not bpy.app.timers.is_registered(_drain):
        bpy.app.timers.register(_drain, first_interval=0.5, persistent=True)


def stop():
    global _server
    if _server is not None:
        _server.stop()
        _server = None
    if bpy.app.timers.is_registered(_drain):
        bpy.app.timers.unregister(_drain)


def _drain():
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
    if root and not layout.is_project_root(root):
        raise RuntimeError(f"Not a GM's Screen project: {root}")
    if op == "ping":
        return None
    apps.bring_to_front()
    if op == "open_asset":
        return open_asset(cmd)
    if op == "open_file":
        return open_file(cmd["path"])
    if op == "adopt":
        _pending_adopt.clear()
        _pending_adopt.update(cmd)
        return run_op("gameart.adopt", "INVOKE_DEFAULT")
    if op == "level_sync":
        from . import levelsync_ops
        return levelsync_ops.from_command(cmd)
    raise RuntimeError(f"Unknown command {op}")


def after_load(fn):
    _after_load.append(fn)


@persistent
def on_load_post(*_a):
    if not bpy.app.background and _server is None:
        bpy.app.timers.register(lambda: (start(), None)[1], first_interval=0.2)
    fns = list(_after_load)
    _after_load.clear()
    for fn in fns:
        bpy.app.timers.register(lambda fn=fn: (fn(), None)[1], first_interval=0.2)


# ---------------------------------------------------------------------------
# Opening files on request
# ---------------------------------------------------------------------------
_pending_switch = {}


def open_file(path, then=None):
    """Open a .blend (asks what to do with unsaved changes first), then run then()."""
    if same_file(bpy.data.filepath, path):
        if then:
            then()
        return
    if then:
        after_load(then)
    if bpy.data.is_dirty and bpy.data.filepath:
        _pending_switch["path"] = path
        return run_op("gameart.switch_file", "INVOKE_DEFAULT")
    run_op("wm.open_mainfile", filepath=path)


class GAS_OT_switch_file(bpy.types.Operator):
    """Open the file GM's Screen or Unreal asked for. The open file has unsaved changes"""
    bl_idname = "gameart.switch_file"
    bl_label = "Open Another File"

    save: EnumProperty(name="Unsaved changes", default="SAVE", items=[
        ("SAVE", "Save", "Save your changes, then open the other file"),
        ("DISCARD", "Don't Save", "Throw your changes away")])

    def invoke(self, context, event):
        return props_dialog(context, self, 480, "Open another file", "Open")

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


def open_asset(cmd):
    """Open an asset's or environment's task file, making it when it doesn't exist yet (Rigging from the model,
    Animation from the rig, Sculpting and environment steps new), then post_open(cmd)."""
    entity_dir = cmd.get("asset_dir") or cmd["env_dir"]
    task = cmd.get("task") or ("BLOCKOUT" if model.entity_kind(entity_dir) == "environment" else "MDL")
    target = model.existing_work_file(entity_dir, task)
    if target:
        return open_file(target, lambda: post_open(cmd))
    if task in ("RIG", "ANIM"):
        need = "RIG" if task == "ANIM" else "MDL"
        if not model.existing_work_file(entity_dir, need):
            raise RuntimeError(f"{os.path.basename(entity_dir)} has no "
                               f"{os.path.basename(model.work_file(entity_dir, need))} yet")
    elif not model.work_file(entity_dir, task).endswith(".blend"):
        raise RuntimeError(f"{model.TASK_LABELS.get(task, task)} has no Blender file")
    if task == "MDL":
        raise RuntimeError(f"{os.path.basename(model.asset_file(entity_dir))} does not exist yet (GM's Screen makes it)")
    after_load(lambda: post_open(cmd))
    run_op("gameart.task_file", task=task, entity_dir=entity_dir)


def post_open(cmd):
    apps.bring_to_front()
    imp = cmd.get("import_anim")
    if imp:
        try:
            act = import_action(imp["fbx"], imp["name"])
            asset_dir = cmd["asset_dir"]
            name = model.entity_name(asset_dir)
            clip = re.sub(r"[^A-Za-z0-9_]", "_", act.name if act.name.startswith("AS_") else f"AS_{name}_{act.name}")
            update_entity(asset_dir, lambda d: d.setdefault("ue", {}).setdefault("anims", {}).__setitem__(
                clip + ".fbx", imp["ue_path"]))
            log(f"Imported animation {os.path.basename(imp['fbx'])}")
            if bpy.data.filepath:
                bpy.ops.wm.save_mainfile()
        except Exception as e:  # noqa: BLE001
            notify(f"Animation import failed: {e}", "ERROR")
    if cmd.get("action"):
        set_active_action(cmd["action"], cmd.get("asset_dir", ""))


# ---------------------------------------------------------------------------
# Actions
# ---------------------------------------------------------------------------
def armature():
    arms = [ob for ob in bpy.context.scene.objects if ob.type == "ARMATURE"]
    local = [a for a in arms if a.library is None]
    return (local or arms or [None])[0]


def find_action(name, asset_name=""):
    cands = [name]
    if asset_name and name.startswith(f"AS_{asset_name}_"):
        cands.append(name[len(f"AS_{asset_name}_"):])
    for c in cands:
        if bpy.data.actions.get(c):
            return bpy.data.actions[c]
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
    except Exception:  # noqa: BLE001
        pass
    a, b = act.frame_range
    bpy.context.scene.frame_start, bpy.context.scene.frame_end = int(a), int(b)


def set_active_action(name, asset_dir=""):
    act = find_action(name, model.entity_name(asset_dir) if asset_dir else "")
    arm = armature()
    if act is None or arm is None:
        notify(f"Action {name} not found in this file", "ERROR")
        return
    act.use_fake_user = True
    assign_action(arm, act)
    log(f"Active action: {act.name}")


def import_action(fbx, ue_name):
    """Import an animation FBX exported by Unreal and keep only its action (named like the Unreal asset)."""
    root_layer_active()
    before, before_actions = set(bpy.data.objects), set(bpy.data.actions)
    with win_ctx():
        bpy.ops.import_scene.fbx(filepath=fbx, use_anim=True, ignore_leaf_bones=True,
                                 automatic_bone_orientation=False)
    new_objs = [o for o in bpy.data.objects if o not in before]
    new_actions = [a for a in bpy.data.actions if a not in before_actions]
    if not new_actions:
        raise RuntimeError("The FBX has no animation")
    act = max(new_actions, key=lambda a: len(getattr(a, "fcurves", [])))
    act.name = ue_name
    act.use_fake_user = True
    for o in new_objs:
        bpy.data.objects.remove(o, do_unlink=True)
    arm = armature()
    if arm is not None:
        assign_action(arm, act)
    return act


# ---------------------------------------------------------------------------
# Bring an Unreal asset into the library
# ---------------------------------------------------------------------------
_pending_adopt = {}


def adopt_category_items(self, context):
    return [(c[0], c[1], "") for c in model.CATEGORIES if c[4]]


def adopt_env_items(self, context):
    root = _pending_adopt.get("root", "")
    envs = [os.path.basename(d) for d in model.iter_envs(root)] if root else []
    return [("", "(Shared)", "Shared asset in the Assets folder")] + [(e, e, f"Only in {e}") for e in envs]


class GAS_OT_adopt(bpy.types.Operator):
    """Copy an Unreal asset into the project: folders, asset.json and a Modeling file with its mesh. Later sends
    go back to the same Unreal asset, so levels keep their references"""
    bl_idname = "gameart.adopt"
    bl_label = "Bring into Library"

    asset_name: StringProperty(name="Name", description="Name of the new asset (letters, digits, _)")
    category: EnumProperty(name="Category", items=adopt_category_items)
    env: EnumProperty(name="Environment", items=adopt_env_items,
                      description="Leave on Shared for an asset any environment can use")
    save_current: BoolProperty(name="Save the open file first", default=True)

    def invoke(self, context, event):
        c = _pending_adopt
        if not c:
            return {"CANCELLED"}
        self.asset_name = c.get("name", "")
        for prop in ("category", "env"):
            if c.get(prop):
                try:
                    setattr(self, prop, c[prop])
                except TypeError:
                    pass
        return props_dialog(context, self, 560, "Bring Unreal asset into the library", "Create")

    def draw(self, context):
        col = self.layout.column()
        col.label(text=f"From Unreal: {_pending_adopt.get('ue_path', '')}")
        col.prop(self, "asset_name")
        col.prop(self, "category")
        col.prop(self, "env")
        if bpy.data.is_dirty and bpy.data.filepath:
            col.prop(self, "save_current")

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
    asset_dir = model.create_asset(root, name, cat_id, mesh_type, env, 2048, os_user())
    # Unreal mirrors Explorer: the adopted mesh (and its skeleton / animations) move into the asset's folder
    folder = ue_paths.ue_dir_for(root, asset_dir)
    moves = [[c["ue_path"], folder, ""]]
    ue = {}
    if c.get("skeleton"):
        moves.append([c["skeleton"], folder, ""])
        ue["skeleton"] = folder + "/" + c["skeleton"].split(".")[0].rsplit("/", 1)[-1]
    if c.get("anims"):
        ue["anims"] = {}
        ue["anim_dir"] = folder
        moves += [[a["ue_path"], folder, ""] for a in c["anims"]]

    def fn(d):
        d["ue"] = ue
        d["adopted"] = {"from": c["ue_path"], "time": now_iso(), "by": os_user()}
        d["engine_name"] = c["ue_path"].split(".")[0].rsplit("/", 1)[-1]
    update_entity(asset_dir, fn)
    bpy.app.timers.register(lambda: _move_in_unreal(root, moves), first_interval=1.0)
    src_dir = os.path.join(model.ref_dir(asset_dir), "ue_source")
    os.makedirs(src_dir, exist_ok=True)
    for f in [c["fbx"]] + list(c.get("textures", [])):
        try:
            shutil.copy2(f, os.path.join(src_dir, os.path.basename(f)))
        except OSError:
            pass
    if save_current and bpy.data.is_dirty and bpy.data.filepath:
        bpy.ops.wm.save_mainfile()
    job = {"asset_dir": asset_dir, "name": name, "mesh_type": mesh_type, "fbx": c["fbx"],
           "mdl": model.asset_file(asset_dir, name), "rig": model.rig_file(asset_dir, name), "then": c.get("then", "MDL"),
           "anims": c.get("anims", []), "root": root}
    os.makedirs(os.path.dirname(job["mdl"]), exist_ok=True)
    after_load(lambda: _finish_adopt(job))
    bpy.ops.wm.read_homefile(use_empty=False)
    return asset_dir


def _move_in_unreal(root, moves):
    """After Unreal's request is answered: Unreal moves the adopted assets into the asset's folder."""
    try:
        res = unreal.bridge_call("content_move", {"moves": moves}, root, log=log, unattended=False)
        for e in res.get("errors", []) or ([] if res.get("ok") else [res.get("error", "")]):
            log(f"Unreal move: {e}")
    except Exception as e:  # noqa: BLE001  (Unreal closed: Check structure in GM's Screen fixes it later)
        log(f"Unreal move: {e}")
    return None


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
    name, mesh_type = job["name"], job["mesh_type"]
    clear_startup_objects(bpy.context.scene)
    setup_model_scene(name, mesh_type, model.material_name(name, {"naming": model.NAMING}))
    exp = bpy.data.collections.get(export_collection_name(name, mesh_type))
    low = bpy.data.collections.get(COLL_LOW)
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
        (low if o.type == "MESH" and low is not None else exp).objects.link(o)
        if o.type == "MESH" and not o.name.endswith(LOW_SUFFIX) and not re.match(r"^U(CX|BX|SP|CP)_", o.name):
            o.name = re.sub(r"[^A-Za-z0-9_]", "_", o.name) + LOW_SUFFIX
    if mesh_type == "SKELETAL":
        # the imported armature and skinned mesh are the rig file; the model file keeps the mesh only
        rig_coll = ensure_collection("Rig", exp)
        for o in objs:
            if o.type == "ARMATURE":
                for col in list(o.users_collection):
                    col.objects.unlink(o)
                rig_coll.objects.link(o)
        bpy.ops.wm.save_as_mainfile(filepath=job["rig"], check_existing=False)
        set_task(job["asset_dir"], "RIG", "wip", job["rig"])
        for o in [o for o in objs if o.type == "MESH"]:
            mw = o.matrix_world.copy()
            for m in [m for m in o.modifiers if m.type == "ARMATURE"]:
                o.modifiers.remove(m)
            o.parent = None
            o.matrix_world = mw
            o.vertex_groups.clear()
        for o in [o for o in objs if o.type != "MESH"]:
            bpy.data.objects.remove(o)
        if rig_coll.name in bpy.data.collections:
            bpy.data.collections.remove(rig_coll)
    bpy.ops.wm.save_as_mainfile(filepath=job["mdl"], check_existing=False)
    set_task(job["asset_dir"], "MDL", "wip", job["mdl"])
    log(f"Adopted {name}: {job['mdl']}")
    then = job.get("then", "MDL")
    if then == "painter":
        bpy.ops.gameart.open_in_painter()
    elif then == "ANIM" and job.get("anims"):
        first, rest = job["anims"][0], job["anims"][1:]

        def more():
            for a in rest:
                try:
                    import_action(a["fbx"], a["name"])
                except Exception as e:  # noqa: BLE001
                    log(f"{a['name']}: {e}")
            if rest:
                bpy.ops.wm.save_mainfile()
        after_load(more)
        open_asset({"op": "open_asset", "root": job["root"], "asset_dir": job["asset_dir"], "task": "ANIM",
                    "action": first["name"], "import_anim": first})


# ---------------------------------------------------------------------------
# Blender started by Unreal / GM's Screen with a command
# ---------------------------------------------------------------------------
def startup_job():
    path = os.environ.pop(apps.BLENDER_JOB_ENV, "")
    if not path or bpy.app.background:
        return
    cmd = read_json(path, {}) or {}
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
                with ui_ctx():
                    bpy.ops.gameart.level_sync("INVOKE_DEFAULT", prefer=cmd.get("prefer", "ue"),
                                               select=json.dumps(cmd.get("select", [])), auto=True)
            else:
                handle(cmd)
        except Exception as e:  # noqa: BLE001
            log(traceback.format_exc())
            notify(str(e), "ERROR")
    bpy.app.timers.register(lambda: (go(), None)[1], first_interval=2.0)


class GAS_OT_show_in_gmscreen(bpy.types.Operator):
    """Select this file's asset or environment in GM's Screen (statuses, notes, activity). Starts GM's Screen if
    it is closed"""
    bl_idname = "gameart.show_in_gmscreen"
    bl_label = "Show in GM's Screen"

    @classmethod
    def poll(cls, context):
        return bool(bpy.data.filepath)

    def execute(self, context):
        try:
            self.report({"INFO"}, apps.show_in_gmscreen(bpy.data.filepath))
        except Exception as e:  # noqa: BLE001
            self.report({"ERROR"}, str(e))
            return {"CANCELLED"}
        return {"FINISHED"}


classes = (GAS_OT_switch_file, GAS_OT_adopt, GAS_OT_show_in_gmscreen)


def register():
    bpy.app.handlers.load_post.append(on_load_post)
    if not bpy.app.background:
        # persistent: Blender started with a .blend loads it after the add-ons; a plain timer would be dropped by
        # that load, and the command port would never open
        bpy.app.timers.register(lambda: (start(), startup_job(), None)[2], first_interval=0.5, persistent=True)


def unregister():
    stop()
    if on_load_post in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.remove(on_load_post)


