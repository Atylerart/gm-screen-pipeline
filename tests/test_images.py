"""2D / UI assets: images in, textures in Unreal, in the core, the window, the gmscreen tools and Unreal's import."""
import os
import time
from unittest import mock

import pytest

from gms_core import images, model, publish, unreal
from test_app import _app, wait, win  # noqa: F401  (fixture)
from test_core import png
from test_mcp import box, call, call_err  # noqa: F401  (fixture)
from test_unreal_bridge import _import_ns


@pytest.fixture
def card(proj):
    d = model.create_asset(proj["root"], "CardBack", "UI", "STATIC", user="me")
    for n in ("Frame", "Painting"):
        png(os.path.join(d, "Images", n + ".png"))
    return d


def touch_changed(path, w):
    png(path, w=w)
    t = time.time() + 5
    os.utime(path, (t, t))


def test_ui_asset_has_images_and_one_task(proj, card):
    assert os.path.relpath(card, proj["root"]).replace(os.sep, "/") == "Props/UI/CardBack"
    data = model.entity_data(card)
    assert list(data["tasks"]) == ["IMAGES"] and data["engine_name"] == ""
    assert sorted(n for n in os.listdir(card)) == ["Export", "Images", "Ref", "asset.json"]
    assert model.steps(card) == ["IMAGES"]


def test_texture_names():
    names = {f: images.texture_name("Icons", f) for f in
             ("Sword.png", "icons_Sword.png", "T_Icons_Sword.tga", "t_Sword.png", "big sword (2).png", "Icons.png",
              "Iconsword.png")}
    assert names == {"Sword.png": "T_Icons_Sword", "icons_Sword.png": "T_icons_Sword",
                     "T_Icons_Sword.tga": "T_Icons_Sword", "t_Sword.png": "T_Sword",
                     "big sword (2).png": "T_Icons_big_sword_2", "Icons.png": "T_Icons",
                     "Iconsword.png": "T_Icons_Iconsword"}


def test_publish_images_and_state(proj, card, monkeypatch):
    root = proj["root"]
    sent = []
    from gms_core import ue_paths
    monkeypatch.setattr(ue_paths, "uproject_for_root", lambda r: "x.uproject")
    monkeypatch.setattr(publish.project, "tool", lambda k: "UnrealEditor.exe")
    monkeypatch.setattr(unreal, "import_asset", lambda r, d, params, **k: sent.append(params) or {"ok": True})
    monkeypatch.setattr(publish.apps, "run_blender_job", lambda *a, **k: pytest.fail("no Blender for images"))
    assert publish.task_state(card, "IMAGES") == "none" and not publish.needs_blender(card, "IMAGES")

    res = publish.publish_task(root, card, "IMAGES", log=lambda *_: None)
    assert res["ok"] and res["unreal_ok"] and not res["warnings"], res
    exp = os.path.join(card, "Export")
    assert sent[0]["images"] == {f"T_CardBack_{n}": os.path.join(exp, f"T_CardBack_{n}.png")
                                 for n in ("Frame", "Painting")}
    assert sent[0]["dest"].endswith("/Props/UI/CardBack") and not sent[0]["mesh"] and not sent[0]["textures"]
    assert publish.task_state(card, "IMAGES") == publish.entity_status(card) == "current"

    # the same name again after a save: the same texture
    frame = os.path.join(card, "Images", "Frame.png")
    touch_changed(frame, 32)
    assert publish.task_state(card, "IMAGES") == "changed"
    assert publish.publish_task(root, card, "IMAGES", log=lambda *_: None)["ok"]
    assert sent[1]["images"] == sent[0]["images"] and publish.task_state(card, "IMAGES") == "current"
    assert open(os.path.join(exp, "T_CardBack_Frame.png"), "rb").read() == open(frame, "rb").read()

    # an image added, then one taken out: orange; the one taken out is reported, its texture isn't touched
    png(os.path.join(card, "Images", "Glow.png"))
    assert publish.task_state(card, "IMAGES") == "changed"
    os.remove(frame)
    res = publish.publish_task(root, card, "IMAGES", log=lambda *_: None)
    assert res["ok"] and "still in Unreal: T_CardBack_Frame" in res["warnings"][0]
    assert sorted(os.listdir(exp)) == ["T_CardBack_Glow.png", "T_CardBack_Painting.png"]


def test_publish_refuses_what_it_cant_send(proj, card):
    root, d = proj["root"], os.path.join(card, "Images")
    png(os.path.join(d, "T_CardBack_Frame.png"))                # the same texture as Frame.png
    open(os.path.join(d, "Broken.png"), "wb").write(b"nope")
    res = publish.publish_task(root, card, "IMAGES", log=lambda *_: None)
    assert not res["ok"] and "same Unreal texture" in " ".join(res["errors"]) and "Broken.png" in " ".join(res["errors"])
    assert os.listdir(os.path.join(card, "Export")) == [] and publish.record(card, "images") == {}
    for n in ("T_CardBack_Frame.png", "Broken.png"):
        os.remove(os.path.join(d, n))
    os.makedirs(os.path.join(d, "old"))
    open(os.path.join(d, "Glow.webp"), "wb").write(b"x")
    open(os.path.join(d, "Frame.psd"), "wb").write(b"x")         # a source file next to its image: not mentioned
    res = publish.publish_task(root, card, "IMAGES", log=lambda *_: None)
    assert res["ok"] and "Glow.webp, old/ (" in res["warnings"][0] and "psd" not in res["warnings"][0]


# ---------------------------------------------------------------------------- inside Unreal
class Texture2D:
    def __init__(self):
        self.p = {"compression_settings": "default", "mip_gen_settings": "group", "lod_group": "world", "srgb": False}

    def get_editor_property(self, k):
        return self.p[k]

    def set_editor_property(self, k, v):
        self.p[k] = v


