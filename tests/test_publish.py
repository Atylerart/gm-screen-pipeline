"""Automatic publishing: publish folder, check-in trigger/queue, locks (fake cm), validation, Unreal step."""
import json
import os
import struct
import sys
import zlib

import pytest

import pipeline_core as pc
from gmscreen.core import plastic, publisher
from gmscreen.core import publish as pub

HERE = os.path.dirname(os.path.abspath(__file__))


def png(path, w, h):
    raw = b"".join(b"\x00" + b"\x80\x80\x80" * w for _ in range(h))
    chunk = lambda t, d: struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)  # noqa
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
                + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


@pytest.fixture
def ws(tmp_path, monkeypatch):
    """A Plastic workspace (fake cm) holding a game project with one asset."""
    root = tmp_path / "ws"
    (root / ".plastic").mkdir(parents=True)
    wrapper = tmp_path / ("cm.bat" if sys.platform.startswith("win") else "cm")
    if sys.platform.startswith("win"):
        wrapper.write_text(f'@"{sys.executable}" "{os.path.join(HERE, "fake_cm.py")}" %*\n')
    else:
        wrapper.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{os.path.join(HERE, "fake_cm.py")}" "$@"\n')
        wrapper.chmod(0o755)
    monkeypatch.setenv("GMS_CM", str(wrapper))
    monkeypatch.setenv("FAKE_CM_USER", "austin")
    appdata = tmp_path / "appdata"
    monkeypatch.setenv("APPDATA", str(appdata))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(appdata))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    plastic._ws_cache.clear()
    plastic._me.clear()
    pc.create_blender_project(str(root), "Demo")
    os.makedirs(root / ".gmscreen", exist_ok=True)
    pc.write_json(str(root / ".gmscreen" / "project.json"), {"name": "Demo", "mode": "game"})
    asset = pc.create_asset_folders(str(root), "Crate", "Prop", "static")
    return str(root), asset


def test_task_of_path(ws):
    root, asset = ws
    assert pub.task_of_path(root, os.path.join(asset, "MDL", "Crate_MDL.blend")) == (asset, "MDL")
    assert pub.task_of_path(root, os.path.join(asset, "TEX", "Crate.spp")) == (asset, "TEX")
    assert pub.task_of_path(root, os.path.join(asset, "Publish", "MDL", "Crate_MDL.blend")) == ("", "")
    assert pub.task_of_path(root, os.path.join(asset, "asset.json"))[1] == ""
    assert pub.publish_base(root, asset) == os.path.join(asset, "Publish")


def test_create_replaces_one_live_version(ws, tmp_path):
    root, asset = ws
    src = tmp_path / "SM_Crate.fbx"
    src.write_bytes(b"one")
    r1 = pub.create(root, asset, "MDL", [("SM_Crate.fbx", str(src), "mesh")], user="austin")
    assert r1["version"] == 1
    src.write_bytes(b"two")
    r2 = pub.create(root, asset, "MDL", [("SM_Crate.fbx", str(src), "mesh")], user="austin")
    assert r2["version"] == 2
    d = pub.task_dir(root, asset, "MDL")
    assert sorted(os.listdir(d)) == ["SM_Crate.fbx", "publish.json"]
    assert open(os.path.join(d, "SM_Crate.fbx"), "rb").read() == b"two"
    assert not [n for n in os.listdir(os.path.dirname(d)) if n.startswith(".gms_")]   # no leftovers
    assert pub.published_file(root, asset, "MDL", role="mesh") == os.path.join(d, "SM_Crate.fbx")


def test_texture_validation(tmp_path):
    png(str(tmp_path / "T_A_BC.png"), 64, 64)
    png(str(tmp_path / "T_A_N.png"), 60, 64)
    v = publisher.validate_textures({"A": {"BC": str(tmp_path / "T_A_BC.png"), "N": str(tmp_path / "T_A_N.png")}})
    assert any("power of two" in e for e in v["errors"])
    assert any("ORM" in w for w in v["warnings"])
    assert publisher.image_size(str(tmp_path / "T_A_BC.png")) == (64, 64)


