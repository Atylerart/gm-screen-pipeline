"""Game Art Setup bridge for Adobe Substance 3D Painter (startup plugin).

Installed automatically by the Blender add-on into
    Documents/Adobe/Adobe Substance 3D Painter/python/startup/pipeline_bridge.py

What it does
- Blender's "Send to Painter" writes TEX/.pipeline/painter_job.json and either
  calls run_job() through remote scripting (Painter already running) or launches
  Painter with PIPELINE_PAINTER_JOB=<job path>, which start_plugin() picks up.
- run_job(): new project from <Asset>_low.fbx (DirectX normals, per-fragment
  tangents, texture size from asset.json), high-poly bake matched by _low/_high
  names, save as TEX/<Asset>.spp. If that .spp exists it is opened and its mesh
  reloaded (strokes preserved) and the bake re-run.
- Saving the project (Ctrl+S) exports T_<TextureSet>_BC / _N / _ORM (+ _E when
  the set has an Emissive channel) to <asset>/.local/Textures and writes
  TEX/.pipeline/last_export.json, which Blender watches to reload textures.
- File menu: "Pipeline: Export Textures" does the same export on demand.

Painter keeps the project locked while its save events (ProjectAboutToSave /
ProjectSaved) run, and the API raises ProjectError "The project is locked" if a
handler touches the project. So every handler only schedules its work (_later):
it runs after the event returns, when Painter is not busy, and is retried every
0.5 s (up to 30 s) while the project is still locked or busy.

v1.1.1: fixes "The project is locked" when exporting on save (Painter 12.2).
v1.2.0: round trip with Unreal. A job with "mode": "open" (Unreal's Edit in Substance) only opens the .spp.
After the export on save, the textures are pushed to the open Unreal Editor (same texture assets, so material
instances keep them), when the project allows it (GM's Screen > Settings > Project > Round trip). Needs the
shared module gms_rt in Painter's python/modules folder (GM's Screen installs it).
v1.3.0: Plastic locks. Opening a pipeline .spp checks it out (exclusive lock); if someone else has it, a message
says so and nothing is pushed to Unreal from this Painter. Saves update only YOUR Unreal (live); the team gets
the textures when you check in, through GM's Screen's publish.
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

try:
    from gms_rt import roundtrip as _rt
except Exception:  # GM's Screen not installed: no push to Unreal
    _rt = None
try:
    from gms_rt import plastic as _plastic
except Exception:  # GM's Screen older than 1.5: no locks
    _plastic = None

PLUGIN_VERSION = "1.3.0"
CHANNEL = "Pipeline"
JOB_ENV = "PIPELINE_PAINTER_JOB"
PIPELINE_DIR = ".pipeline"
JOB_FILE = "painter_job.json"

RETRY_MS = 500
RETRY_MAX = 60          # 60 x 0.5 s = 30 s

_state = {"job": None, "step": None, "actions": [], "export_pending": False, "locked_by": "", "lock_file": ""}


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


def _check_lock():
    """Check out the open .spp in Plastic (worker thread), or tell who has it."""
    if _plastic is None:
        return
    try:
        spp = project.file_path() or ""
    except Exception:
        spp = ""
    _state["locked_by"], _state["lock_file"] = "", spp
    if not spp or not _plastic.enabled(spp) or os.path.basename(os.path.dirname(spp)).upper() != "TEX":
        return
    box = {}

    def work():
        try:
            ok, owner, _msg = _plastic.checkout(spp)
            box["owner"] = "" if ok else (owner or "someone")
        except Exception as e:
            box["owner"] = ""
            _warn(f"Plastic check-out failed: {e}")

    th = threading.Thread(target=work, daemon=True)
    th.start()

    def poll():
        if th.is_alive():
            QtCore.QTimer.singleShot(300, poll)
            return
        _state["locked_by"] = box.get("owner", "")
        if _state["locked_by"]:
            _message(f"Read only: {_state['locked_by']} is working on this project.\n"
                     "Your changes can't be checked in, and nothing is pushed to Unreal from here.")
    QtCore.QTimer.singleShot(300, poll)


def _read_only():
    try:
        return bool(_state["locked_by"]) and _state["lock_file"] == (project.file_path() or "")
    except Exception:
        return False


def _on_edition_entered(_e):
    QtCore.QTimer.singleShot(0, _check_lock)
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


def export_textures(job=None):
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
    _push_textures(job)


def _push_textures(job):
    """Reimport the exported textures in the open Unreal Editor (worker thread; result polled on the UI thread)."""
    if _rt is None or _read_only():
        return
    asset_dir = os.path.dirname(os.path.dirname(job["export_dir"]))
    root = job.get("project_root") or ""
    if not root:
        try:
            root = _rt.pc.find_project_root(asset_dir) or ""
        except Exception:
            root = ""
    if not root or not _rt.prefs(root).get("auto_push_textures", True):
        return
    if _state.get("push_thread") and _state["push_thread"].is_alive():
        _state["push_again"] = True
        return
    box = {"lines": []}

    def work():
        try:
            box["res"] = _rt.push_asset(root, asset_dir, ("textures",), log=box["lines"].append)
        except Exception as e:
            box["err"] = e

    th = threading.Thread(target=work, daemon=True)
    _state["push_thread"] = th
    th.start()

    def poll():
        if th.is_alive():
            QtCore.QTimer.singleShot(500, poll)
            return
        err, res = box.get("err"), box.get("res") or {}
        if err is not None:
            msg = str(err)
            if "No Unreal Editor" in msg:
                _info("Unreal is not open: textures not pushed")
            else:
                _warn(f"Push to Unreal failed: {msg}")
        elif res.get("ok"):
            _info("Textures updated in your Unreal (the team gets them when you check in)")
            _record_live_push(asset_dir)
        else:
            _warn(f"Push to Unreal failed: {res.get('error')}")
        if _state.pop("push_again", False):
            _push_textures(job)
    QtCore.QTimer.singleShot(500, poll)


def _record_live_push(asset_dir):
    """GM's Screen puts your Unreal back to the publish if these changes are undone in Plastic."""
    if _rt is None or _plastic is None or not _plastic.enabled(asset_dir):
        return
    try:
        p = os.path.join(_rt.app_data_dir(), "live_pushes.json")
        data = _rt.read_json(p, {}) or {}
        data[os.path.normpath(asset_dir)] = {"time": datetime.now().astimezone().isoformat(timespec="seconds"),
                                             "task": "TEX"}
        _rt.write_json(p, data)
    except Exception as e:
        _warn(f"Could not record the live push: {e}")


