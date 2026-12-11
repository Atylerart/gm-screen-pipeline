"""Every `pc.NAME` (pipeline_core) and `gas.NAME` (Game Art Setup add-on, used by GM's Screen's Blender scripts)
that the code reads must exist: a renamed or removed constant otherwise only fails inside Blender."""
import ast
import glob
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _names(path, alias):
    tree = ast.parse(open(path, encoding="utf-8").read())
    out = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == alias \
                and isinstance(node.ctx, ast.Load):
            out.add((node.attr, node.lineno))
    return out


def _defined(path):
    tree = ast.parse(open(path, encoding="utf-8").read())
    names = set()
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.ClassDef)):
            names.add(node.name)
        elif isinstance(node, ast.Assign):
            for t in node.targets:
                for n in ast.walk(t):
                    if isinstance(n, ast.Name):
                        names.add(n.id)
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            names.add(node.target.id)
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            for a in node.names:
                names.add((a.asname or a.name).split(".")[0])
    return names


def test_pipeline_core_names_exist():
    core = _defined(os.path.join(ROOT, "gm_screen", "gmscreen", "core", "pipeline_core.py"))
    files = [f for f in glob.glob(os.path.join(ROOT, "**", "*.py"), recursive=True)
             if "archive" not in f and "/tests/" not in f.replace(os.sep, "/")]
    bad = []
    for f in files:
        for name, line in _names(f, "pc"):
            if name not in core:
                bad.append(f"{os.path.relpath(f, ROOT)}:{line} pc.{name}")
    assert not bad, "\n".join(sorted(bad))


def test_blender_scripts_use_existing_addon_names():
    addon = _defined(os.path.join(ROOT, "blender", "game_art_setup", "__init__.py"))
    bad = []
    for f in glob.glob(os.path.join(ROOT, "gm_screen", "gmscreen", "scripts", "*.py")):
        for name, line in _names(f, "gas"):
            if name not in addon:
                bad.append(f"{os.path.relpath(f, ROOT)}:{line} gas.{name}")
    assert not bad, "\n".join(sorted(bad))