def test_trigger_queue_and_tex_publish(ws, monkeypatch):
    root, asset = ws
    for m in ("BC", "N", "ORM"):
        png(os.path.join(pc.tex_export_dir(asset), f"T_Crate_{m}.png"), 32, 32)
    with open(os.path.join(asset, "TEX", "Crate.spp"), "wb") as f:
        f.write(b"spp")
    # The artist checks in the Painter project (cs:1); Plastic runs the trigger.
    cs = plastic.checkin([os.path.join(asset, "TEX")], "Crate textures")
    assert cs == 1
    spawned = []
    monkeypatch.setattr(publisher, "spawn_worker", lambda: spawned.append(1) or True)
    publisher.trigger_main("", {"PLASTIC_CHANGESET": "cs:1@rep:test@repserver:local",
                                "PLASTIC_COMMENT": "Crate textures", "PLASTIC_WKSPACE_PATH": root})
    assert spawned and len(publisher.queue()) == 1
    # Our own publish check-ins never queue again
    publisher.trigger_main("", {"PLASTIC_CHANGESET": "cs:9", "PLASTIC_COMMENT": pub.COMMENT_TAG + " x",
                                "PLASTIC_WKSPACE_PATH": root})
    assert len(publisher.queue()) == 1
    ue_calls = []
    monkeypatch.setattr(publisher, "update_unreal", lambda *a, **k: ue_calls.append(a[2]) or (True, [], ""))
    assert publisher.worker_main(settings={"blender_exe": "", "ue_editor_exe": ""}) == 1
    assert publisher.queue() == []
    rec = pub.record(root, asset, "TEX")
    assert rec and rec["changeset"] == 1 and rec["comment"] == "Crate textures"
    assert sorted(f["name"] for f in rec["files"]) == ["T_Crate_BC.png", "T_Crate_N.png", "T_Crate_ORM.png"]
    assert ue_calls == ["TEX"]
    assert pub.state(asset, "TEX")["state"] == "ok"
    # The publish was checked in as its own tagged changeset
    st = json.load(open(os.path.join(root, ".plastic", "fake.json")))
    assert st["changesets"][-1]["comment"].startswith(pub.COMMENT_TAG + " Crate TEX #1 from cs:1")
    assert any("Publish" in p for p in st["changesets"][-1]["paths"])


def test_failed_validation_keeps_previous(ws, monkeypatch):
    root, asset = ws
    for m in ("BC", "N", "ORM"):
        png(os.path.join(pc.tex_export_dir(asset), f"T_Crate_{m}.png"), 32, 32)
    monkeypatch.setattr(publisher, "update_unreal", lambda *a, **k: (True, [], ""))
    publisher.publish_task(root, asset, "TEX", None)
    assert pub.current_version(root, asset, "TEX") == 1
    png(os.path.join(pc.tex_export_dir(asset), "T_Crate_BC.png"), 30, 32)       # broken
    res = publisher.publish_task(root, asset, "TEX", None)
    assert not res["ok"]
    assert pub.current_version(root, asset, "TEX") == 1                        # old publish stays live
    st = pub.state(asset, "TEX")
    assert st["state"] == "failed" and "power of two" in st["message"] and st["version"] == 1


def test_locks(ws, monkeypatch):
    root, asset = ws
    f = os.path.join(asset, "MDL", "Crate_MDL.blend")
    os.makedirs(os.path.dirname(f), exist_ok=True)
    open(f, "wb").write(b"x")
    assert plastic.checkout(f)[0]
    monkeypatch.setenv("FAKE_CM_USER", "jordan")
    plastic._me.clear()
    ok, owner, _ = plastic.checkout(f)
    assert not ok and owner == "austin"
    assert plastic.lock_owner(f) == "austin"


