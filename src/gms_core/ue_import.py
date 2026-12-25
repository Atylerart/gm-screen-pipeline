# Runs INSIDE the Unreal Editor: never imported, only read as text by gms_core.unreal.import_code(), which replaces
# __PARAMS__ with a JSON object (see unreal.import_params) and sends it to the editor. Reimports go to the same paths, so every
# level and Blueprint that uses the asset keeps its reference.
import json
import os
import time

import unreal

P = json.loads(r'''__PARAMS__''')
LOG = []
tools = unreal.AssetToolsHelpers.get_asset_tools()
eal = unreal.EditorAssetLibrary
mel = unreal.MaterialEditingLibrary


def log(msg):
    LOG.append(msg)
    unreal.log("[GM's Screen] " + msg)


FBX_CVAR = "Interchange.FeatureFlags.Import.FBX"


class LegacyFbx:
    """Use the classic FBX importer (its options are what we set) while importing, whatever the project uses."""
    def __enter__(self):
        self.old = None
        try:
            self.old = unreal.SystemLibrary.get_console_variable_bool_value(FBX_CVAR)
            if self.old:
                unreal.SystemLibrary.execute_console_command(None, f"{FBX_CVAR} 0")
        except Exception:  # cvar missing (older engine): nothing to do
            self.old = None
        return self

    def __exit__(self, *exc):
        if self.old:
            unreal.SystemLibrary.execute_console_command(None, f"{FBX_CVAR} 1")
        return False


def tag(path, extra=None):
    """Mark an imported asset as a pipeline asset (Edit in Blender / Edit in Substance find it by this)."""
    try:
        a = eal.load_asset(path)
        if a is None:
            return
        tags = {"gms.asset": P.get("asset_tag", ""), "gms.root": P.get("project", ""),
                "gms.imported": str(int(time.time()))}
        tags.update(extra or {})
        for k, v in tags.items():
            if v:
                eal.set_metadata_tag(a, k, v)
        eal.save_asset(path)
    except Exception as e:  # noqa: BLE001
        log(f"Could not tag {path}: {e}")


def run_task(filename, dest, name=None, options=None):
    # replace_existing=True reimports INTO the existing asset (same object, same path) instead of deleting and
    # re-creating it. That is what keeps every level, Blueprint and material that references the asset working.
    # automated=True: no import dialog. save=True: the package is saved, so the change survives an editor crash.
    t = unreal.AssetImportTask()
    t.set_editor_property("filename", filename)
    t.set_editor_property("destination_path", dest)
    if name:
        t.set_editor_property("destination_name", name)
    t.set_editor_property("automated", True)
    t.set_editor_property("replace_existing", True)
    t.set_editor_property("save", True)
    if options is not None:
        t.set_editor_property("options", options)
    with LegacyFbx():
        tools.import_asset_tasks([t])
    return [str(p) for p in t.get_editor_property("imported_object_paths")]


def obj_path(p):
    return p.split(".")[0] if "." in p.rsplit("/", 1)[-1] else p


def fbx_options(kind, skeleton=None, collision=False):
    ui = unreal.FbxImportUI()
    ui.set_editor_property("import_materials", False)
    ui.set_editor_property("import_textures", False)
    ui.set_editor_property("automated_import_should_detect_type", False)
    if kind == "static":
        ui.set_editor_property("import_mesh", True)
        ui.set_editor_property("import_as_skeletal", False)
        ui.set_editor_property("import_animations", False)
        ui.set_editor_property("mesh_type_to_import", unreal.FBXImportType.FBXIT_STATIC_MESH)
        d = ui.get_editor_property("static_mesh_import_data")
        d.set_editor_property("combine_meshes", True)
        d.set_editor_property("auto_generate_collision", bool(collision))
    elif kind == "skeletal":
        ui.set_editor_property("import_mesh", True)
        ui.set_editor_property("import_as_skeletal", True)
        ui.set_editor_property("import_animations", False)
        ui.set_editor_property("create_physics_asset", skeleton is None)
        ui.set_editor_property("mesh_type_to_import", unreal.FBXImportType.FBXIT_SKELETAL_MESH)
        if skeleton:
            ui.set_editor_property("skeleton", skeleton)
        d = ui.get_editor_property("skeletal_mesh_import_data")
        d.set_editor_property("import_morph_targets", True)
        # rigs are exported "FBX All" (metres in the file's unit scale): Unreal must convert them to centimetres, or
        # SK_ arrives 100x too small. Animations get the same conversion so they match the mesh.
        d.set_editor_property("convert_scene_unit", True)
    else:  # animation
        ui.set_editor_property("import_mesh", False)
        ui.set_editor_property("import_as_skeletal", True)
        ui.set_editor_property("import_animations", True)
        ui.set_editor_property("mesh_type_to_import", unreal.FBXImportType.FBXIT_ANIMATION)
        ui.set_editor_property("skeleton", skeleton)
        ui.get_editor_property("anim_sequence_import_data").set_editor_property("convert_scene_unit", True)
    return ui


