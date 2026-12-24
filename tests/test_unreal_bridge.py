"""The Unreal bridge loads (with a stand-in unreal module) and its gms_core uses resolve."""
import importlib
import json
import os
import sys
from unittest import mock

from conftest import ROOT


def test_bridge_imports(tmp_path, monkeypatch):
    sys.path.insert(0, os.path.join(ROOT, "tools"))
    import vendor
    out = vendor.build_integrations(str(tmp_path / "integrations"))
    ue = os.path.join(out, "unreal")
    assert os.path.isfile(os.path.join(ue, "init_unreal.py"))
    assert os.path.isfile(os.path.join(ue, "gms_bridge", "gms_core", "publish.py"))
    assert os.path.isfile(os.path.join(out, "blender", "game_art_setup", "painter_plugin", "pipeline_bridge.py"))
    monkeypatch.setitem(sys.modules, "unreal", mock.MagicMock())
    monkeypatch.syspath_prepend(ue)
    for name in [m for m in sys.modules if m == "gms_bridge" or m.startswith("gms_bridge.")]:
        monkeypatch.delitem(sys.modules, name)
    ops = importlib.import_module("gms_bridge.ops")
    menus = importlib.import_module("gms_bridge.menus")
    assert ops.__file__.startswith(ue)
    assert menus.__name__ == "gms_bridge.menus"


def test_painter_plugin_imports(monkeypatch, tmp_path):
    """Painter's modules are stand-ins; the plugin must import and find gms_core."""
    for m in ("substance_painter", "substance_painter.event", "substance_painter.project", "substance_painter.ui",
              "substance_painter.export", "substance_painter.textureset", "substance_painter.resource",
              "substance_painter.logging", "substance_painter.baking", "PySide6.QtGui"):
        if m not in ("PySide6.QtGui",):
            monkeypatch.setitem(sys.modules, m, mock.MagicMock())
    monkeypatch.syspath_prepend(os.path.join(ROOT, "src", "painter_plugin"))
    monkeypatch.delitem(sys.modules, "pipeline_bridge", raising=False)
    mod = importlib.import_module("pipeline_bridge")
    assert mod.PLUGIN_VERSION == "2.0.0" and mod.publish is not None

    # Open in Painter: an existing project is only opened (never created, reloaded, baked or saved over)
    proj = mod.project
    spp = tmp_path / "Crate.spp"
    spp.write_bytes(b"painted work")
    job = tmp_path / "painter_job.json"
    for mode in ("bake", "open"):
        job.write_text(json.dumps({"spp": str(spp), "mode": mode, "low": str(tmp_path / "Crate_low.fbx"),
                                   "export_dir": str(tmp_path)}))
        proj.reset_mock()
        proj.is_open.return_value = False
        assert mod.run_job(str(job)) == "opening"
        proj.open.assert_called_once_with(str(spp))
        assert not proj.create.called and not proj.reload_mesh.called and not proj.save_as.called
    assert spp.read_bytes() == b"painted work"


def _fake_unreal(existing, template_ok=False, new_ok=False, copy_ok=False, dirty=False, save_ok=True):
    """A stand-in unreal module whose level calls succeed or fail as told; records what was called."""
    ue = mock.MagicMock()
    calls = []
    eal = ue.EditorAssetLibrary
    eal.does_asset_exist.side_effect = lambda p: p in existing
    les = mock.MagicMock()
    ue.get_editor_subsystem.return_value = les

    def made(ok, name):
        def fn(path, *a):
            calls.append(name)
            if ok:
                existing.add(a[0] if name == "copy" else path)
            return ok
        return fn
    les.new_level_from_template.side_effect = made(template_ok, "template")
    les.new_level.side_effect = made(new_ok, "new")
    eal.duplicate_asset.side_effect = made(copy_ok, "copy")
    les.load_level.return_value = True
    ue.EditorLevelLibrary.get_game_world.return_value = None
    ue.EditorLoadingAndSavingUtils.get_dirty_map_packages.return_value = ["x"] if dirty else []
    ue.EditorLoadingAndSavingUtils.get_dirty_content_packages.return_value = []
    ue.EditorLoadingAndSavingUtils.save_dirty_packages_with_dialog.side_effect = \
        lambda *a: calls.append("save") or save_ok
    ue.Paths.project_log_dir.return_value = "/nonexistent"
    return ue, calls


def _ue_level(monkeypatch, ue):
    monkeypatch.setitem(sys.modules, "unreal", ue)
    monkeypatch.syspath_prepend(os.path.join(ROOT, "src"))
    monkeypatch.delitem(sys.modules, "gms_core.ue_level", raising=False)
    return importlib.import_module("gms_core.ue_level")


