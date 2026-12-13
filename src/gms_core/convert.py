"""Convert: adopt an existing project (art on disk + an Unreal project) into the pipeline layout.

    1. scan_disk()      art files that are in no asset or environment yet
    2. build_plan()     group them (and the Unreal content, from gms_bridge.content.scan) into rows: one per asset,
                        environment or Blueprint, with where everything goes. The person reviews and edits the rows.
    3. apply_disk()     create the assets / environments and MOVE the files in (nothing is deleted or overwritten);
                        remap_job() then fixes the paths inside moved .blend files (Blender job)
    4. ue_payload()     what Unreal moves (gms_bridge.content.move: references kept, redirectors cleaned up)
    5. write_report()   <project>/.gmscreen/reports/convert-<time>.md: everything that moved and what was left alone

A row:
    {"id", "include", "kind": asset | environment | blueprint, "name", "category", "mesh_type",
     "files": [{"src", "task", "sub", "dst_name"}], "ue": [unreal items], "dest": Unreal folder (blueprint rows),
     "note"}
"""
import os
import re
import shutil
import time

from . import layout, model, project, relayout, structure, ue_paths
from .util import rel

MODEL_EXT = (".fbx", ".obj", ".abc", ".glb", ".gltf", ".usd", ".usda", ".usdc", ".usdz", ".ztl", ".zpr", ".ma",
             ".mb", ".max", ".c4d", ".3ds", ".dae", ".ply", ".stl")
ART_EXT = (".blend", ".spp", ".sbs", ".sbsar") + MODEL_EXT
SKIP_DIRS = {"__pycache__", "Saved", "Intermediate", "DerivedDataCache", "Binaries", "Build"}
# Words in a file name that say what it is, not which asset it is
NOISE = {"wip", "final", "low", "high", "lo", "hi", "lp", "hp", "mdl", "model", "mesh", "tex", "texture", "textures",
         "rig", "rigged", "rigging", "anim", "anims", "animation", "blockout", "layout", "bake", "baked", "uv", "uvs",
         "retopo", "sculpt", "export", "game", "old", "backup", "copy", "new", "temp", "tmp", "level", "env",
         "environment", "map", "scene", "ref", "reference"} | structure.SUFFIX_WORDS
ENV_WORDS = {"blockout", "layout", "level", "env", "environment", "map", "scene"}
ENV_FOLDERS = {"environments", "environment", "envs", "levels", "maps", "scenes"}
REF_FOLDERS = {"ref", "refs", "reference", "references", "concept", "concepts"}
CORE_WORDS = ("GameMode", "GameState", "PlayerController", "PlayerState", "GameInstance", "HUD", "Pawn",
              "Character", "SaveGame", "Subsystem")


# ---------------------------------------------------------------------------
# 1. Disk
# ---------------------------------------------------------------------------
def _ue_project_dirs(root):
    out = []
    for dp, dn, fn in os.walk(root):
        dn[:] = [d for d in dn if not d.startswith(".") and d not in SKIP_DIRS]
        if any(f.lower().endswith(".uproject") for f in fn):
            out.append(os.path.normpath(dp))
            dn[:] = []
    return out


def find_uprojects(folder, depth=4):
    """.uproject files in folder (a few levels down), nearest first."""
    out = []
    base = os.path.normpath(folder)
    for dp, dn, fn in os.walk(base):
        lvl = os.path.relpath(dp, base).count(os.sep) + (0 if dp == base else 1)
        dn[:] = [] if lvl >= depth else [d for d in dn if not d.startswith(".") and d not in SKIP_DIRS
                                         and d != "Content"]
        out += [os.path.join(dp, f) for f in fn if f.lower().endswith(".uproject")]
    return sorted(out, key=lambda p: (p.count(os.sep), p.lower()))


def scan_disk(root):
    """Art files (and images next to them) in the project that belong to no asset or environment yet. Skips hidden
    folders, the Unreal project, Publish folders and the project-wide Ref / Documents / Story folders."""
    root = os.path.normpath(root)
    lay = layout.load(root)
    skip = {os.path.normcase(os.path.join(root, n)) for n in (lay[r] for r in layout.PROJECT_FOLDER_ROLES)}
    skip |= {os.path.normcase(d) for d in _ue_project_dirs(root)}
    out = []
    for dp, dn, fn in os.walk(root):
        if model.entity_json_path(dp) and os.path.normcase(dp) != os.path.normcase(root):
            dn[:] = []          # a registered asset / environment: already in the pipeline
            continue
        dn[:] = [d for d in dn if not d.startswith(".") and d not in SKIP_DIRS
                 and os.path.normcase(os.path.join(dp, d)) not in skip]
        for f in fn:
            if f.lower().endswith(ART_EXT + model.IMAGE_EXT) and not f.startswith("."):
                out.append(os.path.join(dp, f))
    return sorted(out)


