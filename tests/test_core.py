"""gms_core: folder layout, entities, publishing and its status, folder renames, Unreal paths, level sync maths."""
import json
import math
import os
import random
import struct
import zlib

import pytest

from gms_core import layout, levelsync as ls, model, project, publish, relayout, ue_paths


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
    for name in ("Characters", "Props", "Materials", "Environments", ".gmscreen"):
        assert os.path.isdir(os.path.join(root, name)), name
    for name in ("Ref", "Documents", "Story"):          # made when first used
        assert not os.path.exists(os.path.join(root, name)), name
    assert layout.find_root(proj["crate"]) == root
    assert proj["crate"] == os.path.join(root, "Props", "Prop", "Crate")
    assert proj["lamp"] == os.path.join(root, "Environments", "Harbor", "Lamp")
    for sub in ("Ref", "Export"):
        assert os.path.isdir(os.path.join(proj["crate"], sub)), sub
    assert not os.path.exists(os.path.join(proj["crate"], "MDL"))
    data = model.entity_data(proj["crate"])
    assert data["engine_name"] == "SM_Crate" and list(data["tasks"]) == ["CONCEPT", "MDL", "TEX", "IMPLEMENT"]
    assert model.asset_file(proj["crate"]) == os.path.join(proj["crate"], "Crate.blend")
    assert model.painter_project(proj["crate"]) == os.path.join(proj["crate"], "Crate.spp")
    assert model.work_file(proj["crate"], "TEX") == os.path.join(proj["crate"], "Crate_Tex.blend")
    assert model.env_file(proj["harbor"]) == os.path.join(proj["harbor"], "Harbor_Blockout.blend")
    assert model.work_file(proj["harbor"], "LAYOUT") == os.path.join(proj["harbor"], "Harbor_Layout.blend")
    assert model.file_tasks(model.env_file(proj["harbor"], "DRESSING"))[1] == ["DRESSING"]   # one file per step
    assert model.work_file(proj["crate"], "CONCEPT") == model.concept_file(proj["crate"]) and \
        model.work_file(proj["crate"], "IMPLEMENT") == ""
    assert model.task_of_path(model.asset_file(proj["crate"])) == (proj["crate"], "MDL")
    assert model.task_of_path(os.path.join(proj["crate"], "Export", "SM_Crate.fbx")) == (proj["crate"], "")
    assert sorted(model.iter_assets(root)) == sorted([proj["crate"], proj["lamp"]])


def test_character_and_material_folders(proj):
    root = proj["root"]
    hero = model.create_asset(root, "Hero", "Character", "SKELETAL")
    assert hero == os.path.join(root, "Characters", "Hero")
    assert os.path.isdir(os.path.join(hero, "Animations"))
    assert model.anim_file(hero) == os.path.join(hero, "Animations", "Hero_Anim.blend")
    assert model.file_tasks(model.asset_file(hero))[1] == ["MDL"]             # the rig is never in the model file
    assert model.task_of_path(model.rig_file(hero)) == (hero, "RIG")
    mat = model.create_asset(root, "MetalPainted", "Material", "STATIC")
    assert mat == os.path.join(root, "Materials", "MetalPainted")
    with pytest.raises(ValueError):
        model.create_asset(root, "Export", "Prop", "STATIC", env="Harbor")      # a pipeline folder's name


def test_names_and_categories():
    assert model.validate_name("Crate_01") == ""
    assert model.validate_name("1Crate") and model.validate_name("") and model.validate_name("Cr ate")
    assert model.tasks_for("Character", "SKELETAL") == ["CONCEPT", "SCULPT", "MDL", "TEX", "RIG", "ANIM",
                                                        "IMPLEMENT"]
    assert model.tasks_for("Prop", "SKELETAL") == ["CONCEPT", "MDL", "TEX", "RIG", "ANIM", "IMPLEMENT"]
    assert model.tasks_for("Prop", "STATIC") == ["CONCEPT", "MDL", "TEX", "IMPLEMENT"]
    assert model.engine_asset_name("Hero", "skeletal") == "SK_Hero"


def test_duplicate_and_bad_env(proj):
    with pytest.raises(FileExistsError):
        model.create_asset(proj["root"], "Crate", "Prop", "STATIC")
    with pytest.raises(ValueError):
        model.create_asset(proj["root"], "Rock", "Prop", "STATIC", env="Nowhere")


def test_validate_layout():
    assert layout.validate(dict(layout.DEFAULTS)) == []
    bad = dict(layout.DEFAULTS, asset_file="Model", export="Ref")
    assert len(layout.validate(bad)) >= 2


def test_custom_layout_drives_paths(proj, tmp_path):
    root = str(tmp_path / "Custom")
    project.create(root, "Custom")
    layout.save(root, dict(layout.DEFAULTS, props="Library", asset_file="{asset}_Model"))
    d = model.create_asset(root, "Rock", "Rock", "STATIC")
    assert d == os.path.join(root, "Library", "Rock", "Rock")
    assert model.asset_file(d) == os.path.join(d, "Rock_Model.blend")


