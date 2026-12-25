"""Reading and reorganising the project's Content inside Unreal: the Unreal half of Convert and Check structure
(gms_core.convert / gms_core.structure decide what goes where; this only lists and moves).

Moves use Unreal's own rename (AssetTools.rename_assets), so every Blueprint, level and material that uses a moved
asset keeps its reference. Unreal leaves a redirector at each old path; fixup_redirectors() points the referencing
assets at the new paths and deletes the redirectors, then removes folders left empty."""
import unreal

from .gms_core import ue_level

eal = unreal.EditorAssetLibrary

DEPS_FOR = {"Blueprint", "AnimBlueprint", "WidgetBlueprint"}     # Blueprints: which meshes they use


def _registry():
    return unreal.AssetRegistryHelpers.get_asset_registry()


def _class_name(ad):
    try:
        return str(ad.asset_class_path.asset_name)
    except AttributeError:            # older engine versions
        return str(ad.asset_class)


def _deps(ar, package):
    try:
        opts = unreal.AssetRegistryDependencyOptions(include_soft_package_references=True,
                                                     include_hard_package_references=True)
        return [str(d) for d in (ar.get_dependencies(package, opts) or []) if str(d).startswith("/Game/")]
    except Exception:
        return []


def scan(p):
    """Every asset under p["roots"] (default /Game), minus p["exclude"] folders.
    Returns {"assets": [{"path", "name", "cls", "folder", "deps"?}], "current_level"}."""
    ar = _registry()
    try:
        ar.scan_paths_synchronous(["/Game"], True)
    except Exception:
        pass
    exclude = [e.rstrip("/") + "/" for e in p.get("exclude", [])]
    out = []
    for root in p.get("roots") or ["/Game"]:
        for ad in ar.get_assets_by_path(root, recursive=True) or []:
            cls = _class_name(ad)
            package = str(ad.package_name)
            if any((package + "/").startswith(e) for e in exclude):
                continue
            item = {"path": package, "name": str(ad.asset_name), "cls": cls, "folder": str(ad.package_path)}
            if cls in DEPS_FOR:
                item["deps"] = _deps(ar, package)
            out.append(item)
    try:
        world = unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem).get_editor_world()
        cur = world.get_outermost().get_name() if world else ""
    except Exception:
        cur = ""
    return {"assets": out, "current_level": cur}


def _leave_level(paths):
    """Unreal can't rename the level that is open: save it and switch to a blank one first."""
    try:
        world = unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem).get_editor_world()
        cur = world.get_outermost().get_name() if world else ""
    except Exception:
        return
    if cur in paths:
        unreal.EditorLoadingAndSavingUtils.new_blank_map(False)


def move(p):
    """p["moves"]: [[asset path, destination folder, new name or ""]]. Renames in one batch (references kept),
    saves, then fixes the redirectors in the folders they left. Returns {"moved", "errors", "redirectors_left"}."""
    tools = unreal.AssetToolsHelpers.get_asset_tools()
    moves = p.get("moves", [])
    errors, data, done, sources = [], [], [], set()
    # Unreal's own Save dialog for unsaved work first (Cancel stops here); after that, everything unsaved is ours
    if not ue_level.save_changes_first():
        return {"moved": [], "errors": ["Cancelled in Unreal (unsaved changes): nothing was moved."],
                "redirectors_left": 0, "removed_folders": []}
    _leave_level({m[0] for m in moves})
    for src, folder, name in moves:
        src = src.split(".")[0]
        name = name or src.rsplit("/", 1)[-1]
        dst = folder.rstrip("/") + "/" + name
        if dst == src:
            continue
        if not eal.does_asset_exist(src):
            errors.append(f"{src}: not found in Unreal")
            continue
        if eal.does_asset_exist(dst):
            errors.append(f"{src}: {dst} already exists, left where it was")
            continue
        obj = eal.load_asset(src)
        if obj is None:
            errors.append(f"{src}: Unreal could not load it")
            continue
        eal.make_directory(folder)
        data.append(unreal.AssetRenameData(asset=obj, new_package_path=folder.rstrip("/"), new_name=name))
        done.append([src, dst])
        sources.add(src.rsplit("/", 1)[0])
    if data and not tools.rename_assets(data):
        errors.append("Unreal reported a problem renaming some assets (see the Output Log)")
    moved = [d for d in done if eal.does_asset_exist(d[1])]
    for d in done:
        if d not in moved:
            errors.append(f"{d[0]}: was not moved")
    unreal.EditorLoadingAndSavingUtils.save_dirty_packages(True, True)
    fix = fixup_redirectors({"folders": sorted(sources | set(p.get("fix_folders", []))), "keep": p.get("keep", [])})
    if p.get("sweep"):          # every other folder under /Game that holds no assets (old structure leftovers)
        try:
            tops = [str(s) for s in (_registry().get_sub_paths("/Game", False) or [])]
        except Exception:
            tops = []
        for f in tops:
            if f.rstrip("/") not in (p.get("keep") or []) and not f.startswith("/Game/__"):
                fix.setdefault("removed_folders", []).extend(remove_empty_folders(f, p.get("keep") or []))
    return {"moved": moved, "errors": errors + fix.get("errors", []), "redirectors_left": fix.get("left", 0),
            "removed_folders": fix.get("removed_folders", [])}


