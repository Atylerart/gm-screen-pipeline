"""Changing a project's folder layout (GM's Screen > Settings > Folder Layout): plan the moves, move, fix links.

plan(root, old, new) lists every rename (work files first, then task folders, then the folders above them), so the
user can review it. apply() moves the files, rewrites the paths stored in asset.json / environment.json, saves the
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


def _entities(root, names):
    """[(kind, dir, name)] of every asset and environment, found with the given layout names."""
    out = []
    base = os.path.join(root, names["assets"])
    for cat in _dirs(base):
        for a in _dirs(os.path.join(base, cat)):
            d = os.path.join(base, cat, a)
            if os.path.isfile(os.path.join(d, model.ASSET_JSON)):
                out.append(("asset", d, a))
    envs = os.path.join(root, names["environments"])
    for env in _dirs(envs):
        ed = os.path.join(envs, env)
        if not os.path.isfile(os.path.join(ed, model.ENV_JSON)):
            continue
        for a in _dirs(os.path.join(ed, names["env_assets"])):
            d = os.path.join(ed, names["env_assets"], a)
            if os.path.isfile(os.path.join(d, model.ASSET_JSON)):
                out.append(("asset", d, a))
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
    for kind, d, name in ents:
        if kind != "asset":
            continue
        for t in model.ASSET_TASKS:
            folder = os.path.join(d, old[t])
            if t == "TEX":
                rename(folder, old["painter_file"].format(asset=name) + ".spp",
                       new["painter_file"].format(asset=name) + ".spp", "Painter project name")
            else:
                rename(folder, old["asset_file"].format(asset=name, task=t) + ".blend",
                       new["asset_file"].format(asset=name, task=t) + ".blend", "work file name")
        for t in model.ASSET_TASKS:
            rename(d, old[t], new[t], f"{model.TASK_LABELS[t]} folder")
        rename(d, old["ref"], new["ref"], "reference folder")
        rename(d, old["publish"], new["publish"], "publish folder")
    for kind, d, name in ents:
        if kind != "environment":
            continue
        for t in model.ENV_BLENDER_TASKS:
            label = model.env_task(t)[1].replace(" ", "")
            rename(os.path.join(d, old[t]), old["env_file"].format(env=name, task=label) + ".blend",
                   new["env_file"].format(env=name, task=label) + ".blend", "work file name")
            rename(d, old[t], new[t], f"{model.TASK_LABELS[t]} folder")
        rename(d, old["ref"], new["ref"], "reference folder")
        rename(d, old["publish"], new["publish"], "publish folder")
        rename(d, old["env_assets"], new["env_assets"], "the environment's own assets")
    lib_old = os.path.join(root, *old["asset_library"].split("/"))
    lib_new = os.path.join(root, *new["asset_library"].split("/"))
    if os.path.normcase(lib_old) != os.path.normcase(lib_new) and os.path.isfile(lib_old):
        moves.append({"src": lib_old, "dst": lib_new, "why": "Blender asset library"})
    rename(root, old["assets"], new["assets"], "shared assets folder")
    rename(root, old["environments"], new["environments"], "environments folder")
    for role, why in (("project_ref", "project reference folder"), ("documents", "documents folder"),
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
    """Every .blend in the asset and environment folders, Publish and hidden folders included only for publishes
    (their links matter too), staging folders skipped."""
    out = []
    for base in (os.path.join(root, names["assets"]), os.path.join(root, names["environments"])):
        for dp, dn, fn in os.walk(base):
            dn[:] = [d for d in dn if not d.startswith(".")]
            out += [os.path.join(dp, f) for f in fn if f.lower().endswith(".blend")]
    lib = os.path.join(root, *names["asset_library"].split("/"))
    if os.path.isfile(lib):
        out.append(lib)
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