def test_layout_change_moves_files(proj):
    root, crate = proj["root"], proj["crate"]
    open(model.asset_file(crate), "wb").write(b"x")
    open(model.env_file(proj["harbor"]), "wb").write(b"x")
    old = layout.read_names(root)
    new = dict(old, props="Library", asset_file="{asset}_Model", export="ForUnreal", env_file="{env}_Level_{step}")
    moves = relayout.plan(root, old, new)
    assert any(m["dst"].endswith("Library") for m in moves)
    res = relayout.apply(root, old, new, moves, log=lambda *_: None)
    assert res["ok"], res
    layout.forget_roots()
    moved = os.path.join(root, "Library", "Prop", "Crate")
    assert os.path.isfile(os.path.join(moved, "Crate_Model.blend"))
    assert os.path.isdir(os.path.join(moved, "ForUnreal"))
    assert os.path.isfile(os.path.join(proj["harbor"], "Harbor_Level_Blockout.blend"))
    assert os.path.isdir(os.path.join(proj["lamp"], "ForUnreal"))
    assert layout.read_names(root)["props"] == "Library"
    assert layout.previous(root)[-1]["props"] == "Props"


# ---------------------------------------------------------------------------- publishing
def _fbx_exporter(asset_dir, placeholder=False, box=None):
    def export(*_a):
        out = os.path.join(model.export_dir(asset_dir), "SM_Crate.fbx")
        os.makedirs(os.path.dirname(out), exist_ok=True)
        open(out, "wb").write(b"fbx")
        return {"files": [out], "validation": {"errors": [], "warnings": []}, "source": model.asset_file(asset_dir),
                "placeholder": placeholder, "bounds": box}
    return export


def test_texture_publish_writes_export(proj):
    root, crate = proj["root"], proj["crate"]
    for m in ("BC", "N", "ORM"):
        png(os.path.join(model.tex_export_dir(crate), f"T_Crate_{m}.png"))
    assert publish.status(crate, "textures") == "none"
    r1 = publish.publish_task(root, crate, "TEX", comment="first", user="me", log=lambda *_: None)
    assert r1["ok"], r1
    assert "Unreal not updated" in r1["unreal"]
    assert sorted(os.listdir(model.export_dir(crate))) == ["T_Crate_BC.png", "T_Crate_N.png", "T_Crate_ORM.png"]
    rec = publish.record(crate, "textures")
    assert rec["user"] == "me" and rec["files"] == ["Export/T_Crate_BC.png", "Export/T_Crate_N.png",
                                                    "Export/T_Crate_ORM.png"]
    acts = open(project.activity_path(root, project.current_user(root)), encoding="utf-8").read().splitlines()
    last = json.loads(acts[-1])
    assert last["action"] == "publish" and last["entity"] == "Props/Prop/Crate" and last["text"] == "first"


def test_failed_validation_changes_nothing(proj):
    root, crate = proj["root"], proj["crate"]
    png(os.path.join(model.tex_export_dir(crate), "T_Crate_BC.png"))
    assert publish.publish_task(root, crate, "TEX", log=lambda *_: None)["ok"]

    def bad_export(*_a):
        return {"files": [], "validation": {"errors": ["Scale not applied on SM_Crate"], "warnings": []}}
    res = publish.publish_task(root, crate, "MDL", exporter=bad_export, log=lambda *_: None)
    assert not res["ok"] and "Scale" in res["message"]
    assert publish.record(crate, "mesh") == {} and publish.record(crate, "textures")


def test_status_dots_follow_the_source_file(proj):
    root, crate = proj["root"], proj["crate"]
    src = model.asset_file(crate)
    open(src, "wb").write(b"version 1")
    assert publish.status(crate, "mesh") == "none"
    box = {"min": [-0.5, -0.5, 0.0], "max": [0.5, 0.5, 1.0]}
    res = publish.publish_task(root, crate, "MDL", exporter=_fbx_exporter(crate, True, box), log=lambda *_: None)
    assert res["ok"] and res["placeholder"]
    assert publish.status(crate, "mesh") == "placeholder"
    st = os.stat(src)
    os.utime(src, (st.st_atime, st.st_mtime + 50))              # a Plastic update: new date, same content
    assert publish.status(crate, "mesh") == "placeholder"
    open(src, "wb").write(b"version 2, the finished mesh")
    assert publish.status(crate, "mesh") == "changed"
    assert publish.entity_status(crate) == "changed"
    big = {"min": [-2, -2, 0.0], "max": [2, 2, 1.0]}           # the finished mesh is 4x wider: placed copies shift
    res = publish.publish_task(root, crate, "MDL", exporter=_fbx_exporter(crate, False, big), log=lambda *_: None)
    assert res["ok"] and not res["placeholder"] and any("different size" in w for w in res["warnings"])
    assert publish.status(crate, "mesh") == "current"
    assert publish.combine(["current", "none"]) == "current" and publish.combine(["none", "none"]) == "none"
    assert publish.combine(["placeholder", "current"]) == "placeholder"


