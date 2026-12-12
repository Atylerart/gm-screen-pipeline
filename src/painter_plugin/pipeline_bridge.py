"""GM's Screen plugin for Adobe Substance 3D Painter (startup plugin).

Installed by GM's Screen (and by Blender's Send to Painter) into
    Documents/Adobe/Adobe Substance 3D Painter/python/startup/pipeline_bridge.py
with the shared gms_core package in python/modules.

- Blender's Send to Painter writes TEX/.pipeline/painter_job.json and calls run_job() through remote scripting
  (Painter running) or starts Painter with PIPELINE_PAINTER_JOB=<job>, picked up by start_plugin().
- run_job(): new project from <Asset>_low.fbx (DirectX normals, per-fragment tangents, texture size from asset.json),
  high-poly bake matched by _low / _high names, saved as TEX/<Asset>.spp. An existing .spp is opened, its mesh
  reloaded (strokes kept) and baked again. A job with "mode": "open" (Unreal's Edit in Substance) only opens it.
- Each save exports T_<Set>_BC / _N / _ORM (+ _E) to <asset>/.local/Textures (Blender reloads them live) and, while
  Live update UE is on, sends them to this person's open Unreal.
- File menu: GM's Screen: Export Textures, Publish Textures (the shared version Unreal and the team use), and the
  Live update UE switch (the same switch as in Blender and GM's Screen).

Painter locks the project while its save events run (ProjectError "The project is locked" if a handler touches it),
so handlers only schedule work (_later), retried every 0.5 s for up to 30 s.
"""
import json
import os
import threading
import traceback
from datetime import datetime

import substance_painter.baking as baking
import substance_painter.event as event
import substance_painter.export as export
import substance_painter.logging as log
import substance_painter.project as project
import substance_painter.textureset as textureset
import substance_painter.ui as ui

try:
    from substance_painter.exception import ProjectError
except ImportError:  # keep working if the module moves; any error is then retried like a lock
    ProjectError = RuntimeError

try:
    from PySide6 import QtCore, QtGui, QtWidgets
    QAction = QtGui.QAction
except ImportError:  # older Painter builds
    from PySide2 import QtCore, QtGui, QtWidgets
    QAction = QtWidgets.QAction

try:        # GM's Screen's shared package (python/modules/gms_core): Publish, Live update UE, asset.json
    from gms_core import live, model, publish
    from gms_core import project as gproject
except Exception:  # noqa: BLE001  (plugin copied without GM's Screen: export only)
    live = model = publish = gproject = None

PLUGIN_VERSION = "2.0.0"
CHANNEL = "GM's Screen"
JOB_ENV = "PIPELINE_PAINTER_JOB"
PIPELINE_DIR = ".pipeline"
JOB_FILE = "painter_job.json"

RETRY_MS = 500
RETRY_MAX = 60          # 60 x 0.5 s = 30 s

_state = {"job": None, "step": None, "actions": [], "export_pending": False}


def _info(msg):
    log.info(f"[{CHANNEL}] {msg}")


def _warn(msg):
    log.warning(f"[{CHANNEL}] {msg}")


def _norm(p):
    return os.path.normcase(os.path.normpath(p)) if p else ""


def _read_job(path):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def _job_for_open_project():
    """Find the job file next to the open .spp (TEX/.pipeline/painter_job.json)."""
    try:
        spp = project.file_path()
    except Exception:
        return None
    if not spp:
        return None
    path = os.path.join(os.path.dirname(spp), PIPELINE_DIR, JOB_FILE)
    if os.path.isfile(path):
        try:
            return _read_job(path)
        except (OSError, ValueError):
            return None
    return None


# ---------------------------------------------------------------------------
# Deferred execution (the project is locked inside save events)
# ---------------------------------------------------------------------------
def _retryable(err):
    msg = str(err).lower()
    return "lock" in msg or "busy" in msg


def _later(fn, what, done=None, attempt=0, delay=0):
    """Run fn() after the current event handler returns and Painter is not busy.
    Retries while the project is locked or busy. done() runs once fn finished or gave up."""
    def finish():
        if done:
            try:
                done()
            except Exception:
                _warn(traceback.format_exc())

    def run():
        try:
            fn()
        except ProjectError as e:
            if _retryable(e) and attempt < RETRY_MAX:
                _later(fn, what, done, attempt + 1, RETRY_MS)
                return
            _warn(f"{what} failed: {e}")
        except Exception:
            _warn(f"{what} failed:\n{traceback.format_exc()}")
        finish()

    def when_free():
        try:
            project.execute_when_not_busy(run)
        except Exception:
            run()

    QtCore.QTimer.singleShot(delay, when_free)