def test_create_level_falls_back(monkeypatch):
    T = "/Engine/Maps/Templates/Template_Default"
    ue, calls = _fake_unreal({T}, template_ok=False, new_ok=True, dirty=True)
    m = _ue_level(monkeypatch, ue)
    res = m.create_level("/Game/Maps/Forest")
    assert res["ok"] and res["created"] and res["method"] == "new"
    assert calls == ["save", "template", "new"]      # unsaved work saved before switching levels

    ue, calls = _fake_unreal({T}, copy_ok=True)
    m = _ue_level(monkeypatch, ue)
    assert m.create_level("/Game/Maps/Forest")["method"] == "copy"

    ue, calls = _fake_unreal({T})
    m = _ue_level(monkeypatch, ue)
    res = m.create_level("/Game/Maps/Forest")
    assert not res["ok"] and "Output Log" in res["error"] and calls == ["template", "new", "copy"]

    ue, calls = _fake_unreal({T}, dirty=True, save_ok=False)
    m = _ue_level(monkeypatch, ue)
    assert "Cancelled" in m.create_level("/Game/Maps/Forest")["error"] and calls == ["save"]


def test_create_level_rejects_bad_paths(monkeypatch):
    ue, calls = _fake_unreal({"/Engine/Maps/Templates/Template_Default"}, template_ok=True)
    m = _ue_level(monkeypatch, ue)
    assert "characters" in m.create_level("/Game/My Game/Maps/Forest")["error"]
    assert "characters" in m.create_level("/Game/GM's/Maps/Forest")["error"]
    assert "start with a letter" in m.create_level("/Game/P/Maps/1Forest")["error"]
    assert calls == []
    assert m.create_level("/Game/P/Maps/Forest_01")["ok"]


def test_level_code_is_valid_python():
    sys.path.insert(0, os.path.join(ROOT, "src"))
    from gms_core import unreal as gue
    code = gue.level_code("/Game/P/Maps/Forest", "basic")
    compile(code, "level_code", "exec")
    assert "def create_level" in code and "GMS_UE_RESULT" in code


def test_level_state_reads_only_the_steps_sublevel(tmp_path, monkeypatch):
    """Sync Level for a step: every step sublevel is added, the step's one made current, and only its actors are
    read (the other steps' actors are left alone)."""
    sys.path.insert(0, os.path.join(ROOT, "tools"))
    import vendor
    ue_dir = os.path.join(vendor.build_integrations(str(tmp_path / "integrations")), "unreal")
    ue = mock.MagicMock()
    monkeypatch.setitem(sys.modules, "unreal", ue)
    monkeypatch.syspath_prepend(ue_dir)
    for name in [m for m in sys.modules if m == "gms_bridge" or m.startswith("gms_bridge.")]:
        monkeypatch.delitem(sys.modules, name)
    levels = importlib.import_module("gms_bridge.levels")
    root = str(tmp_path / "P")
    from gms_core import model, project      # the vendored copy is the same code
    project.create(root, "P")
    env = model.create_env(root, "Harbor", user="me")
    main = "/Game/P/Maps/Harbor/L_Harbor"
    monkeypatch.setattr(levels, "current_level", lambda: main)
    calls = {}
    monkeypatch.setattr(levels.ue_level, "ensure_sublevels", lambda subs: calls.setdefault("subs", subs) and
                        {"ok": True, "made": subs})
    monkeypatch.setattr(levels.ue_level, "make_current", lambda sub: calls.setdefault("current", sub) or True)

    def actor(name, level):
        a = mock.MagicMock()
        a.get_path_name.return_value = f"{level}.{level.rsplit('/', 1)[-1]}:PersistentLevel.{name}"
        a.get_actor_label.return_value = name
        a.tags = []
        a.get_class.return_value.get_name.return_value = "StaticMeshActor"
        return a
    actors = [actor("Rock", main + "_Blockout"), actor("Tree", main + "_Layout"), actor("Sun", main)]
    eas = ue.get_editor_subsystem.return_value
    eas.get_all_level_actors.return_value = actors
    monkeypatch.setattr(levels, "actor_item", lambda r, a, e, ids: {"id": ids[a.get_path_name()],
                                                                    "name": a.get_actor_label(), "type": "empty"})
    res = levels.level_state({"root": root, "env_dir": env, "task": "LAYOUT"})
    assert res["ok"], res
    assert res["sub"] == main + "_Layout" and calls["current"] == main + "_Layout"
    assert len(calls["subs"]) == 5 and main + "_Polish" in calls["subs"]
    assert [i["name"] for i in res["items"].values()] == ["Tree"]