def rename_if(old_path, new_path):
    if eal.does_asset_exist(old_path) and not eal.does_asset_exist(new_path):
        eal.rename_asset(old_path, new_path)
        log(f"Renamed {old_path.rsplit('/', 1)[-1]} -> {new_path.rsplit('/', 1)[-1]}")


def import_textures(dest):
    out = {}
    for set_name, maps in P.get("textures", {}).items():
        for m, path in maps.items():
            name = f"T_{set_name}_{m}"
            imported = run_task(path, dest, name)
            if not imported:
                log(f"Texture import failed: {path}")
                continue
            tp = obj_path(imported[0])
            tex = eal.load_asset(tp)
            _texture_settings(tex, m)
            eal.save_asset(tp)
            tag(tp)
            out.setdefault(set_name, {})[m] = tex
        log(f"Textures imported for set {set_name}: {', '.join(sorted(maps))}")
    return out


def ui_settings():
    """What a new 2D / UI texture gets: uncompressed colour with alpha, no mipmaps, the UI texture group."""
    return {"compression_settings": unreal.TextureCompressionSettings.TC_EDITOR_ICON,
            "mip_gen_settings": unreal.TextureMipGenSettings.TMGS_NO_MIPMAPS,
            "lod_group": unreal.TextureGroup.TEXTUREGROUP_UI, "srgb": True}


def import_images(dest, images):
    """A 2D / UI asset's images as textures {name: file}. A texture that is already there is updated in place and keeps
    its settings, also ones changed in Unreal (e.g. mipmaps on for art used in the 3D world). Raises when any image
    didn't arrive, after importing the others."""
    failed = []
    for name, path in sorted(images.items()):
        tp = f"{dest}/{name}"
        settings = ui_settings()
        if eal.does_asset_exist(tp):
            old = eal.load_asset(tp)
            if not isinstance(old, unreal.Texture2D):
                failed.append(f"{name} (something else in Unreal has this name)")
                continue
            settings = {k: old.get_editor_property(k) for k in settings}
        tex = eal.load_asset(tp) if run_task(path, dest, name) else None
        if tex is None:
            failed.append(name)
            continue
        for k, v in settings.items():
            if tex.get_editor_property(k) != v:
                tex.set_editor_property(k, v)
        eal.save_asset(tp, only_if_is_dirty=False)
        tag(tp)
    log(f"Imported {len(images) - len(failed)} image(s) into {dest}")
    if failed:
        raise RuntimeError("not imported: " + ", ".join(failed))


SAMPLER = {"BC": "SAMPLERTYPE_COLOR", "E": "SAMPLERTYPE_COLOR", "N": "SAMPLERTYPE_NORMAL",
           "ORM": "SAMPLERTYPE_MASKS"}
PARAM = {"BC": "BaseColor", "N": "Normal", "ORM": "ORM", "E": "Emissive"}


DEFAULT_PIXEL = {"BC": (128, 128, 128), "N": (128, 128, 255), "ORM": (255, 128, 0), "E": (0, 0, 0)}
WARN = []        # problems to show in the publish result (sent back with the log)


def _png(path, rgb, size=4):
    """A tiny solid-colour PNG (plain zlib: Unreal's Python has no imaging library)."""
    import struct
    import zlib

    def chunk(kind, data):
        c = kind + data
        return struct.pack(">I", len(data)) + c + struct.pack(">I", zlib.crc32(c) & 0xFFFFFFFF)
    row = b"\0" + bytes(rgb) * size
    raw = zlib.compress(row * size)
    with open(path, "wb") as f:
        f.write(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0))
                + chunk(b"IDAT", raw) + chunk(b"IEND", b""))