def test_unreal_waits_on_lock(ws, tmp_path, monkeypatch):
    root, asset = ws
    up = tmp_path / "ue"                       # Unreal project inside the same workspace
    up = os.path.join(root, "UE")
    os.makedirs(os.path.join(up, "Content", "Demo", "Prop", "Crate"))
    uproject = os.path.join(up, "Demo.uproject")
    open(uproject, "w").write("{}")
    uasset = os.path.join(up, "Content", "Demo", "Prop", "Crate", "SM_Crate.uasset")
    open(uasset, "wb").write(b"u")
    monkeypatch.setattr(publisher.rt, "uproject_for_root", lambda r: uproject)
    monkeypatch.setattr(publisher.rt, "content_root", lambda r: "/Game/Demo")
    src = tmp_path / "SM_Crate.fbx"
    src.write_bytes(b"m")
    pub.create(root, asset, "MDL", [("SM_Crate.fbx", str(src), "mesh")])
    monkeypatch.setenv("FAKE_CM_USER", "jordan")
    plastic._me.clear()
    assert plastic.checkout(uasset)[0]           # Jordan is editing the mesh asset in Unreal
    monkeypatch.setenv("FAKE_CM_USER", "austin")
    plastic._me.clear()
    called = []
    monkeypatch.setattr(publisher.rt, "run_in_ue", lambda *a, **k: called.append(1) or (True, []))
    ok, paths, msg = publisher.update_unreal(root, asset, "MDL", {"ue_editor_exe": "x"})
    assert not ok and msg.startswith("Waiting on jordan") and not called
    # Jordan checks in: now it goes through (in the open editor)
    monkeypatch.setenv("FAKE_CM_USER", "jordan")
    plastic._me.clear()
    plastic.undo([uasset])
    monkeypatch.setenv("FAKE_CM_USER", "austin")
    plastic._me.clear()
    monkeypatch.setattr(publisher.rt, "run_in_ue",
                        lambda code, *a, **k: called.append(code) or (True, ['GMS_UE_RESULT {"ok": true}']))
    ok, paths, msg = publisher.update_unreal(root, asset, "MDL", {"ue_editor_exe": "x"})
    assert ok and paths and not msg
    assert os.path.join(asset, "Publish", "MDL", "SM_Crate.fbx").replace("\\", "\\\\") in called[-1] or \
        "SM_Crate.fbx" in called[-1]


def test_catch_up(ws, monkeypatch):
    root, asset = ws
    assert publisher.catch_up(root) == 0          # first look: remembers where it is
    png(os.path.join(pc.tex_export_dir(asset), "T_Crate_BC.png"), 32, 32)
    with open(os.path.join(asset, "TEX", "Crate.spp"), "wb") as f:
        f.write(b"spp")
    plastic.checkin([os.path.join(asset, "TEX")], "tex")
    assert publisher.catch_up(root) == 1
    assert publisher.catch_up(root) == 0          # not twice
    assert publisher.queue()[0]["changeset"] == 1


def test_trigger_command():
    cmd = plastic.trigger_command([r"C:\Program Files\GMScreen\GMScreen.exe"])
    assert cmd == r'"C:\Program Files\GMScreen\GMScreen.exe" --publish-trigger'


def test_live_push_undone_restores_publish(ws, tmp_path, monkeypatch):
    root, asset = ws
    up = os.path.join(root, "UE")
    content = os.path.join(up, "Content", "Demo", "Prop", "Crate")
    os.makedirs(content)
    uproject = os.path.join(up, "Demo.uproject")
    open(uproject, "w").write("{}")
    monkeypatch.setattr(publisher.rt, "uproject_for_root", lambda r: uproject)
    monkeypatch.setattr(publisher.rt, "content_root", lambda r: "/Game/Demo")
    src = tmp_path / "SM_Crate.fbx"
    src.write_bytes(b"m")
    pub.create(root, asset, "MDL", [("SM_Crate.fbx", str(src), "mesh")])
    # Austin edits MDL (checked out) and his Blender pushed it live to his Unreal
    mdl = os.path.join(asset, "MDL", "Crate_MDL.blend")
    open(mdl, "wb").write(b"x")
    plastic.checkout(mdl)
    pc.write_json(os.path.join(publisher.rt.app_data_dir(), publisher.LIVE_FILE),
                  {asset: {"time": pc.now_iso(), "task": "MDL"}})
    calls = []
    monkeypatch.setattr(publisher.rt, "run_in_ue", lambda code, *a, **k: calls.append(code) or (True, []))
    assert publisher.restore_reverted(None) == 0 and not calls          # still editing: stays live
    plastic.undo([os.path.join(asset, "MDL")])                         # he abandons the change
    os.remove(mdl)
    assert publisher.restore_reverted(None) == 1 and calls            # Unreal gets the publish back
    assert "Publish" in calls[0]
    assert publisher.live_pushes() == {}


