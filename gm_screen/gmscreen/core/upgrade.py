"""Upgrade a Game project made by GM's Screen 1.0-1.5 (folder layout 1) to layout 2.

Layout 1                                        Layout 2
  Library/<Cat>/<Asset>/                          Assets/<Cat>/<Asset>/
    00_Ref/                                         Ref/
    MDL/<Asset>_MDL_v003.blend (+ v001, v002)       MDL/<Asset>_MDL.blend (older versions: MDL/_OldVersions/)
    Export/                                         .local/Export/       (per person, not checked in)
    TEX/Export/                                     .local/Textures/     (per person, not checked in)
  Environments/<Env>/                             Environments/<Env>/
    Unique/<Asset>/                                 Assets/<Asset>/
    00_Ref/  Export/                                Ref/  .local/Export/
    Blockout/<Env>_Blockout_v002.blend              Blockout/<Env>_Blockout.blend
  AssetLibrary/<Project>_Library.blend            .pipeline/BlenderAssetLibrary.blend

Rules:
- Only offered when detect() finds layout 1 content (a project made by an older GM's Screen). New and already
  upgraded projects never see it: .gmscreen/project.json gets "layout": 2.
- plan() only reads; the user reviews the list; apply() does it. Moves go through Plastic (cm move) so the history
  follows the files; per-person folders are un-versioned (cm remove --nodisk) and listed in ignore.conf.
- .blend files link each other (layouts link assets, refs on image planes, exporter paths). After the moves a
  background Blender rewrites those paths (op "remap_paths" of the Game Art Setup add-on), using the file's old
  location to resolve its relative paths.
- Unreal keeps working: its gms.asset tags with Library/... paths are translated (roundtrip.upgraded_rel_paths).
"""
import json
import os
import shutil

from . import pipeline_core as pc
from . import plastic
from .util import read_json, write_json

GMS_DIR = ".gmscreen"
PROJECT_JSON = "project.json"
OLD_VERSIONS_DIR = "_OldVersions"
OLD_LIBRARY_DIR = "AssetLibrary"
NEW_LIBRARY_DIR = ".pipeline"
NEW_LIBRARY_FILE = "BlenderAssetLibrary.blend"
IGNORE_RULES = [pc.LOCAL_DIR]


def _config_path(root):
    return os.path.join(root, GMS_DIR, PROJECT_JSON)


def layout_of(root):
    return int((read_json(_config_path(root), {}) or {}).get("layout") or 1)


def mark_upgraded(root):
    cfg = read_json(_config_path(root), {}) or {}
    cfg["layout"] = pc.LAYOUT_VERSION
    write_json(_config_path(root), cfg)


def _dirs(path):
    try:
        return sorted(d for d in os.listdir(path) if os.path.isdir(os.path.join(path, d)) and not d.startswith("."))
    except OSError:
        return []


def _files(path):
    try:
        return sorted(f for f in os.listdir(path) if os.path.isfile(os.path.join(path, f)))
    except OSError:
        return []


def _asset_dirs_layout1(root):
    """[(asset_dir, in_env)] of layout 1 asset folders (Library/<Cat>/<Asset>, Environments/<Env>/Unique/<Asset>)
    and layout 2 folders that still hold layout 1 content."""
    out = []
    for base in (os.path.join(root, pc.OLD_LIBRARY_DIR), os.path.join(root, pc.LIBRARY_DIR)):
        for cat in _dirs(base):
            for a in _dirs(os.path.join(base, cat)):
                d = os.path.join(base, cat, a)
                if os.path.isfile(os.path.join(d, pc.ASSET_JSON)):
                    out.append((d, False))
    for env in _dirs(os.path.join(root, pc.ENV_DIR)):
        for sub in (pc.OLD_ENV_UNIQUE_DIR, pc.ENV_UNIQUE_DIR):
            for a in _dirs(os.path.join(root, pc.ENV_DIR, env, sub)):
                d = os.path.join(root, pc.ENV_DIR, env, sub, a)
                if os.path.isfile(os.path.join(d, pc.ASSET_JSON)):
                    out.append((d, True))
    return out


