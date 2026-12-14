"""Run by test_blender.py in its own Python with the bpy module (Blender 5.3 as a module):
    python tests/blender_e2e.py <built add-on parent> <work dir>
Builds an asset's <Asset>.blend, publishes the blockout as Unreal's placeholder, links it into an environment
layout, then models the final mesh in Low and publishes again under the same name. Prints E2E OK at the end."""
import os
import sys

sys.path.insert(0, sys.argv[1])
work = sys.argv[2]
os.environ["XDG_CONFIG_HOME"] = os.environ["APPDATA"] = os.path.join(work, "config")
os.environ["GMS_SETTINGS"] = os.path.join(work, "settings.json")

import bpy  # noqa: E402
import game_art_setup as gas  # noqa: E402

gas.register()
from game_art_setup import common, jobs, scene  # noqa: E402
from game_art_setup import publish as apub  # noqa: E402
from game_art_setup.gms_core import model, project, publish  # noqa: E402

root = os.path.join(work, "Elixir")
project.create(root, "Elixir")
ad = model.create_asset(root, "Crate", "Prop", "STATIC", user="me")
src = model.asset_file(ad)

# the asset file, as GM's Screen's background job makes it
res = jobs.build_asset_scene({"asset_dir": ad, "out_file": src, "approx_height": 1.0})
assert os.path.isfile(src) and res["file"] == src, res


def add_cube(name, coll, size=2.0):
    bpy.ops.mesh.primitive_cube_add(size=size)
    ob = bpy.context.active_object
    ob.name = name
    for c in list(ob.users_collection):
        c.objects.unlink(ob)
    bpy.data.collections[coll].objects.link(ob)
    return ob


def do_publish(comment):
    out = apub.export_open_file(ad, "mesh", publish.export_dir(ad))
    assert not out["validation"]["errors"], out["validation"]
    r = publish.publish(root, ad, "mesh", comment, "me", exporter=lambda *a: out, update_ue=False, log=print)
    assert r["ok"], r
    return r


# 1. blockout only: Publish sends a placeholder under the final name
add_cube("Crate_blockout", common.COLL_BLOCKOUT)
bpy.ops.wm.save_mainfile()
assert apub.will_be_placeholder()
assert publish.status(ad, "mesh") == "none"
r = do_publish("blockout")
assert r["placeholder"], r
assert os.path.isfile(os.path.join(publish.export_dir(ad), "SM_Crate.fbx")), os.listdir(publish.export_dir(ad))
assert publish.status(ad, "mesh") == "placeholder"

# 2. a layout links the asset file (the blockout while it is a placeholder)
ed = model.create_env(root, "Harbor", user="me")
lay = model.env_file(ed)
bpy.ops.wm.read_homefile(use_empty=True)
scene.setup_env_scene(bpy.context, "Harbor")
bpy.ops.wm.save_as_mainfile(filepath=lay)
common.forget_current()
assert bpy.ops.gameart.link_asset(asset=ad) == {"FINISHED"}
libs = [os.path.normcase(os.path.normpath(bpy.path.abspath(lb.filepath))) for lb in bpy.data.libraries]
assert libs == [os.path.normcase(src)], libs
bpy.ops.wm.save_mainfile()

# 3. final mesh in Low: the same name is published again, no longer a placeholder
bpy.ops.wm.open_mainfile(filepath=src)
add_cube("Crate_low", common.COLL_LOW, size=2.1)
bpy.ops.wm.save_mainfile()
assert publish.status(ad, "mesh") == "changed"
assert not apub.will_be_placeholder()
r = do_publish("final")
assert not r["placeholder"], r
assert publish.status(ad, "mesh") == "current"
assert sorted(publish.record(ad, "mesh")["files"]) == ["Export/SM_Crate.fbx"], publish.record(ad, "mesh")

# every icon name the add-on uses exists in this Blender (a wrong one breaks the whole panel)
import re  # noqa: E402
from game_art_setup import panels  # noqa: E402
icons = {e.identifier for e in bpy.types.UILayout.bl_rna.functions["label"].parameters["icon"].enum_items}
addon_dir = os.path.dirname(gas.__file__)
used = set(panels.STATE_ICON.values())
for f in os.listdir(addon_dir):
    if f.endswith(".py"):
        used |= set(re.findall(r'icon=["\']([A-Z0-9_]+)["\']', open(os.path.join(addon_dir, f), encoding="utf-8").read()))
assert used <= icons, sorted(used - icons)
gas.unregister()
print("E2E OK")
