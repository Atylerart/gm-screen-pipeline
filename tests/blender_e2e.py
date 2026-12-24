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
from game_art_setup import common, jobs, linking, scene  # noqa: E402
from game_art_setup import publish as apub  # noqa: E402
from game_art_setup.gms_core import model, project, publish  # noqa: E402

root = os.path.join(work, "Elixir")
project.create(root, "Elixir")
ad = model.create_asset(root, "Crate", "Prop", "STATIC", user="me")
src = model.asset_file(ad)

# the asset file, as GM's Screen's background job makes it
res = jobs.build_asset_scene({"asset_dir": ad, "out_file": src, "approx_height": 1.0})
assert os.path.isfile(src) and res["file"] == src, res


crate_entry = bpy.data.collections["SM_Crate"]                    # in the project's asset library from the start
assert crate_entry.asset_data is not None and [c.name for c in crate_entry.children] == ["Blockout"]
assert "Props" in open(os.path.join(root, "blender_assets.cats.txt"), encoding="utf-8").read()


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
# Publish swaps the library entry to the finished mesh; the layout's placed copy follows
from game_art_setup import library  # noqa: E402
entry, ph = library.update_entry(root, ad, preview=True)
assert entry.name == "SM_Crate" and not ph and [c.name for c in entry.children] == ["EXPORT_SM_Crate"]
assert entry.preview is not None
bpy.ops.wm.save_mainfile()
bpy.ops.wm.open_mainfile(filepath=lay)
inst = next(o for o in bpy.data.objects if o.instance_type == "COLLECTION")
assert inst.instance_collection.name == "SM_Crate", inst.instance_collection
assert [c.name for c in inst.instance_collection.children] == ["EXPORT_SM_Crate"]
assert library.has_entry(ad)                                                 # on disk, in the model file
assert not any(s.name.startswith("__gms") for s in bpy.data.scenes)
bpy.ops.wm.open_mainfile(filepath=src)

# 3b. trim sheet, UV checker and the Texturing file
from game_art_setup import texturing  # noqa: E402


def png(path, size=16, value=0.5):
    img = bpy.data.images.new(os.path.basename(path), size, size)
    img.pixels.foreach_set([value] * (size * size * 4))
    img.filepath_raw = path
    img.file_format = "PNG"
    img.save()
    return img


def wire_bc(mat, img):
    bsdf = next(n for n in mat.node_tree.nodes if n.bl_idname == "ShaderNodeBsdfPrincipled")
    tn = mat.node_tree.nodes.new("ShaderNodeTexImage")
    tn.image = img
    mat.node_tree.links.new(tn.outputs["Color"], bsdf.inputs["Base Color"])


wood = model.create_asset(root, "Wood", "Material", "STATIC", user="me")          # a trim sheet
bpy.ops.wm.read_homefile(use_empty=True)
texturing.make_tex_scene(wood)
bpy.ops.wm.save_as_mainfile(filepath=model.tex_file(wood))
wmat = next(m for m in bpy.data.materials if m.name == "M_Wood" and m.library is None)
wmat.use_nodes = True
wire_bc(wmat, png(os.path.join(wood, "wood_bc.png")))
bpy.ops.wm.save_mainfile()
assert [d for d, _n in texturing.trim_sheets(root)] == [wood]

bpy.ops.wm.open_mainfile(filepath=src)                                       # the model
common.forget_current()
low = bpy.data.objects["SM_Crate"]                                    # saving named the only Low mesh
assert [s.material.name for s in low.material_slots] == ["M_Crate"]    # saving gave it the asset's material
for ob in bpy.context.view_layer.objects:
    ob.select_set(ob is low)
assert bpy.ops.gameart.load_trim(trim=wood) == {"FINISHED"}
assert [s.material.name for s in low.material_slots] == ["M_Crate", "M_Wood"]
assert texturing.trim_dir_of(low.material_slots[1].material) == wood                 # linked, not copied
assert bpy.ops.gameart.uv_checker() == {"FINISHED"}
assert all(s.material.name == texturing.CHECKER for s in low.material_slots)
assert "1 m blocks" in bpy.data.materials[texturing.CHECKER]["gms_checker_scale"]
bpy.ops.wm.save_mainfile()
out = apub.export_open_file(ad, "mesh", os.path.join(work, "check_export"))      # the checker is never published
from game_art_setup.gms_core import ue_paths  # noqa: E402
assert out["trims"] == {"M_Wood": ue_paths.asset_ue_dir(root, wood) + "/MI_Wood"}, out["trims"]
assert out["trims"]["M_Wood"].endswith("/Materials/Wood/MI_Wood")
assert all(s.material.name == texturing.CHECKER for s in low.material_slots)        # and it comes back after
assert bpy.ops.gameart.uv_checker() == {"FINISHED"}                                 # off: the materials are back
assert [s.material.name for s in low.material_slots] == ["M_Crate", "M_Wood"]
assert texturing.trim_dir_of(low.material_slots[1].material) == wood
bpy.ops.wm.save_mainfile()