def detect(root):
    """True when a Game project still has layout 1 folders or files. Reads folder listings only (run it off the
    UI thread: on a network drive this can take a few seconds)."""
    cfg = read_json(_config_path(root), {}) or {}
    if (cfg.get("mode") or pc.MODE_GAME) != pc.MODE_GAME or int(cfg.get("layout") or 1) >= pc.LAYOUT_VERSION:
        return False
    return bool(plan(root)["moves"])


# ---------------------------------------------------------------------------
# Plan
# ---------------------------------------------------------------------------
def _versioned(folder, stem):
    """[(version, file name)] of layout 1 <stem>_v###.<ext> files in folder, ascending."""
    out = []
    for f in _files(folder):
        low = f.lower()
        if low.startswith(stem.lower() + "_"):
            m = pc.VERSION_RE.search(f)
            if m:
                out.append((int(m.group(1)), f))
    return sorted(out)


def _task_file_moves(folder, stem, moves, why):
    """Newest <stem>_v###.<ext> -> <stem>.<ext>; older ones -> _OldVersions/."""
    by_ext = {}
    for v, f in _versioned(folder, stem):
        by_ext.setdefault(os.path.splitext(f)[1].lower(), []).append((v, f))
    for ext, vs in by_ext.items():
        target = os.path.join(folder, stem + ext)
        if os.path.exists(target):
            newest = []
            older = vs
        else:
            newest, older = vs[-1:], vs[:-1]
        for _v, f in newest:
            moves.append({"src": os.path.join(folder, f), "dst": target, "why": why + ": newest version becomes "
                          "the work file"})
        for _v, f in older:
            moves.append({"src": os.path.join(folder, f), "dst": os.path.join(folder, OLD_VERSIONS_DIR, f),
                          "why": why + ": older version (kept; delete it whenever you like)", "old_version": True})


def _entity_moves(d, name, task_stems, moves):
    """Moves inside one asset or environment folder (paths at their layout 1 location)."""
    if os.path.isdir(os.path.join(d, pc.OLD_REF_DIR)) and not os.path.exists(os.path.join(d, pc.REF_DIR)):
        moves.append({"src": os.path.join(d, pc.OLD_REF_DIR), "dst": os.path.join(d, pc.REF_DIR),
                      "why": "reference images folder renamed"})
    if os.path.isdir(os.path.join(d, pc.OLD_EXPORT_DIR)):
        moves.append({"src": os.path.join(d, pc.OLD_EXPORT_DIR), "dst": pc.export_dir(d), "local": True,
                      "why": "your exports move out of the checked-in files (Publish is the team's copy)"})
    old_tex = os.path.join(d, "TEX", pc.OLD_TEX_EXPORT_DIR)
    if os.path.isdir(old_tex):
        moves.append({"src": old_tex, "dst": pc.tex_export_dir(d), "local": True,
                      "why": "Painter's texture exports move out of the checked-in files"})
    for folder, stem in task_stems:
        _task_file_moves(os.path.join(d, folder), stem, moves, f"{name} {folder}")