def test_reimport_drops_unused_material_slots(monkeypatch):
    """A reimport keeps the mesh's old slot next to the new one: it is removed, and the section keeps its material."""
    ue = mock.MagicMock()

    class StaticMesh:
        pass

    class Slot:
        def __init__(self, name):
            self.name = name

        def get_editor_property(self, _k):
            return self.name

    mesh = StaticMesh()
    state = {"slots": [Slot("Crate"), Slot("M_Crate")], "sections": {(0, 0): 1}}
    mesh.get_editor_property = lambda k: list(state["slots"])
    mesh.set_editor_property = lambda k, v: state.__setitem__("slots", list(v))
    mesh.get_num_lods = lambda: 1
    mesh.get_num_sections = lambda lod: 1
    sub = mock.MagicMock()
    sub.get_lod_material_slot.side_effect = lambda m, lod, sec: state["sections"][(lod, sec)]

    def set_slot(m, idx, lod, sec):
        assert idx < len(state["slots"]), "a section must never point past the slot list"
        state["sections"][(lod, sec)] = idx
    sub.set_lod_material_slot.side_effect = set_slot
    ue.StaticMesh = StaticMesh
    ue.get_editor_subsystem.return_value = sub
    ue.EditorAssetLibrary.does_asset_exist.return_value = True
    ue.EditorAssetLibrary.load_asset.return_value = mesh
    monkeypatch.setitem(sys.modules, "unreal", ue)
    src = open(os.path.join(ROOT, "src", "gms_core", "ue_import.py"), encoding="utf-8").read()
    ns = {}
    exec(src.replace("__PARAMS__", "{}").replace("\n    main()\n", "\n    pass\n"), ns)
    assert ns["drop_unused_slots"]("/Game/Props/Prop/Crate/SM_Crate") == 1
    assert [s.name for s in state["slots"]] == ["M_Crate"] and state["sections"][(0, 0)] == 0
    assert ns["drop_unused_slots"]("/Game/Props/Prop/Crate/SM_Crate") == 0          # nothing left to remove


def _import_ns(monkeypatch, ue, params="{}"):
    monkeypatch.setitem(sys.modules, "unreal", ue)
    src = open(os.path.join(ROOT, "src", "gms_core", "ue_import.py"), encoding="utf-8").read()
    ns = {}
    exec(src.replace("__PARAMS__", params).replace("\n    main()\n", "\n    pass\n"), ns)
    return ns


def test_master_material_default_png(monkeypatch, tmp_path):
    """The master's default textures are written without an imaging library and are valid PNGs."""
    ns = _import_ns(monkeypatch, mock.MagicMock())
    f = tmp_path / "T_Default_N.png"
    ns["_png"](str(f), (128, 128, 255))
    import struct
    import zlib
    data = f.read_bytes()
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    w, h = struct.unpack(">II", data[16:24])
    pos, idat = 8, b""
    while pos < len(data):                   # every chunk's CRC must match, as an image reader checks it
        n = struct.unpack(">I", data[pos:pos + 4])[0]
        kind, body = data[pos + 4:pos + 8], data[pos + 8:pos + 8 + n]
        assert struct.unpack(">I", data[pos + 8 + n:pos + 12 + n])[0] == zlib.crc32(kind + body) & 0xFFFFFFFF
        idat += body if kind == b"IDAT" else b""
        pos += 12 + n
    rows = zlib.decompress(idat)
    assert (w, h) == (4, 4) and rows[0] == 0 and rows[1:4] == bytes((128, 128, 255))


def test_broken_master_material_is_repaired(monkeypatch):
    """A master whose texture parameters lost their defaults (or use an asset's texture) is rebuilt in place."""
    ue = mock.MagicMock()
    ue.EditorAssetLibrary.does_asset_exist.return_value = True
    defaults = {}

    class Tex:
        def __init__(self, path):
            self.path = path

        def get_path_name(self):
            return self.path

    def load(path):
        if "/Defaults/" in path:
            return defaults.setdefault(path, Tex(path + "." + path.rsplit("/", 1)[-1]))
        return master
    master = mock.MagicMock()
    ue.EditorAssetLibrary.load_asset.side_effect = load
    state = {"broken": True}
    mel = ue.MaterialEditingLibrary

    def default_value(mat, name):
        if state["broken"]:
            return None if name != "ORM" else Tex("/Game/TEST/Props/Crate/T_Crate_ORM.T_Crate_ORM")
        return Tex("/Game/TEST/Materials/Defaults/T_Default_X.T_Default_X")
    mel.get_material_default_texture_parameter_value.side_effect = default_value
    mel.delete_all_material_expressions.side_effect = lambda m: state.__setitem__("broken", False)
    ns = _import_ns(monkeypatch, ue, '{"master_material": "/Game/TEST/Materials/M_Master_Standard"}')
    assert len(ns["_master_problems"](master)) == 4
    assert ns["master_material"]() is master
    assert mel.delete_all_material_expressions.called and mel.recompile_material.called
    assert ns["_master_problems"](master) == [] and ns["WARN"] == []
    textures = [c.args[1] for c in mel.create_material_expression.return_value.set_editor_property.call_args_list
                if c.args and c.args[0] == "texture"]
    assert textures and all("/Defaults/T_Default_" in t.get_path_name() for t in textures)


