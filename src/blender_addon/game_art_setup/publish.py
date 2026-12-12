"""Publish from Blender, and which file linked assets come from.

Publish: save, export the open work file into a staging folder (here, on Blender's main thread), then hand it to
gms_core.publish (validation result, swap into Publish/<TASK>, Unreal update) in a worker thread.

Linked assets (layouts, the asset library): saved files always point at publishes. While Live update UE is on, the
open file shows work files instead: the links are switched after loading and switched back around each save."""
import os
import shutil

import bpy
from bpy.app.handlers import persistent
from bpy.props import StringProperty

from .common import (current_entity, current_task, forget_current, log, notify, project_root, props_dialog,
                     redraw, run_async, user_name)
from .export import export_actions_to, export_mesh_to, mesh_checks, the_armature
from .gms_core import layout, live, model, publish
from .gms_core.publish import STAGING_PREFIX
from .scene import find_export_collection

# ---------------------------------------------------------------------------
# Export of the open file into a staging folder (also used by background jobs)
# ---------------------------------------------------------------------------
def link_problems():
    """Warnings for linked files: missing, or a work file instead of a publish."""
    out = []
    for lib in bpy.data.libraries:
        p = os.path.abspath(bpy.path.abspath(lib.filepath))
        if not os.path.isfile(p):
            out.append(f"Missing linked file: {lib.filepath}")
        elif _work_task(p):
            out.append(f"Links a work file instead of a publish: {os.path.basename(p)}")
    return out


def export_open_file(entity_dir, task, out_dir):
    """Write the publish files of the open work file into out_dir.
    Returns {"files": [(name, path, role)], "validation": {"errors", "warnings"}, "source"}."""
    errors, warnings, files = [], [], []
    name = model.entity_name(entity_dir)
    kind = model.entity_kind(entity_dir)
    os.makedirs(out_dir, exist_ok=True)
    if kind == "asset" and task in ("MDL", "RIG"):
        coll = find_export_collection()
        if coll is None:
            errors.append("This file has no EXPORT_ collection.")
        else:
            e, w = mesh_checks(coll, coll.name.startswith("EXPORT_SK_"))
            errors += e
            warnings += w
            if not errors:
                out = export_mesh_to(coll, os.path.join(out_dir, coll.name[len("EXPORT_"):] + ".fbx"))
                if out:
                    files.append((os.path.basename(out), out, "mesh"))
                else:
                    errors.append("The FBX exporter wrote no file.")
    elif kind == "asset" and task == "ANIM":
        arm = the_armature(bpy.context)
        if arm is None:
            errors.append("The Animation file needs exactly one armature.")
        else:
            anims = export_actions_to(bpy.context, arm, name, os.path.join(out_dir, "Anim"))
            if not anims:
                errors.append("There are no actions to publish.")
            files += [("Anim/" + os.path.basename(p), p, "anim") for p in anims]
    warnings += link_problems()
    if not errors:
        blend = os.path.join(out_dir, f"{os.path.splitext(os.path.basename(bpy.data.filepath))[0]}.blend")
        with keep_publish_links():
            bpy.ops.wm.save_as_mainfile(filepath=blend, copy=True, relative_remap=True, compress=True,
                                        check_existing=False)
        files.insert(0, (os.path.basename(blend), blend, "blend"))
    return {"files": files, "validation": {"errors": errors, "warnings": warnings}, "source": bpy.data.filepath}


# ---------------------------------------------------------------------------
# Publish button
# ---------------------------------------------------------------------------
_busy = set()


class GAS_OT_publish(bpy.types.Operator):
    """Publish this task: save, check and export it, and make it the shared version that layouts, the asset
    library and Unreal use. Problems that would break Unreal stop the publish; smaller ones are listed"""
    bl_idname = "gameart.publish"
    bl_label = "Publish"

    comment: StringProperty(name="What changed", description="Optional note shown in GM's Screen's Activity")

    @classmethod
    def poll(cls, context):
        return bool(bpy.data.filepath) and bool(current_task())

    def invoke(self, context, event):
        return props_dialog(context, self, 420, f"Publish {current_task()}", "Publish")

    def execute(self, context):
        entity_dir, _ = current_entity()
        task = current_task()
        root = project_root()
        if not entity_dir or not task or not root:
            self.report({"ERROR"}, "Open a task's work file first")
            return {"CANCELLED"}
        if (entity_dir, task) in _busy:
            self.report({"WARNING"}, "This task is already publishing")
            return {"CANCELLED"}
        if bpy.data.is_dirty:
            bpy.ops.wm.save_mainfile()
        staging = publish.staging_dir(entity_dir, task)
        try:
            out = export_open_file(entity_dir, task, staging)
        except Exception as e:  # noqa: BLE001
            shutil.rmtree(staging, ignore_errors=True)
            self.report({"ERROR"}, f"Export failed: {e}")
            return {"CANCELLED"}
        _busy.add((entity_dir, task))
        comment, user = self.comment, user_name(root)
        label = f"{model.entity_name(entity_dir)} {model.TASK_LABELS.get(task, task)}"

        def work():
            try:
                return publish.publish_task(root, entity_dir, task, comment, user, exporter=lambda *_a: out, log=log)
            finally:
                shutil.rmtree(staging, ignore_errors=True)

        def done(res, err):
            _busy.discard((entity_dir, task))
            forget_current()
            redraw()
            if err is not None:
                notify(f"{label}: publish failed.\n{err}", "ERROR")
            elif not res.get("ok"):
                notify(f"{label}: not published.\n" + "\n".join(res.get("errors") or [res.get("message", "")]),
                       "ERROR")
            else:
                lines = [f"{label}: {res['message']}"] + ([res["unreal"]] if res.get("unreal") else [])
                notify("\n".join(lines), "INFO" if not res.get("warnings") else "ERROR")
        run_async(work, done)
        self.report({"INFO"}, f"Publishing {label}…")
        return {"FINISHED"}