def plan(root):
    """{"moves": [{src, dst, why, local?, old_version?}] in the order apply() runs them, "blend_files": [...]}.
    Inner moves come first (at layout 1 paths), then the top-level folder moves."""
    root = os.path.normpath(root)
    moves, top = [], []
    for d, _in_env in _asset_dirs_layout1(root):
        data = read_json(os.path.join(d, pc.ASSET_JSON), {}) or {}
        name = data.get("name") or os.path.basename(d)
        stems = [(pc.TASK_DIRS[t], f"{name}_{t}") for t in pc.ASSET_TASKS if t != "TEX"]
        _entity_moves(d, name, stems, moves)
    for env in _dirs(os.path.join(root, pc.ENV_DIR)):
        d = os.path.join(root, pc.ENV_DIR, env)
        if not os.path.isfile(os.path.join(d, pc.ENV_JSON)):
            continue
        stems = [(t[2], f"{env}_{t[1].replace(' ', '')}") for t in pc.ENV_TASKS if t[4] == "blender"]
        _entity_moves(d, env, stems, moves)
        old_u, new_u = os.path.join(d, pc.OLD_ENV_UNIQUE_DIR), os.path.join(d, pc.ENV_UNIQUE_DIR)
        if os.path.isdir(old_u):
            if os.path.exists(new_u):
                for a in _dirs(old_u):
                    top.append({"src": os.path.join(old_u, a), "dst": os.path.join(new_u, a),
                                "why": f"{env}: assets used only here live in Assets"})
            else:
                top.append({"src": old_u, "dst": new_u, "why": f"{env}: assets used only here live in Assets"})
    old_lib, new_lib = os.path.join(root, pc.OLD_LIBRARY_DIR), os.path.join(root, pc.LIBRARY_DIR)
    if os.path.isdir(old_lib):
        if not os.path.exists(new_lib):
            top.append({"src": old_lib, "dst": new_lib, "why": "the asset folders: Library is now Assets"})
        else:
            for cat in _dirs(old_lib):
                src, dst = os.path.join(old_lib, cat), os.path.join(new_lib, cat)
                if not os.path.exists(dst):
                    top.append({"src": src, "dst": dst, "why": "the asset folders: Library is now Assets"})
                else:
                    for a in _dirs(src):
                        top.append({"src": os.path.join(src, a), "dst": os.path.join(dst, a),
                                    "why": "the asset folders: Library is now Assets"})
    blib = os.path.join(root, OLD_LIBRARY_DIR)
    if os.path.isdir(blib):
        for f in _files(blib):
            if f.lower().endswith("_library.blend"):
                top.append({"src": os.path.join(blib, f), "dst": os.path.join(root, NEW_LIBRARY_DIR, NEW_LIBRARY_FILE),
                            "why": "the generated Blender asset library moves to the hidden .pipeline folder"})
        if os.path.isdir(os.path.join(blib, ".cache")):
            top.append({"src": os.path.join(blib, ".cache"), "dst": os.path.join(root, NEW_LIBRARY_DIR, ".cache"),
                        "why": "the asset library's cache"})
        top.append({"src": blib, "dst": "", "why": "the old AssetLibrary folder, once empty", "remove_if_empty": True})
    return {"moves": moves + top}


def path_mapper(moves):
    """fn(old absolute path) -> new absolute path, applying every move (longest matching source first) and the
    top-level folder moves on top of the inner ones."""
    pairs = [(os.path.normcase(os.path.normpath(m["src"])), os.path.normpath(m["dst"]))
             for m in moves if m.get("dst")]

    def one(path):
        p = os.path.normpath(path)
        key = os.path.normcase(p)
        best = None
        for src, dst in pairs:
            if key == src or key.startswith(src + os.sep):
                if best is None or len(src) > len(best[0]):
                    best = (src, dst)
        if best is None:
            return p
        return best[1] + p[len(best[0]):]

    def fn(path):
        cur = path
        for _ in range(4):            # inner move, then the folder above it moving
            nxt = one(cur)
            if os.path.normcase(nxt) == os.path.normcase(cur):
                return nxt
            cur = nxt
        return cur
    return fn


# ---------------------------------------------------------------------------
# Apply
# ---------------------------------------------------------------------------
def _rewrite_json_paths(json_path, entity_dir_old, mapper):
    """Paths stored relative to the entity in asset.json / environment.json (task "file", exports)."""
    data = read_json(json_path)
    if not data:
        return False
    changed = [False]

    def fix(v):
        if isinstance(v, str) and ("/" in v or "\\" in v) and not v.startswith("/Game"):
            old_abs = os.path.normpath(os.path.join(entity_dir_old, v))
            new_abs = mapper(old_abs)
            if os.path.normcase(new_abs) != os.path.normcase(old_abs):
                # the entity folder itself moves too: express the result relative to its new place
                new_rel = os.path.relpath(new_abs, mapper(entity_dir_old)).replace("\\", "/")
                changed[0] = True
                return new_rel
            return v
        if isinstance(v, dict):
            return {k: fix(x) for k, x in v.items()}
        if isinstance(v, list):
            return [fix(x) for x in v]
        return v
    new = fix(data)
    if changed[0]:
        write_json(json_path, new)
    return changed[0]


