"""Upgrade project: GM's Screen 1.5 (layout 1) Game project -> layout 2."""
import json
import os

import pipeline_core as pc
from gmscreen.core import upgrade


def touch(p, data=b"x"):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "wb") as f:
        f.write(data)


def layout1(root):
    """A project as GM's Screen 1.5 left it."""
    os.makedirs(os.path.join(root, ".gmscreen"))
    with open(os.path.join(root, ".gmscreen", "project.json"), "w") as f:
        json.dump({"name": "Demo", "mode": "game"}, f)
    a = os.path.join(root, "Library", "Prop", "Crate")
    with open(os.path.join(os.makedirs(a) or a, "asset.json"), "w") as f:
        json.dump({"name": "Crate", "category": "Prop", "tasks": {"MDL": {"status": "wip",
                   "file": "MDL/Crate_MDL_v002.blend"}}, "exports": {"mesh": "Export/SM_Crate.fbx"}}, f)
    touch(os.path.join(a, "MDL", "Crate_MDL_v001.blend"))
    touch(os.path.join(a, "MDL", "Crate_MDL_v002.blend"))
    touch(os.path.join(a, "00_Ref", "front.png"))
    touch(os.path.join(a, "Export", "SM_Crate.fbx"))
    touch(os.path.join(a, "TEX", "Export", "T_Crate_BC.png"))
    touch(os.path.join(a, "TEX", "Crate.spp"))
    e = os.path.join(root, "Environments", "Harbor")
    os.makedirs(e)
    with open(os.path.join(e, "environment.json"), "w") as f:
        json.dump({"name": "Harbor", "tasks": {}}, f)
    touch(os.path.join(e, "Blockout", "Harbor_Blockout_v001.blend"))
    u = os.path.join(e, "Unique", "Dock")
    with open(os.path.join(os.makedirs(u) or u, "asset.json"), "w") as f:
        json.dump({"name": "Dock", "category": "Architecture", "tasks": {}}, f)
    touch(os.path.join(u, "MDL", "Dock_MDL_v003.blend"))
    touch(os.path.join(root, "AssetLibrary", "Demo_Library.blend"))
    return a, e


def test_detect_plan_apply(tmp_path):
    root = str(tmp_path)
    layout1(root)
    assert upgrade.detect(root)
    moves = upgrade.plan(root)["moves"]
    s = upgrade.summary(moves)
    assert s["old_versions"] == 1 and s["local"] == 2
    jobs = []
    res = upgrade.apply(root, moves, log=lambda *_: None, remap_blend=lambda job: jobs.append(job) or {"ok": True})
    assert res["ok"], res
    a = os.path.join(root, "Assets", "Prop", "Crate")
    assert os.path.isfile(os.path.join(a, "MDL", "Crate_MDL.blend"))
    assert os.path.isfile(os.path.join(a, "MDL", "_OldVersions", "Crate_MDL_v001.blend"))
    assert os.path.isfile(os.path.join(a, "Ref", "front.png"))
    assert os.path.isfile(os.path.join(a, ".local", "Export", "SM_Crate.fbx"))
    assert os.path.isfile(os.path.join(a, ".local", "Textures", "T_Crate_BC.png"))
    assert os.path.isfile(os.path.join(a, "TEX", "Crate.spp"))
    assert not os.path.exists(os.path.join(root, "Library"))
    e = os.path.join(root, "Environments", "Harbor")
    assert os.path.isfile(os.path.join(e, "Blockout", "Harbor_Blockout.blend"))
    assert os.path.isfile(os.path.join(e, "Assets", "Dock", "MDL", "Dock_MDL.blend"))
    assert os.path.isfile(os.path.join(root, ".pipeline", "BlenderAssetLibrary.blend"))
    assert not os.path.exists(os.path.join(root, "AssetLibrary"))
    data = pc.read_json(os.path.join(a, "asset.json"))
    assert data["tasks"]["MDL"]["file"] == "MDL/Crate_MDL.blend"
    assert data["exports"]["mesh"] == ".local/Export/SM_Crate.fbx"
    # the Blender remap job knows where each file used to be
    files = dict((os.path.normpath(c), os.path.normpath(o)) for c, o in jobs[0]["files"])
    assert files[os.path.join(a, "MDL", "Crate_MDL.blend")] == \
        os.path.join(root, "Library", "Prop", "Crate", "MDL", "Crate_MDL_v002.blend")
    assert files[os.path.join(e, "Assets", "Dock", "MDL", "Dock_MDL.blend")] == \
        os.path.join(e, "Unique", "Dock", "MDL", "Dock_MDL_v003.blend")
    # done once: never offered again
    assert not upgrade.detect(root)
    assert upgrade.layout_of(root) == 2


def test_new_project_is_not_offered(tmp_path):
    root = str(tmp_path)
    pc.create_blender_project(root, "Demo")
    from gmscreen.core.project import Project
    Project(root, None, mode="game")
    pc.create_asset_folders(root, "Crate", "Prop", "static")
    assert not upgrade.detect(root)


def test_mapper_composes_inner_and_folder_moves(tmp_path):
    root = str(tmp_path)
    layout1(root)
    m = upgrade.path_mapper(upgrade.plan(root)["moves"])
    old = os.path.join(root, "Library", "Prop", "Crate", "00_Ref", "front.png")
    assert m(old) == os.path.join(root, "Assets", "Prop", "Crate", "Ref", "front.png")