assert bpy.ops.gameart.task_file(task="CONCEPT") == {"FINISHED"}                   # new Crate_Concept.blend
assert os.path.normcase(bpy.data.filepath) == os.path.normcase(model.concept_file(ad)), bpy.data.filepath
assert "Concept" in bpy.data.collections and common.COLL_REF in bpy.data.collections
assert model.entity_data(ad)["tasks"]["CONCEPT"]["status"] == "wip"
assert model.file_tasks(bpy.data.filepath) == (ad, ["CONCEPT"])
bpy.ops.wm.open_mainfile(filepath=model.asset_file(ad))
common.forget_current()

assert bpy.ops.gameart.task_file(task="TEX") == {"FINISHED"}                       # new Crate_Tex.blend
assert os.path.normcase(bpy.data.filepath) == os.path.normcase(model.tex_file(ad)), bpy.data.filepath
common.forget_current()
assert common.current_task() == "TEX"
tob = [o for o in texturing.tex_objects(bpy.context.scene) if o.name == "SM_Crate"]
assert tob and tob[0].override_library is not None, texturing.tex_objects(bpy.context.scene)
slots = tob[0].material_slots
assert [s.link for s in slots] == ["OBJECT", "DATA"]          # the trim slot keeps the model's link
assert slots[0].material.library is None and slots[0].material.name == "M_Crate"     # this file's own material
assert texturing.trim_dir_of(slots[1].material) == wood                              # the trim stays linked
assert model.entity_data(ad)["tex_slots"]["SM_Crate"][1]["material"] == "M_Wood"
wire_bc(slots[0].material, png(os.path.join(work, "crate_paint.png"), value=0.25))   # an image made in Blender
bpy.ops.wm.save_mainfile()
assert not slots[0].material.use_fake_user                                          # used, so no fake user
bpy.ops.wm.open_mainfile(filepath=model.tex_file(ad))                               # still assigned after reopening
common.forget_current()
tob = [o for o in texturing.tex_objects(bpy.context.scene) if o.name == "SM_Crate"]
slots = tob[0].material_slots
assert slots[0].material.name == "M_Crate" and slots[0].material.library is None and \
    not slots[0].material.use_fake_user and slots[0].material.users == 1, slots[0].material.users
assert slots[1].material is not None and texturing.trim_dir_of(slots[1].material) == wood, \
    (slots[1].material, [(m.name, m.library) for m in bpy.data.materials])
assert apub.current_parts() == (ad, ["mesh", "textures"])
tex_out = os.path.join(work, "tex_export")
t = apub.export_open_file(ad, "textures", tex_out)
assert not t["validation"]["errors"], t["validation"]
assert sorted(os.path.basename(f) for f in t["files"]) == ["T_Crate_BC.png", "T_Crate_N.png", "T_Crate_ORM.png"], \
    t["files"]
m = apub.export_open_file(ad, "mesh", tex_out)
assert not m["validation"]["errors"] and os.path.isfile(m["files"][0]), m
assert list(m["trims"]) == ["M_Wood"] and m["inputs"] == [model.asset_file(ad)], m
r = publish.publish(root, ad, "mesh", "with materials", "me", exporter=lambda *a: m, update_ue=False, log=print)
assert r["ok"] and publish.status(ad, "mesh") == "current", r
assert publish.record(ad, "mesh")["source"] == "Crate_Tex.blend"