def test_unreal_updates_the_same_texture_and_keeps_its_settings(monkeypatch):
    ue = mock.MagicMock()
    ue.Texture2D = Texture2D
    ue.TextureCompressionSettings.TC_EDITOR_ICON = "ui"
    ue.TextureMipGenSettings.TMGS_NO_MIPMAPS = "none"
    ue.TextureGroup.TEXTUREGROUP_UI = "ui group"
    world = {"/Game/P/Other": object()}
    ue.EditorAssetLibrary.does_asset_exist.side_effect = lambda p: p in world
    ue.EditorAssetLibrary.load_asset.side_effect = world.get
    ns = _import_ns(monkeypatch, ue)
    refused = set()

    def run_task(path, dest, name, options=None):
        if name in refused:
            return []
        t = world.setdefault(f"{dest}/{name}", Texture2D())
        t.p.update(mip_gen_settings="reset by the import")
        return [f"{dest}/{name}.{name}"]
    ns["run_task"] = run_task
    ns["import_images"]("/Game/P", {"T_A": "a.png", "T_B": "b.png"})
    a = world["/Game/P/T_A"]
    assert a.p == {"compression_settings": "ui", "mip_gen_settings": "none", "lod_group": "ui group", "srgb": True}

    a.p["mip_gen_settings"] = "on, set by hand"
    ns["import_images"]("/Game/P", {"T_A": "a.png"})
    assert world["/Game/P/T_A"] is a and a.p["mip_gen_settings"] == "on, set by hand"

    refused.add("T_C")
    with pytest.raises(RuntimeError, match="Other .*T_C"):        # the rest still arrives, and the publish says so
        ns["import_images"]("/Game/P", {"Other": "o.png", "T_C": "c.png", "T_D": "d.png"})
    assert "/Game/P/T_D" in world and type(world["/Game/P/Other"]) is object


# ---------------------------------------------------------------------------- GM's Screen
def test_window_publishes_images(win, card, monkeypatch):  # noqa: F811
    from PySide6.QtWidgets import QInputDialog
    from gmscreen.ui import open_actions
    key = "Props/UI/CardBack"
    monkeypatch.setattr(QInputDialog, "getText", staticmethod(lambda *a, **k: ("new art", True)))
    monkeypatch.setattr(publish, "update_unreal", lambda *a, **k: {"ok": True, "message": "skipped"})
    opened = []
    monkeypatch.setattr(open_actions, "open_path", opened.append)
    win.refresh()
    wait(_app(), lambda: win.project.entity(key) is not None and win.project.entity(key).scanned)
    e = win.project.entity(key)
    assert [os.path.basename(p) for p in e.images()] == ["Frame.png", "Painting.png"]
    assert os.path.basename(e.thumbnail_sources()[0][1]) == "Frame.png"
    win.asset_detail.show_entity(win.project, e)
    assert "2 images" in win.asset_detail.meta.text() and "Painting.png: T_CardBack_Painting" in win.asset_detail.files.text()
    win.open_requested(e)
    assert opened == [os.path.join(card, "Images")]
    win.publish_task(win.project.entity(key), "IMAGES")            # no Blender set up in these settings
    wait(_app(), lambda: publish.record(card, "images") and not win.jobs.running())
    assert publish.record(card, "images")["comment"] == "new art"
    wait(_app(), lambda: win.project.entity(key).publish_status("IMAGES") == "current")
    # an image saved over in place is noticed by the change check, and Choose files to publish lists it
    before = win.project.scan_signature()
    touch_changed(os.path.join(card, "Images", "Frame.png"), 48)
    assert win.project.scan_signature() != before
    win.refresh()
    wait(_app(), lambda: win.project.entity(key).publish_status("IMAGES") == "changed")
    from gmscreen.ui.publish_dialog import PublishChoiceDialog
    dlg = PublishChoiceDialog(win.project)
    row = dlg.tree.topLevelItem(0)
    assert [row.text(i) for i in (1, 2, 3)] == ["CardBack", "Images", "2 images"]


def test_thumbnail_reads_tga(win, tmp_path):  # noqa: F811
    from PySide6.QtGui import QImageReader
    from gmscreen.ui.media import make_thumb
    if b"tga" not in [bytes(f) for f in QImageReader.supportedImageFormats()]:
        pytest.skip("Qt without its TGA plugin")
    p = tmp_path / "a.tga"
    p.write_bytes(bytes([0, 0, 2]) + bytes(9) + (4).to_bytes(2, "little") * 2 + bytes([24, 0]) + b"\x10\x80\xff" * 16
                  + bytes(8) + b"TRUEVISION-XFILE.\0")
    assert make_thumb("image", str(p)).width() == 4


def test_gmscreen_tools(box, proj, monkeypatch):  # noqa: F811
    a = call(box, "create_asset", name="Icons", category="UI", mesh_type="SKELETAL")
    assert a["created"]["tasks"] == {"IMAGES": "not_started"} and "blender_file" not in a
    assert "Icons has no images" in call_err(box, "publish", item="Icons", task="IMAGES")
    png(os.path.join(a["images_folder"], "Sword.png"))
    row = call(box, "get_item", item="Icons")["tasks"][0]
    assert row["images"] == [{"file": "Sword.png", "unreal_texture": "T_Icons_Sword"}] and row["publish"] == "none"
    res = call(box, "publish", item="Icons", task="Images", comment="first")
    assert res["state"] == "done" and res["result"]["published"] == 1, res
    assert call(box, "list_unpublished")["count"] == 0
    touch_changed(os.path.join(a["images_folder"], "Sword.png"), 16)
    assert [t["item"] for t in call(box, "list_unpublished")["tasks"]] == ["Props/UI/Icons"]
