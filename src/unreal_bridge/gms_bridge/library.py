"""Asset checks: does an asset exist, was it changed in Unreal since the pipeline imported it."""
import os

import unreal

from .gms_core import ue_paths
from .common import eal, pkg, tag_of


def _package_file(obj):
    try:
        path = pkg(obj.get_path_name())
        if path.startswith("/Game/"):
            content = unreal.Paths.convert_relative_path_to_full(unreal.Paths.project_content_dir())
            return os.path.join(content, path[len("/Game/"):].replace("/", os.sep) + ".uasset")
    except Exception:
        pass
    return ""


def _fresh(obj, exported):
    src = _package_file(obj)
    try:
        return bool(src) and os.path.getmtime(exported) >= os.path.getmtime(src)
    except OSError:
        return False


def assets_exist(p):
    return {"ok": True, "exists": {x: bool(eal.does_asset_exist(x)) for x in p.get("paths", [])}}


def asset_changed_since_import(p):
    """For each mesh path: True if its package was saved in Unreal after the last pipeline import."""
    out = {}
    for path in p.get("paths", []):
        try:
            obj = eal.load_asset(path)
            stamp = float(tag_of(obj, ue_paths.IMPORTED_TAG) or 0)
            src = _package_file(obj)
            out[path] = bool(stamp and src and os.path.getmtime(src) > stamp + 120)
        except Exception:
            out[path] = False
    return {"ok": True, "changed": out}


# ---------------------------------------------------------------------------
# Remote entry point
# ---------------------------------------------------------------------------