def _texture_settings(tex, m):
    if m == "N":
        tex.set_editor_property("compression_settings", unreal.TextureCompressionSettings.TC_NORMALMAP)
        tex.set_editor_property("srgb", False)
    elif m == "ORM":
        tex.set_editor_property("compression_settings", unreal.TextureCompressionSettings.TC_MASKS)
        tex.set_editor_property("srgb", False)
    else:
        tex.set_editor_property("compression_settings", unreal.TextureCompressionSettings.TC_DEFAULT)
        tex.set_editor_property("srgb", True)


def default_textures():
    """The master material's own default textures, <master folder>/Defaults/T_Default_<Map> (grey, flat normal,
    AO 1 / rough 0.5 / metal 0, black emissive), made once. The master never uses an asset's textures: a reimport
    of those could leave it without defaults, and then it (and every instance) fails to compile."""
    import tempfile
    folder = P["master_material"].rsplit("/", 1)[0] + "/Defaults"
    out = {}
    for m, rgb in DEFAULT_PIXEL.items():
        path = f"{folder}/T_Default_{m}"
        if not eal.does_asset_exist(path):
            f = os.path.join(tempfile.gettempdir(), f"T_Default_{m}.png")
            _png(f, rgb)
            run_task(f, folder, f"T_Default_{m}")
            tex = eal.load_asset(path)
            if tex is None:
                raise RuntimeError(f"Could not make {path}")
            _texture_settings(tex, m)
            eal.save_asset(path)
            log(f"Made {path}")
        out[m] = eal.load_asset(path)
    return out


MASK_CLIP = 0.33        # opacity below this is cut away on masked instances


def _build_master(mat, defaults):
    """The master's graph: one texture parameter per map (sampler type matching its texture), ORM split, emissive
    times EmissiveStrength, BaseColor alpha on Opacity Mask. The master itself is opaque (the mask is ignored);
    an instance whose BaseColor carries opacity switches itself to Masked + Two Sided. Any old graph is replaced;
    instances keep the same parameter names."""
    try:
        mel.delete_all_material_expressions(mat)
    except Exception:  # noqa: BLE001
        pass
    nodes = {}
    y = -300
    for m in ("BC", "N", "ORM", "E"):
        n = mel.create_material_expression(mat, unreal.MaterialExpressionTextureSampleParameter2D, -800, y)
        n.set_editor_property("parameter_name", PARAM[m])
        n.set_editor_property("sampler_type", getattr(unreal.MaterialSamplerType, SAMPLER[m]))
        n.set_editor_property("texture", defaults[m])
        nodes[m] = n
        y += 260
    mel.connect_material_property(nodes["BC"], "RGB", unreal.MaterialProperty.MP_BASE_COLOR)
    mel.connect_material_property(nodes["BC"], "A", unreal.MaterialProperty.MP_OPACITY_MASK)
    mel.connect_material_property(nodes["N"], "RGB", unreal.MaterialProperty.MP_NORMAL)
    mel.connect_material_property(nodes["ORM"], "R", unreal.MaterialProperty.MP_AMBIENT_OCCLUSION)
    mel.connect_material_property(nodes["ORM"], "G", unreal.MaterialProperty.MP_ROUGHNESS)
    mel.connect_material_property(nodes["ORM"], "B", unreal.MaterialProperty.MP_METALLIC)
    strength = mel.create_material_expression(mat, unreal.MaterialExpressionScalarParameter, -500, y)
    strength.set_editor_property("parameter_name", "EmissiveStrength")
    strength.set_editor_property("default_value", 0.0)
    mult = mel.create_material_expression(mat, unreal.MaterialExpressionMultiply, -250, y - 100)
    mel.connect_material_expressions(nodes["E"], "RGB", mult, "A")
    mel.connect_material_expressions(strength, "", mult, "B")
    mel.connect_material_property(mult, "", unreal.MaterialProperty.MP_EMISSIVE_COLOR)
    _set_skeletal_usage(mat)        # characters use the same master
    mel.recompile_material(mat)


def _has_skeletal_usage(mat):
    try:
        return bool(mel.has_material_usage(mat, unreal.MaterialUsage.MATUSAGE_SKELETAL_MESH))
    except Exception:  # noqa: BLE001
        return bool(mat.get_editor_property("used_with_skeletal_mesh"))