def unregistered_art(root):
    """Only the art files (no images): what Check structure reports."""
    return [f for f in scan_disk(root) if f.lower().endswith(ART_EXT)]


# ---------------------------------------------------------------------------
# 2. Plan
# ---------------------------------------------------------------------------
def words(stem):
    stem = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", stem)             # CamelCase -> Camel_Case
    return [w for w in re.split(r"[_\-\s.()\[\]]+", stem) if w]


def asset_name(stem):
    """Pipeline name from a file name: SM_old_barrel_v003_final -> OldBarrel ("" when nothing is left)."""
    s = stem
    for p in structure.PREFIXES:
        if s.upper().startswith(p.upper()):
            s = s[len(p):]
            break
    ws = [w for w in words(s) if w.lower() not in NOISE and not re.fullmatch(r"v?\d+", w.lower())]
    name = "".join(w[:1].upper() + w[1:] for w in ws)
    name = re.sub(r"[^A-Za-z0-9_]", "", name)
    if name and name[0].isdigit():
        name = "A" + name
    return name


def _is_env(path, root):
    ws = {w.lower() for w in words(os.path.splitext(os.path.basename(path))[0])}
    folders = {p.lower() for p in rel(os.path.dirname(path), root).replace("\\", "/").split("/")}
    return bool(ws & ENV_WORDS) or bool(folders & ENV_FOLDERS)


def guess_category(path_parts):
    """Category id from folder names (Props, characters, Weapon, ...), or ""."""
    labels = {}
    for cid, label, *_ in model.CATEGORIES:
        for v in (cid, label, label.replace(" ", "")):
            labels[v.lower()] = cid
            labels[v.lower() + "s"] = cid
            labels[v.lower() + "es"] = cid
    labels.update({"chars": "Character", "props": "Prop", "env_props": "Prop", "modular": "ModularKit",
                   "kits": "ModularKit", "plants": "Foliage", "trees": "Foliage", "buildings": "Architecture",
                   "materials": "Material", "decals": "Decal"})
    for p in reversed(path_parts):
        cid = labels.get(p.lower().replace(" ", ""))
        if cid:
            return cid
    return ""


def _task(path, env):
    ext = os.path.splitext(path)[1].lower()
    ws = {w.lower() for w in words(os.path.splitext(os.path.basename(path))[0])}
    folders = {p.lower() for p in re.split(r"[\\/]", os.path.dirname(path))}
    if ext in model.IMAGE_EXT:
        if folders & REF_FOLDERS:
            return "REF", ""
        return ("LAYOUT", "") if env else ("TEX", "Textures")
    if env:
        return ("BLOCKOUT" if "blockout" in ws else "LAYOUT"), ""
    if ext == ".spp":
        return "TEX", ""
    if ext in (".sbs", ".sbsar"):
        return "TEX", layout.TEX_DESIGNER_DIR
    if ext == ".blend":
        if ws & {"rig", "rigged", "rigging"}:
            return "RIG", ""
        if ws & {"anim", "anims", "animation"}:
            return "ANIM", ""
    return "MDL", ""