def _master_world(monkeypatch, leftover=False):
    """A stand-in Unreal where loading a path follows redirectors and consolidate/rename leave one behind."""
    ue = mock.MagicMock()

    class Tex:
        def __init__(self, path):
            self.path = path

        def get_path_name(self):
            return self.path

    class MIC:
        def __init__(self):
            self.parent = None

        def get_editor_property(self, _k):
            return self.parent

    class Redir:
        def __init__(self, target):
            self.target = target

    ue.MaterialInstanceConstant = MIC              # UE 5.8: no ObjectRedirector class, no fixup_referencers
    del ue.ObjectRedirector
    del ue.AssetToolsHelpers.get_asset_tools.return_value.fixup_referencers
    old, fresh, mi = mock.MagicMock(name="old"), mock.MagicMock(name="fresh"), MIC()
    path, tmp = "/Game/TEST/Materials/M_Master_Standard", "/Game/TEST/Materials/M_Master_Standard_Rebuilt"
    mi.parent = fresh if leftover else old
    assets = {"/Game/TEST/Props/Car/MI_Body": mi}
    assets.update({path: Redir(tmp), tmp: fresh} if leftover else {path: old})
    saved = []
    eal, mel, tools = ue.EditorAssetLibrary, ue.MaterialEditingLibrary, ue.AssetToolsHelpers.get_asset_tools()

    def load(p):
        a = assets.get(p)
        while isinstance(a, Redir):
            a = assets.get(a.target)
        return a or Tex(p)

    def rename(a, b):
        if b in assets:
            return False
        assets[b], assets[a] = assets[a], Redir(b)
        return True

    def consolidate(to, olds):
        assets[path] = Redir(tmp)

    mi_path = "/Game/TEST/Props/Car/MI_Body"

    def referencers(p, *_a):
        if p != path or (isinstance(assets.get(p), Redir) and mi_path in saved):
            return []
        return [mi_path]

    def registry_entry(p):
        ad = mock.MagicMock()
        ad.asset_class_path.asset_name = "ObjectRedirector" if isinstance(assets.get(p), Redir) else "Material"
        return [ad] if p in assets else []

    eal.does_asset_exist.side_effect = lambda p: p in assets or "/Defaults/" in p
    eal.load_asset.side_effect = load
    eal.save_asset.side_effect = lambda p, **k: saved.append(p)
    eal.delete_asset.side_effect = lambda p: assets.pop(p, None) is not None
    ue.AssetRegistryHelpers.get_asset_registry().get_assets_by_package_name.side_effect = registry_entry
    tools.create_asset.side_effect = lambda *a: assets.__setitem__(tmp, fresh) or fresh
    eal.find_package_referencers_for_asset.side_effect = referencers
    mel.set_material_instance_parent.side_effect = lambda m, parent: setattr(m, "parent", parent)
    eal.consolidate_assets.side_effect = consolidate
    eal.rename_asset.side_effect = rename
    mel.get_material_default_texture_parameter_value.side_effect = lambda mat, name: (
        Tex("/Game/TEST/Props/Prop/Crate/T_Crate_N") if mat is old and name == "Normal"
        else Tex("/Game/TEST/Materials/Defaults/T_Default_X"))
    ns = _import_ns(monkeypatch, ue, '{"master_material": "%s"}' % path)
    return ns, assets, saved, (path, tmp, old, fresh, mi)


def test_master_with_hidden_old_nodes_is_replaced(monkeypatch):
    """Old parameter nodes the rebuild can't remove keep an asset's texture as default: a fresh master takes over
    (instances re-parented and saved, the old name's redirector fixed up, the new master renamed and saved)."""
    ns, assets, saved, (path, tmp, old, fresh, mi) = _master_world(monkeypatch)
    assert ns["master_material"]() is fresh
    assert mi.parent is fresh
    assert assets[path] is fresh and tmp not in assets
    assert "/Game/TEST/Props/Car/MI_Body" in saved and tmp in saved and path in saved
    assert ns["WARN"] == []


def test_half_done_master_replacement_is_finished(monkeypatch):
    """An earlier publish left the old name a redirector to <name>_Rebuilt (unsaved): the next one saves it and
    gives it the name."""
    ns, assets, saved, (path, tmp, old, fresh, mi) = _master_world(monkeypatch, leftover=True)
    assert ns["master_material"]() is fresh
    assert assets[path] is fresh and tmp not in assets
    assert tmp in saved and path in saved
    assert ns["WARN"] == []