def _set_skeletal_usage(mat):
    """Used with Skeletal Mesh on the master: without it, its instances on an SK_ mesh render grey in game ("missing
    usage flag SkeletalMesh"). Returns True when it changed."""
    if _has_skeletal_usage(mat):
        return False
    for call in (lambda: mel.set_base_material_usage(mat, unreal.MaterialUsage.MATUSAGE_SKELETAL_MESH, True),
                 lambda: mel.set_material_usage(mat, unreal.MaterialUsage.MATUSAGE_SKELETAL_MESH),
                 lambda: mat.set_editor_property("used_with_skeletal_mesh", True)):
        try:
            call()
            return True
        except Exception:  # noqa: BLE001 - the name differs between Unreal versions
            continue
    WARN.append(f"{mat.get_name()}: could not tick Used with Skeletal Mesh (tick it in the material's Details)")
    return False


def _master_problems(mat):
    """Why the master won't work: a texture parameter with no default (it can't compile), or a default that is an
    asset's texture (a reimport can take it away again). [] when it is fine."""
    folder = P["master_material"].rsplit("/", 1)[0] + "/Defaults/"
    out = []
    for m in ("BC", "N", "ORM", "E"):
        try:
            tex = mel.get_material_default_texture_parameter_value(mat, PARAM[m])
        except Exception:  # noqa: BLE001
            tex = None
        if tex is None:
            out.append(f"{PARAM[m]} has no default texture")
            continue
        path = tex.get_path_name()
        if not path.startswith(folder) and not path.startswith("/Engine/"):
            out.append(f"{PARAM[m]} uses {path.split('.')[0]} as its default")
    try:
        if mel.get_material_property_input_node(mat, unreal.MaterialProperty.MP_OPACITY_MASK) is None:
            out.append("Opacity Mask is not connected to BaseColor alpha")
    except Exception:  # noqa: BLE001  (engine without this call: not checked)
        pass
    return out


def _is_redirector(path):
    """True when the package at `path` is a redirector (asked of the asset registry: loading by path follows a
    redirector, and newer engines have no ObjectRedirector class in Python)."""
    try:
        ads = unreal.AssetRegistryHelpers.get_asset_registry().get_assets_by_package_name(path) or []
    except Exception:
        return False
    for ad in ads:
        try:
            cls = str(ad.asset_class_path.asset_name)
        except AttributeError:            # older engine versions
            cls = str(ad.asset_class)
        if cls == "ObjectRedirector":
            return True
    return False


def _referencers(path):
    try:
        return [str(p) for p in eal.find_package_referencers_for_asset(path, False) or []]
    except Exception:
        return []


def _save(paths):
    for p in paths:
        try:
            if eal.does_asset_exist(p):
                eal.save_asset(p, only_if_is_dirty=False)
        except Exception as e:  # noqa: BLE001
            log(f"Could not save {p}: {e}")


def _fix_redirector(path):
    """Everything that uses the redirector at `path` is loaded and saved (loading follows the redirector, so the
    saved packages point at its target), then the redirector is deleted once nothing uses it. True when `path` is
    free afterwards."""
    if not _is_redirector(path):
        return not eal.does_asset_exist(path)
    users = _referencers(path)
    for u in users:
        eal.load_asset(u)
    _save(users)
    left = _referencers(path)
    if left:
        log(f"{path} is still used by {', '.join(left[:3])}")
        return False
    eal.delete_asset(path)
    return not eal.does_asset_exist(path)


def _take_name(tmp, path):
    """The master at `tmp` moves to `path` once the redirector there is gone; saved, and the redirector the rename
    leaves at `tmp` cleared. Returns the master at `path`, or None."""
    if not _fix_redirector(path) or not eal.rename_asset(tmp, path):
        return None
    _save([path])
    _fix_redirector(tmp)
    return eal.load_asset(path)


