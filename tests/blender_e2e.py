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

# 4. character: the model publishes a static SM_ placeholder; the rig lives in its own file and publishes SK_
hero = model.create_asset(root, "Hero", "Character", "SKELETAL", user="me")
hero_mdl = model.asset_file(hero)
bpy.ops.wm.read_homefile()                        # GM's Screen makes it in a fresh Blender
jobs.build_asset_scene({"asset_dir": hero, "out_file": hero_mdl, "approx_height": 1.8})
assert "Rig" not in bpy.data.collections, "the model file must not hold a rig"
add_cube("Hero_body", common.COLL_LOW)
bpy.ops.wm.save_mainfile()
assert apub.will_be_placeholder()
out = apub.export_open_file(hero, "mesh", publish.export_dir(hero))
assert not out["validation"]["errors"] and out["placeholder"], out
assert [os.path.basename(f) for f in out["files"]] == ["SM_Hero.fbx"], out["files"]
publish.publish(root, hero, "mesh", "", "me", exporter=lambda *a: out, update_ue=False, log=print)
assert publish.status(hero, "mesh") == "placeholder"

assert bpy.ops.gameart.task_file(task="RIG") == {"FINISHED"}
rig = model.rig_file(hero)
assert os.path.isfile(rig) and os.path.normcase(bpy.data.filepath) == os.path.normcase(rig), bpy.data.filepath
assert "Hero_body" in bpy.data.objects and "Rig" in bpy.data.collections
assert [o.name for o in bpy.data.objects if o.type == "MESH"] == ["Hero_body"], list(bpy.data.objects)
assert publish.status(hero, "mesh") == "changed"            # the rig file is now the source
body = bpy.data.objects["Hero_body"]
arm_data = bpy.data.armatures.new("Hero_Skeleton")
arm = bpy.data.objects.new("Hero_Armature", arm_data)
bpy.data.collections["Rig"].objects.link(arm)
bpy.context.view_layer.objects.active = arm
bpy.ops.object.mode_set(mode="EDIT")
b = arm_data.edit_bones.new("root")
b.head, b.tail = (0, 0, 0), (0, 0, 1)
bpy.ops.object.mode_set(mode="OBJECT")
body.parent = arm
vg = body.vertex_groups.new(name="root")
vg.add([v.index for v in body.data.vertices], 1.0, "REPLACE")
body.modifiers.new("Armature", "ARMATURE").object = arm
bpy.ops.wm.save_mainfile()
out = apub.export_open_file(hero, "mesh", publish.export_dir(hero))
assert not out["validation"]["errors"] and not out["placeholder"], out
assert [os.path.basename(f) for f in out["files"]] == ["SK_Hero.fbx"], out["files"]
publish.publish(root, hero, "mesh", "", "me", exporter=lambda *a: out, update_ue=False, log=print)
assert publish.status(hero, "mesh") == "current"
assert not os.path.exists(os.path.join(publish.export_dir(hero), "SM_Hero.fbx"))

# the model changes: Update Mesh from Model brings it in with the weights, armature and parent
bpy.ops.wm.open_mainfile(filepath=hero_mdl)
o = bpy.data.objects["Hero_body"]
o.scale = (1.0, 1.0, 1.2)
bpy.ops.object.select_all(action="DESELECT")
o.select_set(True)
bpy.context.view_layer.objects.active = o
bpy.ops.object.transform_apply(scale=True)
bpy.ops.wm.save_mainfile()
model_out = apub.export_open_file(hero, "mesh", publish.export_dir(hero))
assert model_out["validation"]["errors"], "publishing from the model must point to the rig file once it exists"
bpy.ops.wm.open_mainfile(filepath=rig)
assert bpy.ops.gameart.update_rig_mesh() == {"FINISHED"}
body = bpy.data.objects["Hero_body"]
assert body.parent and body.parent.name == "Hero_Armature" and "root" in body.vertex_groups
assert any(m.type == "ARMATURE" for m in body.modifiers)
assert len([o for o in bpy.data.objects if o.name.startswith("Hero_body")]) == 1
assert abs(max(v.co.z for v in body.data.vertices) - 1.2) < 1e-3

# 5. environment steps: each has its own file and sublevel; a later step links the earlier ones in as guides
import json  # noqa: E402
import subprocess  # noqa: E402

from game_art_setup import breakdown, levelsync_scene  # noqa: E402
bpy.ops.wm.open_mainfile(filepath=lay)
common.forget_current()
local_colls = lambda: sorted(c.name for c in bpy.data.collections if c.library is None and c.override_library is None)  # noqa: E731
assert local_colls() == ["Blockout", "Ref"], local_colls()                 # one collection per step file
assert "Crate" in [o.name for o in bpy.data.collections["Blockout"].objects]   # Link Asset places into it
blk = add_cube("Harbor_ground", "Blockout", size=10)