def test_redirectors_fixed_without_redirector_class(tmp_path, monkeypatch):
    """UE 5.8 has no ObjectRedirector class in Python and no AssetTools.fixup_referencers: the redirector's users
    are resaved and the redirector deleted once nothing uses it."""
    sys.path.insert(0, os.path.join(ROOT, "tools"))
    import vendor
    ue_dir = os.path.join(vendor.build_integrations(str(tmp_path / "integrations")), "unreal")
    ue = mock.MagicMock()
    del ue.ObjectRedirector
    del ue.AssetToolsHelpers.get_asset_tools.return_value.fixup_referencers
    monkeypatch.setitem(sys.modules, "unreal", ue)
    monkeypatch.syspath_prepend(ue_dir)
    for name in [m for m in sys.modules if m == "gms_bridge" or m.startswith("gms_bridge.")]:
        monkeypatch.delitem(sys.modules, name)
    content = importlib.import_module("gms_bridge.content")
    redirs, saved = {"/Game/Old/SM_Moved"}, []
    user = "/Game/Levels/L_Test"

    def ad(pkg):
        a = mock.MagicMock()
        a.asset_class_path.asset_name = "ObjectRedirector"
        a.package_name = pkg
        return a
    ar = ue.AssetRegistryHelpers.get_asset_registry.return_value
    ar.get_assets_by_path.side_effect = lambda f, recursive=True: [ad(r) for r in redirs if r.startswith(f + "/")]
    ar.get_sub_paths.return_value = []
    eal = ue.EditorAssetLibrary
    eal.does_directory_exist.return_value = True
    eal.find_package_referencers_for_asset.side_effect = lambda p, *a: [] if user in saved else [user]
    eal.save_asset.side_effect = lambda p, **k: saved.append(p)
    eal.delete_asset.side_effect = lambda p: redirs.discard(p) or True
    res = content.fixup_redirectors({"folders": ["/Game/Old"]})
    assert res["fixed"] == 1 and res["left"] == 0 and res["errors"] == []
    assert saved == [user]


def test_material_instances_masked_and_hand_set_parent(monkeypatch):
    """A set whose BaseColor carries opacity gets a Masked, Two Sided instance of the master; a solid set stays
    opaque; an instance someone re-parented by hand keeps that parent on republish (only its texture parameters are
    set), and the publish log says so."""
    ue = mock.MagicMock()

    class Named:
        def __init__(self, path):
            self.path = path

        def get_name(self):
            return self.path.rsplit("/", 1)[-1]

        def get_path_name(self):
            return self.path + "." + self.get_name()

    class Overrides:
        def __init__(self):
            self.props = {}

        def set_editor_property(self, k, v):
            self.props[k] = v

    class MIC(Named):
        def __init__(self, path):
            super().__init__(path)
            self.props = {"parent": None, "base_property_overrides": Overrides()}
            self.textures = {}

        def get_editor_property(self, k):
            return self.props[k]

        def set_editor_property(self, k, v):
            self.props[k] = v

    master = Named("/Game/TEST/Materials/M_Master_Standard")
    foliage = Named("/Game/TEST/Materials/M_Master_Foliage")
    dest = "/Game/TEST/Props/Prop/TestPalm"
    assets, tags = {}, {}
    eal, mel = ue.EditorAssetLibrary, ue.MaterialEditingLibrary
    eal.does_asset_exist.side_effect = lambda p: p in assets
    eal.load_asset.side_effect = lambda p: assets.get(p)
    eal.set_metadata_tag.side_effect = lambda a, k, v: tags.setdefault(a.path, {}).__setitem__(k, v)
    eal.get_metadata_tag.side_effect = lambda a, k: tags.get(a.path, {}).get(k, "")

    def create(name, folder, *_a):
        assets[f"{folder}/{name}"] = MIC(f"{folder}/{name}")
        return assets[f"{folder}/{name}"]
    ue.AssetToolsHelpers.get_asset_tools.return_value.create_asset.side_effect = create
    mel.set_material_instance_parent.side_effect = lambda mi, p: mi.props.__setitem__("parent", p)
    mel.set_material_instance_texture_parameter_value.side_effect = lambda mi, n, t: mi.textures.__setitem__(n, t)
    mel.get_material_instance_texture_parameter_value.side_effect = lambda mi, n: mi.textures.get(n)
    mel.get_texture_parameter_names.side_effect = lambda m: ["BaseColor", "Normal", "Opacity"]
    params = '{"master_material": "%s", "masked": ["TestPalm_Leaves"]}' % master.path
    ns = _import_ns(monkeypatch, ue, params)
    ns["master_material"] = lambda: master
    tex = {s: {m: Named(f"{dest}/T_{s}_{m}") for m in ("BC", "N", "ORM")} for s in ("TestPalm_Bark", "TestPalm_Leaves")}
    ns["material_instances"](dest, tex)
    bark, leaves = assets[f"{dest}/MI_TestPalm_Bark"], assets[f"{dest}/MI_TestPalm_Leaves"]
    assert bark.props["parent"] is master and leaves.props["parent"] is master
    ov = leaves.props["base_property_overrides"].props
    assert ov["override_blend_mode"] and ov["blend_mode"] == ue.BlendMode.BLEND_MASKED and ov["two_sided"]
    assert ov["opacity_mask_clip_value"] == 0.33
    assert bark.props["base_property_overrides"].props == {}                       # solid: untouched
    assert tags[leaves.path]["gms.masked"] == "1" and tags[bark.path]["gms.masked"] == "0"

    leaves.props["parent"] = foliage                                               # re-parented by hand in Unreal
    leaves.textures.clear()
    ns["LOG"].clear()
    ns["material_instances"](dest, tex)
    assert leaves.props["parent"] is foliage
    assert set(leaves.textures) == {"BaseColor", "Normal"}                         # no ORM parameter on that parent
    assert any("kept your parent M_Master_Foliage" in m and "ORM" in m for m in ns["LOG"]), ns["LOG"]
    assert bark.props["parent"] is master


