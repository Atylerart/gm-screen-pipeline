"""Sync Level in Unreal: the environment's main level, the step sublevels, state (read) and apply (write)."""
import os
import time

import unreal

from .gms_core import ue_paths
from .gms_core import levelsync as ls
from .gms_core import ue_level
from .actors import KIND_CLASS, actor_item, ensure_id, mesh_ref, read_xf, write_camera, write_light, write_xf
from .common import LOG, actor_mesh, current_level, eal, export_asset, log, warn
from .library import _fresh

def open_step(p):
    """Open the environment's main level (made only when p["create"]) with every step sublevel loaded, and make
    the task's sublevel current so new actors go into it. Returns {"ok", "level", "sub"} or an error dict."""
    root, env_dir, task = p["root"], p["env_dir"], p.get("task") or ""
    want = p.get("level") or ue_paths.env_level(root, env_dir)
    if current_level() != want:
        if not eal.does_asset_exist(want):
            if not p.get("create"):
                return {"ok": False, "code": "no_level", "level": want, "current": current_level(),
                        "error": f"The level {want} does not exist in Unreal yet."}
            made = ue_level.create_level(want, template="")    # an empty level; saves unsaved work first (Unreal's dialog)
            if not made.get("ok"):
                return {"ok": False, "code": "create_failed", "level": want, "error": made.get("error", ""),
                        "details": made.get("details", [])}
    if current_level() != want:     # it existed already (or was made but not opened)
        if not ue_level.save_changes_first():
            return {"ok": False, "error": "Cancelled in Unreal (unsaved changes)"}
        if not unreal.get_editor_subsystem(unreal.LevelEditorSubsystem).load_level(want):
            return {"ok": False, "error": f"Unreal could not load {want}"}
    sub = ""
    if task:
        sub = ue_paths.env_sublevel(root, env_dir, task)
        res = ue_level.ensure_sublevels(list(ue_paths.env_sublevels(root, env_dir).values()))
        for x in res.get("made", []):
            log(f"Made sublevel {x}")
        if not res.get("ok"):
            return {"ok": False, "error": "Could not add the step sublevels: " + res.get("error", "")}
        if not ue_level.make_current(sub):
            return {"ok": False, "error": f"Could not make {sub} the current level in Unreal."}
    return {"ok": True, "level": want, "sub": sub}


def _step_actors(sub):
    """The actors Sync Level works on: the step's sublevel, or (no step) every actor in the open level."""
    eas = unreal.get_editor_subsystem(unreal.EditorActorSubsystem)
    actors = list(eas.get_all_level_actors())
    return ue_level.actors_in(sub, actors) if sub else actors


def level_state(p):
    """State of one environment step: the actors in its sublevel (the main level is opened if it isn't)."""
    opened = open_step(p)
    if not opened.get("ok"):
        return opened
    root, env_dir = p["root"], p["env_dir"]
    env_name = os.path.basename(env_dir)
    actors = _step_actors(opened["sub"])
    ids, items, seen = {}, {}, set()
    for a in actors:
        iid = ensure_id(a)
        if iid in seen:       # duplicated in Unreal (Alt-drag copies tags): give the copy its own id
            tags = [t for t in a.tags if not str(t).startswith(ls.TAG_PREFIX)]
            iid = ls.new_id()
            tags.append(unreal.Name(ls.tag_for(iid)))
            a.set_editor_property("tags", tags)
        seen.add(iid)
        ids[a.get_path_name()] = iid
    for a in actors:
        it = actor_item(root, a, env_name, ids)
        if it:
            items[it["id"]] = it
    meshes = sorted({it["ref"][3:] for it in items.values() if it.get("ref", "").startswith("ue:")} |
                    {pt["ref"][3:] for it in items.values() for pt in (it.get("proxy") or {}).get("parts", [])
                     if pt["ref"].startswith("ue:")})
    return {"ok": True, "level": opened["level"], "sub": opened["sub"], "items": items, "ue_meshes": meshes,
            "log": list(LOG)}


def _find_actors(sub=""):
    out = {}
    for a in _step_actors(sub):
        iid = ls.id_from_tags(a.tags)
        if iid:
            out[iid] = a
    return out


