"""Per-project folder layout (Settings > Folder Layout): every path follows .gmscreen/layout.json; changing it
moves the files."""
import os

import pytest

from gmscreen.core import pipeline_core as pc
from gmscreen.core import publish as pub
from gmscreen.core import roundtrip as rt
from gmscreen.core import upgrade


@pytest.fixture
def proj(tmp_path):
    root = str(tmp_path / "Game")
    pc.create_blender_project(root, "Game")
    os.makedirs(os.path.join(root, ".gmscreen"), exist_ok=True)
    pc.write_json(os.path.join(root, ".gmscreen", "project.json"), {"name": "Game", "mode": "game", "layout": 2})
    pc.use_layout(root)
    yield root
    pc.apply_layout(None)
    pc._layout_state.update(root=None, misses={})


def test_validate_layout():
    assert pc.validate_layout(pc.DEFAULT_LAYOUT) == []
    bad = dict(pc.DEFAULT_LAYOUT, MDL="", asset_file="{asset}", ref="Re/f", TEX="RIG")
    errs = " ".join(pc.validate_layout(bad))
    assert "can't be empty" in errs and "{task}" in errs and "single folder" in errs and "different names" in errs


def test_custom_layout_drives_every_path(proj):
    names = dict(pc.DEFAULT_LAYOUT, assets="Props", MDL="Model", TEX="Textures", asset_file="{task}_{asset}",
                 painter_file="{asset}_paint", publish="Shared", asset_library="Lib/All.blend")
    pc.save_layout(proj, names)
    pc.use_layout(proj)
    a = pc.create_asset_folders(proj, "Crate", "Prop", "static")
    assert a == os.path.join(proj, "Props", "Prop", "Crate")
    assert os.path.isdir(os.path.join(a, "Model")) and os.path.isdir(os.path.join(a, "Textures"))
    assert pc.task_file(a, "Crate", "MDL") == os.path.join(a, "Model", "MDL_Crate.blend")
    assert pc.painter_project(a, "Crate") == os.path.join(a, "Textures", "Crate_paint.spp")
    assert pub.publish_base(proj, a) == os.path.join(a, "Shared")
    assert pub.task_of_path(proj, os.path.join(a, "Model", "MDL_Crate.blend")) == (a, "MDL")
    assert rt.library_file(proj) == os.path.join(proj, "Lib", "All.blend")
    # another project (any tool, any file) switches automatically
    other = os.path.join(os.path.dirname(proj), "Other")
    pc.create_blender_project(other, "Other")
    os.makedirs(os.path.join(other, ".gmscreen"))
    assert pc.asset_dir_for(other, "Box", "Prop") == os.path.join(other, "Assets", "Prop", "Box")
    assert pc.task_file(a, "Crate", "MDL").endswith("MDL_Crate.blend")


def test_broken_layout_file_falls_back_to_defaults(proj):
    pc.write_json(os.path.join(proj, ".gmscreen", "layout.json"), {"names": {"MDL": "", "asset_file": "x"}})
    pc.use_layout(proj)
    assert pc.LAYOUT == pc.DEFAULT_LAYOUT


def test_layout_change_moves_files(proj):
    a = pc.create_asset_folders(proj, "Crate", "Prop", "static")
    mdl = pc.task_file(a, "Crate", "MDL")
    open(mdl, "w").write("x")
    open(pc.painter_project(a, "Crate"), "w").write("spp")
    pc.set_task(a, "MDL", status="wip", file_path=mdl)
    env = pc.create_env_folders(proj, "Harbor")
    open(pc.env_task_file(env, "Harbor", "BLOCKOUT"), "w").write("b")
    old = dict(pc.LAYOUT)
    new = dict(old, assets="Props", MDL="Model", asset_file="{asset}-{task}", BLOCKOUT="Block", env_assets="Own")
    moves = upgrade.plan_layout_change(proj, old, new)["moves"]
    whys = [m["why"] for m in moves]
    assert whys[-1] == "shared assets folder"            # top folders last
    res = upgrade.apply_layout_change(proj, old, new, moves, log=lambda m: None, check_in=False)
    assert res["ok"], res
    na = os.path.join(proj, "Props", "Prop", "Crate")
    assert os.path.isfile(os.path.join(na, "Model", "Crate-MDL.blend"))
    assert os.path.isfile(os.path.join(na, "TEX", "Crate.spp"))
    assert os.path.isfile(os.path.join(proj, "Environments", "Harbor", "Block", "Harbor-Blockout.blend")) is False
    assert os.path.isfile(os.path.join(proj, "Environments", "Harbor", "Block", "Harbor_Blockout.blend"))
    assert os.path.isdir(os.path.join(proj, "Environments", "Harbor", "Own"))
    assert pc.read_layout(proj) == new and pc.LAYOUT == new
    data = pc.read_json(os.path.join(na, "asset.json"))
    assert data["tasks"]["MDL"]["file"] == "Model/Crate-MDL.blend"
    assert pc.latest_task_file(na, "Crate", "MDL") == os.path.join(na, "Model", "Crate-MDL.blend")
    # Unreal tags written with the old names still find the asset
    assert rt.asset_for_ue_path(proj, "/Game/X/SM_Crate.SM_Crate", tag="Assets/Prop/Crate") == na


def test_show_in_gmscreen_handoff(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    monkeypatch.setattr(rt, "app_data_dir", lambda: str(tmp_path))
    started = []
    monkeypatch.setattr(rt.subprocess, "Popen", lambda cmd, **k: started.append(cmd))
    with pytest.raises(RuntimeError):
        rt.show_in_gmscreen("/p/Assets/Prop/Crate")          # never started on this PC: nothing to launch
    rt.write_json(os.path.join(str(tmp_path), rt.APP_ALIVE), {"time": 0, "command": ["GMScreen"]})
    assert rt.show_in_gmscreen("/p/Assets/Prop/Crate") == "starting GM's Screen" and started == [["GMScreen"]]
    import time
    rt.write_json(os.path.join(str(tmp_path), rt.APP_ALIVE), {"time": time.time(), "command": ["GMScreen"]})
    assert rt.show_in_gmscreen("/p/Assets/Prop/Box") == "shown in GM's Screen" and len(started) == 1
    assert rt.take_show_request() == "/p/Assets/Prop/Box"
    assert rt.take_show_request() == ""


def test_project_top_folders(tmp_path):
    from gmscreen.core import pipeline_core as pc
    from gmscreen.core import upgrade
    root = str(tmp_path)
    pc.use_layout(root)
    made = {os.path.basename(d) for d in pc.ensure_project_folders(root)}
    assert {"Assets", "Environments", "Ref", "Documents", "Story"} <= made
    assert [os.path.basename(p) for _r, _w, p in pc.project_folders(root)] == ["Ref", "Documents", "Story"]
    # top folder names must differ
    bad = dict(pc.DEFAULT_LAYOUT, documents="story", story="Story")
    assert any("top folders" in e for e in pc.validate_layout(bad))
    # renaming a top folder moves it
    old = pc.read_layout(root)
    new = dict(old, documents="Docs")
    moves = upgrade.plan_layout_change(root, old, new)["moves"]
    assert any(m["src"].endswith("Documents") and m["dst"].endswith("Docs") for m in moves)
