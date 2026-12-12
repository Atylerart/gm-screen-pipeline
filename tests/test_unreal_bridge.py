"""The Unreal bridge loads (with a stand-in unreal module) and its gms_core uses resolve."""
import importlib
import os
import sys
from unittest import mock

from conftest import ROOT


def test_bridge_imports(tmp_path, monkeypatch):
    sys.path.insert(0, os.path.join(ROOT, "tools"))
    import vendor
    out = vendor.build_integrations(str(tmp_path / "integrations"))
    ue = os.path.join(out, "unreal")
    assert os.path.isfile(os.path.join(ue, "init_unreal.py"))
    assert os.path.isfile(os.path.join(ue, "gms_bridge", "gms_core", "publish.py"))
    assert os.path.isfile(os.path.join(out, "blender", "game_art_setup", "painter_plugin", "pipeline_bridge.py"))
    monkeypatch.setitem(sys.modules, "unreal", mock.MagicMock())
    monkeypatch.syspath_prepend(ue)
    for name in [m for m in sys.modules if m == "gms_bridge" or m.startswith("gms_bridge.")]:
        monkeypatch.delitem(sys.modules, name)
    ops = importlib.import_module("gms_bridge.ops")
    menus = importlib.import_module("gms_bridge.menus")
    assert ops.__file__.startswith(ue)
    assert menus.__name__ == "gms_bridge.menus"


def test_painter_plugin_imports(monkeypatch, tmp_path):
    """Painter's modules are stand-ins; the plugin must import and find gms_core."""
    for m in ("substance_painter", "substance_painter.event", "substance_painter.project", "substance_painter.ui",
              "substance_painter.export", "substance_painter.textureset", "substance_painter.resource",
              "substance_painter.logging", "substance_painter.baking", "PySide6.QtGui"):
        if m not in ("PySide6.QtGui",):
            monkeypatch.setitem(sys.modules, m, mock.MagicMock())
    monkeypatch.syspath_prepend(os.path.join(ROOT, "src", "painter_plugin"))
    monkeypatch.delitem(sys.modules, "pipeline_bridge", raising=False)
    mod = importlib.import_module("pipeline_bridge")
    assert mod.PLUGIN_VERSION == "2.0.0" and mod.live is not None and mod.publish is not None