def publishing(entity_dir, task):
    return (entity_dir, task) in _busy


# ---------------------------------------------------------------------------
# Linked assets: publish <-> work file
# ---------------------------------------------------------------------------
LINK_TASKS = ("MDL", "RIG")


def _work_task(path):
    """(entity_dir, task) when path is an asset's MDL / RIG work file, else None."""
    ed, task = model.task_of_path(path)
    return (ed, task) if ed and task in LINK_TASKS and model.entity_kind(ed) == "asset" else None


def _publish_task(path):
    """(entity_dir, task) when path is the .blend of an MDL / RIG publish, else None."""
    if not publish.is_publish_path(path) or STAGING_PREFIX in path:
        return None
    ed = model.find_entity_dir(path)
    parts = os.path.relpath(path, ed).replace("\\", "/").split("/")
    if len(parts) == 3 and parts[0] == layout.for_path(ed).publish and parts[1] in LINK_TASKS:
        return ed, parts[1]
    return None


def _lib_path(lib):
    return os.path.abspath(bpy.path.abspath(lib.filepath))


def _set_lib(lib, path, reload):
    lib.filepath = bpy.path.relpath(path) if bpy.data.filepath else path
    if reload:
        try:
            lib.reload()
        except Exception as e:  # noqa: BLE001
            log(f"Could not reload {path}: {e}")


def swap_links(live_on, reload=True):
    """Point linked MDL / RIG files at work files (live_on) or at publishes. Returns how many changed."""
    n = 0
    for lib in list(bpy.data.libraries):
        p = _lib_path(lib)
        if live_on:
            hit = _publish_task(p)
            target = model.existing_work_file(*hit) if hit else ""
        else:
            hit = _work_task(p)
            target = publish.published_file(hit[0], hit[1], "blend") if hit else ""
            if target and lib.get("gas_live_from"):
                del lib["gas_live_from"]
        if target and os.path.normcase(target) != os.path.normcase(p):
            if live_on:
                lib["gas_live_from"] = p
            _set_lib(lib, target, reload)
            n += 1
    return n


class keep_publish_links:
    """Context manager: the file is written with publish links even while Live shows work files."""

    def __enter__(self):
        self.swapped = []
        for lib in bpy.data.libraries:
            src = lib.get("gas_live_from")
            if src and os.path.isfile(src):
                self.swapped.append((lib, _lib_path(lib)))
                lib.filepath = bpy.path.relpath(src) if bpy.data.filepath else src
        return self

    def __exit__(self, *exc):
        for lib, p in self.swapped:
            lib.filepath = bpy.path.relpath(p) if bpy.data.filepath else p
        return False


_save_ctx = []


@persistent
def on_save_pre(*_a):
    ctx = keep_publish_links()
    ctx.__enter__()
    _save_ctx.append(ctx)


@persistent
def on_save_post(*_a):
    while _save_ctx:
        _save_ctx.pop().__exit__(None, None, None)


@persistent
def on_load_post(*_a):
    if live.enabled() and bpy.data.libraries:
        n = swap_links(True)
        if n:
            log(f"Live update UE: {n} linked asset(s) show work files")


def register():
    bpy.app.handlers.save_pre.append(on_save_pre)
    bpy.app.handlers.save_post.append(on_save_post)
    bpy.app.handlers.load_post.append(on_load_post)


def unregister():
    for lst, fn in ((bpy.app.handlers.save_pre, on_save_pre), (bpy.app.handlers.save_post, on_save_post),
                    (bpy.app.handlers.load_post, on_load_post)):
        if fn in lst:
            lst.remove(fn)


classes = (GAS_OT_publish,)
