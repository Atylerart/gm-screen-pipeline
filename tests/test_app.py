"""GM's Screen: the tracker store, and the window (Qt offscreen) with Publish and the status dots."""
import os
import time

import pytest

from gms_core import model, publish


# ---------------------------------------------------------------------------- store (no Qt)
def test_store_tracker(proj):
    from gmscreen.core.store import Store
    st = Store(proj["root"])
    st.ensure_current_user()
    st.scan()
    assert set(st.assets) == {"Props/Prop/Crate", "Environments/Harbor/Lamp"}
    assert set(st.envs) == {"Environments/Harbor"}
    crate = st.entity("Props/Prop/Crate")
    st.set_task_status(crate.key, "MDL", "review")
    st.set_task_assignee(crate.key, "TEX", st.user_id)
    st.add_note(crate.key, "Thicker planks", "MDL")
    issue = st.new_issue(title="Crate clips through floor", assets=[crate.key])
    st.scan()
    crate = st.entity("Props/Prop/Crate")
    assert crate.task("MDL")["status"] == "review" and crate.status() == model.rollup_status(["review", "not_started"])
    assert crate.assignees() == [st.user_id]
    assert [n["text"] for n in st.notes(crate.key)] == ["Thicker planks"]
    assert issue["key"].endswith("-1") and st.issues()[0]["title"] == "Crate clips through floor"
    acts = [a["action"] for a in st.activity(key=crate.key)]
    assert "status" in acts and "assign" in acts and "note" in acts
    env = st.entity("Environments/Harbor")
    assert env.task_code("BLOCKOUT") == "BLK" and env.task_label("DRESSING") == "Set Dressing"
    assert env.task_app("LIGHTING") == "blender"
    assert st.delete_entities([crate.key], log=lambda *_: None) == [crate.key]
    assert not os.path.exists(crate.dir)
    assert os.listdir(os.path.join(proj["root"], ".local", "Deleted"))[0].startswith("Crate_")


