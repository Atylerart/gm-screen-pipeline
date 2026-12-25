"""GM's Screen plugin for Adobe Substance 3D Painter (startup plugin).

Installed by GM's Screen (and by Blender's Open in Painter) into
    Documents/Adobe/Adobe Substance 3D Painter/python/startup/pipeline_bridge.py
with the shared gms_core package in python/modules.

- Blender's Open in Painter writes <asset>/.pipeline/painter_job.json and calls run_job() through remote scripting
  (Painter running) or starts Painter with PIPELINE_PAINTER_JOB=<job>, picked up by start_plugin().
- run_job(): an existing <asset>/<Asset>.spp is only opened, exactly as it was saved (no mesh reload, no bake, never
  rewritten). Only when there is no .spp yet: new project from <Asset>_low.fbx (DirectX normals, per-fragment
  tangents, texture size from asset.json), high-poly bake matched by _low / _high names, saved as <Asset>.spp.
- Each save exports T_<Set>_BC / _N / _ORM (+ _E) to <asset>/.local/Textures (Blender's preview reloads them).
  A texture set with an Opacity channel exports it in the BaseColor alpha.
- File menu: GM's Screen: Export Textures, Publish Textures (into the asset's Export folder and your Unreal; check
  Export in to share it).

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

try:        # GM's Screen's shared package (python/modules/gms_core): Publish, asset.json
    from gms_core import model, publish
    from gms_core import project as gproject
except Exception:  # noqa: BLE001  (plugin copied without GM's Screen: export only)
    model = publish = gproject = None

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
    """Find the job file next to the open .spp (<asset>/.pipeline/painter_job.json)."""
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

    if job.get("mode") == "open" or os.path.isfile(spp):
        return _open_only(spp)               # an existing project is never remade, reloaded or baked over

    if project.is_open():
        current = project.file_path()
        _message(f"Another project is open:\n{current or '(unsaved)'}\n\n"
                 f"Save and close it, then click Open in Painter again.")
        return "busy"

    settings = project.Settings(
        normal_map_format=project.NormalMapFormat.DirectX,
        tangent_space_mode=project.TangentSpace.PerFragment,
        default_texture_resolution=int(job.get("texture_size", 2048)),
        export_path=job["export_dir"],
        import_cameras=False,
    )
    kept = keep_existing_textures(job["export_dir"])
    if kept:
        _message(f"This asset already had textures that no Painter project made ({', '.join(kept['files'][:4])}"
                 f"{'…' if len(kept['files']) > 4 else ''}).\n\nThey were moved, unchanged, to\n{kept['folder']}\n"
                 f"so the new Painter project's exports can't replace them.")
    _state["step"] = "created"
    project.create(mesh_file_path=job["low"], settings=settings)
    return "creating"


def keep_existing_textures(export_dir):
    """Before a NEW Painter project exports for the first time: textures already in its export folder (made some
    other way, e.g. baked in Blender) are moved into <export folder>/Kept_<date_time>/, never written over.
    Returns {"folder", "files"} or None when there were none."""
    try:
        names = sorted(f for f in os.listdir(export_dir)
                       if f.lower().startswith("t_") and os.path.isfile(os.path.join(export_dir, f)))
    except OSError:
        return None
    if not names:
        return None
    folder = os.path.join(export_dir, f"Kept_{datetime.now():%Y%m%d_%H%M%S}")
    os.makedirs(folder, exist_ok=True)
    moved = []
    for f in names:
        try:
            os.replace(os.path.join(export_dir, f), os.path.join(folder, f))
            moved.append(f)
        except OSError as e:
            _warn(f"Could not keep {f}: {e}")
    _info(f"Kept {len(moved)} existing texture(s) in {folder}")
    return {"folder": folder, "files": moved}


def _open_only(spp):
    """Open the .spp as it is (no mesh reload, no bake, nothing saved)."""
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
                     f"Save or close it, then open {os.path.basename(spp)} again.")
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
        if ts.name() in (job.get("bake_opacity") or []):
            _setup_opacity_bake(ts, params)
    _state["after_bake_save"] = save_as
    _info("Baking all texture sets")
    baking.bake_selected_textures_async()


# Card ray settings for "Painter: bake Opacity map from High mesh" (Blender, per material): thin cards only pick up
# their own high pieces. Painter's default distance is 0.01 (relative to the bounding box).
OPACITY_RAY_DISTANCE = 0.02


def _param_key(params, *names):
    """A baking parameter by one of its names (spaces and case ignored), or None."""
    want = {n.replace(" ", "").lower() for n in names}
    for k in list(params.keys()):
        if str(k).replace(" ", "").lower() in want:
            return params[k]
    return None


def _setup_opacity_bake(ts, params):
    """For a texture set Blender marked "bake Opacity map from High mesh": an Opacity channel (exported in the
    BaseColor alpha), the Opacity baker on, backfaces ignored, short ray distances. Each step that fails is reported."""
    name = ts.name()
    try:
        stack = ts.get_stack()
        if not stack.has_channel(textureset.ChannelType.Opacity):
            stack.add_channel(textureset.ChannelType.Opacity, textureset.ChannelFormat.L8)
        _info(f"{name}: Opacity channel added")
    except Exception as e:  # noqa: BLE001
        _warn(f"{name}: could not add the Opacity channel ({e}); add it in Texture Set Settings")
    try:
        usage = getattr(baking, "MeshMapUsage", None) or textureset.MeshMapUsage
        params.set_baker_enabled(usage.Opacity, True)
        _info(f"{name}: Opacity baker on")
    except Exception as e:  # noqa: BLE001
        _warn(f"{name}: could not turn on the Opacity baker ({e}); tick Opacity in the Baking window")
    common = params.common()
    values, missing = {}, []
    for names, value in ((("IgnoreBackface", "Ignore Backface"), True),
                         (("MaxFrontal", "Max Frontal Distance", "MaxHeight"), OPACITY_RAY_DISTANCE),
                         (("MaxRear", "Max Rear Distance", "MaxDepth"), OPACITY_RAY_DISTANCE)):
        prop = _param_key(common, *names)
        if prop is None:
            missing.append(names[1])
        else:
            values[prop] = value
    if values:
        baking.BakingParameters.set(values)
    if missing:
        _warn(f"{name}: set {', '.join(missing)} in the Baking window (not found in this Painter version)")
    _info(f"{name}: to see the cut-out in Painter's viewport, pick a shader with alpha test in Shader Settings "
          f"(the Python API can't change a texture set's shader)")


def _on_bake_ended(e):
    save_as = _state.pop("after_bake_save", None)
    _info(f"Bake finished: {getattr(e, 'status', '?')}")
    _later(lambda: _save(save_as), "Save after bake")


def _save(save_as):
    """Raises ProjectError while Painter is busy/locked; call through _later."""
    if save_as:
        if os.path.exists(save_as):          # a new project never replaces an existing one
            stem, ext = os.path.splitext(save_as)
            save_as = f"{stem}_{datetime.now():%Y%m%d_%H%M%S}{ext}"
            _warn(f"The project already exists; the new one is saved as {save_as}")
        project.save_as(save_as, project.ProjectSaveMode.Full)
        _info(f"Saved {save_as}")
    elif project.needs_saving():
        project.save(project.ProjectSaveMode.Incremental)


# ---------------------------------------------------------------------------
# Export (T_<Set>_BC / _N / _ORM / _E, UE5 convention, DirectX normals; Opacity channel -> BaseColor alpha)
# ---------------------------------------------------------------------------
def _ch(dest, src_type, src_name, src_ch="L"):
    return {"destChannel": dest, "srcChannel": src_ch, "srcMapType": src_type, "srcMapName": src_name}


def _preset(name, emissive, opacity=False):
    bc = [_ch(c, "documentMap", "basecolor", c) for c in "RGB"]
    if opacity:                       # opacity travels in the BaseColor alpha (Unreal: Masked, Two Sided)
        bc.append(_ch("A", "documentMap", "opacity", "L"))
    maps = [
        {"fileName": "T_$textureSet_BC", "channels": bc},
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


def _has_channel(ts, kind):
    try:
        return ts.get_stack().has_channel(getattr(textureset.ChannelType, kind))
    except Exception:
        return False


def _preset_name(ts):
    """UE5 + _E (emissive) + _A (opacity in BaseColor alpha), from the channels the texture set has."""
    return "UE5" + ("_E" if _has_channel(ts, "Emissive") else "") + ("_A" if _has_channel(ts, "Opacity") else "")


PRESETS = [_preset(n, "_E" in n, "_A" in n) for n in ("UE5", "UE5_E", "UE5_A", "UE5_E_A")]


def export_textures(job=None):
    job = job or _job_for_open_project() or _state.get("job")
    if not project.is_open():
        _warn("No project open")
        return
    if not job:
        _warn("No pipeline job for this project; use Open in Painter from Blender first")
        return
    export_list = []
    for ts in textureset.all_texture_sets():
        export_list.append({"rootPath": ts.name(), "exportPreset": _preset_name(ts)})
    config = {
        "exportPath": job["export_dir"],
        "exportShaderParams": False,
        "defaultExportPreset": "UE5",
        "exportPresets": PRESETS,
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
    """Export, then publish the textures (validation, the asset's Export folder, Unreal import)."""
    job = _job_for_open_project()
    if not job or publish is None:
        _message("This project isn't a pipeline project, or GM's Screen isn't installed.\n"
                 "Open in Painter from Blender first.")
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
        export_textures(job)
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
        _in_thread(lambda: publish.publish(root, asset_dir, "textures", comment, log=_info, task="TEX"), done)
    _later(go, "Publish")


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
