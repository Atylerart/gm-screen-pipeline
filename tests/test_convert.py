"""Convert (adopt an existing project) and Check structure, with a stand-in list of Unreal content."""
import os

from gms_core import convert, model, structure, ue_paths


def _touch(path, text="x"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write(text)
    return path


def _ue(path, cls, deps=None):
    folder, name = path.rsplit("/", 1)
    d = {"path": path, "name": name, "cls": cls, "folder": folder}
    if deps is not None:
        d["deps"] = deps
    return d


UE = [
    _ue("/Game/OldStuff/Barrel/Barrel_mesh", "StaticMesh"),
    _ue("/Game/OldStuff/Barrel/MI_Barrel", "MaterialInstanceConstant"),
    _ue("/Game/OldStuff/Barrel/T_Barrel_BC", "Texture2D"),
    _ue("/Game/Blueprints/BP_Explosive", "Blueprint", deps=["/Game/OldStuff/Barrel/Barrel_mesh"]),
    _ue("/Game/Blueprints/BP_MyGameMode", "Blueprint", deps=[]),
    _ue("/Game/Widgets/WBP_Menu", "WidgetBlueprint", deps=[]),
    _ue("/Game/Maps/Forest", "World"),
    _ue("/Game/Megascans/Rocks/SM_StoreRock", "StaticMesh"),
    _ue("/Game/Megascans/Rocks/T_Moss_BC", "Texture2D"),
    _ue("/Game/Props/SM_Lantern", "StaticMesh"),
    _ue("/Game/Audio/Music/Theme", "SoundWave"),
    _ue("/Game/Mats/M_Master", "Material"),
    _ue("/Game/Data/DT_Items", "DataTable"),
    _ue("/Game/Developers/me/SM_Test", "StaticMesh"),
]


def test_names():
    assert convert.asset_name("SM_big_barrel_v003_final") == "BigBarrel"
    assert convert.asset_name("Barrel_mesh") == "Barrel"
    assert convert.asset_name("forest_blockout") == "Forest"
    assert structure.key("T_Barrel_BC") == "barrel" and structure.key("SM_Barrel_Large") == "barrel_large"
    owned = structure.assign([_ue("/G/SM_Barrel_Large", "StaticMesh"), _ue("/G/SM_Barrel", "StaticMesh"),
                              _ue("/G/SM_Barrels", "StaticMesh")], ["Barrel", "Barrel_Large"])
    assert [i["name"] for i in owned["Barrel"]] == ["SM_Barrel"]
    assert [i["name"] for i in owned["Barrel_Large"]] == ["SM_Barrel_Large"]


def test_convert_plan_and_apply(proj):
    root = proj["root"]
    old = os.path.join(root, "Old Art")
    blend = _touch(os.path.join(old, "Props", "Barrel", "barrel_v003.blend"))
    spp = _touch(os.path.join(old, "Props", "Barrel", "barrel.spp"))
    tex = _touch(os.path.join(old, "Props", "Barrel", "T_Barrel_BC.png"))
    env = _touch(os.path.join(old, "Levels", "Forest_blockout.blend"))
    lonely = _touch(os.path.join(old, "random_photo.png"))
    _touch(os.path.join(root, "Unreal", "Game.uproject"), "{}")
    _touch(os.path.join(root, "Unreal", "Content", "skip.fbx"))
    doc = _touch(os.path.join(old, "notes", "plan.docx"))
    files = convert.scan_disk(root)
    assert blend in files and lonely in files and not any("Unreal" in f for f in files)
    assert all("Crate" not in f for f in files)               # registered assets are already in the pipeline

    rows = convert.build_plan(root, files, UE)
    by = {(r["kind"], r["name"]): r for r in rows}
    barrel = by[("asset", "Barrel")]
    assert barrel["category"] == "Prop" and barrel["include"]
    assert {f["src"] for f in barrel["files"]} == {blend, spp, tex}
    assert {i["name"] for i in barrel["ue"]} == {"Barrel_mesh", "MI_Barrel", "T_Barrel_BC", "BP_Explosive"}
    forest = by[("environment", "Forest")]
    assert [f["src"] for f in forest["files"]] == [env] and forest["ue"][0]["path"] == "/Game/Maps/Forest"
    assert not by[("asset", "StoreRock")]["include"]          # in a store pack: not ticked
    assert by[("asset", "Lantern")]["include"]                # only in Unreal, the project's own: ticked
    assert by[("files", "Old Art")]["include"] and {f["src"] for f in by[("files", "Old Art")]["files"]} == {lonely, doc}
    assert by[("unreal", "/Game/Audio")]["include"] and not by[("unreal", "/Game/Megascans")]["include"]
    bps = {r["name"]: r["dest"] for r in rows if r["kind"] == "blueprint"}
    assert bps == {"BP_MyGameMode": "Core", "WBP_Menu": "UI"}
    assert not any(r["name"] == "Test" for r in rows)         # Developers folders are skipped
    assert convert.validate(rows) == []

    disk = convert.apply_disk(root, rows, log=lambda *_: None)
    assert not disk["errors"]
    bdir = os.path.join(root, "Assets", "Prop", "Barrel")
    assert os.path.isfile(os.path.join(bdir, "MDL", "Barrel_MDL.blend"))
    assert os.path.isfile(os.path.join(bdir, "TEX", "Barrel.spp"))
    assert os.path.isfile(os.path.join(bdir, "TEX", "Textures", "T_Barrel_BC.png"))
    fdir = os.path.join(root, "Environments", "Forest")
    assert os.path.isfile(os.path.join(fdir, "Blockout", "Forest_Blockout.blend"))
    assert model.entity_data(bdir)["tasks"]["MDL"]["status"] == "in_progress"
    assert os.path.isfile(os.path.join(root, "Ref", "Old Art", "random_photo.png"))
    assert os.path.isfile(os.path.join(root, "Documents", "Old Art", "notes", "plan.docx"))
    assert not os.path.exists(old)                            # the old structure is gone
    job = convert.remap_job(root, disk["moves"])
    assert [os.path.join(bdir, "MDL", "Barrel_MDL.blend"), blend] in job["files"]

    ue = convert.ue_payload(root, rows)
    moves = {m[0]: (m[1], m[2]) for m in ue["moves"]}
    assert moves["/Game/OldStuff/Barrel/Barrel_mesh"] == ("/Game/Elixir/Assets/Prop/Barrel", "SM_Barrel")
    assert moves["/Game/Blueprints/BP_Explosive"] == ("/Game/Elixir/Assets/Prop/Barrel", "")
    assert moves["/Game/Maps/Forest"] == ("/Game/Elixir/Environments/Forest", "Forest")
    assert moves["/Game/Blueprints/BP_MyGameMode"] == ("/Game/Elixir/Core", "")
    assert "/Game/Megascans/Rocks/SM_StoreRock" not in moves
    assert moves["/Game/Audio/Music/Theme"] == ("/Game/Elixir/Audio/Music", "")
    assert moves["/Game/Mats/M_Master"] == ("/Game/Elixir/Materials", "")
    assert moves["/Game/Data/DT_Items"] == ("/Game/Elixir/Core", "")
    assert "/Game/Elixir/Core" in ue["keep"]
    assert ue["tags"]["/Game/Elixir/Assets/Prop/Barrel/SM_Barrel"]["gms.asset"] == "Assets/Prop/Barrel"
    report = convert.write_report(root, rows, disk, {"moved": [], "errors": []})
    assert os.path.isfile(report)


def test_check_structure(proj):
    root = proj["root"]
    crate_ue = ue_paths.ue_dir_for(root, proj["crate"])
    items = [
        _ue("/Game/Props/SM_Crate", "StaticMesh"),                 # misplaced
        _ue(crate_ue + "/MI_Crate", "MaterialInstanceConstant"),   # fine
        _ue("/Game/Maps/Harbor", "World"),                         # level in the wrong place
        _ue("/Game/Elixir/Assets/Prop/Ghost/SM_Ghost", "StaticMesh"),   # no folder on disk
        _ue("/Game/Old/SM_Moved", "ObjectRedirector"),
    ]
    issues = {i["code"]: i for i in structure.check(root, items, disk_files=["x.blend"])}
    assert issues["misplaced"]["moves"] == [["/Game/Props/SM_Crate", crate_ue, ""]]
    assert issues["level"]["moves"] == [["/Game/Maps/Harbor", "/Game/Elixir/Environments/Harbor", "Harbor"]]
    assert issues["orphan"]["action"] == "convert"
    assert issues["redirectors"]["fixup"] == ["/Game/Old"]
    assert issues["unregistered"]["action"] == "convert"
    pay = structure.fix_payload(issues.values())
    assert len(pay["moves"]) == 2 and pay["fix_folders"] == ["/Game/Old"]
    # all in place: nothing to report
    ok = [_ue(crate_ue + "/SM_Crate", "StaticMesh"), _ue("/Game/Elixir/Environments/Harbor/Harbor", "World")]
    assert structure.check(root, ok) == []


def test_existing_folders_are_reused(tmp_path):
    from gms_core import layout, project
    root = tmp_path / "Work"
    for d in ("Docs", "Concept", "Art"):
        (root / d).mkdir(parents=True)
    project.create(str(root), "Work")
    lay = layout.load(str(root))
    assert lay["documents"] == "Docs" and lay["project_ref"] == "Concept" and lay["story"] == "Story"
    assert not (root / "Documents").exists() and not (root / "Ref").exists()
