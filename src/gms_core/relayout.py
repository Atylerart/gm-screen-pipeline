"""Changing a project's folder layout (GM's Screen > Settings > Folder Layout): plan the moves, move, fix links.

plan(root, old, new) lists every rename (work files first, then the folders inside assets, then the top folders), so
the user can review it. apply() moves the files, rewrites the paths stored in asset.json / environment.json, saves the
new layout.json, and hands the .blend files to a Blender job ("remap_paths") that fixes the links inside them.
"""
import os
import shutil

from . import layout, model
from .util import read_json, write_json


def _dirs(path):
    try:
        return sorted(n for n in os.listdir(path) if os.path.isdir(os.path.join(path, n)) and not n.startswith("."))
    except OSError:
        return []


def _assets_under(base, skip):
    out = []
    for dp, dn, fn in os.walk(base):
        if model.ASSET_JSON in fn:
            out.append(("asset", dp, os.path.basename(dp)))
            dn[:] = []
        else:
            dn[:] = sorted(d for d in dn if not d.startswith(".") and d.lower() not in skip)
    return out


def _entities(root, names):
    """[(kind, dir, name)] of every asset and environment, found with the given layout names."""
    out = []
    skip = {names[k].lower() for k in ("ref", "export", "animations")}
    for role in ("characters", "props", "materials"):
        out += _assets_under(os.path.join(root, names[role]), skip)
    envs = os.path.join(root, names["environments"])
    for env in _dirs(envs):
        ed = os.path.join(envs, env)
        if not os.path.isfile(os.path.join(ed, model.ENV_JSON)):
            continue
        for a in _dirs(ed):
            if a.lower() not in skip:
                out += _assets_under(os.path.join(ed, a), skip)
        out.append(("environment", ed, env))
    return out


def plan(root, old, new):
    """Moves [{"src", "dst", "why"}] that turn a project laid out with names `old` into one with `new` (full layout
    dicts). Inner items first, top folders last. Only reads."""
    root = os.path.normpath(root)
    moves = []

    def rename(parent, a, b, why):
        if a != b and os.path.exists(os.path.join(parent, a)):
            moves.append({"src": os.path.join(parent, a), "dst": os.path.join(parent, b), "why": why})

    ents = _entities(root, old)
    for kind, d, name in ents:          # Concept (assets and environments): the .blend and every painting
        a = old.get("concept_file", "{asset}_Concept").format(asset=name)
        b = new.get("concept_file", "{asset}_Concept").format(asset=name)
        if a == b:
            continue
        try:
            names = sorted(os.listdir(d))
        except OSError:
            names = []
        for n in names:
            stem, ext = os.path.splitext(n)
            if stem.lower().startswith(a.lower()) and ext.lower() in (".blend", ".psd", ".psb"):
                rename(d, n, b + stem[len(a):] + ext, "concept file name")
    for kind, d, name in ents:
        if kind != "asset":
            continue
        rename(os.path.join(d, old["animations"]), old["anim_file"].format(asset=name) + ".blend",
               new["anim_file"].format(asset=name) + ".blend", "animation file name")
        rename(d, old["asset_file"].format(asset=name) + ".blend", new["asset_file"].format(asset=name) + ".blend",
               "Blender file name")
        for role, why in (("sculpt_file", "sculpt file name"), ("rig_file", "rig file name")):
            rename(d, old[role].format(asset=name) + ".blend", new[role].format(asset=name) + ".blend", why)
        rename(d, old["painter_file"].format(asset=name) + ".spp", new["painter_file"].format(asset=name) + ".spp",
               "Painter project name")
        for role, why in (("ref", "reference folder"), ("export", "Export folder"),
                          ("animations", "animations folder")):
            rename(d, old[role], new[role], why)
    for kind, d, name in ents:
        if kind != "environment":
            continue
        for step in model.ENV_STEP.values():
            rename(d, old["env_file"].format(env=name, step=step) + ".blend",
                   new["env_file"].format(env=name, step=step) + ".blend", f"{step} file name")
        rename(d, old["ref"], new["ref"], "reference folder")
        rename(d, old["export"], new["export"], "Export folder")
    for role, why in (("characters", "characters folder"), ("props", "props folder"),
                      ("materials", "materials folder"), ("environments", "environments folder"),
                      ("project_ref", "project reference folder"), ("documents", "documents folder"),
                      ("story", "story folder")):
        rename(root, old[role], new[role], why)
    return moves


