"""Run by test_blender.py in its own Python with the bpy module (Blender 5.3 as a module):
    python tests/blender_e2e.py <built add-on parent> <work dir>
Builds an asset's MDL file, publishes it, links it into an environment layout and checks Live update UE swaps the
link to the work file and back, and that a saved layout always points at the publish. Prints E2E OK at the end."""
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
from game_art_setup.gms_core import live, model, project, publish  # noqa: E402

root = os.path.join(work, "Elixir")
project.create(root, "Elixir")
ad = model.create_asset(root, "Crate", "Prop", "STATIC", user="me")

# first MDL file, as GM's Screen's background job makes it
mdl = model.task_file(ad, "MDL")
res = jobs.build_asset_scene({"asset_dir": ad, "out_file": mdl, "approx_height": 1.0})
assert os.path.isfile(mdl) and res["file"] == mdl, res
bpy.ops.mesh.primitive_cube_add()
ob = bpy.context.active_object
ob.name = "Crate_low"
for c in list(ob.users_collection):
    c.objects.unlink(ob)
bpy.data.collections["Low"].objects.link(ob)
bpy.ops.wm.save_mainfile()

# publish from the open file (what the Publish button does)
st = publish.staging_dir(ad, "MDL")
out = apub.export_open_file(ad, "MDL", st)
assert out["validation"]["ok"] if "ok" in out["validation"] else not out["validation"]["errors"], out["validation"]
r = publish.publish_task(root, ad, "MDL", "first", "me", exporter=lambda *a: out, update_ue=True, log=print)
assert r["ok"], r
names = sorted(os.listdir(publish.task_dir(ad, "MDL")))
assert "SM_Crate.fbx" in names and "Crate_MDL.blend" in names, names
pub_blend = publish.published_file(ad, "MDL", "blend")

# environment layout links the publish
ed = model.create_env(root, "Harbor", user="me")
bpy.ops.wm.read_homefile(use_empty=True)
scene.setup_env_scene(bpy.context, "Harbor", "LAYOUT")
lay = model.env_task_file(ed, "LAYOUT")
os.makedirs(os.path.dirname(lay), exist_ok=True)
bpy.ops.wm.save_as_mainfile(filepath=lay)
common.forget_current()
assert bpy.ops.gameart.link_asset(asset=ad) == {"FINISHED"}


def libs():
    return [os.path.normcase(os.path.normpath(bpy.path.abspath(lb.filepath))) for lb in bpy.data.libraries]


assert libs() == [os.path.normcase(pub_blend)], libs()
project.set_user_setting(live.SETTING, True)
apub.swap_links(True)
assert libs() == [os.path.normcase(mdl)], libs()
bpy.ops.wm.save_mainfile()                     # saved file keeps the publish path
project.set_user_setting(live.SETTING, False)
bpy.ops.wm.open_mainfile(filepath=lay)
assert libs() == [os.path.normcase(pub_blend)], libs()
project.set_user_setting(live.SETTING, True)
bpy.ops.wm.open_mainfile(filepath=lay)         # Live on: load swaps to the work file
assert libs() == [os.path.normcase(mdl)], libs()
apub.swap_links(False)
assert libs() == [os.path.normcase(pub_blend)], libs()
gas.unregister()
print("E2E OK")