# The finished, textured mesh: the library entry moves to the Texturing file (with its materials); a layout that
# linked the model file's entry switches over; the model file loses its entry (no duplicate in the Asset Browser)
assert os.path.normcase(publish.library_file(ad)) == os.path.normcase(model.tex_file(ad))
fresh = publish.fresh_parts(ad)
entry, ph = library.update_entry(root, ad, preview=True)
assert entry is not None and not ph and [c.name for c in entry.children] == ["EXPORT_SM_Crate"]
assert entry.children[0].override_library is not None and entry.asset_data is not None
bpy.ops.wm.save_mainfile()
publish.refresh_fingerprints(ad, fresh)                     # saved by the pipeline itself: still "current"
assert publish.status(ad, "mesh") == "current"
assert library.entry_in(model.tex_file(ad), ad) and library.entry_in(model.asset_file(ad), ad)
assert library.needs_update(ad)
bpy.ops.wm.read_homefile(use_empty=True)
with bpy.data.libraries.load(model.asset_file(ad), link=True) as (_f, _t):
    _t.collections = ["SM_Crate"]
placed = bpy.data.objects.new("placed", None)
placed.instance_type, placed.instance_collection = "COLLECTION", _t.collections[0]
bpy.context.scene.collection.objects.link(placed)
assert linking.refresh_entries() == 1
assert os.path.normcase(bpy.path.abspath(placed.instance_collection.library.filepath)) == \
    os.path.normcase(model.tex_file(ad))
mats = [s.material.name for o in placed.instance_collection.all_objects if o.type == "MESH" for s in o.material_slots]
assert "M_Crate" in mats, mats
fresh = publish.fresh_parts(ad)
bpy.ops.wm.open_mainfile(filepath=model.asset_file(ad))
assert library.update_entry(root, ad) == (None, False)
assert bpy.data.collections["SM_Crate"].asset_data is None
bpy.ops.wm.save_mainfile()
publish.refresh_fingerprints(ad, fresh)
assert not library.needs_update(ad) and publish.status(ad, "mesh") == "current"
bpy.ops.wm.open_mainfile(filepath=model.tex_file(ad))
tob = [o for o in texturing.tex_objects(bpy.context.scene) if o.name == "SM_Crate"]
os.utime(model.asset_file(ad), None)                                    # the model is saved again (same bytes)
assert publish.status(ad, "mesh") == "current"
with open(model.asset_file(ad), "ab") as f:                             # ... and now really changed
    f.write(b"\0")
assert publish.status(ad, "mesh") == "changed"

# Painter's "DefaultMaterial" set (a mesh that had no material) goes into the asset's material on its slot
for mp in ("BC", "N", "ORM"):
    png(os.path.join(model.tex_export_dir(ad), f"T_DefaultMaterial_{mp}.png"))
assert scene.build_materials_for_asset(ad) == ["M_Crate"]
crate_mat = next(m for m in bpy.data.materials if m.name == "M_Crate" and m.library is None)
assert any(n.bl_idname == "ShaderNodeTexImage" and n.image and "DefaultMaterial_BC" in n.image.filepath
           for n in crate_mat.node_tree.nodes)
assert not [m for m in bpy.data.materials if m.name == "DefaultMaterial"]
for mp in ("BC", "N", "ORM"):                 # Painter now exports the real set; the old DefaultMaterial files remain
    png(os.path.join(model.tex_export_dir(ad), f"T_Crate_{mp}.png"))
scene.build_materials_for_asset(ad)
assert any(n.bl_idname == "ShaderNodeTexImage" and n.image and "T_Crate_BC" in n.image.filepath
           for n in crate_mat.node_tree.nodes), "a leftover set must not replace the asset's own"
assert tob[0].material_slots[0].material == crate_mat

# 3c. a tree: bark and leaves are separate materials (one texture set each); only the leaves bake Opacity
def raw_png(path, alpha):
    import struct
    import zlib

    def chunk(kind, data):
        c = kind + data
        return struct.pack(">I", len(data)) + c + struct.pack(">I", zlib.crc32(c) & 0xFFFFFFFF)
    px = bytes([90, 120, 60] + ([128] if alpha else []))
    raw = zlib.compress((b"\0" + px * 4) * 4)
    with open(path, "wb") as f:
        f.write(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 4, 4, 8, 6 if alpha else 2, 0, 0, 0))
                + chunk(b"IDAT", raw) + chunk(b"IEND", b""))


