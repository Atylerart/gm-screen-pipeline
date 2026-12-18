"""Shared test setup: src/ on sys.path (gms_core, gmscreen), and every test gets its own empty per-user folders
(settings.json, Live update UE state, logs) so nothing touches the real ones."""
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "src")
if SRC not in sys.path:
    sys.path.insert(0, SRC)


@pytest.fixture(autouse=True)
def user_dirs(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    for var, sub in (("APPDATA", "appdata"), ("LOCALAPPDATA", "local"), ("XDG_CONFIG_HOME", "config"),
                     ("XDG_DATA_HOME", "data"), ("XDG_CACHE_HOME", "cache")):
        monkeypatch.setenv(var, str(tmp_path / sub))
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("GMS_SETTINGS", str(tmp_path / "settings.json"))
    monkeypatch.setenv("GMS_NO_SETUP_CHECK", "1")
    from gms_core import layout
    layout.forget_roots()
    return tmp_path


@pytest.fixture
def proj(tmp_path):
    """A new project "Elixir" with a shared asset, an environment and an environment asset."""
    from gms_core import model, project
    root = str(tmp_path / "Elixir")
    project.create(root, "Elixir")
    crate = model.create_asset(root, "Crate", "Prop", "STATIC", user="me")
    harbor = model.create_env(root, "Harbor", user="me")
    lamp = model.create_asset(root, "Lamp", "Prop", "STATIC", env="Harbor", user="me")
    return {"root": root, "crate": crate, "harbor": harbor, "lamp": lamp}
