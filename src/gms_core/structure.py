"""Check structure: compare the project's folders with Unreal's Content and list every mismatch, with the fix.

Unreal must mirror Explorer (see ue_paths): every asset's meshes, materials, textures, animations and Blueprints in
<content root>/<its folder on disk>, every environment's level in <content root>/Maps/<Env>/L_<Env>. This module is
pure: the Unreal half lists the Content (gms_bridge.content.scan) and applies the moves (content.move), which keep
references and clean up redirectors.

An issue is a dict:
    code      misplaced | level | orphan | redirectors | unregistered | not_in_ue
    title     one line for the list;  detail: what it means and what Fix does
    entity    the asset / environment folder ("" when none)
    moves     [[Unreal path, destination folder, new name or ""]]  (Fix moves them)
    fixup     [Unreal folders]  (Fix cleans up redirectors there)
    action    "" | "convert" | "update_unreal"  (Fix asks the app to do this instead)
"""
import os
import re

from . import layout, model, project, ue_paths
from .util import rel

# Unreal naming prefixes (UE style guide) and suffix words that don't belong to an asset's name
PREFIXES = ("SM_", "SK_", "SKM_", "S_", "MI_", "MIC_", "M_", "MF_", "T_", "BP_", "ABP_", "WBP_", "A_", "AM_", "AS_",
            "BS_", "PA_", "PHYS_", "SKEL_", "L_", "LV_", "Map_", "NS_", "FX_")
SUFFIX_WORDS = {"bc", "basecolor", "albedo", "diffuse", "d", "n", "normal", "nrm", "orm", "arm", "r", "roughness",
                "m", "metallic", "ao", "e", "emissive", "h", "height", "mask", "opacity", "skeleton", "physicsasset",
                "physics", "inst", "mat", "material"}
MESH_CLASSES = ("StaticMesh", "SkeletalMesh")
BLUEPRINT_CLASSES = ("Blueprint", "AnimBlueprint", "WidgetBlueprint")
ASSET_CLASSES = MESH_CLASSES + ("Skeleton", "PhysicsAsset", "AnimSequence", "AnimMontage", "AnimBlueprint",
                                "BlendSpace", "Material", "MaterialInstanceConstant", "Texture2D", "Blueprint")
# Unreal folders that never hold project content
SKIP_UE = ("/Game/Developers", "/Game/Collections", "/Game/__ExternalActors__", "/Game/__ExternalObjects__")


def key(name):
    """Lower-case name without Unreal prefixes and map / helper suffixes: SM_Barrel_01 -> barrel_01,
    T_Barrel_BC -> barrel, MI_Barrel -> barrel."""
    n = name
    for p in PREFIXES:
        if n.upper().startswith(p.upper()):
            n = n[len(p):]
            break
    parts = [x for x in re.split(r"[_\-\s.]+", n) if x]
    while len(parts) > 1 and parts[-1].lower() in SUFFIX_WORDS:
        parts.pop()
    return "_".join(parts).lower()


def compact(k):
    return k.replace("_", "")


def assign(items, names):
    """{name: [items]}: each Unreal item goes to the name its key starts with (longest name wins, so Barrel_Large
    items don't go to Barrel). Blueprints also go to the asset whose mesh they use. Items that match nothing are
    left out."""
    keys = sorted(((compact(key(n)), n) for n in names), key=lambda t: -len(t[0]))
    out = {n: [] for n in names}
    mesh_owner = {}
    for it in items:
        k = compact(key(it["name"]))
        for nk, n in keys:
            if nk and (k == nk or (k.startswith(nk) and _boundary(key(it["name"]), nk))):
                out[n].append(it)
                if it["cls"] in MESH_CLASSES:
                    mesh_owner[it["path"]] = n
                break
    taken = {it["path"] for v in out.values() for it in v}
    for it in items:
        if it["cls"] in BLUEPRINT_CLASSES and it["path"] not in taken:
            owners = {mesh_owner[d] for d in it.get("deps", []) if d in mesh_owner}
            if len(owners) == 1:
                out[owners.pop()].append(it)
    return out