def mapper(moves):
    """fn(old absolute path) -> new absolute path, applying every move (longest match first, then the folders
    above it)."""
    pairs = [(os.path.normcase(os.path.normpath(m["src"])), os.path.normpath(m["dst"])) for m in moves]

    def one(path):
        p = os.path.normpath(path)
        key = os.path.normcase(p)
        best = None
        for src, dst in pairs:
            if (key == src or key.startswith(src + os.sep)) and (best is None or len(src) > len(best[0])):
                best = (src, dst)
        return p if best is None else best[1] + p[len(best[0]):]

    def fn(path):
        cur = path
        for _ in range(6):
            nxt = one(cur)
            if os.path.normcase(nxt) == os.path.normcase(cur):
                return nxt
            cur = nxt
        return cur
    return fn


def _rewrite_json_paths(json_path, entity_dir_old, fn):
    """Paths stored relative to the entity (task "file", exports) follow the moves."""
    data = read_json(json_path)
    if not data:
        return
    changed = [False]
    new_entity = fn(entity_dir_old)

    def fix(v):
        if isinstance(v, str) and ("/" in v or "\\" in v) and not v.startswith("/Game"):
            old_abs = os.path.normpath(os.path.join(entity_dir_old, v))
            new_abs = fn(old_abs)
            if os.path.normcase(new_abs) != os.path.normcase(old_abs):
                changed[0] = True
                return os.path.relpath(new_abs, new_entity).replace("\\", "/")
            return v
        if isinstance(v, dict):
            return {k: fix(x) for k, x in v.items()}
        if isinstance(v, list):
            return [fix(x) for x in v]
        return v
    new = fix(data)
    if changed[0]:
        write_json(json_path, new)


def blend_files(root, names):
    """Every .blend in the asset and environment folders (hidden folders skipped)."""
    out = []
    for base in [os.path.join(root, names[r]) for r in layout.ENTITY_ROOT_ROLES]:
        for dp, dn, fn in os.walk(base):
            dn[:] = [d for d in dn if not d.startswith(".")]
            out += [os.path.join(dp, f) for f in fn if f.lower().endswith(".blend")]
    return sorted(out)


def _unmap(new_path, moves, fn):
    """Old location of a file that moved with its folder."""
    best = None
    n = os.path.normcase(os.path.normpath(new_path))
    for m in moves:
        dst = os.path.normpath(fn(m["src"]))
        key = os.path.normcase(dst)
        if (n == key or n.startswith(key + os.sep)) and (best is None or len(key) > len(best[0])):
            best = (key, m["src"], dst)
    if best is None:
        return new_path
    return os.path.normpath(best[1] + os.path.normpath(new_path)[len(best[2]):])


def apply(root, old, new, moves, log=print, remap_blend=None, cancelled=lambda: False):
    """Move, rewrite json paths, save layout.json, fix .blend links (remap_blend(job) runs the Blender job; None
    skips it). Returns {"ok", "moved", "errors", "remap"}."""
    root = os.path.normpath(root)
    fn = mapper(moves)
    errors, moved = [], 0
    for kind, d, _name in _entities(root, old):
        _rewrite_json_paths(os.path.join(d, model.ASSET_JSON if kind == "asset" else model.ENV_JSON), d, fn)
    for m in moves:
        if cancelled():
            errors.append("Cancelled part way. Open Settings > Folder Layout and apply again to finish.")
            break
        src, dst = m["src"], m["dst"]
        if not os.path.exists(src):
            continue
        if os.path.exists(dst):
            errors.append(f"{dst} already exists; {src} was not moved.")
            continue
        try:
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.move(src, dst)
            moved += 1
            log(f"{os.path.relpath(src, root)}  ->  {os.path.relpath(dst, root)}")
        except OSError as e:
            errors.append(f"{src}: {e}")
    if errors:
        return {"ok": False, "moved": moved, "errors": errors, "remap": None}
    layout.save(root, new, replaced=old)
    remap = None
    if remap_blend is not None and moves:
        files = blend_files(root, new)
        old_of = {os.path.normcase(fn(m["src"])): m["src"] for m in moves if m["src"].lower().endswith(".blend")}
        job = {"op": "remap_paths", "pairs": [[m["src"], fn(m["src"])] for m in moves],
               "files": [[f, old_of.get(os.path.normcase(f)) or _unmap(f, moves, fn)] for f in files]}
        log(f"Fixing links inside {len(files)} Blender file(s)…")
        remap = remap_blend(job)
    return {"ok": True, "moved": moved, "errors": [], "remap": remap}