def _replace_master(path, old, defaults):
    """A new master built from scratch takes the old one's place: its instances are re-parented (their settings
    stay), anything else that used it is pointed at the new one (Unreal's Replace References), everything touched
    is saved, and the new one gets the old name. Returns the master (under its temporary name if the rename failed)."""
    folder, name = path.rsplit("/", 1)
    tmp = f"{folder}/{name}_Rebuilt"
    if eal.does_asset_exist(tmp):
        eal.delete_asset(tmp)
    new = tools.create_asset(f"{name}_Rebuilt", folder, unreal.Material, unreal.MaterialFactoryNew())
    _build_master(new, defaults)
    eal.save_asset(tmp)
    users = _referencers(path)
    moved = 0
    for pkg in users:
        a = eal.load_asset(pkg)
        if isinstance(a, unreal.MaterialInstanceConstant) and a.get_editor_property("parent") == old:
            mel.set_material_instance_parent(a, new)
            moved += 1
    eal.consolidate_assets(new, [old])        # any other user; leaves a redirector at the old path
    _save([tmp] + users)
    done = _take_name(tmp, path)
    if done is not None:
        log(f"Rebuilt {name} ({moved} material instance(s) moved onto it)")
        return done
    WARN.append(f"The rebuilt master is {tmp}: rename it to {name} in Unreal (Fix Up Redirectors afterwards)")
    return new


def _finish_replace(path):
    """A replacement an earlier publish left half done (the old name a redirector to <name>_Rebuilt) is finished."""
    tmp = path + "_Rebuilt"
    if not eal.does_asset_exist(tmp) or not _is_redirector(path):
        return
    _save([tmp])
    if _take_name(tmp, path) is not None:
        log(f"Renamed {tmp.rsplit('/', 1)[-1]} to {path.rsplit('/', 1)[-1]}")


def master_material():
    """The project master material: made when missing, rebuilt (same asset, so every instance keeps its parent)
    when its texture parameters are broken. Returns the material or None."""
    path = P["master_material"]
    defaults = default_textures()
    if eal.does_asset_exist(path):
        _finish_replace(path)
        mat = eal.load_asset(path)
        problems = _master_problems(mat)
        if not problems:
            return mat
        log(f"Repairing {path.rsplit('/', 1)[-1]}: " + "; ".join(problems))
        _build_master(mat, defaults)
        eal.save_asset(path)
        if not _master_problems(mat):
            return mat
        # Old parameter nodes the graph rebuild can't reach still hold the defaults: build a fresh master and move
        # every user of the old one onto it, under the same name.
        mat = _replace_master(path, mat, defaults)
        left = _master_problems(mat)
        if left:
            WARN.append(f"{path.rsplit('/', 1)[-1]} could not be repaired: " + "; ".join(left))
        return mat
    folder, name = path.rsplit("/", 1)
    mat = tools.create_asset(name, folder, unreal.Material, unreal.MaterialFactoryNew())
    _build_master(mat, defaults)
    eal.save_asset(path)
    log(f"Created master material {path}")
    return mat


def _own_parent(mi, master):
    """The parent someone set by hand (anything other than the pipeline master), or None."""
    try:
        parent = mi.get_editor_property("parent")
    except Exception:  # noqa: BLE001
        return None
    if parent is None or parent == master:
        return None
    try:
        if parent.get_path_name().split(".")[0] == P["master_material"]:
            return None
    except Exception:  # noqa: BLE001
        pass
    return parent


def _texture_params(mat):
    """Texture parameter names a material has, or None when they can't be read."""
    try:
        return {str(n) for n in mel.get_texture_parameter_names(mat)}
    except Exception:  # noqa: BLE001
        return None


def set_masked(mi, mi_path, on):
    """Masked + Two Sided (clip MASK_CLIP) on an instance of the master whose BaseColor carries opacity; turned off
    again only where the pipeline turned it on."""
    try:
        was = eal.get_metadata_tag(eal.load_asset(mi_path) or mi, "gms.masked") == "1"
    except Exception:  # noqa: BLE001
        was = False
    if not on and not was:
        return
    ov = mi.get_editor_property("base_property_overrides")
    ov.set_editor_property("override_blend_mode", on)
    ov.set_editor_property("blend_mode", unreal.BlendMode.BLEND_MASKED if on else unreal.BlendMode.BLEND_OPAQUE)
    ov.set_editor_property("override_two_sided", on)
    ov.set_editor_property("two_sided", on)
    ov.set_editor_property("override_opacity_mask_clip_value", on)
    ov.set_editor_property("opacity_mask_clip_value", MASK_CLIP)
    mi.set_editor_property("base_property_overrides", ov)
    log(f"{mi_path.rsplit('/', 1)[-1]}: " + ("Masked, Two Sided (opacity from BaseColor alpha)" if on
                                             else "Opaque again (BaseColor has no alpha now)"))