def test_task_rows_turn_orange_only_for_their_own_saved_files(proj):
    """The Modeling row stays green after Texturing exists and publishes the mesh from the Texturing file; it turns
    orange only when the model file itself is saved after the publish that used it."""
    root, crate = proj["root"], proj["crate"]
    mdl, tex = model.asset_file(crate), model.tex_file(crate)
    open(mdl, "wb").write(b"model v1")
    assert publish.task_state(crate, "MDL") == "none"
    assert publish.publish_task(root, crate, "MDL", exporter=_fbx_exporter(crate), log=lambda *_: None)["ok"]
    assert publish.task_state(crate, "MDL") == "current"
    open(tex, "wb").write(b"texturing v1")                      # moving on to Texturing
    assert publish.task_state(crate, "MDL") == "current"        # was "changed" (mesh source moved to the Tex file)
    assert publish.task_state(crate, "TEX") == "none"

    def tex_export(*_a):
        out = os.path.join(model.export_dir(crate), "SM_Crate.fbx")
        open(out, "wb").write(b"fbx2")
        return {"files": [out], "validation": {"errors": [], "warnings": []}, "source": tex, "inputs": [mdl]}
    assert publish.publish(root, crate, "mesh", exporter=tex_export, log=lambda *_: None, update_ue=False)["ok"]
    assert publish.task_state(crate, "MDL") == "current"
    open(tex, "wb").write(b"texturing v2, saved")
    assert publish.task_state(crate, "MDL") == "current"
    assert publish.task_state(crate, "TEX") == "changed"
    open(mdl, "wb").write(b"model v2, saved")
    assert publish.task_state(crate, "MDL") == "changed"
    assert "Saved, not published" in publish.task_tip(crate, "MDL")


def test_publish_removes_files_the_last_publish_wrote(proj):
    root = proj["root"]
    hero = model.create_asset(root, "Hero", "Character", "SKELETAL")
    open(model.anim_file(hero), "wb").write(b"a")
    adir = publish.anim_export_dir(hero)

    def anims(names):
        def export(*_a):
            os.makedirs(adir, exist_ok=True)
            out = []
            for n in names:
                p = os.path.join(adir, n + ".fbx")
                open(p, "wb").write(b"x")
                out.append(p)
            return {"files": out, "validation": {"errors": [], "warnings": []}}
        return export
    assert publish.publish_task(root, hero, "ANIM", exporter=anims(["AS_Hero_Run", "AS_Hero_Old"]),
                                log=lambda *_: None)["ok"]
    assert publish.publish_task(root, hero, "ANIM", exporter=anims(["AS_Hero_Run"]), log=lambda *_: None)["ok"]
    assert sorted(os.listdir(adir)) == ["AS_Hero_Run.fbx"]
    assert not publish.publish_task(root, proj["harbor"], "LAYOUT", log=lambda *_: None)["ok"]


# ---------------------------------------------------------------------------- Unreal paths
def test_ue_paths(proj, tmp_path):
    root = proj["root"]
    assert ue_paths.content_root(root) == "/Game/Elixir"          # no Unreal project yet: the project's name
    # Unreal mirrors Explorer under the content root; levels live in Maps
    assert ue_paths.asset_ue_mesh(root, proj["crate"]) == "/Game/Elixir/Props/Prop/Crate/SM_Crate"
    assert ue_paths.default_level(root, "Harbor") == "/Game/Elixir/Maps/Harbor/L_Harbor"
    assert ue_paths.env_mesh_dir(root, "Harbor") == "/Game/Elixir/Environments/Harbor/Blockout"
    # every environment step has its own sublevel under the main level
    assert ue_paths.env_sublevel(root, proj["harbor"], "DRESSING") == "/Game/Elixir/Maps/Harbor/L_Harbor_Dressing"
    assert len(ue_paths.env_sublevels(root, proj["harbor"])) == 5
    assert ue_paths.env_for_level(root, "/Game/Elixir/Maps/Harbor/L_Harbor_Lighting") == (proj["harbor"], "LIGHTING")
    assert ue_paths.env_for_level(root, "/Game/Elixir/Maps/Harbor/L_Harbor.L_Harbor") == (proj["harbor"], "")
    assert ue_paths.env_for_level(root, "/Game/Other") == ("", "")
    assert ue_paths.asset_for_ue_path(root, "/Game/Elixir/Props/Prop/Crate/SM_Crate") == proj["crate"]
    assert ue_paths.disk_for_ue_dir(root, "/Game/Elixir/Props/Prop/Crate") == os.path.normpath(proj["crate"])
    up = tmp_path / "Game" / "MyGame.uproject"
    up.parent.mkdir()
    up.write_text(json.dumps({"FileVersion": 3, "Plugins": []}))
    changed = ue_paths.setup_ue_project(str(up), root, log=lambda *_: None)
    data = json.loads(up.read_text())
    assert {p["Name"] for p in data["Plugins"]} == {"PythonScriptPlugin", "EditorScriptingUtilities"}
    assert ue_paths.remote_execution_on(str(up)) and len(changed) == 3
    assert ue_paths.content_root(root) == "/Game/MyGame"          # named after the .uproject, recorded
    assert project.config(root)["ue"]["content_root"] == "/Game/MyGame"
    for f in ("Characters", "Props", "Materials", "Environments", "Maps", "Blueprints", "Core", "UI", "Audio", "VFX",
              "Animations", "Data"):
        assert os.path.isdir(up.parent / "Content" / "MyGame" / f), f
    assert ue_paths.uproject_for_root(root) == os.path.normpath(str(up))
    assert ue_paths.root_for_uproject(str(up)) == os.path.normpath(root)


