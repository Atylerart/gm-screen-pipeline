"""Repository-level checks: shared copies in sync, every .py compiles, versions agree."""
import ast
import os
import py_compile
import re
import subprocess
import sys

from conftest import APP, ROOT


def py_files():
    for base, dirs, files in os.walk(ROOT):
        dirs[:] = [d for d in dirs if d not in (".git", "__pycache__", "build", "dist", ".venv")]
        for f in files:
            if f.endswith(".py"):
                yield os.path.join(base, f)


def test_shared_modules_in_sync():
    """pipeline_core / roundtrip / levelsync / ue_import must be identical in every copy (tools/sync_shared.py)."""
    r = subprocess.run([sys.executable, os.path.join(APP, "tools", "sync_shared.py"), "--check"],
                       capture_output=True, text=True)
    assert r.returncode == 0, "Run gm_screen/tools/sync_shared.py:\n" + r.stdout


def test_all_python_compiles(tmp_path):
    bad = []
    for f in py_files():
        try:
            py_compile.compile(f, cfile=str(tmp_path / "x.pyc"), doraise=True)
        except py_compile.PyCompileError as e:
            bad.append(str(e))
    assert not bad, "\n".join(bad)


def _addon_version(path):
    tree = ast.parse(open(path, encoding="utf-8").read())
    for node in tree.body:
        if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", "") == "bl_info":
            info = ast.literal_eval(node.value)
            return ".".join(str(x) for x in info["version"])
    raise AssertionError(f"no bl_info in {path}")


def test_versions_match_readmes_and_changelog():
    const = open(os.path.join(APP, "gmscreen", "core", "constants.py"), encoding="utf-8").read()
    app = re.search(r'APP_VERSION = "([\d.]+)"', const).group(1)
    changelog = open(os.path.join(ROOT, "CHANGELOG.md"), encoding="utf-8").read()
    assert f"## [{app}]" in changelog, f"CHANGELOG.md has no section for GM's Screen {app}"
    for addon in ("game_art_setup", "shot_setup"):
        folder = os.path.join(ROOT, "blender", addon)
        v = _addon_version(os.path.join(folder, "__init__.py"))
        readme = open(os.path.join(folder, "README.md"), encoding="utf-8").readline()
        assert f"v{v}" in readme, f"{addon} README title says {readme.strip()!r}, bl_info says {v}"