def test_tracker_checkin_only_shares_tracker_data(ws):
    root, asset = ws
    mdl = os.path.join(asset, "MDL", "Crate_MDL.blend")
    with open(mdl, "wb") as f:
        f.write(b"blend")
    pc.set_task(asset, "MDL", status="wip")
    pc.write_json(os.path.join(root, ".gmscreen", "users.json"), {"users": [{"id": "austin", "name": "Austin"}]})
    pend = plastic.tracker_pending(root)
    assert os.path.join(asset, "asset.json") in pend
    assert os.path.join(root, ".gmscreen", "users.json") in pend
    assert mdl not in pend                                   # work files are never auto-checked in
    cs, n = plastic.checkin_tracker(root, "Austin")
    assert cs == 1 and n == len(pend)
    st = json.load(open(os.path.join(root, ".plastic", "fake.json")))
    assert st["changesets"][-1]["comment"].startswith(pub.TRACKER_TAG)
    assert mdl not in st["changesets"][-1]["paths"]
    assert plastic.tracker_pending(root) == []
    # The publish trigger ignores tracker check-ins
    publisher.trigger_main("", {"PLASTIC_CHANGESET": "cs:1", "PLASTIC_COMMENT": st["changesets"][-1]["comment"],
                                "PLASTIC_WKSPACE_PATH": root})
    assert publisher.queue() == []


def test_task_checkin_paths_and_keep_lock(ws):
    root, asset = ws
    mdl = os.path.join(asset, "MDL", "Crate_MDL.blend")
    with open(mdl, "wb") as f:
        f.write(b"blend")
    paths = pc.task_checkin_paths(asset, "MDL")
    assert paths == [os.path.join(asset, "MDL"), os.path.join(asset, "asset.json")]
    plastic.checkout(mdl)
    cs = plastic.checkin_keep_lock(paths, pc.default_checkin_comment(asset, "MDL"), keep_open=mdl)
    assert cs == 1
    st = json.load(open(os.path.join(root, ".plastic", "fake.json")))
    assert st["changesets"][-1]["comment"] == "Crate Modeling: update"
    assert mdl in st["checkedout"]                           # still locked by the person who has it open


def test_publish_results_are_recorded(ws, monkeypatch):
    root, asset = ws
    for m in ("BC", "N", "ORM"):
        png(os.path.join(pc.tex_export_dir(asset), f"T_Crate_{m}.png"), 32, 32)
    monkeypatch.setattr(publisher, "update_unreal", lambda *a, **k: (True, [], ""))
    t0 = 0
    publisher.publish_task(root, asset, "TEX", None)
    png(os.path.join(pc.tex_export_dir(asset), "T_Crate_BC.png"), 30, 32)
    publisher.publish_task(root, asset, "TEX", None)
    res = publisher.recent_results(t0)
    assert [r["kind"] for r in res[-2:]] == ["ok", "failed"]
    assert res[-2]["message"].startswith("Published #1") and res[-1]["entity"] == "Crate"


def test_team_info_for_blender_panel(ws):
    root, asset = ws
    pc.write_json(os.path.join(root, ".gmscreen", "users.json"), {"users": [{"id": "sam", "name": "Sam Lee"}]})
    pc.update_json(os.path.join(asset, "asset.json"),
                   lambda d: d["tasks"]["MDL"].update(status="retake", assignee="sam"))
    nd = os.path.join(root, ".gmscreen", "notes", "Assets__Prop__Crate")
    pc.write_json(os.path.join(nd, "1.json"), {"task": "MDL", "author": "sam", "time": "2026-12-01T10:00:00",
                                               "text": "old"})
    pc.write_json(os.path.join(nd, "2.json"), {"task": "MDL", "author": "sam", "time": "2026-12-02T10:00:00",
                                               "text": "Lid too thick"})
    pc.write_json(os.path.join(nd, "3.json"), {"task": "TEX", "author": "sam", "time": "2026-12-03T10:00:00",
                                               "text": "not for MDL"})
    info = pc.team_info(root, asset, "MDL")
    assert info["status"] == "retake" and info["assignee"] == "Sam Lee"
    assert info["note"]["text"] == "Lid too thick" and info["note"]["author"] == "Sam Lee"
    assert pc.project_mode(root) == "game"
    assert pc.team_info(root, "/nope", "MDL")["status"] == ""