def test_setup_removes_empty_stray_folders(proj, tmp_path):
    root = proj["root"]
    up = tmp_path / "U" / "Elixir.uproject"
    up.parent.mkdir()
    up.write_text(json.dumps({"FileVersion": 3, "Plugins": []}))
    content = up.parent / "Content"
    (content / "Elixir-Elixir" / "Assets").mkdir(parents=True)        # made by an earlier setup: empty
    (content / "Props").mkdir()
    (content / "Props" / "SM_Rock.uasset").write_text("x")            # holds an asset: kept (Convert sorts it)
    (content / "StarterContent").mkdir()
    (content / "StarterContent" / "M_Wood.uasset").write_text("x")    # a pack, outside the project folder: kept
    ue_paths.setup_ue_project(str(up), root, log=lambda *_: None)
    assert not (content / "Elixir-Elixir").exists() and (content / "Props" / "SM_Rock.uasset").exists()
    assert (content / "StarterContent" / "M_Wood.uasset").exists()
    assert (content / "Elixir" / "Props").is_dir() and (content / "Elixir" / "Maps").is_dir()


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


def test_character_rig_is_its_own_file(proj):
    """A skeletal asset's rig never lives in the model file; the mesh publishes from the rig file once it exists,
    and before that the model goes to Unreal as a static SM_ placeholder."""
    root = proj["root"]
    hero = model.create_asset(root, "Hero", "Character", "SKELETAL")
    mdl, rig = model.asset_file(hero), model.rig_file(hero)
    assert rig == os.path.join(hero, "Hero_Rig.blend")
    assert model.work_file(hero, "MDL") == mdl and model.work_file(hero, "RIG") == rig
    assert model.file_tasks(mdl)[1] == ["MDL"] and model.file_tasks(rig)[1] == ["RIG"]
    open(mdl, "wb").write(b"model")
    assert publish.source_file(hero, "mesh") == mdl
    os.makedirs(publish.export_dir(hero), exist_ok=True)
    fbx = os.path.join(publish.export_dir(hero), "SM_Hero.fbx")
    open(fbx, "wb").write(b"fbx")
    r = publish.publish(root, hero, "mesh", exporter=lambda *a: {"files": [fbx], "validation": {"errors": []},
                                                                 "source": mdl, "placeholder": True},
                        update_ue=False, log=lambda *_: None)
    assert r["ok"] and publish.status(hero, "mesh") == "placeholder"
    p = publish.import_params(root, hero, "mesh")
    assert p["mesh_type"] == "static" and p["engine_name"] == "SM_Hero" and p["placeholder"]
    open(rig, "wb").write(b"rig")                    # the rig file exists now: the published model is out of date
    assert publish.source_file(hero, "mesh") == rig and publish.status(hero, "mesh") == "changed"
    sk = os.path.join(publish.export_dir(hero), "SK_Hero.fbx")
    open(sk, "wb").write(b"sk")
    publish.publish(root, hero, "mesh", exporter=lambda *a: {"files": [sk], "validation": {"errors": []},
                                                             "source": rig}, update_ue=False, log=lambda *_: None)
    assert publish.status(hero, "mesh") == "current" and not os.path.exists(fbx)
    p = publish.import_params(root, hero, "mesh")
    assert p["mesh_type"].lower() == "skeletal" and p["engine_name"] == "SK_Hero"
    t = os.path.getmtime(rig)
    os.utime(mdl, (t + 10, t + 10))
    assert publish.model_newer_than_rig(hero) and "Update Mesh from Model" in publish.status_tip(hero, "mesh")


def test_uproject_with_bom_and_trailing_commas(tmp_path):
    """Unreal writes / accepts a UTF-8 BOM and trailing commas; setup must read them too."""
    up = tmp_path / "Elixir.uproject"
    up.write_bytes(b'\xef\xbb\xbf{\n\t"FileVersion": 3,\n\t"Plugins": [\n\t\t{"Name": "X", "Enabled": true},\n\t],\n}\n')
    assert ue_paths.read_uproject(str(up))["FileVersion"] == 3
    up.write_text("")
    with pytest.raises(RuntimeError, match="empty"):
        ue_paths.read_uproject(str(up))
    with pytest.raises(RuntimeError, match="does not exist"):
        ue_paths.read_uproject(str(tmp_path / "missing.uproject"))
    up.write_text('{"a": 1,, }')
    with pytest.raises(RuntimeError, match="line 1"):
        ue_paths.read_uproject(str(up))


def test_setup_writes_read_only_files(proj, tmp_path):
    """Version control can leave the .uproject and DefaultEngine.ini read-only; setup still writes them."""
    import stat
    up = tmp_path / "UE" / "Game.uproject"
    up.parent.mkdir()
    up.write_text('{"FileVersion": 3}')
    os.chmod(up, stat.S_IREAD)
    ue_paths.setup_ue_project(str(up), proj["root"], log=lambda *_: None)
    assert "PythonScriptPlugin" in up.read_text()
    assert (tmp_path / "UE" / ue_paths.UE_LINK_FILE).is_file()


def test_stale_duplicate_project_entry_does_not_win(tmp_path, monkeypatch):
    """settings.json with D:/Projects/Test (old, missing .uproject) and D:/Projects/TEST (current):
    the exact entry wins, and a write merges them keeping the current values."""
    import os
    from gms_core import project, util
    monkeypatch.setattr(project, "norm", lambda p: os.path.normpath(p).lower())   # Windows-style match
    root = tmp_path / "TEST"
    root.mkdir()
    exact = os.path.normpath(str(root))
    stale = os.path.join(str(tmp_path), "Test")
    util.write_json(project.settings_path(), {"projects": {
        stale: {"uproject": "D:/gone/Elixir.uproject", "user_id": "old"},
        exact: {"uproject": "D:/Projects/TEST/TEST/TEST.uproject"}}})
    got = project.project_settings(str(root))
    assert got["uproject"].endswith("TEST.uproject") and got["user_id"] == "old"
    project.set_project_setting(str(root), "x", 1)
    projects = util.read_json(project.settings_path())["projects"]
    assert list(projects) == [exact]
    assert projects[exact]["uproject"].endswith("TEST.uproject") and projects[exact]["x"] == 1