def test_master_gets_opacity_mask(monkeypatch):
    """The master wires BaseColor alpha to Opacity Mask; a master without it counts as needing repair."""
    ue = mock.MagicMock()
    ns = _import_ns(monkeypatch, ue, '{"master_material": "/Game/TEST/Materials/M_Master_Standard"}')
    mel = ue.MaterialEditingLibrary
    ns["_build_master"](mock.MagicMock(), {m: mock.MagicMock() for m in ("BC", "N", "ORM", "E")})
    assert any(c.args[1:] == ("A", ue.MaterialProperty.MP_OPACITY_MASK)
               for c in mel.connect_material_property.call_args_list)
    mel.get_material_default_texture_parameter_value.return_value.get_path_name.return_value = \
        "/Game/TEST/Materials/Defaults/T_Default_BC.T_Default_BC"
    mel.get_material_property_input_node.return_value = None
    assert ns["_master_problems"](mock.MagicMock()) == ["Opacity Mask is not connected to BaseColor alpha"]


def test_painter_opacity_bake_and_export(monkeypatch):
    """Only texture sets Blender marked get the Opacity channel, the Opacity baker and the card ray settings; any set
    with an Opacity channel exports it in the BaseColor alpha."""
    for m in ("substance_painter", "substance_painter.event", "substance_painter.project", "substance_painter.ui",
              "substance_painter.export", "substance_painter.textureset", "substance_painter.resource",
              "substance_painter.logging", "substance_painter.baking"):
        monkeypatch.setitem(sys.modules, m, mock.MagicMock())
    monkeypatch.syspath_prepend(os.path.join(ROOT, "src", "painter_plugin"))
    monkeypatch.delitem(sys.modules, "pipeline_bridge", raising=False)
    mod = importlib.import_module("pipeline_bridge")
    tset, baking = mod.textureset, mod.baking

    class Stack:
        def __init__(self, chans):
            self.chans = set(chans)

        def has_channel(self, c):
            return c in self.chans

        def add_channel(self, c, fmt):
            self.chans.add(c)

    class TS:
        def __init__(self, name, chans=()):
            self.n, self.stack = name, Stack(chans)

        def name(self):
            return self.n

        def get_stack(self):
            return self.stack

    bark, leaves = TS("TestPalm_Bark"), TS("TestPalm_Leaves")
    tset.all_texture_sets.return_value = [bark, leaves]
    per_set = {}

    def from_name(n):
        p = mock.MagicMock()
        p.common.return_value = {"OutputSize": "o", "HipolyMesh": "h", "FilterMethod": mock.MagicMock(),
                                 "IgnoreBackface": "ib", "MaxFrontal": "mf", "MaxRear": "mr"}
        per_set[n] = p
        return p
    baking.BakingParameters.from_texture_set_name.side_effect = from_name
    sets = []
    baking.BakingParameters.set.side_effect = lambda v: sets.append(v)
    monkeypatch.setattr(mod.os.path, "isfile", lambda p: True)
    mod._setup_and_bake({"high": "/x/TestPalm_high.fbx", "texture_size": 2048, "bake_opacity": ["TestPalm_Leaves"]},
                        save_as=None)
    assert tset.ChannelType.Opacity in leaves.stack.chans and tset.ChannelType.Opacity not in bark.stack.chans
    per_set["TestPalm_Leaves"].set_baker_enabled.assert_called_once_with(baking.MeshMapUsage.Opacity, True)
    assert not per_set["TestPalm_Bark"].set_baker_enabled.called
    assert {"ib": True, "mf": 0.02, "mr": 0.02} in sets

    assert mod._preset_name(leaves) == "UE5_A" and mod._preset_name(bark) == "UE5"
    bc = {p["name"]: p["maps"][0] for p in mod.PRESETS}
    assert [c["destChannel"] for c in bc["UE5_A"]["channels"]] == ["R", "G", "B", "A"]
    assert bc["UE5_A"]["channels"][3]["srcMapName"] == "opacity"
    assert [c["destChannel"] for c in bc["UE5"]["channels"]] == ["R", "G", "B"]