def _boundary(k, nk):
    """True when the compacted key nk ends at a word boundary of k (barrel matches barrel_metal, not barrels)."""
    acc = ""
    for part in k.split("_"):
        acc += part
        if acc == nk:
            return True
        if len(acc) > len(nk):
            return False
    return False


def expected(root):
    """[{"kind", "dir", "name", "ue_dir", "level"?}] for every asset and environment."""
    out = []
    for d in model.iter_envs(root):
        out.append({"kind": "environment", "dir": d, "name": os.path.basename(d), "ue_dir": ue_paths.ue_dir_for(root, d),
                    "level": ue_paths.env_level(root, d)})
    for d in model.iter_assets(root):
        data = model.entity_data(d)
        out.append({"kind": "asset", "dir": d, "name": os.path.basename(d), "ue_dir": ue_paths.ue_dir_for(root, d),
                    "engine_name": ue_paths.asset_engine_name(dict(data, name=os.path.basename(d)))})
    return out


def _skip(path):
    return any(path == s or path.startswith(s + "/") for s in SKIP_UE)


def _same_kind(cls, engine_name):
    """False for a static mesh when the asset's name is SK_ (it was changed to skeletal: its SM_ mesh stays as it
    is until the SK_ one replaces it by hand), and the other way round."""
    if engine_name.startswith("SK_"):
        return cls != "StaticMesh"
    if engine_name.startswith("SM_"):
        return cls != "SkeletalMesh"
    return True


def mesh_rename(items, folder, engine_name):
    """[src, folder, new name] for an asset's Unreal items: the one mesh is renamed to the pipeline name
    (SM_<Asset> / SK_<Asset>) so publishes reimport into it; everything else keeps its name."""
    meshes = [it for it in items if it["cls"] in MESH_CLASSES]
    out = []
    for it in items:
        name = ""
        if len(meshes) == 1 and it is meshes[0] and it["name"] != engine_name and \
                _same_kind(it["cls"], engine_name):
            name = engine_name
        if it["folder"] != folder or name:
            out.append([it["path"], folder, name])
    return out