def build_plan(root, files, ue_items=None):
    """Rows for the Convert table (see the module doc)."""
    root = os.path.normpath(root)
    ue_items = [it for it in (ue_items or []) if not structure._skip(it["path"])]
    cr = ue_paths.content_root(root)
    existing = {os.path.basename(e["dir"]).lower(): e for e in structure.expected(root)}
    rows, by_key = [], {}

    def row_for(kind, name, src_path=""):
        k = (kind, name.lower())
        if k not in by_key:
            ex = existing.get(name.lower())
            parts = re.split(r"[\\/]", rel(os.path.dirname(src_path), root)) if src_path else []
            r = {"id": len(rows), "include": True, "kind": kind, "name": ex["name"] if ex else name,
                 "category": guess_category(parts) or "Prop", "mesh_type": "STATIC", "files": [], "ue": [],
                 "dest": "", "note": "adds to the existing " + kind if ex else ""}
            if ex and kind == "asset":
                r["category"] = model.entity_data(ex["dir"]).get("category", r["category"])
            rows.append(r)
            by_key[k] = r
        return by_key[k]

    art = [f for f in files if f.lower().endswith(ART_EXT)]
    images = [f for f in files if f.lower().endswith(model.IMAGE_EXT)]
    for f in sorted(art, key=lambda p: -os.path.getmtime(p) if os.path.exists(p) else 0):
        stem = os.path.splitext(os.path.basename(f))[0]
        name = asset_name(stem) or asset_name(os.path.basename(os.path.dirname(f)))
        if not name:
            continue
        env = _is_env(f, root)
        r = row_for("environment" if env else "asset", name, f)
        task, sub = _task(f, env)
        r["files"].append({"src": f, "task": task, "sub": sub, "dst_name": ""})
    # images follow the asset they are named after (T_Barrel_BC.png -> Barrel); others are left alone
    names = [r["name"] for r in rows]
    for f in images:
        stem = os.path.splitext(os.path.basename(f))[0]
        hit = _match(stem, names)
        if hit:
            r = next(x for x in rows if x["name"] == hit)
            task, sub = _task(f, r["kind"] == "environment")
            r["files"].append({"src": f, "task": task, "sub": sub, "dst_name": ""})
    # Unreal: items named after an asset go with it; levels named after an environment go with it
    assets = [r["name"] for r in rows if r["kind"] == "asset"]
    envs = [r["name"] for r in rows if r["kind"] == "environment"]
    pool = [it for it in ue_items if it["cls"] in structure.ASSET_CLASSES]
    # Unreal-only meshes become asset rows too (ticked off: they may be store / sample content)
    for it in pool:
        if it["cls"] in structure.MESH_CLASSES and not _match(it["name"], assets + list(existing_names(existing))):
            name = asset_name(it["name"])
            if name and name not in assets:
                parts = it["folder"].split("/")
                r = row_for("asset", name)
                r.update(include=False, category=guess_category(parts) or "Prop",
                         note="only in Unreal (tick it to adopt it)")
                assets.append(name)
    owned = structure.assign(pool, assets)
    taken = set()
    for name, items in owned.items():
        r = by_key[("asset", name.lower())]
        for it in items:
            if not _in_place(it, root, r):
                r["ue"].append(it)
            taken.add(it["path"])
            if it["cls"] == "SkeletalMesh":
                r["mesh_type"] = "SKELETAL"
                if r["category"] == "Prop":
                    r["category"] = "Character"
    for r in rows:
        if r["kind"] == "asset" and any(f["task"] in ("RIG", "ANIM") for f in r["files"]):
            r["mesh_type"] = "SKELETAL"
    for it in ue_items:
        if it["cls"] != "World" or it["path"] in taken:
            continue
        hit = _match(it["name"], envs)
        if hit:
            by_key[("environment", hit.lower())]["ue"].append(it)
        else:
            name = asset_name(it["name"])
            if not name or it["path"].startswith(cr + "/"):
                continue
            r = row_for("environment", name)
            r["ue"].append(it)
            r.update(include=False, note="level only in Unreal (tick it to make it an environment)")
            envs.append(name)
        taken.add(it["path"])
    # Blueprints that belong to no asset: to Core, UI or Blueprints
    starter = [cr + "/" + f for f in ("Core", "Blueprints", "UI")]
    for it in ue_items:
        if it["cls"] not in structure.BLUEPRINT_CLASSES or it["path"] in taken:
            continue
        if any(it["folder"] == s or it["folder"].startswith(s + "/") for s in starter):
            continue
        dest = "UI" if it["cls"] == "WidgetBlueprint" else \
            "Core" if any(w.lower() in it["name"].lower() for w in CORE_WORDS) else "Blueprints"
        r = {"id": len(rows), "include": True, "kind": "blueprint", "name": it["name"], "category": "",
             "mesh_type": "", "files": [], "ue": [it], "dest": dest, "note": it["path"]}
        rows.append(r)
    return [r for r in rows if r["files"] or r["ue"]]


def existing_names(existing):
    return [e["name"] for e in existing.values() if e["kind"] == "asset"]


def _match(stem, names):
    """The name a file / Unreal item belongs to (longest match), or ""."""
    k = structure.key(stem)
    best, best_len = "", 0
    for n in names:
        nk = structure.compact(structure.key(n))
        if nk and len(nk) > best_len and (structure.compact(k) == nk or structure._boundary(k, nk)):
            best, best_len = n, len(nk)
    return best


def _in_place(it, root, r):
    want = ue_paths.ue_dir_for(root, entity_dir(root, r))
    return it["folder"] == want and it["cls"] not in structure.MESH_CLASSES