def test_uproject_for_root_ignores_missing_setting(tmp_path):
    from gms_core import project, ue_paths
    project.set_project_setting(str(tmp_path), "uproject", str(tmp_path / "missing.uproject"))
    assert ue_paths.uproject_for_root(str(tmp_path)) == ""


def test_write_json_over_read_only(tmp_path):
    """Checked-in files are read-only: the pipeline's own JSON and Export/ files are still overwritten."""
    import stat
    from gms_core import util
    p = tmp_path / "asset.json"
    util.write_json(str(p), {"a": 1})
    os.chmod(p, stat.S_IREAD)
    util.write_json(str(p), {"a": 2})
    assert util.read_json(str(p)) == {"a": 2}
    d = tmp_path / "Export"
    d.mkdir()
    f = d / "SM_Crate.fbx"
    f.write_text("x")
    os.chmod(f, stat.S_IREAD)
    util.make_writable(str(d))
    f.write_text("y")


def test_failed_unreal_import_is_retried(proj, monkeypatch):
    """A publish whose Unreal import failed is remembered on this PC and imported later (at Unreal's start)."""
    root, crate = proj["root"], proj["crate"]
    monkeypatch.setattr(publish, "_pending_file", lambda: os.path.join(root, "..", "pending.json"))
    publish.set_pending(root, crate, "mesh", True)
    publish.set_pending(root, crate, "textures", True)
    assert sorted(p for _d, p in publish.pending_imports(root)) == ["mesh", "textures"]
    monkeypatch.setattr(publish, "import_params", lambda *a: {"mesh": "x.fbx", "textures": {}, "anims": [],
                                                             "dest": "/Game/Props/Crate"})
    calls = []
    n = publish.import_pending(root, log=lambda *_: None, run_code=lambda code: calls.append(code) or {"ok": True})
    assert n == 1 and len(calls) == 1                  # one mesh import brings the textures too
    assert publish.pending_imports(root) == []


def test_industry_names_for_new_entities_only(proj):
    """New assets and environments get M_ / SM_ / L_ names; ones made before keep their bare names."""
    from gms_core import util
    root, crate, harbor = proj["root"], proj["crate"], proj["harbor"]
    data = model.entity_data(crate)
    assert model.material_name("Crate", data) == "M_Crate" and model.material_base("M_Crate_Metal") == "Crate_Metal"
    assert model.library_entry_name(crate) == "SM_Crate"
    assert ue_paths.default_level(root, "Harbor").endswith("/Maps/Harbor/L_Harbor")
    for d in (crate, harbor):                                  # made before the naming: bare names stay
        path = os.path.join(d, model.ASSET_JSON if d == crate else model.ENV_JSON)
        old = util.read_json(path)
        old.pop("naming")
        util.write_json(path, old)
    assert model.material_name("Crate", model.entity_data(crate)) == "Crate"
    assert model.library_entry_name(crate) == "Crate"
    assert ue_paths.default_level(root, "Harbor").endswith("/Maps/Harbor/Harbor")


def test_removed_tasks_are_not_shown(proj):
    """An asset.json from before the Painting task was removed still lists PAINT: GM's Screen doesn't show it."""
    from gmscreen.core.entity import Entity
    model.update_entity(proj["crate"], lambda d: d["tasks"].__setitem__("PAINT", {"status": "wip"}))
    e = Entity(proj["root"], proj["crate"], model.entity_data(proj["crate"]), "asset")
    assert "PAINT" not in [k for k, _ in e.tasks()] and "TEX" in [k for k, _ in e.tasks()]


def test_blender_leaves_out_implementation(proj):
    """Implementation is Unreal work: Blender's task list and Next step leave it out; GM's Screen keeps it."""
    crate = proj["crate"]
    assert "IMPLEMENT" in model.steps(crate)
    assert "IMPLEMENT" not in model.steps(crate, skip_apps=("unreal",))
    assert model.next_step(crate, "TEX", 1) == "IMPLEMENT"
    assert model.next_step(crate, "TEX", 1, skip_apps=("unreal",)) == ""


def test_open_asks_which_blender_when_one_is_running(monkeypatch):
    """Opening a file while a Blender is running asks: this Blender, a new one, or cancel. Other commands don't."""
    from gms_core import apps
    sent, launched = [], []
    monkeypatch.setattr(apps, "send_to_blender", lambda cmd, **k: sent.append(cmd["op"]) or {"ok": True})
    monkeypatch.setattr(apps, "launch_blender", lambda cmd, f="": launched.append(f))
    cmd = {"op": "open_file", "path": "C.blend"}
    assert apps.blender_do(cmd, "C.blend", choose=lambda: "this") == "sent to Blender"
    assert sent == ["ping", "open_file"] and not launched
    sent.clear()
    assert apps.blender_do(cmd, "C.blend", choose=lambda: "new") == "starting a new Blender"
    assert sent == ["ping"] and launched == ["C.blend"]
    sent.clear()
    assert apps.blender_do(cmd, "C.blend", choose=lambda: None) == "cancelled" and sent == ["ping"]
    sent.clear()
    asked = []
    apps.blender_do({"op": "level_sync"}, "", choose=lambda: asked.append(1))
    assert not asked and sent == ["level_sync"]


