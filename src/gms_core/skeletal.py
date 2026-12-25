"""Change a static mesh asset to skeletal, so it can be rigged and animated.

asset.json changes: mesh_type "skeletal", engine_name SM_<Asset> -> SK_<Asset>, and the Rigging and Animation
tasks are added. The asset's Blender files follow in background Blender (add-on jobs op "to_skeletal"): the model
file's export collection EXPORT_SM_<Asset> becomes EXPORT_SK_<Asset> (with the SK_ exporter and SK_ object names),
and the Texturing file links the renamed collection again with its materials kept.

Unreal is not changed. SM_<Asset> stays where it is, so levels and Blueprints that use it keep working. Publishing
<Asset>_Rig.blend imports SK_<Asset> next to it as a separate asset (with its skeleton); references are switched
to SK_<Asset> by hand, after which SM_<Asset> can be deleted.
"""
import os

from . import apps, model, publish
from .util import now_iso

STATIC, SKELETAL = "SM_", "SK_"


def problem(asset_dir, data=None):
    """Why the asset can't be changed to skeletal, or "" when it can."""
    data = data if data is not None else model.entity_data(asset_dir)
    name = model.entity_name(asset_dir, data)
    if model.entity_kind(asset_dir) != "asset":
        return f"{name} is not an asset."
    if not model.category(data.get("category", ""))[4]:
        return f"{name} has no mesh ({model.category(data.get('category', ''))[1]} assets have none)."
    if model.is_skeletal(data):
        return f"{name} is already a skeletal mesh."
    return ""


def skeletal_engine_name(engine_name, name):
    """SM_<Asset> -> SK_<Asset>; a name without the SM_ prefix is kept (empty: the default SK_<Asset>)."""
    if not engine_name:
        return model.engine_asset_name(name, "SKELETAL")
    if engine_name.startswith(STATIC):
        return SKELETAL + engine_name[len(STATIC):]
    return engine_name


def blender_files(asset_dir):
    """The asset's Blender files that name the mesh (the model and Texturing files that exist)."""
    return [f for f in (model.asset_file(asset_dir), model.tex_file(asset_dir)) if os.path.isfile(f)]


def change(asset_dir, user=""):
    """Change asset.json. Returns {"name", "engine_before", "engine_name", "tasks_added"}. Raises ValueError when
    the asset can't be changed (see problem)."""
    data = model.entity_data(asset_dir)
    why = problem(asset_dir, data)
    if why:
        raise ValueError(why)
    name = model.entity_name(asset_dir, data)
    before = data.get("engine_name") or model.engine_asset_name(name, "STATIC")
    after = skeletal_engine_name(data.get("engine_name", ""), name)
    added = []

    def fn(d):
        d["mesh_type"] = "skeletal"
        d["engine_name"] = after
        tasks = d.setdefault("tasks", {})
        for t in ("RIG", "ANIM"):
            if t not in tasks:
                tasks[t] = model.new_task_entry()
                added.append(t)
        d["changed_to_skeletal"] = {"at": now_iso(), "by": user, "static_engine_name": before}
    model.update_entity(asset_dir, fn)
    return {"name": name, "engine_before": before, "engine_name": after, "tasks_added": added}


def update_blender_files(root, asset_dir, log=print):
    """Rename the mesh in the asset's Blender files (background Blender). Returns {"ok", "message", "files"}."""
    files = blender_files(asset_dir)
    if not files:
        return {"ok": True, "message": "No Blender files to update yet.", "files": []}
    fresh = publish.fresh_parts(asset_dir)
    try:
        res, tail = apps.run_blender_job({"op": "to_skeletal", "root": root, "asset_dir": asset_dir}, files[0],
                                         timeout=900, log=log)
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "message": f"Blender files not updated: {e}", "files": []}
    if not res or not res.get("ok", True):
        return {"ok": False, "files": [],
                "message": "Blender files not updated: " + ((res or {}).get("error") or " | ".join(tail[-3:]))}
    publish.refresh_fingerprints(asset_dir, fresh)      # the pipeline's own saves don't count as unpublished work
    names = ", ".join(os.path.basename(f) for f in res.get("files") or [])
    return {"ok": True, "files": res.get("files") or [], "renamed": res.get("renamed") or [],
            "message": f"Updated {names}." if names else "No Blender files needed changes."}


def unreal_note(info):
    """What happens in Unreal, for the person changing the asset."""
    return (f"Unreal is not changed: {info['engine_before']} stays where it is, so everything that uses it keeps "
            f"working. Publishing the Rigging file imports {info['engine_name']} next to it as a separate asset "
            f"(with its skeleton). Switch references to {info['engine_name']} by hand; then {info['engine_before']} "
            "can be deleted.")
