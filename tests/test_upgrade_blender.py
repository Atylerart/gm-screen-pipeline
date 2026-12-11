"""Upgrade project with real .blend files (needs the bpy module: pip install bpy==5.3; skipped without it).
A stand-in "blender" runs scripts/blender_setup.py with this Python, so the remap code is the shipped one."""
import os
import stat
import sys

import pytest

bpy = pytest.importorskip("bpy")

from gmscreen.core import jobs, upgrade  # noqa: E402
from test_upgrade import layout1  # noqa: E402


def test_upgrade_fixes_links_images_and_exporters(tmp_path):
    FAKE = str(tmp_path / "blender")
    with open(FAKE, "w") as f:
        f.write(f'#!/bin/sh\nexec "{sys.executable}" "$3" "$4" "$5"\n')
    os.chmod(FAKE, os.stat(FAKE).st_mode | stat.S_IEXEC)
    root = str(tmp_path / "proj")
    os.makedirs(root)
    a, e = layout1(root)
    # real blend files: the asset MDL with a mesh + image + exporter; the env Blockout links the mesh
    bpy.ops.wm.read_factory_settings(use_empty=True)
    me = bpy.data.meshes.new("m"); ob = bpy.data.objects.new("Crate", me); bpy.context.scene.collection.objects.link(ob)
    mdl = os.path.join(a, "MDL", "Crate_MDL_v002.blend")
    img = bpy.data.images.new("front", 4, 4); img.filepath_raw = os.path.join(a, "00_Ref", "front.png"); img.source = "FILE"; img.use_fake_user = True
    coll = bpy.data.collections.new("EXPORT_SM_Crate"); bpy.context.scene.collection.children.link(coll)
    coll.objects.link(ob)
    try:
        with bpy.context.temp_override(collection=coll):
            bpy.ops.collection.exporter_add(name="IO_FH_fbx")
        coll.exporters[0].export_properties.filepath = os.path.join(a, "Export", "SM_Crate.fbx")
    except Exception:
        pass
    bpy.ops.wm.save_as_mainfile(filepath=mdl, relative_remap=True)
    bpy.data.images["front"].filepath = bpy.path.relpath(bpy.data.images["front"].filepath)
    if coll.exporters:
        coll.exporters[0].export_properties.filepath = "//../Export/SM_Crate.fbx"
    bpy.ops.wm.save_mainfile()
    bpy.ops.wm.save_as_mainfile(filepath=os.path.join(e, "Unique", "Dock", "MDL", "Dock_MDL_v003.blend"))
    bpy.ops.wm.read_factory_settings(use_empty=True)
    blk = os.path.join(e, "Blockout", "Harbor_Blockout_v001.blend")
    with bpy.data.libraries.load(mdl, link=True, relative=True) as (src, dst):
        dst.objects = ["Crate"]
    for o in dst.objects: bpy.context.scene.collection.objects.link(o)
    bpy.ops.wm.save_as_mainfile(filepath=blk, relative_remap=True)

    class S(dict):
        data = {}

        def __getitem__(self, k):
            return FAKE if k == "blender_exe" else ""
    res = upgrade.apply(root, upgrade.plan(root)["moves"], log=lambda *_: None,
                        remap_blend=lambda job: jobs.remap_blend_paths(S(), job, lambda *_: None))
    
    nblk = os.path.join(e, "Blockout", "Harbor_Blockout.blend")
    bpy.ops.wm.open_mainfile(filepath=nblk)
    libs_after = [(l.filepath, os.path.isfile(bpy.path.abspath(l.filepath))) for l in bpy.data.libraries]
    assert [o.name for o in bpy.data.objects if o.library] == ["Crate"]
    nmdl = os.path.join(root, "Assets", "Prop", "Crate", "MDL", "Crate_MDL.blend")
    bpy.ops.wm.open_mainfile(filepath=nmdl)
    imgs_after = [(i.filepath, os.path.isfile(bpy.path.abspath(i.filepath))) for i in bpy.data.images if i.filepath]
    for c in bpy.data.collections:
        for ex in getattr(c, "exporters", []):
            assert ex.export_properties.filepath == "//../.local/Export/SM_Crate.fbx"
    assert res["ok"] and res["remap"]["ok"], res
    assert libs_after and libs_after[0][1]
    assert imgs_after and imgs_after[0][1]
