"""Sync Level: three-way merge between an environment step's Blender file and its Unreal sublevel, with a review
list. The merge rules are in gms_core.levelsync; levelsync_scene.py reads and writes the Blender side."""
import json
import os
import threading
import time
import traceback

import bpy
from bpy.props import BoolProperty, CollectionProperty, EnumProperty, IntProperty, StringProperty

from . import server, steps
from .common import current_env, log, notify, project_root, props_dialog, run_op, ui_ctx
from .gms_core import model, project, ue_paths, unreal
from .gms_core import levelsync as ls
from .levelsync_scene import (UE_MESH_PREFIX, apply_blender_ops, blender_state, cache_dir, ensure_assets_in_ue,
                              expected_bounds, export_env_mesh, geom_hash, objects_by_id, write_sync_report)


class GMS_LevelChange(bpy.types.PropertyGroup):
    key: StringProperty()
    label: StringProperty()
    detail: StringProperty()
    apply: BoolProperty(name="Apply", default=True, description="Tick to apply this change, untick to skip it")
    conflict: BoolProperty()
    winner: EnumProperty(name="Keep", items=[("blender", "Blender", "Keep Blender's version"),
                                              ("ue", "Unreal", "Keep Unreal's version")],
                          description="Both sides changed this: which version to keep")


class GMS_UL_level_changes(bpy.types.UIList):
    def draw_item(self, context, layout, data, item, icon, active_data, active_propname, index=0):
        row = layout.row(align=True)
        row.prop(item, "apply", text="")
        row.label(text=item.label, icon="ERROR" if item.conflict else "BLANK1")
        row.label(text=item.detail)
        if item.conflict:
            row.prop(item, "winner", text="")


_sync = {}


def from_command(cmd):
    """Unreal's Edit Level in Blender: open the step's file (made, with the earlier steps as guides, when it doesn't
    exist yet), then sync it with the step's sublevel."""
    env_dir = cmd["env_dir"]
    task = cmd.get("task") or model.ENV_TASK_IDS[0]
    path = ue_paths.env_layout_file(env_dir, task)

    def go():
        with ui_ctx():
            bpy.ops.gameart.level_sync("INVOKE_DEFAULT", prefer=cmd.get("prefer", "ue"),
                                       select=json.dumps(cmd.get("select", [])), auto=True)
    if path:
        return server.open_file(path, go)
    target = model.env_file(env_dir, task)
    os.makedirs(os.path.dirname(target), exist_ok=True)
    steps._pending.update(what="ENV", task=task, name=os.path.basename(env_dir), entity_dir=env_dir, target=target)
    server.after_load(lambda: bpy.app.timers.register(lambda: (go(), None)[1], first_interval=0.5))
    if bpy.data.is_dirty and bpy.data.filepath:
        bpy.ops.wm.save_mainfile()
    run_op("wm.read_homefile")


def current_step(env_dir):
    """The environment task (step) of the open file: each step has its own <Env>_<Step>.blend."""
    ed, tasks = model.file_tasks(bpy.data.filepath) if bpy.data.filepath else ("", [])
    return tasks[0] if ed and tasks and tasks[0] in model.ENV_TASK_IDS else ""


def prepare_sync(context, prefer, create=False):
    """Read both sides and compute the changes. Returns (status, message): error | in_sync | review."""
    env_dir, data = current_env()
    if not env_dir:
        return "error", "Open an environment step file first (e.g. <Env>_Blockout.blend)"
    task = current_step(env_dir)
    if not task:
        return "error", "This file is not one of the environment's step files (<Env>_<Step>.blend)"
    root = project_root()
    if bpy.data.is_dirty and bpy.data.filepath:
        bpy.ops.wm.save_mainfile()
    scene = context.scene
    env_name = os.path.basename(env_dir)
    _cursor(context, "WAIT")
    try:
        bstate, env_meshes = blender_state(scene, root, env_name)
        # attended: switching or creating the level may need Unreal's Save dialog for unsaved work
        try:
            ue = unreal.bridge_call("level_state", {"root": root, "env_dir": env_dir, "task": task,
                                                    "create": create}, root, log=log, wait=3.0, unattended=False)
        except unreal.NoEditor:
            return "no_editor", "Unreal is not open"
        if not ue.get("ok") and ue.get("code") == "no_level":
            _level_pick.clear()
            _level_pick.update(env_dir=env_dir, level=ue.get("level", ""), current=ue.get("current", ""))
            return "no_level", ue.get("error", "")
        if not ue.get("ok"):
            raise RuntimeError(ue.get("error", "Unreal did not answer"))
        missing = [p for p in ue.get("ue_meshes", []) if bpy.data.meshes.get(UE_MESH_PREFIX + p) is None]
        if missing:
            ex = unreal.bridge_call("export_meshes", {"paths": missing, "cache_dir": cache_dir(root)}, root, log=log)
            for e in ex.get("errors", []):
                log(e)
    except Exception as e:  # noqa: BLE001
        log(traceback.format_exc())
        return "error", f"Sync: {e}"
    finally:
        _cursor(context, "DEFAULT")
    ue_state = {"items": ue.get("items", {})}
    base = ls.load_base(env_dir, task)
    prefs = project.roundtrip_prefs(root)
    all_changes = ls.merge(base, bstate, ue_state, prefer, prefs.get("sync_deletes", False))
    changes = [c for c in all_changes if not c.get("silent")]
    _sync.clear()
    _sync.update(root=root, env_dir=env_dir, task=task, blender=bstate, ue=ue_state, base=base, changes=changes,
                 level=ue.get("level", ""), env_meshes=env_meshes, all_changes=all_changes)
    if not changes:
        ls.save_base(env_dir, ls.new_base(base, all_changes, bstate, ue_state), ue.get("level", ""),
                     bpy.data.filepath, task)
        if bpy.data.filepath:
            bpy.ops.wm.save_mainfile()
        _sync.clear()
        return "in_sync", "Blender and Unreal are in sync"
    rows = context.window_manager.gms_level_changes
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
    return "review", f"Sync {env_name} {model.ENV_STEP.get(task, task)} with Unreal ({ue.get('sub') or ''})"