# ---------------------------------------------------------------------------- window
@pytest.fixture
def win(proj, monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    from gmscreen.core.settings import Settings
    from gmscreen.ui import theme
    from gmscreen.ui.main_window import MainWindow
    theme.apply(app)
    w = MainWindow(Settings())
    w.resize(1500, 900)
    w.open_project(proj["root"])
    w.show()
    wait(app, lambda: w.project.loaded)
    yield w
    w.close()


def wait(app, cond, timeout=15.0):
    end = time.time() + timeout
    while time.time() < end:
        app.processEvents()
        if cond():
            return True
        time.sleep(0.02)
    raise AssertionError("timed out")


def _app():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance()


def test_window_pages_and_task_panel(win, proj, tmp_path):
    win.goto_entity("Props/Prop/Crate")
    _app().processEvents()
    assert win.assets.current().name == "Crate"
    panel = win.asset_detail
    texts = [b.text() for b in panel.tasks_w.findChildren(type(panel.b_folder))]
    crate = win.project.entity("Props/Prop/Crate")
    assert [k for k, _ in crate.tasks()] == ["CONCEPT", "MDL", "TEX", "IMPLEMENT"]
    assert texts.count("Publish") == 3 and texts.count("Open") == 4        # 3 tasks + the current step
    assert "Open in Blender" in texts       # Concept: no painting app set up on this PC, so its own Blender file
    assert "Modeling ▶" in texts and "◀ Previous step" in texts           # Concept is the current step
    win.goto_entity("Environments/Harbor")
    _app().processEvents()
    texts = [b.text() for b in win.env_detail.tasks_w.findChildren(type(panel.b_folder))]
    assert texts.count("Publish") == 1          # Concept only: environment steps sync their level instead
    for key in ("dashboard", "dev", "activity"):
        assert win.goto_page(key)
        _app().processEvents()
    assert win.grab().save(str(tmp_path / "activity.png"))


def test_publish_button_runs_publish(win, proj, monkeypatch):
    from PySide6.QtWidgets import QInputDialog
    crate = proj["crate"]
    for m in ("BC", "N", "ORM"):
        p = os.path.join(model.tex_export_dir(crate), f"T_Crate_{m}.png")
        os.makedirs(os.path.dirname(p), exist_ok=True)
        open(p, "wb").write(b"\x89PNG\r\n\x1a\n" + b"\x00" * 4 + b"IHDR" + (64).to_bytes(4, "big") * 2)
    monkeypatch.setattr(QInputDialog, "getText", staticmethod(lambda *a, **k: ("first textures", True)))
    monkeypatch.setattr(publish, "update_unreal", lambda *a, **k: {"ok": True, "message": "skipped"})
    e = win.project.entity("Props/Prop/Crate")
    assert e.publish_status("TEX") == "none"
    win.publish_task(e, "TEX")
    wait(_app(), lambda: publish.record(crate, "textures") is not None and not win.jobs.running())
    assert publish.record(crate, "textures")["comment"] == "first textures"
    assert os.path.isfile(os.path.join(crate, "Export", "T_Crate_BC.png"))
    wait(_app(), lambda: win.project.entity("Props/Prop/Crate").publish_status("TEX") == "current")


def test_concept_opens_in_photoshop_and_publishes_into_ref(win, proj, monkeypatch, tmp_path):
    """Concept's Open makes a blank painting (after asking) and opens it in the user's painting app; Publish writes
    the ticked paintings' flattened images into Ref/."""
    from PySide6.QtWidgets import QDialog, QMessageBox
    from gms_core import apps, concept
    from gmscreen.ui import publish_dialog
    ps = tmp_path / "Photoshop.exe"
    ps.write_text("")
    win.settings.data["photoshop_exe"] = str(ps)
    monkeypatch.setattr(apps.project, "tool", lambda key: str(ps) if key == "photoshop_exe" else "")
    opened = []
    monkeypatch.setattr(apps.subprocess, "Popen", lambda cmd, **k: opened.append(cmd))
    monkeypatch.setattr(QMessageBox, "question", staticmethod(lambda *a, **k: QMessageBox.Yes))
    env = proj["harbor"]
    e = win.project.entity("Environments/Harbor")
    win.open_task(e, "CONCEPT")                          # Photoshop is the only painting app set up: the default
    first = os.path.join(env, "Harbor_Concept.psd")
    assert opened == [[str(ps), first]] and os.path.isfile(first)
    win.open_painting(e, "photoshop", new=True)
    assert opened[-1] == [str(ps), os.path.join(env, "Harbor_Concept_02.psd")]
    monkeypatch.setattr(publish_dialog.ConceptPublishDialog, "exec", lambda self: QDialog.Accepted)
    win.publish_task(win.project.entity("Environments/Harbor"), "CONCEPT")
    wait(_app(), lambda: os.path.isfile(os.path.join(env, "Ref", "Harbor_Concept_02.png")) and not win.jobs.running())
    assert os.path.isfile(os.path.join(env, "Ref", "Harbor_Concept.png"))
    wait(_app(), lambda: win.project.entity("Environments/Harbor").publish_status("CONCEPT") == "current")
    assert concept.state(env) == "current"


def test_older_files_get_task_pictures_once(win, proj, monkeypatch):
    """A model file saved before task pictures existed gets one from background Blender, once per file version, and
    the card then shows it; the latest task's picture wins."""
    from PySide6.QtGui import QColor, QImage
    from gmscreen.core import jobs
    crate = proj["crate"]
    open(model.asset_file(crate), "wb").write(b"old model file")
    calls = []

    def fake(files, log, cancelled):
        calls.append(files)
        for _blend, png, _task in files:
            os.makedirs(os.path.dirname(png), exist_ok=True)
            img = QImage(128, 128, QImage.Format_RGB32)          # a real picture: not one flat colour
            for y in range(128):
                for x in range(128):
                    img.setPixelColor(x, y, QColor((x * 7 + y * 13) % 256, (x * y) % 256, (x ^ y) * 2 % 256))
            img.save(png)
        return {"ok": True, "files": [{"file": f[0], "png": f[1], "made": True} for f in files]}
    monkeypatch.setattr(jobs, "task_thumbs", fake)
    win.settings["blender_exe"] = __file__
    win.refresh()
    wait(_app(), lambda: calls and not win.jobs.running())
    assert [f[2] for f in calls[0]] == ["MDL"] and calls[0][0][1] == model.task_thumb(crate, "MDL")
    wait(_app(), lambda: any(s[1] == model.task_thumb(crate, "MDL")
                             for s in win.project.entity("Props/Prop/Crate").thumbnail_sources()))
    win.refresh()
    wait(_app(), lambda: not win.scanner.isRunning() if hasattr(win.scanner, "isRunning") else True)
    _app().processEvents()
    assert len(calls) == 1                                       # not asked again
    assert win.project.entity("Props/Prop/Crate").missing_task_thumb() is None


def test_blank_task_pictures_are_remade(win, proj):
    """A task picture of nothing (one flat colour, from a file with only the scale reference) is not shown and is
    made again."""
    from PySide6.QtGui import QColor, QImage
    crate = proj["crate"]
    blend = model.asset_file(crate)
    open(blend, "wb").write(b"model file")
    png = model.task_thumb(crate, "MDL")
    os.makedirs(os.path.dirname(png), exist_ok=True)
    img = QImage(256, 256, QImage.Format_RGB32)
    img.fill(QColor("#202020"))
    img.save(png)
    e = win.project.entity("Props/Prop/Crate")
    e.scanned = False
    e._thumbs = e._task_thumbs = None
    assert e.missing_task_thumb() == ("MDL", blend)
    assert not any(s[1] == png for s in e.thumbnail_sources())
    big = QImage(256, 256, QImage.Format_RGB32)
    for y in range(256):
        for x in range(256):
            big.setPixelColor(x, y, QColor((x * 7 + y * 13) % 256, (x * y) % 256, (x ^ y) * 2 % 256))
    big.save(png)
    e._thumbs = None
    assert e.missing_task_thumb() is None and any(s[1] == png for s in e.thumbnail_sources())


def test_failed_picture_job_is_not_remembered(win, proj, monkeypatch):
    """When Blender can't run the picture job (an older add-on installed), the files are not remembered as tried and
    the job isn't started again in this session."""
    from gmscreen.core import jobs
    from gmscreen.ui import open_actions
    crate = proj["crate"]
    open(model.asset_file(crate), "wb").write(b"old model file")
    calls = []

    def fail(files, log, cancelled):
        calls.append(files)
        raise RuntimeError("The Game Art Setup add-on installed in Blender is older than this GM's Screen.")
    monkeypatch.setattr(jobs, "task_thumbs", fail)
    win.settings["blender_exe"] = __file__
    win.refresh()
    wait(_app(), lambda: calls and not win.jobs.running())
    _app().processEvents()
    assert win._thumbs_paused and not win._thumbs_tried
    win.queue_task_thumbs()
    assert len(calls) == 1
    from gms_core.util import cache_dir, read_json
    assert not read_json(os.path.join(cache_dir(), open_actions.THUMBS_TRIED), [])


def test_choose_files_to_publish(win, proj, monkeypatch):
    """The popup lists only tasks with saved, unpublished changes; OK publishes the ticked ones, Publish all every
    one, one after the other."""
    from PySide6.QtCore import Qt
    from gmscreen.ui import publish_dialog
    crate, root = proj["crate"], proj["root"]
    lamp = proj["lamp"]
    for d in (crate, lamp):
        open(model.asset_file(d), "wb").write(b"v1")

    def exporter(d):
        def export(*_a):
            out = os.path.join(model.export_dir(d), "SM_X.fbx")
            os.makedirs(os.path.dirname(out), exist_ok=True)
            open(out, "wb").write(b"fbx")
            return {"files": [out], "validation": {"errors": [], "warnings": []}, "source": model.asset_file(d)}
        return export
    for d in (crate, lamp):
        assert publish.publish_task(root, d, "MDL", exporter=exporter(d), log=lambda *_: None, update_ue=False)["ok"]
        open(model.asset_file(d), "wb").write(b"v2, saved after the publish")
    win.refresh()
    wait(_app(), lambda: len(publish_dialog.changed_tasks(win.project)) == 2)
    dlg = publish_dialog.PublishChoiceDialog(win.project, win)
    assert [(e.name, k) for e, k in dlg.items] == [("Crate", "MDL"), ("Lamp", "MDL")]
    assert not dlg.ok.isEnabled()
    dlg.tree.topLevelItem(1).setCheckState(0, Qt.Checked)
    assert dlg.ok.isEnabled() and [e.name for e, _k in dlg.chosen()] == ["Lamp"]
    dlg._publish_all()
    assert [e.name for e, _k in dlg.chosen()] == ["Crate", "Lamp"]
    done = []
    monkeypatch.setattr(publish, "publish_task", lambda r, d, t, **k: done.append((os.path.basename(d), t, k["comment"]))
                        or {"ok": True, "message": "Published the mesh", "warnings": []})
    win.settings["blender_exe"] = __file__
    win.publish_many(dlg.chosen(), "batch note")
    wait(_app(), lambda: len(done) == 2 and not win.jobs.running())
    assert done == [("Crate", "MDL", "batch note"), ("Lamp", "MDL", "batch note")]


def test_convert_and_check_windows(win, monkeypatch):
    """Convert lists loose files (Unreal closed), converts them; Check structure lists and fixes a misplaced mesh."""
    from PySide6.QtWidgets import QApplication
    from gmscreen.ui import adopt
    app = QApplication.instance()
    root = win.project.root
    loose = os.path.join(root, "Old", "Props", "barrel_v2.blend")
    os.makedirs(os.path.dirname(loose))
    open(loose, "w").close()
    monkeypatch.setattr(adopt, "scan_unreal", lambda root, log=print: None)
    monkeypatch.setattr(adopt.TextDialog, "exec", lambda self: True)
    dlg = adopt.ConvertDialog(win)
    wait(app, lambda: dlg.rows)
    assert [r["name"] for r in dlg.rows] == ["Barrel"] and "not open" in dlg.status.text()
    dlg.apply()
    wait(app, lambda: os.path.isfile(os.path.join(root, "Props", "Prop", "Barrel", "Barrel.blend")))
    assert not os.path.exists(loose)
    dlg.close()

    crate = os.path.join(root, "Props", "Prop", "Crate")
    items = [{"path": "/Game/Props/SM_Crate", "name": "SM_Crate", "cls": "StaticMesh", "folder": "/Game/Props"}]
    sent = []
    monkeypatch.setattr(adopt, "scan_unreal", lambda root, log=print: [] if sent else items)
    monkeypatch.setattr(adopt, "unreal_move", lambda root, payload, log=print: sent.append(payload) or {"errors": []})
    sd = adopt.StructureDialog(win)
    wait(app, lambda: sd.issues)
    assert sd.issues[0]["code"] == "misplaced" and sd.issues[0]["entity"] == crate
    sd.fix()
    wait(app, lambda: sent)
    assert sent[0]["moves"] == [["/Game/Props/SM_Crate", "/Game/Elixir/Props/Prop/Crate", ""]]
    sd.close()


def test_dialogs_open(win, tmp_path):
    """Every dialog builds without errors (new project, asset, environment, settings incl. Folder Layout)."""
    from gmscreen.ui.dialogs import NewAssetDialog, NewEnvDialog, NewProjectDialog
    from gmscreen.ui.settings_dialog import SettingsDialog
    np = NewProjectDialog(win)
    np.folder.setText(str(tmp_path / "Fresh"))
    assert "Props" in np.note.text()
    for dlg in (np, NewAssetDialog(win.project, win), NewEnvDialog(win.project, win),
                SettingsDialog(win.settings, win.project, win)):
        dlg.show()
        _app().processEvents()
        dlg.close()


def test_open_unreal_button(win, proj, monkeypatch):
    """The sidebar's Open Unreal button launches the linked .uproject; if Unreal already has it open it says so."""
    from gms_core import project, unreal
    import os
    root = proj["root"]
    os.makedirs(os.path.join(root, "Game"), exist_ok=True)
    up = os.path.join(root, "Game", "Game.uproject")
    open(up, "w").write("{}")
    project.set_project_setting(root, "uproject", up)
    project.set_user_setting("ue_editor_exe", __file__)
    win.open_project(root)
    assert win.ue_button.isVisibleTo(win)
    launched = []
    monkeypatch.setattr(unreal, "editor_running", lambda: False)
    monkeypatch.setattr(unreal, "launch_editor", lambda u, *a, **k: launched.append(u))
    win.ue_button.click()
    assert launched == [up]
    monkeypatch.setattr(unreal, "editor_running", lambda: True)
    monkeypatch.setattr(unreal, "run_in_editor", lambda *a, **k: (True, ["ok"]))
    win.ue_button.click()
    assert launched == [up]


def test_scan_finds_files_in_the_asset_folder(tmp_path):
    """The background scan finds work files that sit directly in the asset folder (<Asset>.blend) and in subfolders."""
    from gms_core import project
    from gmscreen.core.entity import Entity
    root = str(tmp_path / "P")
    project.create(root, "P")
    ad = model.create_asset(root, "Crate", "Prop", "STATIC", user="me")
    for f in (model.asset_file(ad), model.anim_file(ad)):
        os.makedirs(os.path.dirname(f), exist_ok=True)
        open(f, "w").close()
    e = Entity(root, ad, model.entity_data(ad), "asset")
    e.scan_files()
    e.scanned = True
    assert e.work_file("MDL") == model.asset_file(ad)
    assert e.work_file("ANIM") == model.anim_file(ad)
    assert e.work_file("TEX") == ""


def test_change_to_skeletal_from_the_window(win, monkeypatch):
    """Change to Skeletal Mesh: confirm, then the asset has Rigging and Animation (no Blender files: no job)."""
    from PySide6.QtWidgets import QMessageBox
    asked = []
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: asked.append(a[2]) or QMessageBox.Yes)
    crate = win.project.entity("Props/Prop/Crate")
    assert win.change_to_skeletal(crate)
    assert "SK_Crate" in asked[0] and "Unreal is not changed" in asked[0]
    crate = win.project.entity("Props/Prop/Crate")
    assert crate.mesh_type == "skeletal" and crate.task("RIG") is not None and crate.task("ANIM") is not None
    assert not win.change_to_skeletal(crate)                      # already skeletal: a notice, nothing asked
    assert len(asked) == 1