palm = model.create_asset(root, "TestPalm", "Prop", "STATIC", user="me")
bpy.ops.wm.read_homefile(use_empty=True)
jobs.build_asset_scene({"asset_dir": palm, "out_file": model.asset_file(palm), "approx_height": 4.0})
from game_art_setup import thumbs  # noqa: E402
pic = model.task_thumb(palm, "MDL")
os.makedirs(os.path.dirname(pic), exist_ok=True)
open(pic, "wb").write(b"an old picture")
assert thumbs.render_open_file(pic, task="MDL") is False and not os.path.exists(pic)   # only the scale reference
trunk = add_cube("TestPalm_Trunk_low", common.COLL_LOW)
frond = add_cube("TestPalm_Frond_low", common.COLL_LOW, size=1.0)
trunk.data.materials.append(scene.ensure_material("M_TestPalm_Bark"))
frond.data.materials.append(scene.ensure_material("M_TestPalm_Leaves"))
bpy.ops.wm.save_mainfile()
os.remove(pic) if os.path.exists(pic) else None
pub = jobs.publish_export({"entity_dir": palm, "part": "mesh", "out_dir": os.path.join(work, "palm_export")})
assert pub["picture"] and os.path.getsize(pic) > 2048, (pub, os.path.exists(pic))   # Publish makes the picture
bpy.ops.wm.open_mainfile(filepath=model.asset_file(palm))        # the render changed the scene (never saved)
assert not [o for o in bpy.data.objects if o.name.startswith("__gms_thumb")]
assert bpy.ops.gameart.task_file(task="TEX") == {"FINISHED"}
common.forget_current()
from game_art_setup import painter  # noqa: E402
from game_art_setup.gms_core import apps, unreal  # noqa: E402
tex_mats = painter.low_materials(bpy.context.scene)
assert sorted(m.name for m in tex_mats) == ["M_TestPalm_Bark", "M_TestPalm_Leaves"], tex_mats
assert all(m.library is None for m in tex_mats)                        # this file's own: the box can be ticked
assert "bake_opacity" not in model.entity_data(palm)
next(m for m in tex_mats if m.name == "M_TestPalm_Leaves").gms_bake_opacity_ui = True
bpy.ops.wm.save_mainfile()
assert model.entity_data(palm)["bake_opacity"] == ["TestPalm_Leaves"], model.entity_data(palm)
assert model.read_json(apps.write_painter_job(root, palm, "bake"))["bake_opacity"] == ["TestPalm_Leaves"]
exp = model.tex_export_dir(palm)
os.makedirs(exp, exist_ok=True)
for st, alpha in (("TestPalm_Bark", False), ("TestPalm_Leaves", True)):    # Painter: opacity in the BC alpha
    raw_png(os.path.join(exp, f"T_{st}_BC.png"), alpha)
    for mp in ("N", "ORM"):
        raw_png(os.path.join(exp, f"T_{st}_{mp}.png"), False)
assert sorted(scene.build_materials_for_asset(palm)) == ["M_TestPalm_Bark", "M_TestPalm_Leaves"]


def clipped(name):
    mat = next(m for m in bpy.data.materials if m.name == name and m.library is None)
    bsdf = next(n for n in mat.node_tree.nodes if n.bl_idname == "ShaderNodeBsdfPrincipled")
    return any(lk.from_node.bl_idname == "ShaderNodeMath" for lk in bsdf.inputs["Alpha"].links)


assert clipped("M_TestPalm_Leaves") and not clipped("M_TestPalm_Bark")
ip = unreal.import_params(root, palm, textures=model.texture_sets(palm))
assert ip["masked"] == ["TestPalm_Leaves"] and sorted(ip["textures"]) == ["TestPalm_Bark", "TestPalm_Leaves"], ip

# 3d. the static tree changes to skeletal: asset.json, the model's EXPORT_SK_ collection and SK_ names, the
# Texturing file links the renamed model again with its materials kept, and the library keeps one entry
from game_art_setup.gms_core import skeletal  # noqa: E402
bpy.ops.wm.save_mainfile()
before = texturing.model_slot_materials(palm)
assert sorted(before) == ["SM_TestPalm_Frond", "SM_TestPalm_Trunk"], before
bpy.ops.wm.read_homefile(use_empty=True)
info = skeletal.change(palm, "me")
assert (info["engine_before"], info["engine_name"], info["tasks_added"]) == ("SM_TestPalm", "SK_TestPalm",
                                                                             ["RIG", "ANIM"]), info