def _load_mesh(root, ref, env_meshes, env_name):
    if ref.startswith("lib:"):
        d = os.path.normpath(os.path.join(root, ref[4:]))
        path = ue_paths.asset_ue_mesh(root, d)
    elif ref.startswith("env:"):
        path = env_mesh_path(root, env_name, ref[4:])
        if ref[4:] in env_meshes:
            import_env_mesh(root, env_name, ref[4:], env_meshes[ref[4:]])
    elif ref.startswith("ue:"):
        path = ref[3:]
    else:
        return None
    if not eal.does_asset_exist(path):
        warn(f"Mesh {path} does not exist in Unreal")
        return None
    return eal.load_asset(path)


def env_mesh_path(root, env_name, mesh_name):
    return f"{ue_paths.env_mesh_dir(root, env_name)}/SM_{env_name}_{mesh_name}"


_imported_env = set()


def import_env_mesh(root, env_name, mesh_name, fbx):
    """Import (or reimport in place) a mesh made in the layout file. fbx: path, or {"fbx", "geom"}."""
    geom = ""
    if isinstance(fbx, dict):
        geom, fbx = fbx.get("geom", ""), fbx["fbx"]
    key = (env_name, mesh_name, fbx, geom)
    if key in _imported_env:
        return
    path = env_mesh_path(root, env_name, mesh_name)
    folder, name = path.rsplit("/", 1)
    t = unreal.AssetImportTask()
    t.set_editor_property("filename", fbx)
    t.set_editor_property("destination_path", folder)
    t.set_editor_property("destination_name", name)
    t.set_editor_property("automated", True)
    t.set_editor_property("replace_existing", True)
    t.set_editor_property("save", True)
    ui = unreal.FbxImportUI()
    ui.set_editor_property("import_materials", False)
    ui.set_editor_property("import_textures", False)
    ui.set_editor_property("import_as_skeletal", False)
    ui.set_editor_property("automated_import_should_detect_type", False)
    ui.set_editor_property("mesh_type_to_import", unreal.FBXImportType.FBXIT_STATIC_MESH)
    d = ui.get_editor_property("static_mesh_import_data")
    d.set_editor_property("combine_meshes", True)
    d.set_editor_property("auto_generate_collision", True)
    t.set_editor_property("options", ui)
    cvar = "Interchange.FeatureFlags.Import.FBX"
    old = None
    try:
        old = unreal.SystemLibrary.get_console_variable_bool_value(cvar)
        if old:
            unreal.SystemLibrary.execute_console_command(None, f"{cvar} 0")
    except Exception:
        old = None
    try:
        unreal.AssetToolsHelpers.get_asset_tools().import_asset_tasks([t])
    finally:
        if old:
            unreal.SystemLibrary.execute_console_command(None, f"{cvar} 1")
    if eal.does_asset_exist(path):
        m = eal.load_asset(path)
        eal.set_metadata_tag(m, "gms.envmesh", mesh_name)
        eal.set_metadata_tag(m, "gms.env", env_name)
        eal.set_metadata_tag(m, ue_paths.IMPORTED_TAG, str(int(time.time())))
        if geom:
            eal.set_metadata_tag(m, "gms.geom", geom)
        assign_layout_materials(root, m)
        eal.save_asset(path)
        log(f"Imported layout mesh {name}")
    _imported_env.add(key)


def assign_layout_materials(root, mesh):
    """Slots named like an existing material instance (MI_<slot> or <slot>) get it."""
    reg = unreal.AssetRegistryHelpers.get_asset_registry()
    try:
        mats = mesh.get_editor_property("static_materials")
    except Exception:
        return
    for i, sm in enumerate(mats):
        slot = str(sm.get_editor_property("material_slot_name"))
        for cand in (f"MI_{slot}", slot):
            hits = [a for a in reg.get_assets_by_class(unreal.TopLevelAssetPath("/Script/Engine",
                                                                                "MaterialInstanceConstant"))
                    if str(a.asset_name) == cand] if hasattr(unreal, "TopLevelAssetPath") else []
            if hits:
                mesh.set_material(i, hits[0].get_asset())
                break


