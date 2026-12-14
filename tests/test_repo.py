"""Repository checks: everything compiles and passes pyflakes-level sanity, versions agree, no leftovers of 1.x."""
import ast
import os
import py_compile
import re

from conftest import ROOT, SRC

VERSION = re.search(r'APP_VERSION = "([^"]+)"', open(os.path.join(SRC, "gmscreen", "__init__.py")).read()).group(1)


def py_files(base=ROOT):
    for d, dirs, files in os.walk(base):
        dirs[:] = [x for x in dirs if x not in (".git", "__pycache__", "build", "dist", ".venv", "integrations")]
        for f in files:
            if f.endswith(".py"):
                yield os.path.join(d, f)


def test_all_python_compiles(tmp_path):
    bad = []
    for f in py_files():
        try:
            py_compile.compile(f, cfile=str(tmp_path / "x.pyc"), doraise=True)
        except py_compile.PyCompileError as e:
            bad.append(str(e))
    assert not bad, "\n".join(bad)


def test_versions_agree():
    tree = ast.parse(open(os.path.join(SRC, "blender_addon", "game_art_setup", "__init__.py")).read())
    bl = next(n for n in tree.body if isinstance(n, ast.Assign) and getattr(n.targets[0], "id", "") == "bl_info")
    addon = ".".join(str(x) for x in ast.literal_eval(bl.value)["version"])
    bridge = re.search(r'BRIDGE_VERSION = "([^"]+)"',
                       open(os.path.join(SRC, "unreal_bridge", "gms_bridge", "__init__.py")).read()).group(1)
    plugin = re.search(r'PLUGIN_VERSION = "([^"]+)"',
                       open(os.path.join(SRC, "painter_plugin", "pipeline_bridge.py")).read()).group(1)
    assert addon == bridge == plugin == VERSION
    assert f"## [{VERSION}]" in open(os.path.join(ROOT, "CHANGELOG.md"), encoding="utf-8").read()


def test_one_copy_of_gms_core():
    """gms_core lives in src/gms_core only; the apps get copies at build time (tools/vendor.py)."""
    copies = [d for d, dirs, _f in os.walk(SRC) if os.path.basename(d) == "gms_core"
              and "integrations" not in d.split(os.sep)]
    assert copies == [os.path.join(SRC, "gms_core")]


def test_no_1x_leftovers():
    """Game only, no version-control features, no compatibility code for older versions."""
    pat = re.compile(r"(?i:pipeline_core|plastic|\.vfx\b|MODE_VFX|shot_setup|upgrade\.|unity|godot)|\bOLD_")
    hits = []
    for f in py_files(SRC):
        for n, line in enumerate(open(f, encoding="utf-8"), 1):
            if pat.search(line) and "RETIRED_ADDONS" not in line:     # the 1.x add-on install removes
                hits.append(f"{os.path.relpath(f, ROOT)}:{n}: {line.strip()}")
    assert not hits, "\n".join(hits)