def _move(m, log):
    src, dst = m["src"], m["dst"]
    if m.get("remove_if_empty"):
        try:
            if os.path.isdir(src) and not os.listdir(src):
                plastic.remove(src) if plastic.enabled(src) else os.rmdir(src)
                log(f"Removed empty {src}")
        except OSError:
            pass
        return
    if not os.path.exists(src):
        log(f"skip (gone): {src}")
        return
    if os.path.exists(dst) and not os.path.isdir(dst):
        log(f"skip (target exists): {dst}")
        return
    if m.get("local"):
        if plastic.enabled(src):
            plastic.untrack(src)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        if os.path.isdir(dst):            # merge into an existing .local folder
            for f in os.listdir(src):
                if not os.path.exists(os.path.join(dst, f)):
                    shutil.move(os.path.join(src, f), os.path.join(dst, f))
            shutil.rmtree(src, ignore_errors=True)
        else:
            shutil.move(src, dst)
    elif plastic.enabled(src):
        plastic.move(src, dst)
    else:
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.move(src, dst)
    log(f"{os.path.relpath(src, m.get('_root', os.path.dirname(src)))}  ->  "
        f"{os.path.relpath(dst, m.get('_root', os.path.dirname(dst)))}")


def blend_files(root):
    """Every .blend in the Game folders (Assets, Environments), skipping Publish and staging copies."""
    out = []
    for base in (os.path.join(root, pc.LIBRARY_DIR), os.path.join(root, pc.ENV_DIR)):
        for dp, dn, fn in os.walk(base):
            dn[:] = [d for d in dn if d not in (pc.PUBLISH_DIR, OLD_VERSIONS_DIR) and not d.startswith(".")]
            out += [os.path.join(dp, f) for f in fn if f.lower().endswith(".blend")]
    return sorted(out)


def apply(root, moves, log=print, cancelled=lambda: False, remap_blend=None, after_moves=None):
    """Run the planned moves, fix stored paths, add ignore rules, mark the project upgraded.
    remap_blend(job) -> result: runs the Blender path remap (None: skipped, the caller reports it).
    Returns {"ok", "moved", "errors", "remap": result or None}."""
    root = os.path.normpath(root)
    mapper = path_mapper(moves)
    errors, moved = [], 0
    # 1. paths stored in the json files, while everything is still at its old place
    for d, _in_env in _asset_dirs_layout1(root):
        _rewrite_json_paths(os.path.join(d, pc.ASSET_JSON), d, mapper)
    for env in _dirs(os.path.join(root, pc.ENV_DIR)):
        d = os.path.join(root, pc.ENV_DIR, env)
        if os.path.isfile(os.path.join(d, pc.ENV_JSON)):
            _rewrite_json_paths(os.path.join(d, pc.ENV_JSON), d, mapper)
    # 2. the moves (inner first, then the folders above them)
    old_blends = {}
    for m in moves:
        if m.get("dst") and m["src"].lower().endswith(".blend"):
            old_blends[os.path.normcase(mapper(m["src"]))] = m["src"]
    for m in moves:
        if cancelled():
            errors.append("Cancelled: the project is half upgraded. Run Upgrade project again to finish it.")
            break
        m = dict(m, _root=root)
        try:
            _move(m, log)
            moved += 1
        except (OSError, plastic.PlasticError) as e:
            errors.append(f"{m['src']}: {e}")
            log(f"ERROR {m['src']}: {e}")
    if after_moves is not None and not errors:
        after_moves()              # e.g. switch to the new folder names before the .blend files are listed
    # 3. never check in per-person files
    if plastic.enabled(root):
        added = plastic.ensure_ignore_rules(root, IGNORE_RULES)
        if added:
            log("ignore.conf: added " + ", ".join(added))
    # 4. links inside .blend files
    remap = None
    if remap_blend is not None and not errors:
        files = blend_files(root)
        pairs = [[m["src"], mapper(m["src"])] for m in moves if m.get("dst")]
        olds = {}
        for f in files:
            # where this file was before (its relative paths were written from there)
            olds[f] = old_blends.get(os.path.normcase(f)) or _unmap(f, moves, mapper)
        job = {"op": "remap_paths", "files": [[f, olds[f]] for f in files], "pairs": pairs}
        log(f"Fixing links inside {len(files)} Blender file(s)…")
        remap = remap_blend(job)
    if not errors:
        mark_upgraded(root)
        for d in pc.ensure_project_folders(root):
            log(f"Created {os.path.relpath(d, root)}/")
    return {"ok": not errors, "moved": moved, "errors": errors, "remap": remap}


