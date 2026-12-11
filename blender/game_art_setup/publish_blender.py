"""Publishing and Plastic locks inside Blender (Game Art Setup 1.4). Nothing here asks the artist to publish:

- Opening a work file in a Plastic workspace checks it out, which takes the exclusive lock. If someone else has
  it, the Pipeline panel says "Read only: locked by <name>" and nothing is pushed to Unreal from this file.
- Linking an asset (Link Asset, the asset library) uses its published .blend (<asset>/Publish/MDL or RIG), so
  layouts only ever show published work. An asset without a publish yet is linked from its work file.
- Live: in your own layouts, assets you are editing right now (your pending changes in Plastic) are shown from
  your work file instead of the publish. Saving still writes the publish path into the layout, so teammates get
  the publish.
- The first save of a file you hold the lock on puts an Approved / Review task back to In Progress.

The publish itself happens after a Plastic check-in, in GM's Screen (publisher.py), never in this Blender.
"""
import os
import threading

import bpy
from bpy.app.handlers import persistent

from . import pipeline_core as pc
from . import plastic
from . import publish as pub

LOCK_STATE = {"file": "", "locked_by": "", "checked": False, "checked_out": False, "busy": False}
LIVE_PROP = "gms_publish_path"     # on a Library datablock: its publish path while it points at a work file
REOPEN_STATUSES = ("approved", "review", "delivered")


def log(msg):
    print(f"[Game Art Setup] {msg}")


def project_root(path):
    d = os.path.dirname(path)
    for _ in range(30):
        if os.path.isfile(os.path.join(d, ".gmscreen", "project.json")) or \
                os.path.isfile(os.path.join(d, pc.BLENDER_PROJECT_MARKER)):
            return d
        nd = os.path.dirname(d)
        if nd == d:
            return ""
        d = nd
    return ""


# ---------------------------------------------------------------------------
# What to link
# ---------------------------------------------------------------------------
def link_source(root, asset_dir):
    """(path, is_publish) of the .blend to link an asset from: the publish of RIG (skeletal) or MDL, else the
    latest work file; ("", False) if there is none."""
    data = pc.read_json(os.path.join(asset_dir, pc.ASSET_JSON), {}) or {}
    name = data.get("name") or os.path.basename(asset_dir)
    tasks = ("RIG", "MDL") if data.get("mesh_type", "static").lower() == "skeletal" else ("MDL",)
    for t in tasks:
        p = pub.published_file(root, asset_dir, t, role="blend")
        if p:
            return p, True
    for t in tasks:
        p = pc.latest_task_file(asset_dir, name, t)
        if p:
            return p, False
    return "", False


# ---------------------------------------------------------------------------
# Locks
# ---------------------------------------------------------------------------
def is_work_file(path):
    root = project_root(path)
    if not root:
        return False
    _ed, task = pub.task_of_path(root, path)
    return bool(task)


def read_only():
    """Someone else holds the lock on the open file."""
    return bool(LOCK_STATE["locked_by"]) and LOCK_STATE["file"] == bpy.data.filepath


def _check_lock(path):
    """Worker thread: check out the file, or find who holds it."""
    ok, owner, msg = plastic.checkout(path)
    return {"file": path, "locked_by": "" if ok else (owner or "someone"), "checked_out": ok, "msg": msg}


def start_lock_check():
    path = bpy.data.filepath
    LOCK_STATE.update({"file": path, "locked_by": "", "checked": False, "checked_out": False})
    if not path or not is_work_file(path) or not plastic.enabled(path) or LOCK_STATE["busy"]:
        LOCK_STATE["checked"] = True
        return
    LOCK_STATE["busy"] = True
    box = {}

    def work():
        try:
            box["r"] = _check_lock(path)
        except Exception as e:  # noqa: BLE001
            box["r"] = {"file": path, "locked_by": "", "checked_out": False, "msg": str(e)}

    th = threading.Thread(target=work, daemon=True)
    th.start()

    def poll():
        if th.is_alive():
            return 0.3
        LOCK_STATE["busy"] = False
        r = box.get("r") or {}
        if r.get("file") != bpy.data.filepath:
            return None
        LOCK_STATE.update({"locked_by": r.get("locked_by", ""), "checked_out": r.get("checked_out", False),
                           "checked": True})
        if LOCK_STATE["locked_by"]:
            _notify(f"Read only: {LOCK_STATE['locked_by']} is working on this file.\n"
                    "You can look, but your changes can't be checked in and nothing goes to Unreal.")
        for w in bpy.context.window_manager.windows:
            for a in w.screen.areas:
                a.tag_redraw()
        return None
    bpy.app.timers.register(poll, first_interval=0.3)