def entity_dir(root, r):
    if r["kind"] == "environment":
        return model.env_dir_for(root, r["name"])
    existing = [d for d in model.iter_assets(root) if os.path.basename(d).lower() == r["name"].lower()]
    return existing[0] if existing else model.asset_dir_for(root, r["name"], r["category"])


def validate(rows):
    """Problems that stop Apply: bad names, two rows with the same name."""
    errs, seen = [], {}
    for r in rows:
        if not r["include"] or r["kind"] == "blueprint":
            continue
        e = model.validate_name(r["name"])
        if e:
            errs.append(f"{r['name']}: {e}")
        if r["kind"] == "asset" and r["category"] not in model.CATEGORY_IDS:
            errs.append(f"{r['name']}: pick a category")
        k = (r["kind"], r["name"].lower())
        if k in seen:
            errs.append(f"Two {r['kind']}s are named {r['name']}: rename one or untick it")
        seen[k] = r
    return errs


# ---------------------------------------------------------------------------
# 3. Disk moves
# ---------------------------------------------------------------------------
def _free(path):
    if not os.path.exists(path):
        return path
    base, ext = os.path.splitext(path)
    i = 2
    while os.path.exists(f"{base}_{i}{ext}"):
        i += 1
    return f"{base}_{i}{ext}"


def destination(root, r, f, used):
    """Where a file of a row goes. The newest .blend / .spp of a task gets the pipeline work file name; the rest
    keep their names next to it."""
    d = entity_dir(root, r)
    lay = layout.load(root)
    task, sub = f["task"], f["sub"]
    folder = os.path.join(d, lay.ref) if task == "REF" else lay.task_dir(d, task)
    if sub:
        folder = os.path.join(folder, sub)
    name = os.path.basename(f["src"])
    ext = os.path.splitext(name)[1].lower()
    work = ""
    if r["kind"] == "environment" and ext == ".blend":
        work = model.env_task_file(d, task, r["name"])
    elif r["kind"] == "asset" and ext == ".blend" and task in ("MDL", "RIG", "ANIM"):
        work = os.path.join(folder, f"{lay.asset_file(r['name'], task)}.blend")
    elif r["kind"] == "asset" and ext == ".spp" and not sub:
        work = os.path.join(folder, f"{lay.painter_file(r['name'])}.spp")
    if work and os.path.normcase(work) not in used and not os.path.exists(work):
        used.add(os.path.normcase(work))
        return work
    out = _free(os.path.join(folder, name))
    while os.path.normcase(out) in used:
        base, e = os.path.splitext(out)
        out = base + "_x" + e
    used.add(os.path.normcase(out))
    return out


def preview(root, rows):
    """[(row, [(src, dst)])] for the ticked rows: what apply_disk will do."""
    used, out = set(), []
    for r in rows:
        if r["include"] and r["kind"] != "blueprint":
            out.append((r, [(f["src"], destination(root, r, f, used)) for f in r["files"]]))
    return out


def apply_disk(root, rows, log=print, cancelled=lambda: False):
    """Create assets / environments and move the files in. Never overwrites, never deletes (empty source folders
    are removed). Returns {"moves": [{"src", "dst"}], "errors", "created"}."""
    root = os.path.normpath(root)
    moves, errors, created = [], [], []
    user = project.current_user(root) or None
    for r, pairs in preview(root, rows):
        if cancelled():
            errors.append("Cancelled part way: run Convert again to finish.")
            break
        d = entity_dir(root, r)
        try:
            if not model.entity_json_path(d):
                if r["kind"] == "environment":
                    model.create_env(root, r["name"], user=user)
                else:
                    model.create_asset(root, r["name"], r["category"], r["mesh_type"], user=user)
                created.append(d)
                log(f"Created {r['kind']} {r['name']}")
        except (ValueError, OSError) as e:
            errors.append(f"{r['name']}: {e}")
            continue
        for src, dst in pairs:
            if not os.path.isfile(src):
                continue
            try:
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                shutil.move(src, dst)
                moves.append({"src": src, "dst": dst})
                log(f"{rel(src, root)}  ->  {rel(dst, root)}")
            except OSError as e:
                errors.append(f"{src}: {e}")
        for task in {f["task"] for f in r["files"]} - {"REF"}:
            wf = model.existing_work_file(d, task)
            if wf:
                model.set_task(d, task, status="in_progress", file_path=wf)
    _remove_empty_dirs(root, {os.path.dirname(m["src"]) for m in moves})
    return {"moves": moves, "errors": errors, "created": created}


