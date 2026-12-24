"""Google Drive copy: the path mapping, what is copied, and the link in the window."""
import os

import pytest

from gmscreen.core import drive
from test_app import _app, wait, win  # noqa: F401  (win: fixture)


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


@pytest.fixture
def accounts(tmp_path, monkeypatch):
    """Two signed-in accounts, G: and H: stand-ins; the account is the name of the folder holding My Drive."""
    out = []
    for name in ("one@a.com", "two@b.com"):
        d = tmp_path / "mounts" / name / "My Drive"
        d.mkdir(parents=True)
        out.append({"my_drive": str(d), "account": name})
    monkeypatch.setattr(drive, "find_accounts", lambda: list(out))
    monkeypatch.setattr(drive, "account_of", lambda d: os.path.basename(os.path.dirname(d)))
    return out


def copy(root, link, known=None):
    return drive.copy_project(root, link, known, log=lambda *_: None)


def write(root, path, text="x", mtime=None):
    p = os.path.join(root, *path.split("/"))
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w") as f:
        f.write(text)
    if mtime:
        os.utime(p, (mtime, mtime))
    return p


def files(base):
    return {os.path.relpath(os.path.join(d, n), base).replace("\\", "/") for d, _s, f in os.walk(base) for n in f}


def test_every_folder_and_only_the_light_files(proj, accounts):
    root, link = proj["root"], accounts[0]
    crate = os.path.relpath(proj["crate"], root).replace("\\", "/")
    go = {"Ref/mood.png", "Ref/Build/a.png", f"{crate}/Ref/sub/front.png", f"{crate}/.pipeline/thumbs/MDL.png",
          ".gmscreen/notes/n.json"}
    stay = {f"{crate}/Crate.blend", f"{crate}/Export/SM_Crate.fbx", f"{crate}/.local/Textures/T.png",
            f"{crate}/.pipeline/painter_job.json", ".gmscreen/project.json.1.tmp", "Game/Game.uproject",
            "Game/Saved/x.log", "Game/Content/a.uasset"}
    for p in go | stay:
        write(root, p)
    before = tree(root)
    res = copy(root, link)
    assert res["target"] == os.path.join(link["my_drive"], *drive.drive_parts(root)) and not res["failed"]
    assert tree(res["target"]) == {p for p in before if ".local" not in p.split("/") and p != "Game/Saved"}
    got = files(res["target"])
    assert go <= got and not stay & got
    assert {f"{crate}/asset.json", "Environments/Harbor/environment.json", ".gmscreen/project.json"} <= got
    assert tree(root) == before
    again = copy(root, link)
    assert (again["folders"], again["files"]) == (0, 0)


def test_update_copies_changes_and_never_loses_drive_work(proj, accounts):
    from gms_core import model
    root, link = proj["root"], accounts[0]
    write(root, "Ref/a.png", "old", 1_700_000_000)
    write(root, "Ref/b.png", "old", 1_700_000_000)
    first = copy(root, link)
    target = first["target"]
    write(target, "Only in Drive/x.png")
    write(target, "Ref/b.png", "newer in Drive", 1_700_009_000)
    write(root, "Ref/a.png", "new", 1_700_000_100)
    write(root, "Ref/b.png", "pc edit", 1_700_000_100)
    os.remove(os.path.join(proj["crate"], "asset.json"))
    model.create_asset(root, "Barrel", "Prop", "STATIC", user="me")
    res = copy(root, link, first["items"])
    assert open(os.path.join(target, "Ref", "a.png")).read() == "new"
    assert open(os.path.join(target, "Ref", "b.png")).read() == "newer in Drive"
    assert "Only in Drive/x.png" in files(target) and any(p.endswith("/Crate/asset.json") for p in files(target))
    assert any(p.endswith("/Barrel/asset.json") for p in files(target))
    # nothing changed: Drive isn't looked at, so it may even be offline
    assert copy(root, dict(link, my_drive=link["my_drive"] + "_offline"), res["items"])["files"] == 0


def test_a_file_that_fails_is_tried_again(proj, accounts, monkeypatch):
    root, link = proj["root"], accounts[0]
    write(root, "Ref/a.png")
    write(root, "Ref/b.png")
    real = drive.shutil.copyfile

    def locked(src, dst):
        if src.endswith("a.png"):
            raise PermissionError(13, "Permission denied")
        return real(src, dst)
    monkeypatch.setattr(drive.shutil, "copyfile", locked)
    res = copy(root, link)
    assert res["failed"] == ["Ref/a.png: Permission denied"] and "Ref/b.png" in files(res["target"])
    monkeypatch.setattr(drive.shutil, "copyfile", real)
    res = copy(root, link, res["items"])
    assert res["files"] == 1 and "Ref/a.png" in files(res["target"])


def test_copy_refuses(proj, accounts, tmp_path):
    root = proj["root"]
    with pytest.raises(ValueError):                              # the project already lives in Drive
        copy(root, {"my_drive": str(tmp_path), "account": ""})
    with pytest.raises(FileNotFoundError):
        copy(root, {"my_drive": str(tmp_path / "gone"), "account": ""})
    with pytest.raises(RuntimeError):                            # the letter moved to the other account
        copy(root, dict(accounts[0], account="two@b.com"))
    assert not os.listdir(accounts[0]["my_drive"])


# ---------------------------------------------------------------------------- window
def test_link_from_the_window(win, proj, accounts, monkeypatch, tmp_path):
    from gmscreen.ui import drive_actions
    root = proj["root"]
    seen = []

    def pick_second(dlg):
        seen.append([dlg.list.item(i).text() for i in range(dlg.list.count())])
        assert dlg.account() is None and not dlg.b_link.isEnabled()        # two accounts: no silent default
        dlg.list.setCurrentRow(1)
        assert "two@b.com" in dlg.target.text()
        dlg._choose("link")
    monkeypatch.setattr(drive_actions.LinkDriveDialog, "exec", pick_second)
    win.link_drive()
    wait(_app(), lambda: win.settings.project(root).get("gdrive"))
    assert win.settings.project(root)["gdrive"] == accounts[1] and "one@a.com" in seen[0][0]
    target = drive.target_folder(root, accounts[1]["my_drive"])
    assert tree(target) and not os.listdir(accounts[0]["my_drive"])

    win.project.create_asset("Barrel", "Prop", "STATIC", "", 2048, "")     # a new asset gets its folder by itself
    win.refresh()
    wait(_app(), lambda: any(p.endswith("/Barrel/asset.json") for p in files(target)))
    crate = win.project.entity("Props/Prop/Crate")
    win.set_status([crate], "MDL", "review")                               # so does a status change
    copy_json = os.path.join(target, *crate.key.split("/"), "asset.json")
    wait(_app(), lambda: '"review"' in open(copy_json).read())

    monkeypatch.setattr(drive_actions.LinkDriveDialog, "exec", lambda dlg: dlg._choose("unlink"))
    win.link_drive()
    wait(_app(), lambda: not win.settings.project(root).get("gdrive"))
    assert tree(target)


def test_dialog_without_an_account(win, proj):
    from gmscreen.ui.drive_actions import LinkDriveDialog
    dlg = LinkDriveDialog(proj["root"], [], None, win)
    assert dlg.account() is None and not hasattr(dlg, "b_link")
