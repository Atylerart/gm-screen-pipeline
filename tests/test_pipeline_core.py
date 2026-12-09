"""Naming and folder rules shared by GM's Screen and the add-ons (pipeline_core.py)."""
import os

import pipeline_core as pc


def test_names():
    assert pc.validate_name("Crate") == ""
    assert pc.validate_name("bad name!")
    assert pc.engine_asset_name("Crate", "static") == "SM_Crate"
    assert pc.engine_asset_name("Hero", "skeletal") == "SK_Hero"


def test_task_files_and_versions():
    p = pc.task_file("/p/Crate", "Crate", "MDL")
    assert p.replace("\\", "/") == "/p/Crate/MDL/Crate_MDL_v001.blend"
    assert pc.next_version_path("/a/Crate_MDL_v001.blend").endswith("Crate_MDL_v002.blend")
    assert pc.next_version_path("/a/Crate_MDL_v009.blend").endswith("Crate_MDL_v010.blend")


def test_shots():
    assert pc.parse_shotcode(os.path.join("G:", "x", "SHOT0042", "Source")) == "SHOT0042"
    assert pc.parse_shotcode("foo") is None
    assert pc.shot_file_name("SHOT0001", "Fire", "FX") == "SHOT0001_Fire_FX_v001.blend"


def test_asset_folders_on_disk(tmp_path):
    root = str(tmp_path)
    pc.create_blender_project(root, "Demo")
    cat = sorted(pc.CATEGORY_IDS)[0]
    asset_dir = pc.create_asset_folders(root, "Crate", cat, "static")
    data = pc.read_json(os.path.join(asset_dir, "asset.json"))
    assert data["name"] == "Crate"
    pc.set_task(asset_dir, "MDL", status="in_progress")
    assert pc.read_json(os.path.join(asset_dir, "asset.json"))["tasks"]["MDL"]["status"] == "in_progress"