def _notify(text):
    def draw(self, _context):
        for line in text.split("\n"):
            self.layout.label(text=line)
    try:
        bpy.context.window_manager.popup_menu(draw, title="Plastic", icon="LOCKED")
    except Exception:  # noqa: BLE001
        log(text)


def reopen_task_on_save(path):
    """First save while holding the lock: an Approved / Review task goes back to In Progress."""
    root = project_root(path)
    ed, task = pub.task_of_path(root, path) if root else ("", "")
    if not ed or not task:
        return
    data = pc.read_json(pub.entity_json_path(ed), {}) or {}
    st = ((data.get("tasks") or {}).get(task) or {}).get("status", "")
    if st in REOPEN_STATUSES:
        try:
            pc.set_task(ed, task, status="wip")
            log(f"{task} was {st}; it is In Progress again (the last publish stays live until you check in)")
        except OSError:
            pass


# ---------------------------------------------------------------------------
# Live: your own edits in your own layouts
# ---------------------------------------------------------------------------
def _published_libraries(root):
    """{library: (asset_dir, task)} for linked libraries that are publishes."""
    out = {}
    for lib in bpy.data.libraries:
        p = os.path.abspath(bpy.path.abspath(lib.get(LIVE_PROP) or lib.filepath))
        if not pub.is_publish_path(root, p):
            continue
        parts = os.path.normpath(p).split(os.sep)
        if pub.PUBLISH_DIR not in parts:
            continue
        i = len(parts) - 1 - parts[::-1].index(pub.PUBLISH_DIR)
        if i + 1 >= len(parts):
            continue
        asset_dir, task = os.sep.join(parts[:i]), parts[i + 1]
        if os.path.isfile(os.path.join(asset_dir, pc.ASSET_JSON)):
            out[lib] = (asset_dir, task)
    return out


def swap_live_libraries():
    """Point publishes of assets you are editing (pending changes) at your work file. Runs cm once in a
    thread, then remaps on the main thread."""
    path = bpy.data.filepath
    root = project_root(path) if path else ""
    if not root or not plastic.enabled(root):
        return
    libs = _published_libraries(root)
    if not libs:
        return
    targets = {lib.name: v for lib, v in libs.items()}
    box = {}

    def work():
        try:
            box["pending"] = [os.path.normcase(p) for p in plastic.pending(plastic.workspace_root(root))]
        except Exception:  # noqa: BLE001
            box["pending"] = []

    th = threading.Thread(target=work, daemon=True)
    th.start()

    def apply():
        if th.is_alive():
            return 0.3
        if bpy.data.filepath == path:
            apply_live_swaps(targets, box.get("pending", []))
        return None
    bpy.app.timers.register(apply, first_interval=0.3)


def apply_live_swaps(targets, pending):
    """targets: {library name: (asset_dir, task)}; pending: normcased paths with pending changes."""
    for lib_name, (asset_dir, task) in targets.items():
        lib = bpy.data.libraries.get(lib_name)
        if lib is None:
            continue
        task_dir = os.path.normcase(os.path.join(asset_dir, task))
        mine = any(p.startswith(task_dir + os.sep) for p in pending)
        data = pc.read_json(os.path.join(asset_dir, pc.ASSET_JSON), {}) or {}
        work_file = pc.latest_task_file(asset_dir, data.get("name") or os.path.basename(asset_dir), task)
        if mine and work_file and not lib.get(LIVE_PROP):
            lib[LIVE_PROP] = lib.filepath
            lib.filepath = bpy.path.relpath(work_file) if bpy.data.filepath else work_file
            try:
                lib.reload()
                log(f"Live: {os.path.basename(work_file)} instead of its publish (you are editing it)")
            except Exception as e:  # noqa: BLE001
                lib.filepath = lib[LIVE_PROP]
                del lib[LIVE_PROP]
                log(f"Live swap failed for {lib_name}: {e}")
        elif not mine and lib.get(LIVE_PROP):
            lib.filepath = lib[LIVE_PROP]
            del lib[LIVE_PROP]
            try:
                lib.reload()
            except Exception:  # noqa: BLE001
                pass


