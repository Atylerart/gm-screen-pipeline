"""Convert, second half: carry out a reviewed plan (gms_core.convert builds it). Moves files on disk, remaps paths
inside .blend files, builds the Unreal move list, and writes the report."""
import os
import shutil
import time

from . import layout, model, project, relayout, structure, ue_paths
from .util import rel
from .convert import DOC_EXT, JUNK_FILES, entity_dir, type_dest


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
    lay = layout.load(root)
    if r["kind"] == "files":
        role = "documents" if f["src"].lower().endswith(DOC_EXT) else "project_ref"
        out = _free(os.path.join(root, lay[role], rel(f["src"], root)))
        while os.path.normcase(out) in used:
            base, e = os.path.splitext(out)
            out = base + "_x" + e
        used.add(os.path.normcase(out))
        return out
    d = entity_dir(root, r)
    task, sub = f["task"], f["sub"]
    if task == "REF":
        folder = os.path.join(d, lay.ref)
    elif task == "ANIM":
        folder = os.path.join(d, lay.animations)
    else:
        folder = d
    if sub:
        folder = os.path.join(folder, sub)
    name = os.path.basename(f["src"])
    ext = os.path.splitext(name)[1].lower()
    work = ""
    if r["kind"] == "environment" and ext == ".blend":
        step = model.ENV_STEP.get(task, "Blockout")
        work = os.path.join(d, f"{lay.env_file(r['name'], step)}.blend")
    elif r["kind"] == "asset" and ext == ".blend" and task == "MDL":
        work = os.path.join(d, f"{lay.asset_file(r['name'])}.blend")
    elif r["kind"] == "asset" and ext == ".blend" and task == "RIG":
        work = os.path.join(d, f"{lay.rig_file(r['name'])}.blend")
    elif r["kind"] == "asset" and ext == ".blend" and task == "ANIM":
        work = os.path.join(folder, f"{lay.anim_file(r['name'])}.blend")
    elif r["kind"] == "asset" and ext == ".spp" and not sub:
        work = os.path.join(d, f"{lay.painter_file(r['name'])}.spp")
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
        if r["include"] and r["kind"] not in ("blueprint", "unreal") and not (r["kind"] == "files" and
                                                                           r["dest"] == "leave"):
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
        if r["kind"] == "files":
            for src, dst in pairs:
                _move(src, dst, root, moves, errors, log)
            continue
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
            _move(src, dst, root, moves, errors, log)
        for task in {f["task"] for f in r["files"]} - {"REF"}:
            wf = model.existing_work_file(d, task)
            if wf:
                model.set_task(d, task, status="in_progress", file_path=wf)
    _remove_empty_dirs(root, {os.path.dirname(m["src"]) for m in moves})
    return {"moves": moves, "errors": errors, "created": created}


def _move(src, dst, root, moves, errors, log):
    if not os.path.isfile(src):
        return
    try:
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.move(src, dst)
        moves.append({"src": src, "dst": dst})
        log(f"{rel(src, root)}  ->  {rel(dst, root)}")
    except OSError as e:
        errors.append(f"{src}: {e}")


def _remove_empty_dirs(root, dirs):
    """Remove folders the moves emptied (and the ones above them), up to the project folder. Windows' Thumbs.db /
    desktop.ini and macOS' .DS_Store don't count: they go with the folder. The pipeline's own top folders stay."""
    keep = {os.path.normcase(os.path.join(root, n)) for n in layout.read_names(root).values()}
    root = os.path.normcase(os.path.normpath(root))
    for d in sorted(dirs, key=len, reverse=True):
        cur = os.path.normpath(d)
        while os.path.normcase(cur).startswith(root + os.sep) and os.path.normcase(cur) not in keep:
            try:
                left = os.listdir(cur)
                if any(n.lower() not in JUNK_FILES for n in left):
                    break
                for n in left:
                    os.remove(os.path.join(cur, n))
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
        if r["kind"] == "unreal":
            if r["dest"] == "leave":
                continue
            for it in r["ue"]:
                below = it["folder"][len(r["name"]):].strip("/")       # keep its sub-folders
                moves.append([it["path"], "/".join(x for x in (cr, type_dest(it), below) if x), ""])
            continue
        d = entity_dir(root, r)
        folder = ue_paths.ue_dir_for(root, d)
        if r["kind"] == "environment":
            levels = [it for it in r["ue"] if it["cls"] == "World"]
            maps = ue_paths.default_level(root, d).rsplit("/", 1)[0]          # levels go to Maps/<Env>
            for it in r["ue"]:
                name = r["name"] if (it["cls"] == "World" and len(levels) == 1) else ""
                moves.append([it["path"], maps if it["cls"] == "World" else folder, name])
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
    return {"moves": moves, "tags": tags, "folders": folders, "keep": [cr] + folders, "sweep": True}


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