UE_WAIT_SECONDS = 600
_ue_wait = {}


def start_unreal_then_sync(prefer, select="[]"):
    """Unreal is closed: start it on the environment's level and run the sync once the editor answers (checked in a
    thread so Blender stays usable). Returns (level, message) for the operator's report."""
    if _ue_wait:
        return "INFO", "Unreal is still starting: the sync runs when it's ready"
    root = project_root()
    env_dir, _data = current_env()
    if unreal.editor_running():
        return "ERROR", ("Unreal is open, but not with this project or without Python remote execution. Open this "
                         "project in Unreal (GM's Screen > Settings > Project > Set up Unreal project turns remote "
                         "execution on), or close Unreal and sync again.")
    err = unreal.start_editor(root, env_dir)
    if err:
        return "ERROR", err
    uproject = ue_paths.uproject_for_root(root)
    blend = bpy.data.filepath
    state = {"ready": False, "done": False}
    _ue_wait.update(file=blend)

    def poll():
        t0 = time.time()
        while time.time() - t0 < UE_WAIT_SECONDS:
            if unreal.editor_ready(uproject):
                time.sleep(3)                      # let the editor settle (first frame, level streaming)
                state["ready"] = True
                break
            time.sleep(3)
        state["done"] = True
    threading.Thread(target=poll, daemon=True).start()

    def tick():
        if not state["done"]:
            return 2.0
        _ue_wait.clear()
        if not state["ready"]:
            notify("Unreal did not answer within 10 minutes. Sync Level again once it is open.", "ERROR")
        elif bpy.data.filepath != blend:
            notify("Unreal is ready. Open the step file again and Sync Level (another file was opened meanwhile).")
        else:
            log("Unreal is ready: running Sync Level")
            try:
                with ui_ctx():
                    bpy.ops.gameart.level_sync("INVOKE_DEFAULT", prefer=prefer, select=select, auto=True)
            except Exception as e:  # noqa: BLE001
                log(traceback.format_exc())
                notify(f"Unreal is ready, but Sync Level could not start: {e}. Press Sync Level again.", "ERROR")
        return None
    bpy.app.timers.register(tick, first_interval=2.0, persistent=True)
    log("Starting Unreal Editor for Sync Level")
    return "INFO", "Starting Unreal… the sync continues on its own when the editor is ready"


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
                      "Unreal moves the level you have open now to this environment's level path (actors and "
                      "references kept)"))
    items.append(("path", "Another level (type its path)", "Unreal moves that level to this environment's level "
                  "path (actors and references kept), e.g. /Game/Elixir/Maps/Harbor"))
    return items


class GAS_OT_level_pick(bpy.types.Operator):
    """This environment's Unreal level doesn't exist yet: create it, or move an existing level into place"""
    bl_idname = "gameart.level_pick"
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
        col.label(text="Levels live in Maps/<Environment> in Unreal.")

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
        want = _level_pick.get("level", "")
        root = project_root()
        res = unreal.bridge_call("content_move", {"moves": [[lvl, want.rsplit("/", 1)[0], want.rsplit("/", 1)[1]]]},
                                 root, log=log, wait=3.0, unattended=False)
        errs = res.get("errors") or ([] if res.get("ok") else [res.get("error", "Unreal did not answer")])
        if errs:
            self.report({"ERROR"}, "Could not move the level: " + "; ".join(errs))
            return {"CANCELLED"}
        self.report({"INFO"}, f"Moved {lvl} to {want}")
        return self._sync()

    def _sync(self):
        try:
            bpy.ops.gameart.level_sync("INVOKE_DEFAULT", prefer=self.prefer)
        except RuntimeError as e:          # the sync reports its own errors; don't fail the level choice
            self.report({"WARNING"}, str(e).replace("Error: ", ""))
        return {"FINISHED"}