# ---------------------------------------------------------------------------
# Entry point called from Blender (remote scripting) or at startup
# ---------------------------------------------------------------------------
def run_job(job_path):
    try:
        job = _read_job(job_path)
    except (OSError, ValueError) as e:
        _warn(f"Cannot read job {job_path}: {e}")
        return "error"
    _state["job"] = job
    spp = job["spp"]

    if job.get("mode") == "open":
        return _open_only(spp)

    if project.is_open():
        current = project.file_path()
        if current and _norm(current) == _norm(spp):
            _reload_mesh(job)
            return "reloading mesh"
        _message(f"Another project is open:\n{current or '(unsaved)'}\n\n"
                 f"Save and close it, then click Send to Painter again.")
        return "busy"

    if os.path.isfile(spp):
        _state["step"] = "open_then_reload"
        project.open(spp)
        return "opening"

    settings = project.Settings(
        normal_map_format=project.NormalMapFormat.DirectX,
        tangent_space_mode=project.TangentSpace.PerFragment,
        default_texture_resolution=int(job.get("texture_size", 2048)),
        export_path=job["export_dir"],
        import_cameras=False,
    )
    _state["step"] = "created"
    project.create(mesh_file_path=job["low"], settings=settings)
    return "creating"


def _open_only(spp):
    """Unreal's Edit in Substance: open the .spp as it is (no mesh reload, no bake)."""
    if not os.path.isfile(spp):
        _message(f"The Painter project does not exist:\n{spp}")
        return "missing"
    if project.is_open():
        current = project.file_path()
        if current and _norm(current) == _norm(spp):
            _bring_to_front()
            return "already open"
        try:
            dirty = project.needs_saving()
        except Exception:
            dirty = True
        if dirty:
            _message(f"Another project has unsaved changes:\n{current or '(unsaved)'}\n\n"
                     f"Save or close it, then use Edit in Substance again.")
            return "busy"
        project.close()
    _state["step"] = None
    project.open(spp)
    _bring_to_front()
    return "opening"


def _bring_to_front():
    try:
        w = ui.get_main_window()
        w.showNormal() if w.isMinimized() else None
        w.raise_()
        w.activateWindow()
    except Exception:
        pass


def _on_edition_entered(_e):
    step, job = _state.get("step"), _state.get("job")
    _state["step"] = None
    if not job:
        return
    if step == "created":
        _later(lambda: _setup_and_bake(job, save_as=job["spp"]), "Bake setup")
    elif step == "open_then_reload":
        _later(lambda: _reload_mesh(job), "Mesh reload")


def _reload_mesh(job):
    def done(status):
        if status == project.ReloadMeshStatus.SUCCESS:
            _info("Mesh reloaded")
            _later(lambda: _setup_and_bake(job, save_as=None), "Bake setup")
        else:
            _warn("Mesh reload failed; see the log")

    settings = project.MeshReloadingSettings(import_cameras=False, preserve_strokes=True)
    project.reload_mesh(job["low"], settings, done)


# ---------------------------------------------------------------------------
# Baking
# ---------------------------------------------------------------------------
def _setup_and_bake(job, save_as):
    high = job.get("high")
    size = int(job.get("texture_size", 2048))
    log2 = max(7, min(13, size.bit_length() - 1))
    sets = textureset.all_texture_sets()
    if not high or not os.path.isfile(high):
        _info("No high-poly mesh; skipping bake")
        _save(save_as)
        return
    url = QtCore.QUrl.fromLocalFile(high).toString()
    for ts in sets:
        params = baking.BakingParameters.from_texture_set_name(ts.name())
        common = params.common()
        values = {common["OutputSize"]: (log2, log2), common["HipolyMesh"]: url}
        # Match high to low by _low/_high names (Painter's "By Mesh Name").
        try:
            prop = common["FilterMethod"]
            values[prop] = prop.enum_value("By Mesh Name")
        except Exception:
            _warn("Could not set bake matching to 'By Mesh Name'; set it in the Baking window")
        baking.BakingParameters.set(values)
        try:
            baking.set_textures_to_bake(ts, None)  # all texture sets
        except Exception:
            pass
    _state["after_bake_save"] = save_as
    _info("Baking all texture sets")
    baking.bake_selected_textures_async()


def _on_bake_ended(e):
    save_as = _state.pop("after_bake_save", None)
    _info(f"Bake finished: {getattr(e, 'status', '?')}")
    _later(lambda: _save(save_as), "Save after bake")


def _save(save_as):
    """Raises ProjectError while Painter is busy/locked; call through _later."""
    if save_as:
        project.save_as(save_as, project.ProjectSaveMode.Full)
        _info(f"Saved {save_as}")
    elif project.needs_saving():
        project.save(project.ProjectSaveMode.Incremental)


