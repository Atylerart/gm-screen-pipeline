"""Live update UE: one switch per user, shared by Blender, Painter and GM's Screen.

On:  each save of a work file reimports it into your open Unreal Editor (Blender MDL / RIG / ANIM, Painter
     textures), and your Blender layouts and asset library link work files instead of publishes.
Off: Unreal and the layouts use publishes. Turning it off puts every asset you sent live back to its publish.

The switch is "live_update_ue" in the per-user settings.json. Assets sent live are listed in live_pushes.json
(app data folder): {asset_dir: {"time", "task", "root"}}.
"""
import os

from . import model, project, publish
from .util import app_data_dir, now_iso, read_json, write_json

SETTING = "live_update_ue"
PUSHES_FILE = "live_pushes.json"


def enabled():
    return bool(project.user_settings().get(SETTING, False))


def pushes_path():
    return os.path.join(app_data_dir(), PUSHES_FILE)


def pushes():
    return read_json(pushes_path(), {}) or {}


def record_push(root, asset_dir, task):
    """Remember that this asset's Unreal assets now show a work file (so turning Live off can restore them)."""
    data = pushes()
    data[asset_dir] = {"time": now_iso(), "task": task, "root": root}
    write_json(pushes_path(), data)


def set_enabled(on, log=print):
    """Switch Live update UE. Turning it off reimports every asset sent live from its publish (runs for a while
    when there are many: call it off the UI thread). Returns a short message."""
    project.set_user_setting(SETTING, bool(on))
    if on:
        return "Live update UE is on: saves go straight to your Unreal."
    n, failed = restore_publishes(log)
    msg = "Live update UE is off: Unreal uses the publishes."
    if n:
        msg += f" {n} asset(s) put back to their publish."
    if failed:
        msg += f" {len(failed)} could not be updated (is Unreal open?): " + ", ".join(failed[:5])
    return msg


def restore_publishes(log=print):
    """Reimport every asset sent live from its latest publish. Returns (count restored, [names that failed])."""
    data = pushes()
    keep, n, failed = {}, 0, []
    for asset_dir, info in data.items():
        if not os.path.isfile(os.path.join(asset_dir, model.ASSET_JSON)):
            continue
        root = info.get("root") or project.find_root(asset_dir)
        if info.get("task") == "ANIM":
            task = "ANIM" if publish.record(asset_dir, "ANIM") else ""
        elif publish.record(asset_dir, "MDL") or publish.record(asset_dir, "RIG"):
            task = "MDL"              # mesh + textures (the rig's mesh for skeletal assets)
        else:
            task = "TEX" if publish.record(asset_dir, "TEX") else ""
        if not task:
            continue                  # never published: nothing to go back to
        if publish.update_unreal(root, asset_dir, task, log=log, offline=False).get("ok"):
            n += 1
        else:
            failed.append(model.entity_name(asset_dir))
            keep[asset_dir] = info
    write_json(pushes_path(), keep)
    return n, failed


def link_source(asset_dir, live_on=None):
    """(path, is_publish) of the .blend a layout or the asset library links this asset from.
    Live off: the publish of RIG (skeletal) or MDL, else the work file. Live on: the work file first."""
    data = model.entity_data(asset_dir)
    skeletal = data.get("mesh_type", "static").lower() == "skeletal"
    tasks = ("RIG", "MDL") if skeletal else ("MDL",)
    live_on = enabled() if live_on is None else live_on
    work = next((p for p in (model.existing_work_file(asset_dir, t) for t in tasks) if p), "")
    pub = next((p for p in (publish.published_file(asset_dir, t, "blend") for t in tasks) if p), "")
    if live_on and work:
        return work, False
    if pub:
        return pub, True
    return work, False


def push_work(root, asset_dir, what=("mesh", "textures"), mesh="", anims=None, log=print, quiet=False):
    """Send this person's latest work output to their open Unreal Editor (never offline).
    mesh / anims: files just exported (default: the last exports recorded in asset.json); textures: this person's
    Painter exports. quiet: no editor open is not an error (returns {"ok": False, "silent": True}).
    Records the push so turning Live off restores the publish."""
    from . import unreal
    data = model.entity_data(asset_dir)
    ex = data.get("exports") or {}
    if "mesh" in what and not mesh and (ex.get("mesh") or {}).get("file"):
        p = os.path.join(asset_dir, ex["mesh"]["file"])
        mesh = p if os.path.isfile(p) else ""
    if "anims" in what and anims is None:
        anims = [os.path.join(asset_dir, f) for f in (ex.get("anims") or {}).get("files", [])]
    anims = [a for a in (anims or []) if os.path.isfile(a)] if "anims" in what else []
    textures = model.texture_sets(asset_dir) if "textures" in what else {}
    params = unreal.import_params(root, asset_dir, mesh if "mesh" in what else "", textures, anims)
    try:
        res = unreal.import_asset(root, asset_dir, params, offline=False, log=log)
    except unreal.NoEditor:
        if quiet:
            return {"ok": False, "silent": True}
        raise
    if res.get("ok"):
        record_push(root, asset_dir, "ANIM" if "anims" in what and anims else ("TEX" if what == ("textures",) else "MDL"))
    return res