# Make Asset from Selection: a blockout piece becomes an asset of this environment, linked back in its place
crane = add_cube("Crane", "Blockout", size=2)
crane.location = (3.0, 3.0, 1.0)
bpy.context.view_layer.update()
for ob in bpy.context.view_layer.objects:
    ob.select_set(ob is crane)


def build_in_subprocess(cmd):
    """The background Blender job, run by a separate bpy process (as the add-on's own Blender would)."""
    code = ("import sys, json; sys.path.insert(0, sys.argv[1]); import bpy; from game_art_setup import jobs; "
            "print('GMS_RESULT ' + json.dumps(jobs.build_asset_scene(json.loads(sys.argv[2]))))")
    out = subprocess.run([sys.executable, "-c", code, sys.argv[1], json.dumps(cmd)], capture_output=True, text=True)
    assert out.returncode == 0 and "GMS_RESULT" in out.stdout, out.stdout[-1500:] + out.stderr[-1500:]
    res = json.loads(out.stdout.split("GMS_RESULT ", 1)[1].splitlines()[0])
    assert res["blockout_pieces"] == 1, res
    return res


breakdown.build_asset_file = build_in_subprocess
assert bpy.ops.gameart.make_asset(asset_name="Crane", category="Prop") == {"FINISHED"}
crane_dir = model.asset_dir_for(root, "Crane", "Prop", env="Harbor")
assert os.path.isfile(model.asset_file(crane_dir)), crane_dir
assert model.entity_data(crane_dir)["environment"] == "Harbor"
inst = bpy.data.objects["Crane"]
assert inst.instance_type == "COLLECTION" and inst.instance_collection.library is not None
assert inst.instance_collection.name == "Blockout"                       # placeholder until it's modelled
assert (inst.location - __import__("mathutils").Vector((3, 3, 0))).length < 1e-4, inst.location   # bottom centre
piece = inst.instance_collection.objects[0]
assert abs(piece.matrix_world.translation.z - 1.0) < 1e-4 and piece.matrix_world.translation.xy.length < 1e-4
assert inst.name in bpy.data.collections["Blockout"].objects
bpy.ops.wm.save_mainfile()
assert common.current_task() == "BLOCKOUT"

assert bpy.ops.gameart.step(direction=1) == {"FINISHED"}             # Next step: a new Layout file
layout_file = model.env_file(ed, "LAYOUT")
assert os.path.normcase(bpy.data.filepath) == os.path.normcase(layout_file), bpy.data.filepath
assert layout_file.endswith("Harbor_Layout.blend")
common.forget_current()
assert common.current_task() == "LAYOUT"


def check_layout_guides():
    assert local_colls() == ["GUIDE_Blockout", "Layout", "Ref"], local_colls()   # no Blockout of its own
    guide = bpy.data.collections["GUIDE_Blockout"]
    assert guide.hide_select
    wire = [o for o in guide.all_objects if o.name == "Harbor_ground"]
    assert wire and all(o.display_type == "WIRE" for o in wire), [(o.name, o.display_type) for o in wire]
    assert all(o.library is not None or o.override_library is not None for o in guide.all_objects)
    synced = [o.name for o in levelsync_scene.level_objects(bpy.context.scene)[0]]
    assert "Harbor_ground" not in synced and "Crane" not in synced, synced


check_layout_guides()
bpy.ops.wm.save_mainfile()
assert bpy.ops.gameart.step(direction=-1) == {"FINISHED"}            # Previous step: back to Blockout
assert os.path.normcase(bpy.data.filepath) == os.path.normcase(lay)
assert bpy.ops.gameart.step(direction=1) == {"FINISHED"}             # and forward again: the guide is still wire
common.forget_current()
check_layout_guides()
assert model.next_step(ed, "BLOCKOUT", -1) == "" and model.next_step(ed, "POLISH", 1) == ""

# every icon name the add-on uses exists in this Blender (a wrong one breaks the whole panel)
import re  # noqa: E402
from game_art_setup import panels  # noqa: E402
icons = {e.identifier for e in bpy.types.UILayout.bl_rna.functions["label"].parameters["icon"].enum_items}
addon_dir = os.path.dirname(gas.__file__)
used = set(panels.STATE_ICON.values()) | set(panels.GO_ICON.values())
for f in os.listdir(addon_dir):
    if f.endswith(".py"):
        used |= set(re.findall(r'icon=["\']([A-Z0-9_]+)["\']', open(os.path.join(addon_dir, f), encoding="utf-8").read()))
assert used <= icons, sorted(used - icons)
gas.unregister()
print("E2E OK")