def _check_instance(mi, master, maps, name):
    """The instance has the master as parent and each map on its parameter; fixed where it isn't, reported where
    that doesn't hold. A parent set by hand is kept: only the texture parameters it has are set."""
    own = _own_parent(mi, master)
    try:
        if own is None and mi.get_editor_property("parent") != master:
            mel.set_material_instance_parent(mi, master)
            log(f"{name}: parent set to {master.get_name()}")
    except Exception as e:  # noqa: BLE001
        WARN.append(f"{name}: parent not checked ({e})")
    if own is not None:
        have = _texture_params(own)
        skipped = sorted(PARAM[m] for m in maps if have is not None and PARAM[m] not in have)
        maps = {m: t for m, t in maps.items() if have is None or PARAM[m] in have}
        log(f"{name}: kept your parent {own.get_name()}"
            + (f" (it has no {', '.join(skipped)} parameter, so that texture is not set)" if skipped else ""))
    wrong = []
    for m, tex in maps.items():
        try:
            have = mel.get_material_instance_texture_parameter_value(mi, PARAM[m])
        except Exception:  # noqa: BLE001
            have = None
        if have != tex:
            mel.set_material_instance_texture_parameter_value(mi, PARAM[m], tex)
            have = mel.get_material_instance_texture_parameter_value(mi, PARAM[m])
            if have != tex:
                wrong.append(PARAM[m])
    if wrong:
        WARN.append(f"{name}: {', '.join(wrong)} could not be set")
    try:
        mel.update_material_instance(mi)
    except Exception:  # noqa: BLE001
        pass


def material_instances(dest, textures):
    out = {}
    if not textures:
        return out
    master = master_material()
    if master is None:
        return out
    if str(P.get("mesh_type", "")).upper() == "SKELETAL" and _set_skeletal_usage(master):
        eal.save_asset(P["master_material"], only_if_is_dirty=False)
        log(f"{P['master_material'].rsplit('/', 1)[-1]}: ticked Used with Skeletal Mesh")
    for set_name, maps in textures.items():
        mi_path = f"{dest}/MI_{set_name}"
        if eal.does_asset_exist(mi_path):
            # Existing instance: only the texture slots change; tints, tiling etc. set in Unreal stay.
            mi = eal.load_asset(mi_path)
            new = False
        else:
            mi = tools.create_asset(f"MI_{set_name}", dest, unreal.MaterialInstanceConstant,
                                    unreal.MaterialInstanceConstantFactoryNew())
            mel.set_material_instance_parent(mi, master)
            new = True
        own = None if new else _own_parent(mi, master)
        if own is None:
            for m, tex in maps.items():
                mel.set_material_instance_texture_parameter_value(mi, PARAM[m], tex)
            if new or "E" in maps:
                mel.set_material_instance_scalar_parameter_value(mi, "EmissiveStrength",
                                                                 1.0 if "E" in maps else 0.0)
        masked = set_name in P.get("masked", [])
        if own is None:
            set_masked(mi, mi_path, masked)
        _check_instance(mi, master, maps, f"MI_{set_name}")
        eal.save_asset(mi_path)
        tag(mi_path, {"gms.texture_set": set_name, "gms.masked": "1" if masked and own is None else "0"})
        out[set_name] = mi
        log(f"Material instance MI_{set_name}")
    return out


def _same_asset(a, b):
    if a is None or b is None:
        return False
    try:
        return a.get_path_name() == b.get_path_name()
    except AttributeError:
        return a == b