def _unmap(new_path, moves, mapper):
    """Old location of a file that moved with its folder (inverse of mapper for folder moves)."""
    best = None
    for m in moves:
        if not m.get("dst") or m.get("local"):
            continue
        dst = os.path.normpath(mapper(m["src"]))
        key = os.path.normcase(dst)
        n = os.path.normcase(os.path.normpath(new_path))
        if n == key or n.startswith(key + os.sep):
            if best is None or len(key) > len(best[0]):
                best = (key, m["src"], dst)
    if best is None:
        return new_path
    return os.path.normpath(best[1] + os.path.normpath(new_path)[len(best[2]):])


def summary(moves):
    """Counts for the review dialog."""
    return {"folders": sum(1 for m in moves if m.get("dst") and not os.path.splitext(m["src"])[1]),
            "work_files": sum(1 for m in moves if m["src"].lower().endswith((".blend", ".spp")) and
                              not m.get("old_version") and NEW_LIBRARY_DIR not in m.get("dst", "")),
            "old_versions": sum(1 for m in moves if m.get("old_version")),
            "local": sum(1 for m in moves if m.get("local"))}


def to_json(moves):
    return json.dumps(moves, indent=1)


# ---------------------------------------------------------------------------
# Folder layout changes (Settings > Folder Layout)
# ---------------------------------------------------------------------------
def _entity_dirs(root):
    """[(kind, dir, name)] with the layout in use now: assets (shared + per environment) and environments."""
    out = []
    base = os.path.join(root, pc.LIBRARY_DIR)
    for cat in _dirs(base):
        for a in _dirs(os.path.join(base, cat)):
            d = os.path.join(base, cat, a)
            if os.path.isfile(os.path.join(d, pc.ASSET_JSON)):
                out.append(("asset", d, a))
    for env in _dirs(os.path.join(root, pc.ENV_DIR)):
        ed = os.path.join(root, pc.ENV_DIR, env)
        if not os.path.isfile(os.path.join(ed, pc.ENV_JSON)):
            continue
        for a in _dirs(os.path.join(ed, pc.ENV_UNIQUE_DIR)):
            d = os.path.join(ed, pc.ENV_UNIQUE_DIR, a)
            if os.path.isfile(os.path.join(d, pc.ASSET_JSON)):
                out.append(("asset", d, a))
        out.append(("environment", ed, env))
    return out


def _rename(moves, parent, old, new, why):
    if old != new and os.path.exists(os.path.join(parent, old)):
        moves.append({"src": os.path.join(parent, old), "dst": os.path.join(parent, new), "why": why})