def _update_asset_json(job):
    """Record the TEX task in asset.json (same rules as pipeline_core.set_task): file = the .spp,
    status Not Started/Ready -> In Progress. Other fields (assignee etc.) are kept."""
    asset_dir = os.path.dirname(os.path.dirname(job["export_dir"]))   # <asset>/.local/Textures
    path = os.path.join(asset_dir, "asset.json")
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        now = datetime.now().astimezone().isoformat(timespec="seconds")
        t = data.setdefault("tasks", {}).setdefault("TEX", {"status": "not_started", "assignee": "",
                                                             "file": "", "updated": ""})
        if t.get("status", "not_started") in ("not_started", "ready"):
            t["status"] = "wip"
        if job.get("spp"):
            t["file"] = os.path.relpath(job["spp"], asset_dir).replace("\\", "/")
        t["updated"] = now
        data["updated"] = now
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8", newline="\n") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
            f.write("\n")
        os.replace(tmp, path)
    except (OSError, ValueError) as e:
        _warn(f"Could not update {path}: {e}")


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
        QtWidgets.QMessageBox.information(ui.get_main_window(), "Pipeline", text)
    except Exception:
        _warn(text)


def start_plugin():
    event.DISPATCHER.connect_strong(event.ProjectEditionEntered, _on_edition_entered)
    event.DISPATCHER.connect_strong(event.BakingProcessEnded, _on_bake_ended)
    event.DISPATCHER.connect_strong(event.ProjectSaved, _on_saved)
    try:
        action = QAction("Pipeline: Export Textures")
        action.triggered.connect(lambda: _later(export_textures, "Export textures"))
        ui.add_action(ui.ApplicationMenu.File, action)
        _state["actions"].append(action)
    except Exception:
        _warn("Could not add the File menu action")
    job_path = os.environ.pop(JOB_ENV, "")
    if job_path:
        QtCore.QTimer.singleShot(2000, lambda: run_job(job_path))
    _info(f"Pipeline bridge {PLUGIN_VERSION} loaded")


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