def check(root, ue_items, disk_files=None):
    """Every mismatch between the project and Unreal. ue_items: content.scan()["assets"]; disk_files: unregistered
    files (convert.unsorted_files), or None to skip that check."""
    items = [it for it in ue_items if not _skip(it["path"])]
    exp = expected(root)
    issues = []
    cr = ue_paths.content_root(root)
    assets = [e for e in exp if e["kind"] == "asset"]
    envs = [e for e in exp if e["kind"] == "environment"]
    owned = assign([it for it in items if it["cls"] in ASSET_CLASSES], [e["name"] for e in assets])
    by_folder_entity = {}
    for e in assets:
        mine = owned.get(e["name"], [])
        # an asset's items that already sit inside another entity's folder belong to that one
        mine = [it for it in mine if not _inside_other(it["folder"], e["ue_dir"], exp)]
        by_folder_entity[e["dir"]] = mine
        moves = mesh_rename(mine, e["ue_dir"], e["engine_name"])
        if moves:
            issues.append({"code": "misplaced", "entity": e["dir"], "moves": moves, "fixup": [], "action": "",
                           "title": f"{e['name']}: {len(moves)} Unreal item(s) outside {e['ue_dir']}",
                           "detail": "Fix moves them into the asset's folder (references kept, redirectors cleaned "
                                     "up):\n" + "\n".join(f"{m[0]}  ->  {m[1]}/{m[2] or m[0].rsplit('/', 1)[-1]}"
                                                         for m in moves)})
        if not any(it["cls"] in MESH_CLASSES for it in mine) and _has_publish(e["dir"]):
            issues.append({"code": "not_in_ue", "entity": e["dir"], "moves": [], "fixup": [], "action": "update_unreal",
                           "title": f"{e['name']}: published, but not in Unreal",
                           "detail": f"No {e['engine_name']} in Unreal. Fix imports it from the Export folder."})
    levels = [it for it in items if it["cls"] == "World"]
    for e in envs:
        want = e["level"]
        if any(it["path"] == want for it in levels):
            continue
        names = {compact(key(e["name"])), compact(key(want.rsplit("/", 1)[1]))}
        hits = [it for it in levels if compact(key(it["name"])) in names]
        if len(hits) == 1:
            m = [hits[0]["path"], want.rsplit("/", 1)[0], want.rsplit("/", 1)[1]]
            issues.append({"code": "level", "entity": e["dir"], "moves": [m], "fixup": [], "action": "",
                           "title": f"{e['name']}: level is at {hits[0]['path']}",
                           "detail": f"Fix moves it to {want} (actors and references kept)."})
    # Unreal content in the mirrored folders with no asset / environment on disk
    lay = layout.load(root)
    mirrored = [cr + "/" + lay[r] for r in layout.ENTITY_ROOT_ROLES]
    known = [e["ue_dir"] for e in exp]
    stray = {}
    for it in items:
        f = it["folder"]
        if it["cls"] == "ObjectRedirector" or not any(f == m or f.startswith(m + "/") for m in mirrored):
            continue
        if any(f == k or f.startswith(k + "/") for k in known):
            continue
        stray.setdefault(f, []).append(it["path"])
    for f, paths in sorted(stray.items()):
        issues.append({"code": "orphan", "entity": "", "moves": [], "fixup": [], "action": "convert",
                       "title": f"{f}: in Unreal, but no folder in Explorer",
                       "detail": f"{len(paths)} item(s) with no asset or environment on disk ({os.path.normpath(ue_paths.disk_for_ue_dir(root, f))}). "
                                 "Fix opens Convert, which can make them pipeline assets; or delete them in Unreal.\n"
                                 + "\n".join(paths[:20])})
    redirs = sorted({it["folder"] for it in items if it["cls"] == "ObjectRedirector"})
    if redirs:
        n = sum(1 for it in items if it["cls"] == "ObjectRedirector")
        issues.append({"code": "redirectors", "entity": "", "moves": [], "fixup": redirs, "action": "",
                       "title": f"{n} redirector(s) left over from moves",
                       "detail": "Fix points everything that uses them at the real assets and deletes them:\n"
                                 + "\n".join(redirs[:20])})
    if disk_files:
        issues.append({"code": "unregistered", "entity": "", "moves": [], "fixup": [], "action": "convert",
                       "title": f"{len(disk_files)} file(s) in Explorer outside the pipeline folders",
                       "detail": "Fix opens Convert, which moves art into assets and environments and everything "
                                 "else into the reference / documents folders.\n"
                                 + "\n".join(rel(f, root) for f in disk_files[:20])})
    return issues


def _inside_other(folder, own_ue_dir, exp):
    if folder == own_ue_dir or folder.startswith(own_ue_dir + "/"):
        return False
    return any(folder == e["ue_dir"] or folder.startswith(e["ue_dir"] + "/") for e in exp
               if e["ue_dir"] != own_ue_dir and not own_ue_dir.startswith(e["ue_dir"] + "/"))


def _has_publish(entity_dir):
    return bool((model.entity_data(entity_dir).get("publish") or {}).get("mesh"))


def fix_payload(issues):
    """The Unreal half of fixing the chosen issues: {"moves", "fix_folders"}."""
    moves, folders = [], []
    for i in issues:
        moves += i.get("moves", [])
        folders += i.get("fixup", [])
    return {"moves": moves, "fix_folders": sorted(set(folders))}


def summary(root):
    """One line for the window: project name and content root."""
    return f"{project.name(root)}: Unreal folders under {ue_paths.content_root(root)}"