assert model.is_skeletal(model.entity_data(palm)) and skeletal.problem(palm)
out = jobs.to_skeletal({"root": root, "asset_dir": palm})
assert sorted(map(os.path.normcase, out["files"])) == sorted(map(os.path.normcase, skeletal.blender_files(palm))), out
bpy.ops.wm.open_mainfile(filepath=model.asset_file(palm))
assert "EXPORT_SK_TestPalm" in bpy.data.collections and "EXPORT_SM_TestPalm" not in bpy.data.collections
assert sorted(o.name for o in bpy.data.collections[common.COLL_LOW].objects) == ["SK_TestPalm_Frond",
                                                                                  "SK_TestPalm_Trunk"]
assert bpy.data.collections["SK_TestPalm"].asset_data is not None and "SM_TestPalm" not in bpy.data.collections
bpy.ops.wm.open_mainfile(filepath=model.tex_file(palm))
after = texturing.model_slot_materials(palm)
assert after == {"SK_" + k[3:]: v for k, v in before.items()}, (before, after)
assert jobs.to_skeletal({"root": root, "asset_dir": palm})["files"] == []          # done: nothing left to change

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
assert "SK_Hero" in bpy.data.objects and "Rig" in bpy.data.collections
assert [o.name for o in bpy.data.objects if o.type == "MESH"] == ["SK_Hero"], list(bpy.data.objects)
assert publish.status(hero, "mesh") == "changed"            # the rig file is now the source
body = bpy.data.objects["SK_Hero"]                                  # named by the model file's save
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
assert arm.name == "root"                                           # saving the rig file named the armature
out = apub.export_open_file(hero, "mesh", publish.export_dir(hero))
assert not out["validation"]["errors"] and not out["placeholder"], out
assert [os.path.basename(f) for f in out["files"]] == ["SK_Hero.fbx"], out["files"]
publish.publish(root, hero, "mesh", "", "me", exporter=lambda *a: out, update_ue=False, log=print)
assert publish.status(hero, "mesh") == "current"
assert not os.path.exists(os.path.join(publish.export_dir(hero), "SM_Hero.fbx"))

# the model changes: Update Mesh from Model brings it in with the weights, armature and parent
bpy.ops.wm.open_mainfile(filepath=hero_mdl)
o = bpy.data.objects["SK_Hero"]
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
body = bpy.data.objects["SK_Hero"]                                  # named by the model file's save
assert body.parent and body.parent.name == "root" and "root" in body.vertex_groups
assert any(m.type == "ARMATURE" for m in body.modifiers)
assert len([o for o in bpy.data.objects if o.name.startswith("SK_Hero")]) == 1
assert abs(max(v.co.z for v in body.data.vertices) - 1.2) < 1e-3

# 5. environment steps: each has its own file and sublevel; a later step links the earlier ones in as guides
import json  # noqa: E402
import subprocess  # noqa: E402

from game_art_setup import breakdown, levelsync_scene  # noqa: E402
bpy.ops.wm.open_mainfile(filepath=lay)
common.forget_current()
local_colls = lambda: sorted(c.name for c in bpy.data.collections if c.library is None and c.override_library is None)  # noqa: E731
assert local_colls() == ["Blockout", "Ref"], local_colls()                 # one collection per step file
assert "SM_Crate" in [o.name for o in bpy.data.collections["Blockout"].objects]   # Link Asset places into it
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
inst = bpy.data.objects["SM_Crane"]                                      # named like its library entry
assert inst.instance_type == "COLLECTION" and inst.instance_collection.library is not None
assert inst.instance_collection.name == "SM_Crane"                       # its library entry: the blockout
assert [c.name for c in inst.instance_collection.children] == ["Blockout"]   # ... until it's modelled
assert (inst.location - __import__("mathutils").Vector((3, 3, 0))).length < 1e-4, inst.location   # bottom centre
piece = inst.instance_collection.children[0].objects[0]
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

# every task layout preset names real tasks and editors
from game_art_setup import ui_presets  # noqa: E402
for t, p in ui_presets.TASK_PRESETS.items():
    assert t in model.TASK_LABELS, t
    for old, (new, _h) in p["replace"].items():
        assert {old, new} <= {"TIMELINE", "ASSETS", "VIEW_3D", "OUTLINER", "PROPERTIES", "IMAGE_EDITOR",
                              "ShaderNodeTree", "UV"}, (old, new)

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