# ---------------------------------------------------------------------------
# Export (T_<Set>_BC / _N / _ORM / _E, UE5 convention, DirectX normals)
# ---------------------------------------------------------------------------
def _ch(dest, src_type, src_name, src_ch="L"):
    return {"destChannel": dest, "srcChannel": src_ch, "srcMapType": src_type, "srcMapName": src_name}


def _preset(name, emissive):
    maps = [
        {"fileName": "T_$textureSet_BC",
         "channels": [_ch(c, "documentMap", "basecolor", c) for c in "RGB"]},
        {"fileName": "T_$textureSet_N",
         "channels": [_ch(c, "virtualMap", "Normal_DirectX", c) for c in "RGB"]},
        {"fileName": "T_$textureSet_ORM",
         "channels": [_ch("R", "virtualMap", "AO_Mixed"),
                      _ch("G", "documentMap", "roughness"),
                      _ch("B", "documentMap", "metallic")]},
    ]
    if emissive:
        maps.append({"fileName": "T_$textureSet_E",
                     "channels": [_ch(c, "documentMap", "emissive", c) for c in "RGB"]})
    for m in maps:
        m["parameters"] = {"fileFormat": "png", "bitDepth": "8", "dithering": True,
                           "paddingAlgorithm": "infinite"}
    return {"name": name, "maps": maps}


def _has_emissive(ts):
    try:
        stack = ts.get_stack()
        return stack.has_channel(textureset.ChannelType.Emissive)
    except Exception:
        return False


def export_textures(job=None, push=True):
    job = job or _job_for_open_project() or _state.get("job")
    if not project.is_open():
        _warn("No project open")
        return
    if not job:
        _warn("No pipeline job for this project; use Send to Painter from Blender first")
        return
    export_list = []
    for ts in textureset.all_texture_sets():
        export_list.append({"rootPath": ts.name(),
                            "exportPreset": "UE5_E" if _has_emissive(ts) else "UE5"})
    config = {
        "exportPath": job["export_dir"],
        "exportShaderParams": False,
        "defaultExportPreset": "UE5",
        "exportPresets": [_preset("UE5", False), _preset("UE5_E", True)],
        "exportList": export_list,
        "exportParameters": [{"parameters": {"paddingAlgorithm": "infinite"}}],
    }
    os.makedirs(job["export_dir"], exist_ok=True)
    result = export.export_project_textures(config)
    files = []
    try:
        for paths in result.textures.values():
            files.extend(paths)
    except Exception:
        pass
    stamp = os.path.join(job["pipeline_dir"], "last_export.json")
    try:
        os.makedirs(job["pipeline_dir"], exist_ok=True)
        tmp = stamp + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"time": datetime.now().isoformat(timespec="seconds"),
                       "status": str(getattr(result, "status", "")), "files": files}, f, indent=2)
        os.replace(tmp, stamp)
    except OSError as e:
        _warn(f"Could not write {stamp}: {e}")
    _info(f"Exported {len(files)} texture(s) to {job['export_dir']}")
    _update_asset_json(job)
    if push:
        _push_textures(job)


def _asset_dir(job):
    return job.get("asset_dir") or (model.find_asset_dir(job.get("spp", "")) if model else "")


def _root(job):
    return job.get("project_root") or (gproject.find_root(_asset_dir(job)) if gproject else "")


def _in_thread(work, done, poll_ms=500):
    """work() in a worker thread, done(result, error) back on the UI thread."""
    box = {}

    def run():
        try:
            box["res"] = work()
        except Exception as e:  # noqa: BLE001
            box["err"] = e
            _warn(traceback.format_exc())

    th = threading.Thread(target=run, daemon=True)
    th.start()

    def poll():
        if th.is_alive():
            QtCore.QTimer.singleShot(poll_ms, poll)
            return
        done(box.get("res"), box.get("err"))
    QtCore.QTimer.singleShot(poll_ms, poll)
    return th


def _push_textures(job):
    """Live update UE: reimport the exported textures into this person's open Unreal Editor."""
    if live is None or not live.enabled():
        return
    asset_dir, root = _asset_dir(job), _root(job)
    if not asset_dir or not root or not gproject.roundtrip_prefs(root).get("auto_push_textures", True):
        return
    if _state.get("pushing"):
        _state["push_again"] = True
        return
    _state["pushing"] = True
    lines = []

    def done(res, err):
        _state["pushing"] = False
        res = res or {}
        if err is not None:
            _warn(f"Sending textures to Unreal failed: {err}")
        elif res.get("silent"):
            _info("Unreal isn't open: textures not sent")
        elif res.get("ok"):
            _info("Textures updated in your Unreal")
        else:
            _warn(f"Sending textures to Unreal failed: {res.get('error')}")
        if _state.pop("push_again", False):
            _push_textures(job)
    _in_thread(lambda: live.push_work(root, asset_dir, ("textures",), log=lines.append, quiet=True), done)