_swapped_back = []


@persistent
def on_save_pre(*_a):
    """Save the publish paths, never a work file path, into the layout."""
    _swapped_back.clear()
    for lib in bpy.data.libraries:
        pp = lib.get(LIVE_PROP)
        if pp:
            _swapped_back.append((lib.name, lib.filepath, pp))
            lib.filepath = pp
            del lib[LIVE_PROP]


@persistent
def on_save_post(*_a):
    for name, live, pp in _swapped_back:
        lib = bpy.data.libraries.get(name)
        if lib is not None:
            lib.filepath = live
            lib[LIVE_PROP] = pp
    _swapped_back.clear()
    path = bpy.data.filepath
    if path and LOCK_STATE.get("checked_out") and LOCK_STATE.get("file") == path and not bpy.app.background:
        reopen_task_on_save(path)


@persistent
def on_load_post(*_a):
    if bpy.app.background:
        return
    start_lock_check()
    swap_live_libraries()


# ---------------------------------------------------------------------------
# Check in (Plastic) from Blender
# ---------------------------------------------------------------------------
CHECKIN_STATE = {"busy": False, "msg": "", "icon": "INFO", "watch": None}


def _redraw():
    try:
        for w in bpy.context.window_manager.windows:
            for a in w.screen.areas:
                a.tag_redraw()
    except (AttributeError, ReferenceError):
        pass


def can_check_in():
    path = bpy.data.filepath
    return bool(path) and is_work_file(path) and plastic.enabled(path) and not read_only()


def _watch_publish(root, ed, task, before):
    """After a check-in, tell the artist when the automatic publish has finished (or failed). Gives up
    after 15 minutes (GM's Screen may be closed: it catches up next time it starts)."""
    CHECKIN_STATE["watch"] = (ed, task)
    start = [0.0]

    def tick():
        if CHECKIN_STATE.get("watch") != (ed, task):
            return None
        start[0] += 5.0
        st = pub.state(ed, task)
        if st.get("time") != before or st.get("state") in ("failed", "waiting"):
            if st.get("state") == "failed":
                _notify(f"Publish failed: {st.get('message', '')[:200]}\n"
                        "The old publish stays in use. Fix the problem, save, then check in again.")
            elif st.get("state") == "waiting":
                _notify(st.get("message", "Waiting for someone to release a file in Unreal."))
            elif st.get("time"):
                CHECKIN_STATE.update(msg=f"Published #{st.get('version')}: the team and Unreal now use it",
                                     icon="CHECKMARK")
                _redraw()
            CHECKIN_STATE["watch"] = None
            return None
        if start[0] > 900:
            CHECKIN_STATE["watch"] = None
            return None
        return 5.0
    bpy.app.timers.register(tick, first_interval=5.0)


