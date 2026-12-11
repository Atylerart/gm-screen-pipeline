"""New Asset through the real add-on: GM's Screen's background job (scripts/blender_setup.py) builds the MDL file
with the shipped Game Art Setup add-on, in a project with a renamed Ref folder (needs bpy; skipped without it)."""
import os
import stat
import sys

import pytest

pytest.importorskip("bpy")

from gmscreen.core import jobs  # noqa: E402
from gmscreen.core import pipeline_core as pc  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class _Ent:
    def __init__(self, d, name):
        self.dir, self.name = d, name


def test_new_asset_builds_mdl_with_refs(tmp_path):
    fake = str(tmp_path / "blender")
    with open(fake, "w") as f:
        f.write(f'#!/bin/sh\nexec "{sys.executable}" "$3" "$4" "$5"\n')     # -b --python <script> -- <job>
    os.chmod(fake, os.stat(fake).st_mode | stat.S_IEXEC)
    root = str(tmp_path / "proj")
    os.makedirs(root)
    pc.create_blender_project(root, "Proj")
    pc.save_layout(root, dict(pc.DEFAULT_LAYOUT, ref="References"), {})
    pc.use_layout(root)
    asset = pc.create_asset_folders(root, "Crate", "Prop", "static")
    assert os.path.isdir(os.path.join(asset, "References"))
    import bpy
    img = bpy.data.images.new("front", 8, 8)
    img.filepath_raw = os.path.join(asset, "References", "Crate_front.png")
    img.file_format = "PNG"
    img.save()
    logs = []
    try:
        res = jobs.build_asset_scene({"blender_exe": fake}, _Ent(asset, "Crate"), "static", log=logs.append,
                                     addon_path=os.path.join(ROOT, "blender"))
    finally:
        pc.apply_layout(pc.DEFAULT_LAYOUT)
    assert res.get("ok"), (res, "\n".join(logs[-30:]))
    assert os.path.isfile(os.path.join(asset, "MDL", "Crate_MDL.blend"))
    assert res.get("refs_ortho", 0) >= 1, res