def test_command_server_answers_ping_without_queueing():
    import socket
    from gms_core import apps
    with socket.socket() as s:                 # a free port (a fixed one can still be in use from an earlier run)
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    srv = apps.CommandServer(port=port)
    assert srv.start()
    try:
        assert apps.send_to_blender({"op": "ping"}, port=port)["ok"]
        assert apps.send_to_blender({"op": "open_file", "path": "x"}, port=port)["ok"]
        assert [c["op"] for c in srv.pop_all()] == ["open_file"]
    finally:
        srv.stop()


def test_start_editor_opens_the_env_level_when_it_exists(proj, monkeypatch):
    """Sync Level with Unreal closed starts the editor: on the environment's main level when that exists, else
    on the project alone; an editor counts as ready once the bridge answers."""
    from gms_core import unreal
    root, env = proj["root"], proj["harbor"]
    monkeypatch.setattr(ue_paths, "uproject_for_root", lambda r: "/x/TEST/TEST.uproject")
    calls = []
    monkeypatch.setattr(unreal, "launch_editor", lambda up, level="", ue_exe=None: calls.append(level))
    monkeypatch.setattr(unreal, "level_exists", lambda up, level: False)
    assert unreal.start_editor(root, env) == "" and calls == [""]
    monkeypatch.setattr(unreal, "level_exists", lambda up, level: True)
    assert unreal.start_editor(root, env) == "" and calls[-1] == ue_paths.env_level(root, env)

    def fail(*a, **k):
        raise unreal.NoEditor("none")
    monkeypatch.setattr(unreal, "run_in_editor", fail)
    assert unreal.editor_ready("/x/TEST/TEST.uproject") is False
    monkeypatch.setattr(unreal, "run_in_editor", lambda *a, **k: (True, ["GMS_READY\n"]))
    assert unreal.editor_ready("/x/TEST/TEST.uproject") is True


def test_image_has_alpha(tmp_path):
    """PNG / TGA headers say whether BaseColor carries opacity (Unreal then makes the instance Masked)."""
    import struct
    from gms_core.util import image_has_alpha
    for kind, want in ((2, False), (6, True), (4, True)):
        f = tmp_path / f"c{kind}.png"
        f.write_bytes(b"\x89PNG\r\n\x1a\n" + struct.pack(">I", 13) + b"IHDR" + struct.pack(">IIBBBBB", 4, 4, 8, kind, 0, 0, 0))
        assert image_has_alpha(str(f)) is want
    t = tmp_path / "a.tga"
    t.write_bytes(bytes(17) + bytes([8]) + bytes(10))
    assert image_has_alpha(str(t))
    assert not image_has_alpha(str(tmp_path / "missing.png"))


def test_offline_unreal_script_path(tmp_path, monkeypatch):
    """Publishing with Unreal closed: the script sits in the Unreal project's Saved/GMScreen folder and is passed as a
    plain forward-slash path (never a Windows 8.3 short path from Temp); with no answer the error shows Unreal's
    last output; the script is removed afterwards."""
    from gms_core import unreal
    monkeypatch.setattr(unreal, "IS_WIN", True)
    cmd = unreal.offline_command(r"C:\UE\UnrealEditor-Cmd.exe", r"D:\Projects\FoolsRoad\FoolsRoad.uproject",
                                 r"D:\Projects\FoolsRoad\Saved\GMScreen\gms_script_1_2.py")
    assert cmd.endswith('-script="D:/Projects/FoolsRoad/Saved/GMScreen/gms_script_1_2.py"'), cmd
    assert "~" not in cmd
    up = tmp_path / "FoolsRoad" / "FoolsRoad.uproject"
    up.parent.mkdir()
    up.write_text("{}")
    seen = {}

    class Proc:
        def __init__(self, cmd, **kw):
            seen["cmd"] = cmd
            script = cmd.rsplit('-script="', 1)[1].rstrip('"')
            seen["script"] = script
            seen["code"] = open(script, encoding="utf-8").read()
            self.stdout = iter(["LogPython: Error: something broke\n"])

        def wait(self):
            return 1
    monkeypatch.setattr(unreal.subprocess, "Popen", Proc)
    monkeypatch.setattr(unreal, "editor_cmd_exe", lambda exe: "UnrealEditor-Cmd")
    monkeypatch.setattr(unreal, "run_in_editor", lambda *a, **k: (_ for _ in ()).throw(unreal.NoEditor("closed")))
    res = unreal.run("print('hi')", str(up), ue_exe="x", log=lambda m: None)
    assert os.path.dirname(seen["script"]) == str(up.parent / "Saved" / "GMScreen").replace("\\", "/")
    assert seen["code"] == "print('hi')" and not os.path.exists(seen["script"])
    assert res == {"ok": False, "error": "No result from Unreal: LogPython: Error: something broke"}, res