def test_new_painter_project_never_overwrites_textures(monkeypatch, tmp_path):
    """Open in Painter with no .spp but textures already there (baked some other way): before the new project is
    made, those textures move unchanged into Kept_<date_time>/, so its first export can't replace them. An existing
    .spp is only ever opened."""
    for m in ("substance_painter", "substance_painter.event", "substance_painter.project", "substance_painter.ui",
              "substance_painter.export", "substance_painter.textureset", "substance_painter.resource",
              "substance_painter.logging", "substance_painter.baking"):
        monkeypatch.setitem(sys.modules, m, mock.MagicMock())
    monkeypatch.syspath_prepend(os.path.join(ROOT, "src", "painter_plugin"))
    monkeypatch.delitem(sys.modules, "pipeline_bridge", raising=False)
    mod = importlib.import_module("pipeline_bridge")
    monkeypatch.setattr(mod, "_message", lambda text: None)
    tex = tmp_path / ".local" / "Textures"
    tex.mkdir(parents=True)
    for m in ("BC", "N", "ORM"):
        (tex / f"T_Pell_{m}.png").write_bytes(b"baked in blender " + m.encode())
    job = tmp_path / "painter_job.json"
    job.write_text(json.dumps({"spp": str(tmp_path / "Pell.spp"), "mode": "bake", "low": str(tmp_path / "Pell_low.fbx"),
                               "export_dir": str(tex)}))
    mod.project.is_open.return_value = False
    assert mod.run_job(str(job)) == "creating"
    kept = [d for d in tex.iterdir() if d.is_dir() and d.name.startswith("Kept_")]
    assert len(kept) == 1 and sorted(f.name for f in kept[0].iterdir()) == ["T_Pell_BC.png", "T_Pell_N.png",
                                                                             "T_Pell_ORM.png"]
    assert (kept[0] / "T_Pell_BC.png").read_bytes() == b"baked in blender BC"
    assert not list(tex.glob("T_*"))
    assert mod.project.create.called


def test_skeletal_mesh_gets_its_material_instance(monkeypatch):
    """Unreal hands out copies of a skeletal mesh's material structs: each changed copy must go back into the array
    before the array is set, or the SK_ mesh stays grey. The log counts only slots that really hold the material."""
    import copy
    ue = mock.MagicMock()

    class Mat:
        def __init__(self, slot, mi=None):
            self.p = {"material_slot_name": slot, "material_interface": mi}

        def get_editor_property(self, k):
            return self.p[k]

        def set_editor_property(self, k, v):
            self.p[k] = v

    class MI:
        def __init__(self, path):
            self.path = path

        def get_path_name(self):
            return self.path

    class Array:                    # like unreal.Array of structs: reading an element gives a copy
        def __init__(self, items):
            self.items = [copy.deepcopy(m) for m in items]

        def __len__(self):
            return len(self.items)

        def __getitem__(self, i):
            return copy.deepcopy(self.items[i])

        def __setitem__(self, i, v):
            self.items[i] = copy.deepcopy(v)

        def __iter__(self):
            return (copy.deepcopy(m) for m in self.items)

    class SkMesh:
        def __init__(self):
            self.stored = [Mat("M_Pell")]

        def get_editor_property(self, k):
            assert k == "materials"
            return Array(self.stored)

        def set_editor_property(self, k, v):
            self.stored = [copy.deepcopy(m) for m in (v.items if isinstance(v, Array) else v)]
    mesh = SkMesh()
    ue.EditorAssetLibrary.does_asset_exist.return_value = True
    ue.EditorAssetLibrary.load_asset.return_value = mesh
    ns = _import_ns(monkeypatch, ue)
    logged = []
    ns["log"] = logged.append
    mi = MI("/Game/Characters/Pell/MI_Pell.MI_Pell")
    ns["assign_materials"]("/Game/Characters/Pell/SK_Pell", {"Pell": mi}, True, ["Pell"])
    assert mesh.stored[0].get_editor_property("material_interface").get_path_name() == mi.path
    assert logged[-1] == "Assigned 1 material slot(s) on SK_Pell" and not ns["WARN"], (logged, ns["WARN"])
    ue.EditorAssetLibrary.save_asset.assert_called_with("/Game/Characters/Pell/SK_Pell", only_if_is_dirty=False)


def test_rig_and_animation_imports_convert_units(monkeypatch):
    """Rigs are exported in metres ("FBX All"): skeletal meshes and their animations are converted to centimetres
    on import (else SK_ is 100x too small); static meshes (already centimetres) are not."""
    ue = mock.MagicMock()
    ue.FbxImportUI.side_effect = lambda: mock.MagicMock()
    ns = _import_ns(monkeypatch, ue)
    for kind, prop in (("skeletal", "skeletal_mesh_import_data"), ("animation", "anim_sequence_import_data")):
        ui = ns["fbx_options"](kind, skeleton=object())
        ui.get_editor_property(prop).set_editor_property.assert_any_call("convert_scene_unit", True)
    ui = ns["fbx_options"]("static")
    calls = ui.get_editor_property("static_mesh_import_data").set_editor_property.call_args_list
    assert not any(c.args[0] == "convert_scene_unit" for c in calls)