class GAS_OT_level_sync(bpy.types.Operator):
    """Sync this environment file with its Unreal level both ways: a review list shows what changes where"""
    bl_idname = "gameart.level_sync"
    bl_label = "Sync Level with UE5"

    prefer: EnumProperty(name="Conflicts", description="When both sides changed the same object, which wins by default "
                         "(you can still pick per object in the review list)",
                         items=[("blender", "Blender wins", ""), ("ue", "Unreal wins", "")],
                         default="blender")
    select: StringProperty(default="[]", options={"HIDDEN"})
    index: IntProperty(options={"HIDDEN"})
    auto: BoolProperty(default=False, options={"HIDDEN", "SKIP_SAVE"})   # run by itself once Unreal started

    def _say(self, level, message):
        """Operators run from a timer have nowhere to show a report: show it as a popup instead."""
        if self.auto:
            notify(message, level)
        else:
            self.report({level}, message)

    def invoke(self, context, event):
        status, msg = prepare_sync(context, self.prefer)
        if status == "no_editor":
            level, msg = start_unreal_then_sync(self.prefer, self.select)
            self._say(level, msg)
            return {"CANCELLED"}
        if status == "no_level":
            bpy.ops.gameart.level_pick("INVOKE_DEFAULT", prefer=self.prefer)
            return {"CANCELLED"}
        if status == "error":
            self._say("ERROR", msg)
            return {"CANCELLED"}
        if status == "in_sync":
            _select_ids(self.select)
            self._say("INFO", msg)
            return {"FINISHED"}
        return props_dialog(context, self, 760, msg, "Apply")

    def draw(self, context):
        col = self.layout.column()
        rows = context.window_manager.gms_level_changes
        n_c = sum(1 for r in rows if r.conflict)
        col.label(text=f"{len(rows)} change(s)" + (f", {n_c} conflict(s)" if n_c else "") +
                  ". Unticked changes stay pending for the next sync.")
        col.template_list("GMS_UL_level_changes", "", context.window_manager, "gms_level_changes", self, "index",
                          rows=min(14, max(4, len(rows))))
        r = col.row()
        r.label(text="Deletes are off by default; tick them to delete on the other side too.", icon="INFO")

    def execute(self, context):
        if not _sync:   # scripted call without the review list: apply the default choices
            status, msg = prepare_sync(context, self.prefer)
            if status != "review":
                bad = status in ("error", "no_level", "no_editor")
                self._say("ERROR" if bad else "INFO", msg)
                return {"CANCELLED"} if bad else {"FINISHED"}
        rows = {r.key: r for r in context.window_manager.gms_level_changes}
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
                env_fbx[n] = {"fbx": export_env_mesh(ob, os.path.join(model.export_dir(env_dir), "Layout",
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
                res = unreal.bridge_call("level_apply", {"root": root, "env_dir": env_dir, "level": S["level"],
                                                         "task": S["task"], "ops": p["ue"], "env_meshes": env_fbx,
                                                         "expect": expect}, root, log=lines.append)
                if not res.get("ok"):
                    errors += res.get("failed") or [res.get("error", "Unreal reported an error")]
            else:
                res = unreal.bridge_call("level_verify", {"root": root, "env_dir": env_dir, "task": S["task"],
                                                          "expect": expect}, root, log=lines.append)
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
        ls.save_base(env_dir, nb, S["level"], bpy.data.filepath, S["task"])
        bpy.ops.wm.save_mainfile()
        _select_ids(self.select)
        _sync.clear()
        n = sum(1 for c in changes if c.get("apply") and c["op"] != "same")
        if errors:
            notify(f"Applied {n} change(s); {len(errors)} problem(s):\n" + "\n".join(errors[:12]), "ERROR")
        else:
            self._say("INFO", f"Synced: {n} change(s) applied in Blender and Unreal")
        return {"FINISHED"}

    def cancel(self, context):
        _sync.clear()


# ---------------------------------------------------------------------------
# Blender asset library mirroring the Unreal Content Browser
# ---------------------------------------------------------------------------


classes = (GMS_LevelChange, GMS_UL_level_changes, GAS_OT_level_pick, GAS_OT_level_sync)


def register():
    bpy.types.WindowManager.gms_level_changes = CollectionProperty(type=GMS_LevelChange)


def unregister():
    if hasattr(bpy.types.WindowManager, "gms_level_changes"):
        del bpy.types.WindowManager.gms_level_changes