class GAS_OT_check_in(bpy.types.Operator):
    """Save, then send this task's files to Plastic so the team gets them. GM's Screen publishes the task
    automatically afterwards (the Blender asset library and Unreal pick up the new version)"""
    bl_idname = "gameart.check_in"
    bl_label = "Check In"

    comment: bpy.props.StringProperty(
        name="What did you change?",
        description="A short note for your team, shown in the task's history (e.g. 'Fixed UVs on the lid'). "
        "Leave empty for a generic note")

    @classmethod
    def poll(cls, context):
        if CHECKIN_STATE["busy"]:
            cls.poll_message_set("A check-in is already running")
            return False
        if not can_check_in():
            cls.poll_message_set("Only pipeline work files in a Plastic workspace can be checked in "
                                 "(and not while someone else has the file locked)")
            return False
        return True

    def invoke(self, context, event):
        self.comment = ""
        return context.window_manager.invoke_props_dialog(self, width=460, title="Check in to Plastic",
                                                          confirm_text="Check In")

    def draw(self, context):
        root = project_root(bpy.data.filepath)
        ed, task = pub.task_of_path(root, bpy.data.filepath)
        col = self.layout.column()
        col.label(text=f"{os.path.basename(ed)}  {pc.TASK_LABELS.get(task, task)}", icon="CHECKMARK")
        col.label(text="Saves this file, then sends the task folder and its status to Plastic.")
        col.label(text="It is published automatically: teammates and Unreal get it next.")
        col.prop(self, "comment")

    def execute(self, context):
        path = bpy.data.filepath
        root = project_root(path)
        ed, task = pub.task_of_path(root, path)
        if not ed or not task:
            self.report({"ERROR"}, "This file is not a task work file")
            return {"CANCELLED"}
        if bpy.data.is_dirty:
            bpy.ops.wm.save_mainfile()
        paths = pc.task_checkin_paths(ed, task)
        comment = self.comment.strip() or pc.default_checkin_comment(ed, task)
        before = pub.state(ed, task).get("time")
        CHECKIN_STATE.update(busy=True, msg="Checking in…", icon="SORTTIME")
        box = {}

        def work():
            try:
                box["cs"] = plastic.checkin_keep_lock(paths, comment, keep_open=path)
            except Exception as e:  # noqa: BLE001
                box["err"] = str(e)

        th = threading.Thread(target=work, daemon=True)
        th.start()

        def poll():
            if th.is_alive():
                return 0.5
            CHECKIN_STATE["busy"] = False
            if box.get("err"):
                CHECKIN_STATE.update(msg="Check-in failed (details in the popup)", icon="ERROR")
                _notify("Check-in failed:\n" + box["err"][:400] +
                        "\nNothing was lost: your file is saved. Try again, or check in from Plastic.")
            elif not box.get("cs"):
                CHECKIN_STATE.update(msg="Nothing new to check in", icon="INFO")
            else:
                CHECKIN_STATE.update(msg=f"Checked in (changeset {box['cs']}). Publishing…", icon="CHECKMARK")
                _watch_publish(root, ed, task, before)
            _redraw()
            return None
        bpy.app.timers.register(poll, first_interval=0.5)
        self.report({"INFO"}, "Checking in in the background. You can keep working.")
        return {"FINISHED"}


def draw_checkin(layout):
    """Check In button + the last result, for the Pipeline panel."""
    path = bpy.data.filepath
    if not path or not is_work_file(path) or not plastic.enabled(path):
        return
    row = layout.row()
    row.scale_y = 1.3
    row.operator("gameart.check_in", icon="EXPORT")
    if CHECKIN_STATE["msg"]:
        layout.label(text=CHECKIN_STATE["msg"], icon=CHECKIN_STATE["icon"])


def draw_status(layout):
    """One or two lines for the Pipeline panels."""
    path = bpy.data.filepath
    if not path or not is_work_file(path):
        return
    if read_only():
        layout.label(text=f"Read only: locked by {LOCK_STATE['locked_by']}", icon="LOCKED")
        return
    root = project_root(path)
    ed, task = pub.task_of_path(root, path)
    if not ed:
        return
    st = pub.state(ed, task)
    if st.get("state") == "failed":
        layout.label(text=f"Last publish failed: {st.get('message', '')}"[:90], icon="ERROR")
    elif st.get("state") == "waiting":
        layout.label(text=st.get("message", "")[:90], icon="TIME")
    elif st.get("time"):
        layout.label(text=f"Published #{st.get('version')} by {st.get('user', '?')}", icon="CHECKMARK")
    if plastic.enabled(path):
        layout.label(text="Saves stay on your PC. Check In shares them.", icon="INFO")


def register():
    bpy.utils.register_class(GAS_OT_check_in)
    for lst, h in ((bpy.app.handlers.load_post, on_load_post), (bpy.app.handlers.save_pre, on_save_pre),
                   (bpy.app.handlers.save_post, on_save_post)):
        if h not in lst:
            lst.append(h)


def unregister():
    for lst, h in ((bpy.app.handlers.load_post, on_load_post), (bpy.app.handlers.save_pre, on_save_pre),
                   (bpy.app.handlers.save_post, on_save_post)):
        if h in lst:
            lst.remove(h)
    bpy.utils.unregister_class(GAS_OT_check_in)