def assign_materials(mesh_path, mis, skeletal, sets=()):
    """Material instances onto the mesh's slots by name. A slot no name matches gets the asset's only texture set
    when there is exactly one (e.g. Painter's "DefaultMaterial" painted on a slot named after the asset)."""
    if not mis or not eal.does_asset_exist(mesh_path):
        return
    mesh = eal.load_asset(mesh_path)
    only = mis[sets[0]] if len(sets) == 1 and sets[0] in mis else None

    def pick(slot):          # slots carry the Blender material's name: M_Crate paints with MI_Crate
        base = slot[2:] if slot.startswith("M_") else slot
        return mis.get(slot) or mis.get(base) or only
    prop = "materials" if skeletal else "static_materials"
    want = {}                                           # slot index -> material instance
    if skeletal:
        # the array holds struct copies: change each one, put it back, then set the whole array again
        mats = list(mesh.get_editor_property(prop))
        for i in range(len(mats)):
            sm = mats[i]
            mi = pick(str(sm.get_editor_property("material_slot_name")))
            if mi is not None:
                sm.set_editor_property("material_interface", mi)
                mats[i] = sm
                want[i] = mi
        mesh.set_editor_property(prop, mats)
    else:
        for i, sm in enumerate(mesh.get_editor_property(prop)):
            mi = pick(str(sm.get_editor_property("material_slot_name")))
            if mi is not None:
                mesh.set_material(i, mi)
                want[i] = mi
    eal.save_asset(mesh_path, only_if_is_dirty=False)  # setting the array from Python doesn't mark the mesh dirty
    now = list(mesh.get_editor_property(prop))          # count only what really holds the material now
    hits = sum(1 for i, mi in want.items() if i < len(now) and _same_asset(now[i].get_editor_property(
        "material_interface"), mi))
    if hits < len(want):
        WARN.append(f"{mesh_path.rsplit('/', 1)[-1]}: {len(want) - hits} of {len(want)} material slot(s) didn't take "
             "their material instance")
    log(f"Assigned {hits} material slot(s) on {mesh_path.rsplit('/', 1)[-1]}")


def _slot_name(sm):
    return str(sm.get_editor_property("material_slot_name"))


def prepare_slots(mesh_path, names):
    """Before importing over an existing static mesh: its slot list becomes exactly the published file's materials
    (names, in the file's order), each slot keeping its material when its name stays. The reimport matches slots by
    name, so a renamed or removed material's old slot doesn't stay next to the new ones and no material lands in a
    slot named after another. Only sets the mesh's slot array, so it works with Unreal closed (no editor window).
    Returns the slot names taken away."""
    if not names or not eal.does_asset_exist(mesh_path):
        return []
    mesh = eal.load_asset(mesh_path)
    if not isinstance(mesh, unreal.StaticMesh):
        return []
    old = list(mesh.get_editor_property("static_materials"))
    if [_slot_name(s) for s in old] == list(names):
        return []
    have = {}
    for s in old:
        have.setdefault(_slot_name(s), s)
    new = []
    for n in names:
        s = have.get(n)
        if s is None:
            s = unreal.StaticMaterial()
            s.set_editor_property("material_slot_name", n)
        s.set_editor_property("imported_material_slot_name", n)
        new.append(s)
    mesh.set_editor_property("static_materials", new)
    gone = [n for n in have if n not in names]
    log(f"Material slots of {mesh_path.rsplit('/', 1)[-1]} set to the published file's: {', '.join(names)}"
        + (f" (removed {', '.join(gone)})" if gone else ""))
    return gone


def check_slots(mesh_path, names):
    """After the import: the mesh's slots must be the published file's materials. A mismatch goes into the publish
    result (WARN), so it is never only in the log."""
    if not names or not eal.does_asset_exist(mesh_path):
        return True
    mesh = eal.load_asset(mesh_path)
    if not isinstance(mesh, unreal.StaticMesh):
        return True
    got = [_slot_name(s) for s in mesh.get_editor_property("static_materials")]
    extra = [n for n in got if n not in names]
    missing = [n for n in names if n not in got]
    if not extra and not missing:
        return True
    WARN.append(f"{mesh_path.rsplit('/', 1)[-1]} material slots don't match the published file ("
                + "; ".join(x for x in (f"old: {', '.join(extra)}" if extra else "",
                                        f"missing: {', '.join(missing)}" if missing else "") if x)
                + "). Fix them in the Static Mesh editor, or publish again")
    return False


