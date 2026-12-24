"""Google Drive copy: the path mapping and the folders it makes."""
import os

import pytest

from gmscreen.core import drive


def tree(base):
    return {os.path.relpath(os.path.join(d, n), base).replace("\\", "/")
            for d, names, _f in os.walk(base) for n in names}


def test_same_path_without_the_drive_letter():
    want = ["Projects", "ClaudeTestingENV", "FoolsRoad"]
    assert drive.drive_parts(r"D:\Projects\ClaudeTestingENV\FoolsRoad") == want
    assert drive.drive_parts("D:/Projects/ClaudeTestingENV/FoolsRoad/") == want
    assert drive.drive_parts("/Users/me/Elixir") == ["Users", "me", "Elixir"]
    with pytest.raises(ValueError):
        drive.drive_parts("D:\\")


def test_copy_folders_matches_project_and_adds_only_new(proj, tmp_path):
    from gms_core import model
    my_drive = tmp_path / "My Drive"
    my_drive.mkdir()
    root = proj["root"]
    os.makedirs(os.path.join(root, ".local", "Textures"))
    os.makedirs(os.path.join(root, "Ref", "Build"))              # a normal folder that only sounds generated
    os.makedirs(os.path.join(root, "Game", "Saved"))
    os.makedirs(os.path.join(root, "Game", "Content"))
    open(os.path.join(root, "Game", "Game.uproject"), "w").close()
    before = tree(root)
    res = drive.copy_folders(root, str(my_drive), log=lambda *_: None)
    assert res["target"] == str(my_drive.joinpath(*drive.drive_parts(root)))
    left_out = {p for p in before if ".local" in p.split("/") or p == "Game/Saved"}
    assert tree(res["target"]) == before - left_out
    assert "Ref/Build" in tree(res["target"]) and tree(root) == before
    assert not [f for _d, _n, files in os.walk(my_drive) for f in files]

    again = drive.copy_folders(root, str(my_drive), log=lambda *_: None)
    assert again["made"] == 0
    extra = os.path.join(res["target"], "Only in Drive")
    os.mkdir(extra)
    model.create_asset(root, "Barrel", "Prop", "STATIC", user="me")
    assert drive.copy_folders(root, str(my_drive), log=lambda *_: None)["made"] > 0
    assert os.path.isdir(extra) and any(p.endswith("/Barrel") for p in tree(res["target"]))


def test_copy_folders_refuses(proj, tmp_path):
    with pytest.raises(ValueError):                              # the project already lives in Drive
        drive.copy_folders(proj["root"], str(tmp_path))
    with pytest.raises(FileNotFoundError):
        drive.copy_folders(proj["root"], str(tmp_path / "no drive"))