def test_skeletal_names_and_structure():
    """SM_ -> SK_ names; Check structure never renames a changed asset's static SM_ mesh to its SK_ name."""
    from gms_core import skeletal, structure
    assert skeletal.skeletal_engine_name("SM_Pell", "Pell") == "SK_Pell"
    assert skeletal.skeletal_engine_name("", "Pell") == "SK_Pell"
    assert skeletal.skeletal_engine_name("Pell_Mesh", "Pell") == "Pell_Mesh"
    sm = {"cls": "StaticMesh", "name": "SM_Pell", "path": "/Game/Characters/Pell/SM_Pell",
          "folder": "/Game/Characters/Pell"}
    assert structure.mesh_rename([sm], "/Game/Characters/Pell", "SK_Pell") == []
    assert structure.mesh_rename([dict(sm, name="Pell")], "/Game/Characters/Pell", "SM_Pell") == \
        [["/Game/Characters/Pell/SM_Pell", "/Game/Characters/Pell", "SM_Pell"]]


def test_environment_concept_task(proj):
    """Environments have Concept (Ref/, no Blender file or sublevel); one made before that shows it, and a status
    set on it is saved, without changing the environment's own status until then."""
    from gms_core import model
    from gmscreen.core.store import Store
    env = proj["harbor"]
    assert list(model.entity_data(env)["tasks"]) == ["CONCEPT", "BLOCKOUT", "LAYOUT", "DRESSING", "LIGHTING", "POLISH"]
    assert model.work_file(env, "CONCEPT").endswith("Harbor_Concept.blend") and "CONCEPT" not in model.steps(env)

    def old(d):
        d["tasks"].pop("CONCEPT")
        for t in d["tasks"].values():
            t["status"] = "approved"
    model.update_entity(env, old)
    st = Store(proj["root"], "me")
    st.scan()
    e = st.envs["Environments/Harbor"]
    assert [k for k, _ in e.tasks()][0] == "CONCEPT" and e.status() == "approved"
    assert e.task_label("CONCEPT") == "Concept" and e.task_code("CONCEPT") == "CPT" and e.task_app("CONCEPT") == "files"
    e = st.set_task_status(e.key, "CONCEPT", "wip")
    assert model.entity_data(env)["tasks"]["CONCEPT"]["status"] == "wip" and e.status() == "wip"


def test_concept_paintings_publish_into_ref(proj):
    """A Concept task holds several paintings; Publish writes each chosen one's flattened image into Ref/ and the
    task's dot follows them (none -> current -> changed)."""
    import struct
    import zlib
    from gms_core import concept, model, publish
    env = proj["harbor"]
    assert concept.paintings(env) == [] and publish.task_state(env, "CONCEPT") == ""
    first = concept.write_blank_psd(concept.next_painting(env), size=(64, 32))
    second = concept.write_blank_psd(concept.next_painting(env), size=(16, 16))
    assert [os.path.basename(p) for p in concept.paintings(env)] == ["Harbor_Concept.psd", "Harbor_Concept_02.psd"]
    with pytest.raises(FileExistsError):
        concept.write_blank_psd(first)
    assert publish.task_state(env, "CONCEPT") == "none" and concept.to_publish(env) == [first, second]
    r = publish.publish_task(proj["root"], env, "CONCEPT", user="me", files=[first])
    png = concept.image_path(env, first)
    assert r["ok"] and r["files"] == ["Harbor_Concept.png"] and os.path.isfile(png), r
    with open(png, "rb") as f:
        data = f.read()
    w, h = struct.unpack(">II", data[16:24])
    idat = data[data.index(b"IDAT") + 4:data.index(b"IEND") - 8]
    assert (w, h) == (64, 32) and set(zlib.decompress(idat)[1:64 * 3 + 1]) == {255}
    assert concept.painting_state(env, first) == "current" and concept.painting_state(env, second) == "none"
    assert publish.task_state(env, "CONCEPT") == "current"
    os.remove(first)
    concept.write_blank_psd(first, size=(32, 32))                   # saved again after its publish
    assert publish.task_state(env, "CONCEPT") == "changed"
    r = publish.publish_task(proj["root"], env, "CONCEPT")          # no files: every changed / unpublished one
    assert r["ok"] and sorted(r["files"]) == ["Harbor_Concept.png", "Harbor_Concept_02.png"]
    assert publish.task_state(env, "CONCEPT") == "current"
    assert not publish.publish_task(proj["root"], env, "CONCEPT")["ok"]       # nothing changed
    assert set(model.entity_data(env)["concept_publish"]) == {"Harbor_Concept.psd", "Harbor_Concept_02.psd"}


def test_concept_painting_without_flattened_image(tmp_path):
    """A .psd saved without its flattened image (Photoshop's Maximize Compatibility off) is refused with how to fix
    it; 16-bit and grey paintings are read."""
    import struct
    from gms_core import concept
    p = str(tmp_path / "x.psd")
    concept.write_blank_psd(p, size=(8, 4))
    data = bytearray(open(p, "rb").read())
    res = b"8BIM" + struct.pack(">HBxI", 0x0421, 0, 5) + b"\0\0\0\1\0" + b"\0"      # has real merged data: 0
    data[30:34] = struct.pack(">I", len(res))
    data[34:34] = res
    open(p, "wb").write(bytes(data))
    with pytest.raises(concept.PaintingError, match="Maximize PSD"):
        concept.read_composite(p)
    grey16 = str(tmp_path / "g.psd")
    with open(grey16, "wb") as f:
        f.write(b"8BPS" + struct.pack(">H6xHIIHH", 1, 1, 2, 3, 16, 1) + struct.pack(">III", 0, 0, 0)
                + struct.pack(">H", 0) + bytes([0x80, 0, 0x40, 0, 0xFF, 0xFF] * 2))
    w, h, ch, rows = concept.read_composite(grey16)
    assert (w, h, ch) == (3, 2, 3) and rows[0] == bytes([0x80] * 3 + [0x40] * 3 + [0xFF] * 3)