def drop_unused_slots(mesh_path):
    """Remove material slots no section uses. Reimporting over an existing static mesh keeps its old slots (from a
    placeholder or an earlier material name) next to the new ones; they show as extra, unused WorldGridMaterial
    slots. Used slots keep their order; sections are pointed at the new indices before the list is shortened."""
    sms = getattr(unreal, "StaticMeshEditorSubsystem", None)
    if sms is None or not eal.does_asset_exist(mesh_path):
        return 0
    sub = unreal.get_editor_subsystem(sms)
    if sub is None:              # Unreal closed (command-line editor): prepare_slots did the work before the import
        return 0
    mesh = eal.load_asset(mesh_path)
    if not isinstance(mesh, unreal.StaticMesh):
        return 0
    slots = list(mesh.get_editor_property("static_materials"))
    sections = []                                       # (lod, section, slot index)
    for lod in range(mesh.get_num_lods()):
        for sec in range(mesh.get_num_sections(lod)):
            sections.append((lod, sec, sub.get_lod_material_slot(mesh, lod, sec)))
    used = sorted({i for _l, _s, i in sections if 0 <= i < len(slots)})
    if not sections or len(used) == len(slots):
        return 0
    unused = [i for i in range(len(slots)) if i not in used]
    order = used + unused                               # same length first, so every section stays valid
    mesh.set_editor_property("static_materials", [slots[i] for i in order])
    new_index = {old: new for new, old in enumerate(order)}
    for lod, sec, i in sections:
        if new_index[i] != i:
            sub.set_lod_material_slot(mesh, new_index[i], lod, sec)
    mesh.set_editor_property("static_materials", [slots[i] for i in used])
    eal.save_asset(mesh_path)
    names = ", ".join(str(slots[i].get_editor_property("material_slot_name")) for i in unused)
    log(f"Removed {len(unused)} unused material slot(s) on {mesh_path.rsplit('/', 1)[-1]}: {names}")
    return len(unused)


def main():
    dest = P["dest"]
    if P.get("images"):
        import_images(dest, P["images"])
    name = P["engine_name"]
    skeletal = P.get("mesh_type") == "skeletal"
    skel_path = P.get("skeleton") or f"{dest}/SKEL_{P['asset']}"
    mesh_path = f"{dest}/{name}"
    textures = import_textures(dest) if P.get("textures") else {}

    if P.get("mesh"):
        if skeletal:
            skeleton = eal.load_asset(skel_path) if eal.does_asset_exist(skel_path) else None
            run_task(P["mesh"], dest, name, fbx_options("skeletal", skeleton))
            rename_if(f"{dest}/{name}_Skeleton", skel_path)
            rename_if(f"{dest}/{name}_PhysicsAsset", f"{dest}/PHYS_{P['asset']}")
        else:
            try:
                prepare_slots(mesh_path, P.get("slots") or [])
            except Exception as e:  # noqa: BLE001  (the import still runs; check_slots reports what is left)
                log(f"Material slots not prepared: {e}")
            # a placeholder (blockout) gets simple collision so it can be walked on in a test level
            run_task(P["mesh"], dest, name, fbx_options("static", collision=P.get("placeholder")))
        log(f"Imported {mesh_path}" + (" (placeholder)" if P.get("placeholder") else ""))
        tag(mesh_path, {"gms.placeholder": "1" if P.get("placeholder") else "0"})
        if not skeletal:
            try:
                drop_unused_slots(mesh_path)
            except Exception as e:  # noqa: BLE001  (an older engine without these calls: the slot just stays)
                log(f"Unused material slots not removed: {e}")
            check_slots(mesh_path, P.get("slots") or [])

    mis = material_instances(dest, textures)
    for slot, path in (P.get("trims") or {}).items():       # trim sheet slots: the trim's own shared material
        if eal.does_asset_exist(path):
            mis[slot] = eal.load_asset(path)
        else:
            log(f"Trim sheet material {path} isn't in Unreal yet: publish the trim sheet first (slot {slot})")
    assign_materials(mesh_path, mis, skeletal, sorted(textures))

    if P.get("anims"):
        if not eal.does_asset_exist(skel_path):
            log(f"Animations skipped: no skeleton {skel_path}")
        else:
            skeleton = eal.load_asset(skel_path)
            names = P.get("anim_names") or {}
            for f in P["anims"]:
                # An adopted animation goes back to its original Unreal path.
                target = names.get(f.replace("\\", "/").rsplit("/", 1)[-1], "")
                adest, aname = (target.rsplit("/", 1) if target else (P.get("anim_dest") or dest + "/Animations", None))
                imported = run_task(f, adest, aname, fbx_options("anim", skeleton))
                for ip in imported:
                    tag(obj_path(ip))
            log(f"Imported {len(P['anims'])} animation(s)")


try:
    main()
    print("GMS_UE_RESULT " + json.dumps({"ok": True, "log": LOG, "warnings": WARN}))
except Exception as e:  # noqa: BLE001
    import traceback
    print("GMS_UE_RESULT " + json.dumps({"ok": False, "log": LOG, "warnings": WARN, "error": str(e),
                                          "trace": traceback.format_exc()}))
