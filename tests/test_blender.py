"""The Blender add-on in Blender 5.3 (bpy module), in a separate process. Skipped when bpy is not installed."""
import os
import subprocess
import sys

import pytest

from conftest import ROOT

HAVE_BPY = subprocess.run([sys.executable, "-c", "import bpy"], capture_output=True).returncode == 0


@pytest.mark.skipif(not HAVE_BPY, reason="bpy (Blender as a Python module) is not installed")
def test_placeholder_then_final_publish_in_blender(tmp_path):
    sys.path.insert(0, os.path.join(ROOT, "tools"))
    import vendor
    vendor.build_addon(str(tmp_path / "addon"))
    env = dict(os.environ)
    r = subprocess.run([sys.executable, os.path.join(ROOT, "tests", "blender_e2e.py"), str(tmp_path / "addon"),
                        str(tmp_path / "work")], capture_output=True, text=True, timeout=600, env=env)
    assert "E2E OK" in r.stdout, r.stdout[-4000:] + r.stderr[-4000:]


@pytest.mark.skipif(not HAVE_BPY, reason="bpy (Blender as a Python module) is not installed")
def test_auto_sync_reports_as_popups(tmp_path):
    sys.path.insert(0, os.path.join(ROOT, "tools"))
    import vendor
    vendor.build_addon(str(tmp_path / "addon"))
    r = subprocess.run([sys.executable, os.path.join(ROOT, "tests", "blender_autosync.py"), str(tmp_path / "addon")],
                       capture_output=True, text=True, timeout=300)
    assert "AUTOSYNC OK" in r.stdout, r.stdout[-4000:] + r.stderr[-4000:]