def test_painter_starts_from_the_caller_not_background_blender(proj, monkeypatch):
    """A new Painter project: background Blender only exports and writes the job (launch False); Painter is then
    started from the calling process, detached and (Windows) outside the caller's job object, without Blender's
    job variable."""
    from gms_core import apps, model
    calls, started = [], []
    monkeypatch.setattr(apps, "run_blender_job", lambda cmd, blend, **k: calls.append(cmd) or
                        ({"ok": True, "message": "low exported, Painter job written"}, []))
    monkeypatch.setattr(apps, "painter_run_job", lambda job: started.append(job) or "starting Painter")
    res = apps.prepare_painter(proj["root"], proj["crate"], "Crate.blend")
    assert calls[0]["launch"] is False and calls[0]["op"] == "open_in_painter"
    assert started == [model.painter_job_path(proj["crate"])] and res["ok"] and "starting Painter" in res["message"]
    monkeypatch.setattr(apps, "run_blender_job", lambda cmd, blend, **k: (None, ["Traceback", "boom"]))
    started.clear()
    assert apps.prepare_painter(proj["root"], proj["crate"], "Crate.blend") == {"ok": False, "error": "Traceback\nboom"}
    assert not started                                            # nothing to open when the export failed

    exe = os.path.join(proj["root"], "Painter.exe")
    open(exe, "w").close()
    monkeypatch.setattr(apps.project, "tool", lambda key: exe)
    monkeypatch.setenv(apps.BLENDER_JOB_ENV, "blender_job.json")
    popen = []

    def fake_popen(args, env=None, **kw):
        popen.append(kw.get("creationflags", 0))
        if len(popen) == 1 and kw.get("creationflags", 0) & apps.CREATE_BREAKAWAY_FROM_JOB:
            raise PermissionError("access denied")               # a job that forbids breaking away
        assert env[apps.PAINTER_JOB_ENV] == "job.json" and apps.BLENDER_JOB_ENV not in env
    monkeypatch.setattr(apps.subprocess, "Popen", fake_popen)
    monkeypatch.setattr(apps, "IS_WIN", True)
    monkeypatch.setattr(apps, "detached_kwargs", lambda: {"creationflags": 0x8 | 0x200, "close_fds": True})
    apps.launch_painter("job.json")
    assert popen == [0x8 | 0x200 | apps.CREATE_BREAKAWAY_FROM_JOB, 0x8 | 0x200]


def test_settings_dialog_edits_are_saved(tmp_path):
    """App paths changed in Settings (edited in s.data) are written even when settings.json already has them, and a
    plugin's change to another key made meanwhile is kept."""
    from gms_core.util import read_json, write_json
    from gmscreen.core.settings import Settings
    path = str(tmp_path / "settings.json")
    write_json(path, {"moko_exe": "/wrong/Moko.app", "blender_exe": "/b", "painting_app": "photoshop"})
    s = Settings(path)
    s.data["moko_exe"] = "/Applications/Moko.app"
    s.data["painting_app"] = "moko"
    d = read_json(path)
    d["gas_last_root"] = "/proj"                                 # the Blender add-on writes meanwhile
    write_json(path, d)
    s.save()
    d = read_json(path)
    assert d["moko_exe"] == "/Applications/Moko.app" and d["painting_app"] == "moko" and d["blender_exe"] == "/b"
    assert d["gas_last_root"] == "/proj"
    assert Settings(path)["moko_exe"] == "/Applications/Moko.app"
    s.save()                                                      # nothing changed: the file keeps others' edits
    d["blender_exe"] = "/other"
    write_json(path, d)
    s.save()
    assert read_json(path)["blender_exe"] == "/other"


def test_settings_find_an_app_that_moved(tmp_path, monkeypatch):
    """A saved app path that no longer exists (Moko reinstalled for all users) is replaced by where the app is now,
    and saved for the plugins; a path that exists is never replaced."""
    from gms_core.util import read_json, write_json
    from gmscreen.core import settings as S
    now = tmp_path / "Program Files" / "Moko" / "Moko.exe"
    now.parent.mkdir(parents=True)
    now.write_text("")
    monkeypatch.setattr(S, "detect_moko", lambda: str(now))
    path = str(tmp_path / "settings.json")
    mine = tmp_path / "Photoshop.exe"
    mine.write_text("")
    write_json(path, {"moko_exe": str(tmp_path / "Local" / "Programs" / "Moko" / "Moko.exe"), "photoshop_exe": str(mine)})
    monkeypatch.setattr(S, "detect_photoshop", lambda: "/somewhere/else/Photoshop.exe")
    s = S.Settings(path)
    assert s["moko_exe"] == str(now) and read_json(path)["moko_exe"] == str(now)
    assert s["photoshop_exe"] == str(mine)
