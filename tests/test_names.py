"""Every gms_core name the apps use exists (catches a renamed function in one place only: such a mistake would
otherwise surface as an AttributeError in Blender, Unreal or Painter, where there are no tests)."""
import ast
import importlib
import os

from conftest import SRC

CORE_MODULES = ["apps", "images", "layout", "levelsync", "model", "project", "publish", "relayout", "ue_paths",
                "unreal", "util"]          # ue_import, ue_level run inside Unreal only (import unreal)


def _aliases(tree):
    """{local name: gms_core module} from 'from gms_core import x as y' / 'from .gms_core import x' / relative
    imports inside gms_core."""
    out = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            mod = (node.module or "")
            if mod.endswith("gms_core"):
                for a in node.names:
                    if a.name in CORE_MODULES:
                        out[a.asname or a.name] = a.name
    return out


def test_gms_core_attributes_exist():
    mods = {m: importlib.import_module(f"gms_core.{m}") for m in CORE_MODULES}
    missing = []
    for d, _dirs, files in os.walk(SRC):
        if "integrations" in d.split(os.sep) or "__pycache__" in d:
            continue
        for f in files:
            if not f.endswith(".py"):
                continue
            path = os.path.join(d, f)
            tree = ast.parse(open(path, encoding="utf-8").read())
            alias = _aliases(tree)
            if not alias:
                continue
            for node in ast.walk(tree):
                if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id in alias:
                    if not hasattr(mods[alias[node.value.id]], node.attr):
                        missing.append(f"{os.path.relpath(path, SRC)}:{node.lineno}: "
                                       f"{alias[node.value.id]}.{node.attr}")
    assert not missing, "\n".join(missing)