def test_skeletal_publish_ticks_used_with_skeletal_mesh(monkeypatch):
    """Instances on an SK_ mesh render grey unless the master is Used with Skeletal Mesh: a skeletal publish ticks
    it once and saves the master even though Unreal may not call it changed."""
    ue = mock.MagicMock()
    ue.MaterialEditingLibrary.has_material_usage.return_value = False
    ns = _import_ns(monkeypatch, ue, '{"mesh_type": "skeletal", "master_material": "/Game/Materials/M_Master"}')
    master = mock.MagicMock()
    ns["master_material"] = lambda: master
    ns["material_instances"]("/Game/Characters/Pell", {})               # no textures: nothing at all
    ue.MaterialEditingLibrary.set_base_material_usage.assert_not_called()
    ue.EditorAssetLibrary.does_asset_exist.return_value = True
    ns["_own_parent"] = lambda mi, m: None
    ns["material_instances"]("/Game/Characters/Pell", {"Pell": {}})
    ue.MaterialEditingLibrary.set_base_material_usage.assert_called_once_with(
        master, ue.MaterialUsage.MATUSAGE_SKELETAL_MESH, True)
    ue.EditorAssetLibrary.save_asset.assert_any_call("/Game/Materials/M_Master", only_if_is_dirty=False)
    ue.MaterialEditingLibrary.has_material_usage.return_value = True       # already ticked: left alone
    assert ns["_set_skeletal_usage"](master) is False


def test_reimport_with_unreal_closed_gets_the_published_material_slots(monkeypatch):
    """With Unreal closed (no editor subsystem) the slots are set to the published file's materials before the
    reimport: an old slot (M_BattleCard) goes, a kept name keeps its material, and a mismatch left after the import
    reaches the publish result."""
    ue = mock.MagicMock()

    class StaticMesh:
        pass

    class Slot:
        def __init__(self, name="", mat=None):
            self.p = {"material_slot_name": name, "imported_material_slot_name": name, "material_interface": mat}

        def get_editor_property(self, k):
            return self.p[k]

        def set_editor_property(self, k, v):
            self.p[k] = v

    mesh = StaticMesh()
    edge_mi = object()
    state = {"slots": [Slot("M_BattleCard", "old MI"), Slot("M_BattleCard_Edge", edge_mi)]}
    mesh.get_editor_property = lambda k: [s for s in state["slots"]]
    mesh.set_editor_property = lambda k, v: state.__setitem__("slots", list(v))
    ue.StaticMesh = StaticMesh
    ue.StaticMaterial = Slot
    ue.get_editor_subsystem.return_value = None                       # the command-line editor has no subsystem
    ue.EditorAssetLibrary.does_asset_exist.return_value = True
    ue.EditorAssetLibrary.load_asset.return_value = mesh
    ns = _import_ns(monkeypatch, ue)
    path = "/Game/Props/Prop/BattleCard/SM_BattleCard"
    names = ["M_BattleCard_Front", "M_BattleCard_Back", "M_BattleCard_Edge"]
    assert ns["prepare_slots"](path, names) == ["M_BattleCard"]
    assert [s.p["material_slot_name"] for s in state["slots"]] == names
    assert [s.p["imported_material_slot_name"] for s in state["slots"]] == names
    assert state["slots"][2].p["material_interface"] is edge_mi        # a kept slot keeps its material
    assert ns["prepare_slots"](path, names) == []                      # already right: untouched
    assert ns["drop_unused_slots"](path) == 0                          # no subsystem: no error
    assert ns["check_slots"](path, names) and ns["WARN"] == []
    state["slots"].insert(0, Slot("M_BattleCard"))                     # an import that kept the old slot anyway
    assert not ns["check_slots"](path, names)
    assert "old: M_BattleCard" in ns["WARN"][0] and "SM_BattleCard" in ns["WARN"][0]


def test_fbx_material_names(tmp_path):
    """The published FBX's material names (binary as Blender writes it, and ASCII), in file order."""
    import struct
    from gms_core import publish

    def s(text):
        b = text.encode()
        return b"S" + struct.pack("<I", len(b)) + b
    body = b"Kaydara FBX Binary  \x00\x1a\x00" + b"\x00" * 20
    for name in ("M_Card_Front", "M_Card_Back", "M_Card_Front"):
        body += b"\x09Material" + b"L" + struct.pack("<q", 1) + s(name + "\x00\x01Material") + s("")
    body += s("Card\x00\x01Model")
    (tmp_path / "b.fbx").write_bytes(body)
    assert publish.fbx_material_names(str(tmp_path / "b.fbx")) == ["M_Card_Front", "M_Card_Back"]
    (tmp_path / "a.fbx").write_text('; FBX 7.4.0 project file\nObjects:  {\n\tMaterial: 12, "Material::M_A", "" {\n'
                                    '\t}\n\tMaterial: 13, "Material::M_B", "" {\n\t}\n}\n')
    assert publish.fbx_material_names(str(tmp_path / "a.fbx")) == ["M_A", "M_B"]
    assert publish.fbx_material_names(str(tmp_path / "missing.fbx")) == []
