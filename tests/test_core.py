"""gms_core: folder layout, entities, publishing, Live update UE, folder renames, level sync maths."""
import json
import math
import os
import random
import struct
import zlib

import pytest

from gms_core import layout, levelsync as ls, live, model, project, publish, relayout, ue_paths, unreal


def png(path, w=64, h=64):
    """A tiny valid PNG (header is enough for publish.image_size)."""
    os.makedirs(os.path.dirname(path), exist_ok=True)

    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    raw = b"".join(b"\x00" + b"\x00\x00\x00" * w for _ in range(h))
    with open(path, "wb") as f:
        f.write(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
                + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


# ---------------------------------------------------------------------------- project and folders
def test_new_project_folders(proj):
    root = proj["root"]
    for name in ("Assets", "Environments", ".gmscreen"):
        assert os.path.isdir(os.path.join(root, name)), name
    for name in ("Ref", "Documents", "Story"):          # made when first used
        assert not os.path.exists(os.path.join(root, name)), name
    assert layout.find_root(proj["crate"]) == root
    assert proj["crate"] == os.path.join(root, "Assets", "Prop", "Crate")
    assert proj["lamp"] == os.path.join(root, "Environments", "Harbor", "Assets", "Lamp")
    for sub in ("Ref", "MDL", "TEX", os.path.join("TEX", "Bake")):
        assert os.path.isdir(os.path.join(proj["crate"], sub)), sub
    data = model.entity_data(proj["crate"])
    assert data["engine_name"] == "SM_Crate" and list(data["tasks"]) == ["MDL", "TEX"]
    assert model.task_file(proj["crate"], "MDL").endswith(os.path.join("MDL", "Crate_MDL.blend"))
    assert model.env_task_file(proj["harbor"], "LAYOUT").endswith(os.path.join("Layout", "Harbor_Layout.blend"))
    assert model.task_of_path(model.task_file(proj["crate"], "MDL")) == (proj["crate"], "MDL")


def test_names_and_categories():
    assert model.validate_name("Crate_01") == ""
    assert model.validate_name("1Crate") and model.validate_name("") and model.validate_name("Cr ate")
    assert model.tasks_for("Character", "SKELETAL") == ["MDL", "TEX", "RIG", "ANIM"]
    assert model.tasks_for("Prop", "SKELETAL") == ["MDL", "TEX", "RIG", "ANIM"]
    assert model.engine_asset_name("Hero", "skeletal") == "SK_Hero"


def test_duplicate_and_bad_env(proj):
    with pytest.raises(FileExistsError):
        model.create_asset(proj["root"], "Crate", "Prop", "STATIC")
    with pytest.raises(ValueError):
        model.create_asset(proj["root"], "Rock", "Prop", "STATIC", env="Nowhere")


def test_validate_layout():
    assert layout.validate(dict(layout.DEFAULTS)) == []
    bad = dict(layout.DEFAULTS, asset_file="{asset}", MDL="TEX")
    assert len(layout.validate(bad)) >= 2


def test_custom_layout_drives_paths(proj, tmp_path):
    root = str(tmp_path / "Custom")
    project.create(root, "Custom")
    layout.save(root, dict(layout.DEFAULTS, assets="Library", MDL="Model", asset_file="{task}_{asset}"))
    d = model.create_asset(root, "Rock", "Rock", "STATIC")
    assert d == os.path.join(root, "Library", "Rock", "Rock")
    assert model.task_file(d, "MDL") == os.path.join(d, "Model", "MDL_Rock.blend")


def test_layout_change_moves_files(proj):
    root, crate = proj["root"], proj["crate"]
    mdl = model.task_file(crate, "MDL")
    open(mdl, "wb").write(b"x")
    old = layout.read_names(root)
    new = dict(old, assets="Library", MDL="Model", asset_file="{asset}-{task}", BLOCKOUT="Block")
    moves = relayout.plan(root, old, new)
    assert any(m["dst"].endswith("Library") for m in moves)
    res = relayout.apply(root, old, new, moves, log=lambda *_: None)
    assert res["ok"], res
    layout.forget_roots()
    moved = os.path.join(root, "Library", "Prop", "Crate", "Model", "Crate-MDL.blend")
    assert os.path.isfile(moved)
    assert os.path.isdir(os.path.join(proj["harbor"], "Block"))
    assert layout.read_names(root)["assets"] == "Library"
    assert layout.previous(root)[-1]["assets"] == "Assets"


# ---------------------------------------------------------------------------- publishing
def test_texture_publish_replaces_one_live_version(proj):
    root, crate = proj["root"], proj["crate"]
    for m in ("BC", "N", "ORM"):
        png(os.path.join(model.tex_export_dir(crate), f"T_Crate_{m}.png"))
    r1 = publish.publish_task(root, crate, "TEX", comment="first", user="me", log=lambda *_: None)
    assert r1["ok"], r1
    r2 = publish.publish_task(root, crate, "TEX", comment="second", user="me", log=lambda *_: None)
    assert r2["record"]["version"] == 2
    d = publish.task_dir(crate, "TEX")
    assert sorted(os.listdir(d)) == ["T_Crate_BC.png", "T_Crate_N.png", "T_Crate_ORM.png", "publish.json"]
    assert not [n for n in os.listdir(publish.publish_base(crate)) if n.startswith(publish.STAGING_PREFIX)]
    assert publish.state(crate, "TEX")["version"] == 2
    acts = open(project.activity_path(root, project.current_user(root)), encoding="utf-8").read().splitlines()
    last = json.loads(acts[-1])
    assert last["action"] == "publish" and last["entity"] == "Assets/Prop/Crate" and last["text"] == "second"


def test_failed_validation_keeps_previous(proj):
    root, crate = proj["root"], proj["crate"]
    png(os.path.join(model.tex_export_dir(crate), "T_Crate_BC.png"))
    assert publish.publish_task(root, crate, "TEX", log=lambda *_: None)["ok"]

    def bad_export(*_a):
        return {"files": [], "validation": {"errors": ["Scale not applied on SM_Crate"], "warnings": []}}
    res = publish.publish_task(root, crate, "MDL", exporter=bad_export, log=lambda *_: None)
    assert not res["ok"] and "Scale" in res["message"]
    assert publish.state(crate, "MDL")["state"] == "failed"
    assert publish.record(crate, "TEX")["version"] == 1


def test_publish_without_unreal_project_is_fine(proj):
    root, crate = proj["root"], proj["crate"]
    staged = os.path.join(str(proj["root"]), "stage_SM_Crate.fbx")
    open(staged, "wb").write(b"fbx")

    def export(*_a):
        return {"files": [("SM_Crate.fbx", staged, "mesh")], "validation": {"errors": [], "warnings": []}}
    res = publish.publish_task(root, crate, "MDL", exporter=export, log=lambda *_: None)
    assert res["ok"] and "Unreal not updated" in res["unreal"]
    assert publish.published_file(crate, "MDL", "mesh").endswith("SM_Crate.fbx")


# ---------------------------------------------------------------------------- Live update UE
def test_live_link_source_and_restore(proj, monkeypatch):
    root, crate = proj["root"], proj["crate"]
    work = model.task_file(crate, "MDL")
    open(work, "wb").write(b"w")
    assert live.link_source(crate) == (work, False)     # nothing published yet: the work file
    staged = os.path.join(root, "x.blend")
    open(staged, "wb").write(b"p")
    publish.write(crate, "MDL", [("Crate_MDL.blend", staged, "blend")])
    pub = publish.published_file(crate, "MDL", "blend")
    assert live.link_source(crate, live_on=False) == (pub, True)
    assert live.link_source(crate, live_on=True) == (work, False)
    project.set_user_setting(live.SETTING, True)
    assert live.enabled() and live.link_source(crate) == (work, False)

    calls = []
    monkeypatch.setattr(publish, "update_unreal", lambda r, d, t, log=print, offline=True:
                        calls.append((d, t, offline)) or {"ok": True, "message": "ok"})
    live.record_push(root, crate, "MDL")
    msg = live.set_enabled(False, log=lambda *_: None)
    assert not live.enabled() and calls == [(crate, "MDL", False)] and "1 asset" in msg
    assert live.pushes() == {}


def test_push_work_quiet_without_editor(proj, monkeypatch):
    def no_editor(*_a, **_k):
        raise unreal.NoEditor()
    monkeypatch.setattr(unreal, "import_asset", no_editor)
    res = live.push_work(proj["root"], proj["crate"], ("textures",), quiet=True, log=lambda *_: None)
    assert not res.get("ok") and live.pushes() == {}


# ---------------------------------------------------------------------------- Unreal paths
def test_ue_paths(proj, tmp_path):
    root = proj["root"]
    assert ue_paths.content_root(root) == "/Game"
    # Unreal mirrors Explorer
    assert ue_paths.asset_ue_mesh(root, proj["crate"]) == "/Game/Assets/Prop/Crate/SM_Crate"
    assert ue_paths.default_level(root, "Harbor") == "/Game/Environments/Harbor/Harbor"
    assert ue_paths.env_mesh_dir(root, "Harbor") == "/Game/Environments/Harbor/Layout"
    assert ue_paths.asset_for_ue_path(root, "/Game/Assets/Prop/Crate/SM_Crate") == proj["crate"]
    assert ue_paths.disk_for_ue_dir(root, "/Game/Assets/Prop/Crate") == os.path.normpath(proj["crate"])
    up = tmp_path / "Game" / "Game.uproject"
    up.parent.mkdir()
    up.write_text(json.dumps({"FileVersion": 3, "Plugins": []}))
    changed = ue_paths.setup_ue_project(str(up), root, log=lambda *_: None)
    data = json.loads(up.read_text())
    assert {p["Name"] for p in data["Plugins"]} == {"PythonScriptPlugin", "EditorScriptingUtilities"}
    assert ue_paths.remote_execution_on(str(up)) and len(changed) == 3
    for f in ("Assets", "Environments", "Core", "Blueprints", "UI"):
        assert os.path.isdir(up.parent / "Content" / f)
    assert ue_paths.uproject_for_root(root) == os.path.normpath(str(up))
    assert ue_paths.root_for_uproject(str(up)) == os.path.normpath(root)


# ---------------------------------------------------------------------------- level sync maths
def _close(a, b, tol=1e-6):
    return all(abs(x - y) <= tol for x, y in zip(a, b))


def test_levelsync_axes_units_and_round_trip():
    xf = ls.b2u_xf((1, 2, 3), (1, 0, 0, 0), (1, 1, 1))
    assert _close(xf["t"], (100.0, -200.0, 300.0))
    rnd = random.Random(1)
    for kind in ("mesh", "light", "camera"):
        for _ in range(50):
            loc = tuple(rnd.uniform(-50, 50) for _ in range(3))
            q = [rnd.gauss(0, 1) for _ in range(4)]
            n = math.sqrt(sum(c * c for c in q))
            q = tuple(c / n for c in q)
            s = tuple(rnd.uniform(0.1, 3) for _ in range(3))
            loc2, q2, s2 = ls.u2b_xf(ls.b2u_xf(loc, q, s, kind), kind)
            assert _close(loc, loc2) and _close(s, s2)
            assert abs(abs(sum(a * b for a, b in zip(q, q2))) - 1) < 1e-6


def test_levelsync_merge():
    c = ls.merge({"items": {}}, {"items": {"a": {"name": "Rock"}}}, {"items": {}})
    assert len(c) == 1 and c[0]["op"] == "add" and c[0]["to"] == "ue" and not c[0]["conflict"]


def test_setup_removes_empty_stray_folders(proj, tmp_path):
    root = proj["root"]
    up = tmp_path / "U" / "U.uproject"
    up.parent.mkdir()
    up.write_text(json.dumps({"FileVersion": 3, "Plugins": []}))
    content = up.parent / "Content"
    (content / "Elixir-Elixir" / "Assets").mkdir(parents=True)        # made by an earlier setup: empty
    (content / "Props").mkdir()
    (content / "Props" / "SM_Rock.uasset").write_text("x")            # holds an asset: kept (Convert sorts it)
    ue_paths.setup_ue_project(str(up), root, log=lambda *_: None)
    assert not (content / "Elixir-Elixir").exists() and (content / "Props" / "SM_Rock.uasset").exists()
    assert (content / "Assets").is_dir() and (content / "Environments").is_dir()