def _remove_empty_dirs(root, dirs):
    root = os.path.normcase(os.path.normpath(root))
    for d in sorted(dirs, key=len, reverse=True):
        cur = os.path.normpath(d)
        while os.path.normcase(cur).startswith(root + os.sep):
            try:
                if os.listdir(cur):
                    break
                os.rmdir(cur)
            except OSError:
                break
            cur = os.path.dirname(cur)


def remap_job(root, moves):
    """Blender job that fixes paths inside every .blend of the project after the moves (links, images,
    exporter paths), or None when no file moved."""
    if not moves:
        return None
    fn = relayout.mapper(moves)
    back = {os.path.normcase(m["dst"]): m["src"] for m in moves}
    files = relayout.blend_files(root, layout.read_names(root))
    return {"op": "remap_paths", "pairs": [[m["src"], fn(m["src"])] for m in moves],
            "files": [[f, back.get(os.path.normcase(f), f)] for f in files]}


# ---------------------------------------------------------------------------
# 4. Unreal moves
# ---------------------------------------------------------------------------
def ue_payload(root, rows):
    """{"moves": [[path, folder, name]], "tags": {...}, "folders": [...]} for gms_bridge.content (move + tag)."""
    cr = ue_paths.content_root(root)
    moves, tags = [], {}
    for r in rows:
        if not r["include"] or not r["ue"]:
            continue
        if r["kind"] == "blueprint":
            for it in r["ue"]:
                moves.append([it["path"], cr + "/" + r["dest"].strip("/"), ""])
            continue
        d = entity_dir(root, r)
        folder = ue_paths.ue_dir_for(root, d)
        if r["kind"] == "environment":
            levels = [it for it in r["ue"] if it["cls"] == "World"]
            for it in r["ue"]:
                name = r["name"] if (it["cls"] == "World" and len(levels) == 1) else ""
                moves.append([it["path"], folder, name])
            continue
        engine = model.engine_asset_name(r["name"], r["mesh_type"])
        ms = structure.mesh_rename(r["ue"], folder, engine)
        moves += ms
        for it in r["ue"]:
            if it["cls"] in structure.MESH_CLASSES:
                new_name = next((m[2] for m in ms if m[0] == it["path"] and m[2]), it["name"])
                tags[folder + "/" + new_name] = {"gms.asset": rel(d, root).replace("\\", "/"),
                                                 "gms.root": project.name(root)}
    folders = [cr + "/" + f for f in ue_paths.starter_folders(root)]
    return {"moves": moves, "tags": tags, "folders": folders}


# ---------------------------------------------------------------------------
# 5. Report
# ---------------------------------------------------------------------------
def write_report(root, rows, disk, ue=None, remap=None):
    d = os.path.join(root, layout.GMS_DIR, "reports")
    os.makedirs(d, exist_ok=True)
    path = os.path.join(d, time.strftime("convert-%Y%m%d-%H%M%S.md"))
    lines = [f"# Convert report: {project.name(root)}", "", time.strftime("%Y-%m-%d %H:%M"), ""]
    lines += ["## Files moved on disk", ""] + [f"- {rel(m['src'], root)} -> {rel(m['dst'], root)}"
                                               for m in disk.get("moves", [])] + [""]
    if disk.get("created"):
        lines += ["## Assets and environments created", ""] + [f"- {rel(c, root)}" for c in disk["created"]] + [""]
    if ue is not None:
        lines += ["## Moved in Unreal", ""] + [f"- {a} -> {b}" for a, b in ue.get("moved", [])] + [""]
        lines += [f"Redirectors left: {ue.get('redirectors_left', 0)}", ""]
        if ue.get("removed_folders"):
            lines += ["Empty Unreal folders removed: " + ", ".join(ue["removed_folders"]), ""]
    else:
        lines += ["Unreal was not changed (it was not open). Run Convert again with Unreal open.", ""]
    if remap is not None:
        lines += ["Blender links: " + ("fixed" if remap.get("ok") else "NOT fixed: " + str(remap.get("error"))), ""]
    left = [r for r in rows if not r["include"]]
    if left:
        lines += ["## Left alone (unticked)", ""] + [f"- {r['kind']} {r['name']}: "
                                                     + ", ".join([rel(f['src'], root) for f in r['files']]
                                                                 + [i['path'] for i in r['ue']]) for r in left] + [""]
    errs = disk.get("errors", []) + ((ue or {}).get("errors") or [])
    if errs:
        lines += ["## Problems", ""] + [f"- {e}" for e in errs] + [""]
    lines += ["Check in to version control to keep the conversion (the moves show as moved files)."]
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    return path