def _spawn(root, item, env_meshes, env_name):
    eas = unreal.get_editor_subsystem(unreal.EditorActorSubsystem)
    t = item.get("type")
    ref = item.get("ref", "")
    loc = unreal.Vector(*item["xf"]["t"])
    actor = None
    if t == "mesh":
        mesh = _load_mesh(root, ref, env_meshes, env_name)
        if mesh is None:
            return None
        actor = eas.spawn_actor_from_object(mesh, loc)
    elif t == "light":
        cls = getattr(unreal, KIND_CLASS.get((item.get("light") or {}).get("kind", "point"), "PointLight"))
        actor = eas.spawn_actor_from_class(cls, loc)
    elif t == "camera":
        actor = eas.spawn_actor_from_class(unreal.CineCameraActor, loc)
    elif t == "empty":
        actor = eas.spawn_actor_from_class(unreal.TargetPoint, loc)
        if actor:
            actor.set_editor_property("tags", list(actor.tags) + [unreal.Name("gms_empty")])
    elif t == "proxy":
        if ref.startswith("bp:"):
            cls = unreal.EditorAssetLibrary.load_blueprint_class(ref[3:])
        else:
            cls = getattr(unreal, ref[4:], None) if ref.startswith("cls:") else None
        if cls is None:
            warn(f"Cannot place {item.get('name')}: {ref} not found")
            return None
        actor = eas.spawn_actor_from_class(cls, loc)
    if actor is None:
        return None
    actor.set_editor_property("tags", [x for x in actor.tags if not str(x).startswith(ls.TAG_PREFIX)]
                              + [unreal.Name(ls.tag_for(item["id"]))])
    return actor


def _modify(root, actor, group, value, env_meshes, env_name, actors):
    if group == "xf":
        write_xf(actor, value)
    elif group == "folder":
        actor.set_folder_path(value or "")
    elif group == "parent":
        if value and value in actors:
            rule = unreal.AttachmentRule.KEEP_WORLD
            actor.attach_to_actor(actors[value], "", rule, rule, rule, False)
        else:
            rule = unreal.DetachmentRule.KEEP_WORLD
            actor.detach_from_actor(rule, rule, rule)
    elif group in ("ref", "geom"):
        ref = value if group == "ref" else None
        if ref is None:
            m, _k = actor_mesh(actor)
            ref = mesh_ref(root, m, env_name) if m is not None else ""
        if isinstance(actor, unreal.StaticMeshActor):
            mesh = _load_mesh(root, ref, env_meshes, env_name)
            comp = getattr(actor, "static_mesh_component", None) or \
                actor.get_component_by_class(unreal.StaticMeshComponent)
            if mesh is not None and comp is not None:
                comp.set_static_mesh(mesh)
    elif group == "props":
        if value.get("name"):
            actor.set_actor_label(value["name"])
        if value.get("light"):
            write_light(actor, value["light"])
        if value.get("camera"):
            write_camera(actor, value["camera"])


def _vec(v):
    return [float(v.x), float(v.y), float(v.z)]


def _mesh_local_box(actor):
    m, _k = actor_mesh(actor)
    if m is None:
        return None
    try:
        b = m.get_bounding_box()
        return {"min": _vec(b.min), "max": _vec(b.max)}
    except Exception:
        return None


def verify_bounds(actors, expect):
    """Compare each actor's world bounds with the box Blender expects (UE cm). Returns the mismatches."""
    out = []
    for iid, ex in (expect or {}).items():
        a = actors.get(iid)
        if a is None:
            continue
        try:
            origin, extent = a.get_actor_bounds(False)
        except Exception:
            continue
        c, e = _vec(origin), _vec(extent)
        ec = [(ex["min"][i] + ex["max"][i]) / 2 for i in range(3)]
        ee = [(ex["max"][i] - ex["min"][i]) / 2 for i in range(3)]
        size = max(max(ee), 1.0)
        tol = max(2.0, 0.02 * size)
        if all(abs(c[i] - ec[i]) <= tol and abs(e[i] - ee[i]) <= tol for i in range(3)):
            continue
        out.append({"id": iid, "name": a.get_actor_label(), "expected_center": ec, "expected_extent": ee,
                    "ue_center": c, "ue_extent": e, "ue_xf": read_xf(a), "mesh_local_box": _mesh_local_box(a),
                    "hint": ls.bounds_hint(ec, ee, c, e)})
    return out