def _redirectors(folders):
    ar = _registry()
    out = []
    for f in folders:
        if not eal.does_directory_exist(f):
            continue
        for ad in ar.get_assets_by_path(f, recursive=True) or []:
            if _class_name(ad) == "ObjectRedirector":
                out.append(str(ad.package_name))
    return sorted(set(out))


def _redirector(package):
    """The redirector object itself (loading by path follows it to the moved asset instead)."""
    name = package.rsplit("/", 1)[-1]
    try:
        unreal.load_package(package)
    except Exception:
        eal.load_asset(package)
    try:
        o = unreal.find_object(None, f"{package}.{name}")
    except Exception:
        o = None
    cls = getattr(unreal, "ObjectRedirector", None)      # not exposed to Python in newer engines
    return o if isinstance(cls, type) and isinstance(o, cls) else None


def _drop_redirector(package, errors):
    """Everything that uses the redirector is loaded and saved (loading follows it, so they are saved pointing at
    the moved asset), then the redirector is deleted once nothing uses it."""
    def users():
        try:
            return [str(r) for r in eal.find_package_referencers_for_asset(package, False) or []]
        except Exception:
            return []
    for u in users():
        try:
            eal.load_asset(u)
            eal.save_asset(u, only_if_is_dirty=False)
        except Exception as e:  # noqa: BLE001
            errors.append(f"Save {u}: {e}")
    left = users()
    if left:
        errors.append(f"{package} is still used by {', '.join(left[:3])}")
        return
    try:
        eal.delete_asset(package)
    except Exception as e:  # noqa: BLE001
        errors.append(f"Delete {package}: {e}")


def fixup_redirectors(p):
    """Point everything at the moved assets and delete the redirectors in p["folders"] (default /Game); then
    remove folders left empty. Returns {"fixed", "left", "removed_folders", "errors"}."""
    folders = p.get("folders") or ["/Game"]
    tools = unreal.AssetToolsHelpers.get_asset_tools()
    paths = _redirectors(folders)
    errors = []
    fixup = getattr(tools, "fixup_referencers", None)    # missing in newer engines
    objs = [o for o in (_redirector(r) for r in paths) if o is not None] if fixup else []
    if objs:
        try:
            tools.fixup_referencers(objs, False, unreal.RedirectFixupMode.DELETE_FIXED_UP_REDIRECTORS)
        except Exception:
            try:
                tools.fixup_referencers(objs)
            except Exception as e:  # noqa: BLE001
                errors.append(f"Fix up redirectors: {e}")
        unreal.EditorLoadingAndSavingUtils.save_dirty_packages(True, True)
    for r in _redirectors(folders):        # what fixup_referencers didn't handle (or can't, where it's missing)
        _drop_redirector(r, errors)
    left = _redirectors(folders)
    removed = []
    for f in sorted(folders, key=len, reverse=True):
        removed += remove_empty_folders(f, p.get("keep") or [])
    # then the folders above them that are now empty too (up to /Game)
    for f in sorted(folders, key=len, reverse=True):
        parts = f.rstrip("/").split("/")
        for i in range(len(parts) - 1, 2, -1):
            up = "/".join(parts[:i])
            if up in (p.get("keep") or []) or up == "/Game":
                break
            try:
                if eal.does_directory_exist(up) and not eal.does_directory_have_assets(up, True):
                    if eal.delete_directory(up):
                        removed.append(up)
                        continue
            except Exception:
                pass
            break
    return {"fixed": len(paths) - len(left), "left": len(left), "left_paths": left[:50],
            "removed_folders": removed, "errors": errors}


def remove_empty_folders(folder, keep=()):
    """Delete folder and the folders under it that hold no assets (deepest first), except those in keep (the
    pipeline's own folders). Returns the removed ones."""
    removed = []
    if not eal.does_directory_exist(folder) or folder.rstrip("/") in ("/Game", ""):
        return removed
    try:
        subs = sorted(set(str(s) for s in (_registry().get_sub_paths(folder, True) or [])), key=len, reverse=True)
    except Exception:
        subs = []
    for f in subs + [folder]:
        if f.rstrip("/") in keep:
            continue
        try:
            if eal.does_directory_exist(f) and not eal.does_directory_have_assets(f, True):
                if eal.delete_directory(f):
                    removed.append(f)
        except Exception:
            pass
    return removed


def tag(p):
    """p["tags"]: {asset path: {key: value}}: Unreal metadata that marks adopted assets as pipeline assets."""
    errors = []
    for path, tags in (p.get("tags") or {}).items():
        try:
            a = eal.load_asset(path)
            for k, v in tags.items():
                eal.set_metadata_tag(a, k, str(v))
            eal.save_asset(path, False)
        except Exception as e:  # noqa: BLE001
            errors.append(f"{path}: {e}")
    return {"errors": errors}


def make_folders(p):
    for f in p.get("folders", []):
        eal.make_directory(f)
    return {}


FUNCS = {"content_scan": scan, "content_move": move, "content_fixup": fixup_redirectors, "content_tag": tag,
         "content_make_folders": make_folders}