def test_delete_asset_from_project(ws):
    from gmscreen.core.project import Project
    root, asset = ws
    mdl = os.path.join(asset, "MDL", "Crate_MDL.blend")
    with open(mdl, "wb") as f:
        f.write(b"blend")
    plastic.checkin([asset], "add crate")
    os.makedirs(os.path.join(asset, ".local", "Export"), exist_ok=True)
    with open(os.path.join(asset, ".local", "Export", "SM_Crate.fbx"), "w") as f:
        f.write("x")
    p = Project(root, None, mode=pc.MODE_GAME)
    p.scan() if hasattr(p, "scan") else None
    key = "Assets/Prop/Crate"
    p.assets.setdefault(key, p._new_entity(asset, "asset")) if key not in p.assets else None
    msgs = []
    assert p.delete_entities([key], log=msgs.append) == [key]
    assert any("Removing" in m for m in msgs)                       # went through Plastic
    st = json.load(open(os.path.join(root, ".plastic", "fake.json")))
    assert os.path.abspath(mdl) in st["removed"]
    assert not os.path.exists(asset)
    binned = os.listdir(os.path.join(root, ".local", "Deleted"))
    assert len(binned) == 1 and binned[0].startswith("Crate_")
    assert key not in p.assets


def test_connect_version_control(ws, tmp_path, monkeypatch):
    """Setup check asks for version control; connecting makes the folder a workspace and checks it in."""
    import shutil
    from gmscreen.core import vcs, setupcheck
    from gmscreen.core.project import Project
    from gmscreen.core.settings import Settings
    root, _asset = ws
    shutil.rmtree(os.path.join(root, ".plastic"))          # a project not in Plastic yet
    plastic._ws_cache.clear()
    monkeypatch.setenv("FAKE_CM_SERVER", str(tmp_path / "server.json"))
    p = Project(root)
    rows = {r["id"]: r for r in setupcheck.run(Settings(), p)}
    assert rows["vcs"]["ok"] is False and rows["vcs"]["fix"] == "vcs"
    prov = vcs.provider("plastic")
    assert prov.default_server() == ""                       # no repos yet
    import json
    json.dump({"server": "neworg@cloud", "repos": {}, "profiles": [
        {"name": "old_profile", "server": "oldorg@cloud", "user": "a"},
        {"name": "new_profile", "server": "neworg@cloud", "user": "a"}]}, open(tmp_path / "server.json", "w"))
    assert prov.servers(["mine@cloud"]) == ["mine@cloud", "oldorg@cloud", "neworg@cloud"]
    srv = json.load(open(tmp_path / "server.json"))
    srv["signed_out"] = ["oldorg@cloud"]
    json.dump(srv, open(tmp_path / "server.json", "w"))
    ok, user, err, _repos = prov.sign_in("oldorg@cloud")
    assert not ok and "not authenticated" in err
    ok, user, _err, _repos = prov.sign_in("neworg@cloud")
    assert ok and user == "a"
    prov.remove_profile("old_profile")
    assert prov.servers() == ["neworg@cloud"]
    spec = prov.create_repo("neworg@cloud", "Demo")
    assert spec in prov.list_repos("neworg@cloud")
    assert prov.repo_has_content(spec) is False
    msg = prov.connect(root, spec, log=lambda *_: None)
    assert "changeset 1" in msg
    assert plastic.workspace_root(root) == root
    ignore = open(os.path.join(root, "ignore.conf")).read()
    assert "**/.local" in ignore
    vcs.set_choice(p, "plastic")
    rows = {r["id"]: r for r in setupcheck.run(Settings(), Project(root))}
    assert rows["vcs"]["ok"] is True
    # choosing "none" also satisfies the check
    vcs.set_choice(p, vcs.NONE)
    assert {r["id"]: r for r in setupcheck.run(Settings(), Project(root))}["vcs"]["ok"] is True