def level_verify(p):
    """Bounds check only (no changes)."""
    sub = ue_paths.env_sublevel(p["root"], p["env_dir"], p["task"]) if p.get("task") else ""
    return {"ok": True, "mismatch": verify_bounds(_find_actors(sub), p.get("expect"))}


def level_apply(p):
    """Apply level-sync operations to the current level, then save it."""
    root, env_dir = p["root"], p["env_dir"]
    env_name = os.path.basename(env_dir)
    want = p.get("level") or ue_paths.env_level(root, env_dir)
    if current_level() != want:
        return {"ok": False, "error": f"The open level changed (expected {want})."}
    sub = ue_paths.env_sublevel(root, env_dir, p["task"]) if p.get("task") else ""
    if sub and not ue_level.make_current(sub):      # new actors must land in the step's sublevel
        return {"ok": False, "error": f"The step sublevel {sub} is not loaded in Unreal."}
    env_meshes = p.get("env_meshes", {})
    ops = p.get("ops", [])
    actors = _find_actors(sub)
    done, failed = 0, []
    with unreal.ScopedEditorTransaction("GM's Screen: sync from Blender"):
        # Reimport changed layout meshes first (their actors pick the new geometry up).
        for name, fbx in env_meshes.items():
            try:
                import_env_mesh(root, env_name, name, fbx)
            except Exception as e:
                failed.append(f"{name}: {e}")
        for op in [o for o in ops if o["op"] == "add"]:
            try:
                a = _spawn(root, op["item"], env_meshes, env_name)
                if a is None:
                    failed.append(op["item"].get("name", op["id"]))
                    continue
                actors[op["id"]] = a
                it = op["item"]
                write_xf(a, it["xf"])
                _modify(root, a, "props", {"name": it.get("name"), "light": it.get("light"),
                                           "camera": it.get("camera")}, env_meshes, env_name, actors)
                if it.get("folder"):
                    a.set_folder_path(it["folder"])
                done += 1
            except Exception as e:
                failed.append(f"{op['item'].get('name')}: {e}")
        for op in [o for o in ops if o["op"] == "add" and o["item"].get("parent")]:
            if op["id"] in actors:
                _modify(root, actors[op["id"]], "parent", op["item"]["parent"], env_meshes, env_name, actors)
        for op in [o for o in ops if o["op"] == "modify"]:
            a = actors.get(op["id"])
            if a is None:
                failed.append(f"{op['id']}: not in the level")
                continue
            try:
                _modify(root, a, op["group"], op["value"], env_meshes, env_name, actors)
                done += 1
            except Exception as e:
                failed.append(f"{a.get_actor_label()}: {e}")
        eas = unreal.get_editor_subsystem(unreal.EditorActorSubsystem)
        for op in [o for o in ops if o["op"] == "delete"]:
            a = actors.get(op["id"])
            if a is not None:
                eas.destroy_actor(a)
                done += 1
    try:
        unreal.EditorLoadingAndSavingUtils.save_dirty_packages(True, True)
    except Exception as e:
        warn(f"Saving: {e}")
    for f in failed:
        warn("Not applied: " + f)
    log(f"Applied {done} change(s) to {sub or want}")
    mismatch = verify_bounds(_find_actors(sub), p.get("expect"))
    return {"ok": not failed, "applied": done, "failed": failed, "log": list(LOG), "mismatch": mismatch,
            "error": "; ".join(failed[:5]) if failed else ""}


def export_meshes(p):
    """Export Unreal meshes (not in the pipeline) as FBX for Blender proxies. Skips up-to-date files."""
    out, errors = {}, []
    cache = p["cache_dir"]
    for path in p.get("paths", []):
        f = os.path.join(cache, path.strip("/").replace("/", os.sep) + ".fbx")
        try:
            obj = eal.load_asset(path)
            if obj is None:
                errors.append(f"{path}: not found")
                continue
            if not (os.path.isfile(f) and not p.get("force") and _fresh(obj, f)):
                export_asset(obj, f)
            out[path] = f
        except Exception as e:
            errors.append(f"{path}: {e}")
    return {"ok": True, "files": out, "errors": errors, "log": list(LOG)}