def _update_asset_json(job):
    """TEX task: file = the .spp, Not Started / Ready -> In Progress."""
    asset_dir = _asset_dir(job)
    if not asset_dir or model is None:
        return
    try:
        model.set_task(asset_dir, "TEX", "wip" if _tex_status(asset_dir) in ("", "not_started", "ready") else None,
                       job.get("spp") or None)
    except Exception as e:  # noqa: BLE001
        _warn(f"Could not update {asset_dir}: {e}")


def _tex_status(asset_dir):
    return ((model.entity_data(asset_dir).get("tasks") or {}).get("TEX") or {}).get("status", "")


# ---------------------------------------------------------------------------
# Publish (File > GM's Screen: Publish Textures)
# ---------------------------------------------------------------------------
def publish_textures():
    """Export, then publish the textures (validation, Publish/TEX, Unreal update)."""
    job = _job_for_open_project()
    if not job or publish is None:
        _message("This project isn't a pipeline project, or GM's Screen isn't installed.\n"
                 "Send to Painter from Blender first.")
        return
    if _state.get("publishing"):
        return
    comment, ok = QtWidgets.QInputDialog.getText(ui.get_main_window(), "Publish Textures",
                                                 "What changed (optional):")
    if not ok:
        return

    def go():
        if project.needs_saving():
            project.save(project.ProjectSaveMode.Incremental)
        export_textures(job, push=False)
        asset_dir, root = _asset_dir(job), _root(job)
        _state["publishing"] = True
        _info("Publishing textures…")

        def done(res, err):
            _state["publishing"] = False
            if err is not None:
                _message(f"Publish failed: {err}")
            elif not res.get("ok"):
                _message("Not published:\n" + "\n".join(res.get("errors") or [res.get("message", "")]))
            else:
                _message(res["message"] + (f"\n{res['unreal']}" if res.get("unreal") else ""))
        _in_thread(lambda: publish.publish_task(root, asset_dir, "TEX", comment, log=_info), done)
    _later(go, "Publish")


def _toggle_live(on):
    if live is None:
        return

    def done(msg, err):
        _message(str(err) if err is not None else msg)
        _sync_live_action()
    _in_thread(lambda: live.set_enabled(on, log=_info), done)


def _sync_live_action():
    a = _state.get("live_action")
    if a is not None and live is not None:
        a.blockSignals(True)
        a.setChecked(live.enabled())
        a.blockSignals(False)


def _on_saved(_e):
    """Export after every save. Never touch the project here: it is locked until this returns."""
    if _state.get("export_pending"):
        return  # an export is already queued; it exports the latest state

    def run():
        job = _job_for_open_project()
        if job and job.get("auto_export_on_save", True):
            export_textures(job)

    def done():
        _state["export_pending"] = False

    _state["export_pending"] = True
    _later(run, "Export after save", done)


# ---------------------------------------------------------------------------
# UI / plugin lifecycle
# ---------------------------------------------------------------------------
def _message(text):
    try:
        QtWidgets.QMessageBox.information(ui.get_main_window(), "GM's Screen", text)
    except Exception:
        _warn(text)


def start_plugin():
    event.DISPATCHER.connect_strong(event.ProjectEditionEntered, _on_edition_entered)
    event.DISPATCHER.connect_strong(event.BakingProcessEnded, _on_bake_ended)
    event.DISPATCHER.connect_strong(event.ProjectSaved, _on_saved)
    def add(label, fn, checkable=False):
        try:
            action = QAction(label)
            action.setCheckable(checkable)
            (action.toggled if checkable else action.triggered).connect(fn)
            ui.add_action(ui.ApplicationMenu.File, action)
            _state["actions"].append(action)
            return action
        except Exception:  # noqa: BLE001
            _warn(f"Could not add the File menu item {label}")
            return None
    add("GM's Screen: Export Textures", lambda: _later(export_textures, "Export textures"))
    add("GM's Screen: Publish Textures", publish_textures)
    if live is not None:
        _state["live_action"] = add("GM's Screen: Live update UE", _toggle_live, checkable=True)
        _sync_live_action()
    job_path = os.environ.pop(JOB_ENV, "")
    if job_path:
        QtCore.QTimer.singleShot(2000, lambda: run_job(job_path))
    _info(f"GM's Screen plugin {PLUGIN_VERSION} loaded")


def close_plugin():
    for cls, cb in ((event.ProjectEditionEntered, _on_edition_entered),
                    (event.BakingProcessEnded, _on_bake_ended),
                    (event.ProjectSaved, _on_saved)):
        try:
            event.DISPATCHER.disconnect(cls, cb)
        except Exception:
            pass
    for a in _state["actions"]:
        try:
            ui.delete_ui_element(a)
        except Exception:
            pass
    _state["actions"].clear()


if __name__ == "__main__":
    start_plugin()
