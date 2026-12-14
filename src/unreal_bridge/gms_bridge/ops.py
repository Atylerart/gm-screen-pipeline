"""GM's Screen bridge: everything that runs inside the Unreal Editor (rules come from gms_core, copied in at build).

The work is split by concern:
  common.py   messages, the open project and level, selections, asset export
  edit.py     menu actions (Edit in Blender / Substance, Show in GM's Screen, Edit Level in Blender, library sync)
  actors.py   reading / writing level actors for Sync Level
  levels.py   Sync Level: main level + step sublevels, state and apply
  library.py  asset checks and the Blender asset library manifest
  content.py  Convert / Check structure (moves, redirectors, folders)
This module holds the table of functions the Blender add-on, Painter and GM's Screen call through remote execution.
"""
import json
import traceback

from .gms_core import unreal as ue
from . import content, levels, library
from .common import LOG, browse_to, current_level, uproject

FUNCS = {"level_state": levels.level_state, "level_apply": levels.level_apply, "level_verify": levels.level_verify,
         "export_meshes": levels.export_meshes, "assets_exist": library.assets_exist,
         "asset_changed_since_import": library.asset_changed_since_import,
         "library_manifest": library.library_manifest, "browse_to": browse_to,
         "ping": lambda p: {"ok": True, "level": current_level(), "uproject": uproject()}}
FUNCS.update(content.FUNCS)


def remote(func, params_json):
    LOG.clear()
    try:
        res = FUNCS[func](json.loads(params_json))
        res.setdefault("ok", True)
        res.setdefault("log", list(LOG))
    except Exception as e:  # reported to the caller
        res = {"ok": False, "error": f"{type(e).__name__}: {e}", "trace": traceback.format_exc(), "log": list(LOG)}
    print(ue.RESULT_TAG + json.dumps(res))
    return res