def test_install_trigger_name_and_server(ws):
    """Plastic refuses ' in trigger names; the trigger goes to the workspace's server, not the client default."""
    import json
    root, _asset = ws
    assert all(c not in plastic.TRIGGER_NAME for c in "@#/:\"?'\n\r")
    ok, msg = plastic.install_trigger([r"C:\Program Files\GMScreen\GMScreen.exe"], cwd=root)
    assert ok, msg
    st = json.load(open(os.path.join(root, ".plastic", "fake.json")))
    assert st["triggers"][-1]["name"] == plastic.TRIGGER_NAME
    assert st["triggers"][-1]["server"] == "testorg@cloud"
    assert plastic.trigger_installed(root)


def test_existing_workspace_move_into(ws, tmp_path, monkeypatch):
    """Use an existing workspace: the project folder moves into it and is checked in."""
    import json
    import shutil
    from gmscreen.core import vcs
    root, _asset = ws
    shutil.rmtree(os.path.join(root, ".plastic"))
    plastic._ws_cache.clear()
    monkeypatch.setenv("FAKE_CM_SERVER", str(tmp_path / "server.json"))
    other = tmp_path / "plasticws"
    other.mkdir()
    prov = vcs.provider("plastic")
    prov.create_repo("neworg@cloud", "Main")
    plastic.run(["wk", "mk", "Main_ws", str(other), "Main@neworg@cloud"])
    assert ("Main_ws", str(other)) in prov.list_workspaces()
    new = prov.move_into(root, str(other), log=lambda *_: None)
    assert new == os.path.join(str(other), "ws") and not os.path.exists(root)
    assert plastic.workspace_root(new) == str(other)
    st = json.load(open(other / ".plastic" / "fake.json"))
    assert st["changesets"] and any("asset.json" in p for p in st["changesets"][-1]["paths"])


def test_project_in_workspace_subfolder(ws, tmp_path, monkeypatch):
    """Workspace at Elixir/, GM's Screen project at Elixir/Art, Unreal beside it: check-in, tracker check-in,
    trigger -> publish target, trigger install, ignore.conf at the workspace root, setup check."""
    import shutil
    from gmscreen.core import setupcheck, vcs
    from gmscreen.core.project import Project
    from gmscreen.core.settings import Settings
    old_root, _ = ws
    wsroot = tmp_path / "Elixir"
    (wsroot / "Unreal").mkdir(parents=True)
    shutil.move(os.path.join(old_root, ".plastic"), wsroot / ".plastic")
    shutil.move(old_root, wsroot / "Art")
    root = str(wsroot / "Art")
    asset = os.path.join(root, "Assets", "Prop", "Crate")
    plastic._ws_cache.clear()
    assert plastic.workspace_root(root) == str(wsroot)
    p = Project(root)
    assert vcs.chosen(p) == "plastic"
    # ignore rules go to the workspace root
    vcs_rules = plastic.ensure_ignore_rules(root, vcs.IGNORE_RULES)
    assert vcs_rules and os.path.isfile(wsroot / "ignore.conf") and not os.path.isfile(os.path.join(root, "ignore.conf"))
    # task check-in from the subfolder
    with open(os.path.join(asset, "TEX", "Crate.spp"), "wb") as f:
        f.write(b"spp")
    cs = plastic.checkin([os.path.join(asset, "TEX")], "Crate textures")
    assert cs == 1
    # the trigger maps the changeset back to the project in the subfolder
    targets = publisher.job_targets({"workspace": str(wsroot), "changeset": cs})
    assert (root, asset, "TEX") in targets
    # tracker data check-in
    pc.update_json(os.path.join(asset, "asset.json"), lambda d: d.setdefault("tasks", {}).setdefault(
        "MDL", {}).__setitem__("status", "review"))
    tcs, n = plastic.checkin_tracker(root, "austin")
    assert tcs and n >= 1
    # trigger install from the project folder (Setup check passes the workspace root, the dialog the project)
    ok, msg = plastic.install_trigger(["GMScreen.exe"], cwd=plastic.workspace_root(root))
    assert ok, msg
    assert plastic.trigger_installed(root)
    rows = {r["id"]: r for r in setupcheck.run(Settings(), Project(root))}
    assert rows["vcs"]["ok"] and rows["trigger"]["ok"]