def plan_layout_change(root, old, new):
    """Moves that turn a project laid out with names `old` into one laid out with `new` (both full layout
    dicts). Inner items first (files, then task folders, then entity folders), top folders last. Only reads."""
    root = os.path.normpath(root)
    keep = dict(pc.LAYOUT)
    moves = []
    try:
        pc.apply_layout(old)
        ents = _entity_dirs(root)
        for kind, d, name in ents:
            if kind == "asset":
                for t in pc.ASSET_TASKS:
                    folder = os.path.join(d, old[t])
                    if t == "TEX":
                        _rename(moves, folder, old["painter_file"].format(asset=name) + ".spp",
                                new["painter_file"].format(asset=name) + ".spp", "Painter project name")
                    else:
                        _rename(moves, folder, old["asset_file"].format(asset=name, task=t) + ".blend",
                                new["asset_file"].format(asset=name, task=t) + ".blend", "work file name")
                for t in pc.ASSET_TASKS:
                    _rename(moves, d, old[t], new[t], f"{pc.TASK_LABELS[t]} folder")
                _rename(moves, d, old["ref"], new["ref"], "reference folder")
                _rename(moves, d, old["publish"], new["publish"], "publish folder")
        for kind, d, name in ents:
            if kind != "environment":
                continue
            for t in ("BLOCKOUT", "LAYOUT"):
                lbl = pc.env_task(t)[1].replace(" ", "")
                _rename(moves, os.path.join(d, old[t]), old["env_file"].format(env=name, task=lbl) + ".blend",
                        new["env_file"].format(env=name, task=lbl) + ".blend", "work file name")
                _rename(moves, d, old[t], new[t], f"{pc.TASK_LABELS[t]} folder")
            _rename(moves, d, old["ref"], new["ref"], "reference folder")
            _rename(moves, d, old["publish"], new["publish"], "publish folder")
            _rename(moves, d, old["env_assets"], new["env_assets"], "the environment's own assets")
        lib_old = os.path.join(root, *old["asset_library"].split("/"))
        lib_new = os.path.join(root, *new["asset_library"].split("/"))
        if os.path.normcase(lib_old) != os.path.normcase(lib_new) and os.path.isfile(lib_old):
            moves.append({"src": lib_old, "dst": lib_new, "why": "Blender asset library"})
        _rename(moves, root, old["assets"], new["assets"], "shared assets folder")
        _rename(moves, root, old["environments"], new["environments"], "environments folder")
        for role, why in (("project_ref", "project reference folder"), ("documents", "documents folder"),
                          ("story", "story folder")):
            _rename(moves, root, old.get(role, pc.DEFAULT_LAYOUT[role]), new[role], why)
    finally:
        pc.apply_layout(keep)
    return {"moves": moves}


def apply_layout_change(root, old, new, moves, log=print, cancelled=lambda: False, remap_blend=None,
                        check_in=True):
    """Move the files, save the new layout, fix .blend links, then (in Plastic) check it all in as one
    changeset so the whole team switches at once. Returns apply()'s result (+ "changeset")."""
    from .publish import LAYOUT_TAG
    root = os.path.normpath(root)
    in_plastic = plastic.enabled(root)

    def switch():
        pc.save_layout(root, new, previous=old)
        pc.use_layout(root)
    pc.apply_layout(old)
    try:
        res = apply(root, moves, log, cancelled, remap_blend, after_moves=switch)
    finally:
        pc.use_layout(root)
    if not res["ok"] and not moves:
        return res
    if res["ok"] and not moves:
        switch()
    res["changeset"] = 0
    if res["ok"] and in_plastic and check_in:
        try:
            log("Checking in the new layout for the team…")
            res["changeset"] = plastic.checkin_all_changes(
                root, f"{LAYOUT_TAG} folder layout changed", also_add=[os.path.join(root, GMS_DIR, pc.LAYOUT_FILE)])
            log(f"Checked in as cs:{res['changeset']}")
        except plastic.PlasticError as e:
            res["errors"].append(f"Check-in failed: {e}. Check in the moves and .gmscreen/layout.json together.")
            res["ok"] = False
    return res
