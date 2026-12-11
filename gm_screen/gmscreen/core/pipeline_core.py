"""pipeline_core: the pipeline rules shared by GM's Screen and the DCC add-ons.

Pure Python, standard library only, no bpy / Qt. Single file so the Blender add-ons (Game Art Setup,
Shot Setup) and the Painter plugin can ship a copy of it. GM's Screen owns this file; bump CORE_VERSION
when rules change.

Game projects (relative to the project root; default names, a project can rename them in .gmscreen/layout.json):
  Assets/<Category>/<Asset>/asset.json, Ref, MDL, TEX/{Bake,.pipeline[,Designer]}, [RIG, ANIM], Publish/<TASK>
  Environments/<Env>/environment.json, Ref, Blockout, Layout, Assets/<Asset>/..., Publish
  .pipeline/BlenderAssetLibrary.blend; per-person exports in <asset>/.local (not checked in)
  One work file per task (<Asset>_<TASK>.blend, <Asset>.spp); Plastic keeps the history.
  (environment tasks: Blockout and Layout are Blender files; Set Dressing, Lighting and Polish happen in the
  environment's Unreal level)

VFX projects (the root can be any folder; see the VFX section at the end):
  <SHOT>/shot.json, Source/, [EffectName]/, <Effect>/effect.json, CG/<Task>/Output, Comp/Output, Delivery
  Assets/<Type>/<Asset>/asset.json, Ref, Publish, <Task>/
"""
import json
import os
import re
import sys
from datetime import datetime, timezone

CORE_VERSION = 4
SCHEMA_VERSION = 1

BLENDER_PROJECT_MARKER = ".blender_project"
# Game project layout 2 (GM's Screen 1.6). Layout 1 names are kept below for the Upgrade project step.
LAYOUT_VERSION = 2
LIBRARY_DIR = "Assets"                   # <root>/Assets/<Category>/<Asset>: the asset work folders
ENV_DIR = "Environments"
ENV_BLOCKOUT_DIR = "Blockout"
ENV_LAYOUT_DIR = "Layout"
ENV_UNIQUE_DIR = "Assets"                # <Env>/Assets/<Asset>: assets used only in this environment
ASSET_JSON = "asset.json"
ENV_JSON = "environment.json"
REF_DIR = "Ref"
LOCAL_DIR = ".local"                     # per-person output (exports for Live in Unreal); never checked in
EXPORT_DIR = LOCAL_DIR + "/Export"       # relative to the asset folder (also used as Blender //../.local/Export)
TEX_BAKE_DIR = "Bake"
TEX_EXPORT_DIR = "../" + LOCAL_DIR + "/Textures"   # relative to TEX/: Painter's T_ texture exports
PUBLISH_DIR = "Publish"
# Layout 1 (GM's Screen 1.0-1.5)
OLD_LIBRARY_DIR = "Library"
OLD_ENV_UNIQUE_DIR = "Unique"
OLD_REF_DIR = "00_Ref"
OLD_EXPORT_DIR = "Export"
OLD_TEX_EXPORT_DIR = "Export"
CURRENT_VERSION = 1_000_000              # sort key of an unversioned work file (newer than any _v### file)
TEX_DESIGNER_DIR = "Designer"
PIPELINE_DIR = ".pipeline"
THUMBNAIL_FILE = "thumbnail.png"

# Environment tasks in pipeline order: (id, label, folder inside the environment, short code, app).
# Blockout and Layout are Blender work files (<Env>_Blockout_v001.blend, <Env>_Layout_v001.blend). Set Dressing,
# Lighting and Polish are done in Unreal, in the environment's level; they have no folder here.
ENV_TASKS = [
    ("BLOCKOUT", "Blockout",     ENV_BLOCKOUT_DIR, "BLK", "blender"),
    ("LAYOUT",   "Layout",       ENV_LAYOUT_DIR,   "LAY", "blender"),
    ("DRESSING", "Set Dressing", "",               "DRS", "unreal"),
    ("LIGHTING", "Lighting",     "",               "LGT", "unreal"),
    ("POLISH",   "Polish",       "",               "POL", "unreal"),
]
ENV_TASK_IDS = [t[0] for t in ENV_TASKS]
ENV_BLENDER_TASKS = [t[0] for t in ENV_TASKS if t[4] == "blender"]
ENV_UNREAL_TASKS = [t[0] for t in ENV_TASKS if t[4] == "unreal"]

# Task id -> folder inside the asset or environment.
ASSET_TASKS = ["MDL", "TEX", "RIG", "ANIM"]
TASK_DIRS = {"MDL": "MDL", "TEX": "TEX", "RIG": "RIG", "ANIM": "ANIM"}
TASK_DIRS.update({t[0]: t[2] for t in ENV_TASKS if t[2]})
TASK_ORDER = ASSET_TASKS + ENV_TASK_IDS

# ---------------------------------------------------------------------------
# Folder layout: every folder / file name above can be changed per project in <root>/.gmscreen/layout.json
# (GM's Screen > Settings > Folder Layout). Path code reads the module values (LIBRARY_DIR, TASK_DIRS, ...)
# at call time; use_layout() / _ensure() put the open project's names in place.
# ---------------------------------------------------------------------------
LAYOUT_FILE = "layout.json"
# role: (default, what it is, kind). kind: "top" = folder in the project root, "entity" = folder inside every
# asset / environment, "task" = a task's folder, "file" = file name pattern, "path" = path in the project.
LAYOUT_ROLES = [
    ("assets",        "Assets",        "Shared assets (one folder per category, then per asset)", "top"),
    ("environments",  "Environments",  "Environments (one folder each)", "top"),
    ("project_ref",   "Ref",           "Project reference (mood boards, concept art, style guides)", "top"),
    ("documents",     "Documents",     "Project documents (design docs, schedules, briefs)", "top"),
    ("story",         "Story",         "Story (script, storyboards, lore)", "top"),
    ("env_assets",    "Assets",        "Inside an environment: the assets only it uses", "entity"),
    ("ref",           "Ref",           "Reference images (in every asset and environment)", "entity"),
    ("publish",       "Publish",       "Published files (what Unreal and the asset library use)", "entity"),
    ("MDL",           "MDL",           "Modeling task folder", "task"),
    ("TEX",           "TEX",           "Texturing task folder (Painter / Designer files)", "task"),
    ("RIG",           "RIG",           "Rigging task folder", "task"),
    ("ANIM",          "ANIM",          "Animation task folder", "task"),
    ("BLOCKOUT",      "Blockout",      "Environment Blockout task folder", "task"),
    ("LAYOUT",        "Layout",        "Environment Layout task folder", "task"),
    ("asset_file",    "{asset}_{task}", "Asset work file name ({asset}, {task}; the extension is added)", "file"),
    ("env_file",      "{env}_{task}",  "Environment work file name ({env}, {task} = Blockout / Layout)", "file"),
    ("painter_file",  "{asset}",       "Painter project name ({asset}; .spp is added)", "file"),
    ("asset_library", ".pipeline/BlenderAssetLibrary.blend", "Blender asset library file (generated)", "path"),
]
DEFAULT_LAYOUT = {r[0]: r[1] for r in LAYOUT_ROLES}
LAYOUT = dict(DEFAULT_LAYOUT)            # the names in use now
_layout_state = {"root": None, "mtime": None, "checked": 0.0, "misses": {}}


def validate_layout(names):
    """List of problems (empty = fine) with a layout dict."""
    errs = []
    bad = re.compile(r'[<>:"|?*\\]')
    for role, default, what, kind in LAYOUT_ROLES:
        v = str(names.get(role, "")).strip()
        if not v:
            errs.append(f"{what}: can't be empty (it is required).")
            continue
        if bad.search(v) or v.startswith(("/", ".")) and kind != "path" or ".." in v.split("/"):
            errs.append(f"{what}: '{v}' has characters that can't be in a folder or file name.")
        if kind in ("top", "entity", "task") and "/" in v:
            errs.append(f"{what}: '{v}' must be a single folder name (no /).")
        if kind == "file":
            need = {"asset_file": ["{asset}", "{task}"], "env_file": ["{env}", "{task}"],
                    "painter_file": ["{asset}"]}[role]
            for n in need:
                if n not in v:
                    errs.append(f"{what}: must contain {n}.")
            try:
                v.format(asset="A", env="E", task="T")
            except (KeyError, IndexError, ValueError):
                errs.append(f"{what}: only {{asset}}, {{env}} and {{task}} can be used in braces.")
        if kind == "path" and not v.lower().endswith(".blend"):
            errs.append(f"{what}: must end in .blend.")
    tops = [str(names.get(r[0], "")).strip().lower() for r in LAYOUT_ROLES if r[3] == "top"]
    tops = [t for t in tops if t]
    if len(set(tops)) != len(tops):
        errs.append("The top folders (Assets, Environments, Ref, Documents, Story) need different names.")
    inside = [names.get(r) for r in ("env_assets", "ref", "publish", "BLOCKOUT", "LAYOUT")]
    if len(set(inside)) != len(inside):
        errs.append("Inside an environment, Assets, Ref, Publish, Blockout and Layout need different names.")
    inside = [names.get(r) for r in ("ref", "publish", "MDL", "TEX", "RIG", "ANIM")]
    if len(set(inside)) != len(inside):
        errs.append("Inside an asset, Ref, Publish and the task folders need different names.")
    return errs


def apply_layout(names):
    """Put a layout's names into the module values every path function uses."""
    g = globals()
    lay = dict(DEFAULT_LAYOUT)
    lay.update({k: str(v).strip() for k, v in (names or {}).items() if k in DEFAULT_LAYOUT and str(v).strip()})
    if validate_layout(lay):
        lay = dict(DEFAULT_LAYOUT)        # a broken file never breaks the tools: fall back to the defaults
    LAYOUT.clear()
    LAYOUT.update(lay)
    g["LIBRARY_DIR"] = lay["assets"]
    g["ENV_DIR"] = lay["environments"]
    g["ENV_UNIQUE_DIR"] = lay["env_assets"]
    g["REF_DIR"] = lay["ref"]
    g["PUBLISH_DIR"] = lay["publish"]
    g["ENV_BLOCKOUT_DIR"] = lay["BLOCKOUT"]
    g["ENV_LAYOUT_DIR"] = lay["LAYOUT"]
    for t in ASSET_TASKS + ["BLOCKOUT", "LAYOUT"]:
        TASK_DIRS[t] = lay[t]
    for i, t in enumerate(ENV_TASKS):
        if t[2]:
            ENV_TASKS[i] = (t[0], t[1], lay[t[0]], t[3], t[4])
    return lay


def read_layout(root):
    """The layout names saved for a project (defaults for anything missing)."""
    lay = dict(DEFAULT_LAYOUT)
    data = read_json(os.path.join(root, ".gmscreen", LAYOUT_FILE), {}) if root else {}
    if isinstance(data, dict):
        lay.update({k: v for k, v in (data.get("names") or data).items() if k in DEFAULT_LAYOUT and v})
    return lay


def previous_layouts(root):
    """Names the project used before (newest last): old Unreal tags and links can still be translated."""
    data = read_json(os.path.join(root, ".gmscreen", LAYOUT_FILE), {}) if root else {}
    return [p for p in (data.get("previous") or []) if isinstance(p, dict)] if isinstance(data, dict) else []


def save_layout(root, names, previous=None):
    """Write the project's layout. previous: the names it replaces (kept as history)."""
    hist = previous_layouts(root)
    if previous and previous != names:
        hist = (hist + [{k: previous.get(k) for k in DEFAULT_LAYOUT}])[-10:]
    write_json(os.path.join(root, ".gmscreen", LAYOUT_FILE),
               {"schema": 1, "names": {k: names[k] for k in DEFAULT_LAYOUT if k in names}, "previous": hist})


PROJECT_FOLDER_ROLES = ("project_ref", "documents", "story")   # plain folders at the project root (Game)


def project_folders(root):
    """[(role, description, path)] of the plain project folders (Ref, Documents, Story by default)."""
    _ensure(os.path.join(root, ".gmscreen"))
    what = {r[0]: r[2] for r in LAYOUT_ROLES}
    return [(r, what[r], os.path.join(root, LAYOUT[r])) for r in PROJECT_FOLDER_ROLES]


def ensure_project_folders(root):
    """Create the top folders of a Game project that are missing (new projects, and projects made before they
    existed). Returns the folders it created."""
    made = []
    _ensure(os.path.join(root, ".gmscreen"))
    for role in ("assets", "environments") + PROJECT_FOLDER_ROLES:
        d = os.path.join(root, LAYOUT[role])
        if not os.path.isdir(d):
            try:
                os.makedirs(d, exist_ok=True)
                made.append(d)
            except OSError:
                pass
    return made


def use_layout(root):
    """Use this project's folder layout from now on (GM's Screen does this when it opens a project)."""
    path = os.path.join(root, ".gmscreen", LAYOUT_FILE) if root else ""
    try:
        mt = os.path.getmtime(path) if path else None
    except OSError:
        mt = None
    apply_layout(read_layout(root) if root else None)
    _layout_state["previous"] = previous_layouts(root) if root else []
    _layout_state.update(root=os.path.normcase(os.path.normpath(root)) if root else None, mtime=mt,
                         checked=_now_mono())
    return LAYOUT


def _now_mono():
    import time
    return time.monotonic()


def _ensure(path):
    """Make sure the layout of the project holding path is in use (add-ons, Unreal bridge, publisher: they
    work on whatever file is open). Cheap when nothing changed: one string compare, a stat every 5 s."""
    if not path:
        return
    p = os.path.normcase(os.path.normpath(os.path.abspath(path)))
    st = _layout_state
    if st["root"] and (p == st["root"] or p.startswith(st["root"] + os.sep)):
        if _now_mono() - st["checked"] > 5.0:
            st["checked"] = _now_mono()
            try:
                mt = os.path.getmtime(os.path.join(st["root"], ".gmscreen", LAYOUT_FILE))
            except OSError:
                mt = None
            if mt != st["mtime"]:
                use_layout(st["root"])
        return
    d = p if os.path.isdir(p) else os.path.dirname(p)
    if d in st["misses"]:
        return
    probe = d
    for _ in range(12):
        if os.path.isdir(os.path.join(probe, ".gmscreen")) or os.path.isdir(os.path.join(probe, BLENDER_PROJECT_MARKER)):
            use_layout(probe)
            return
        parent = os.path.dirname(probe)
        if parent == probe:
            break
        probe = parent
    st["misses"][d] = True


def task_dir(entity_dir, task):
    """Folder of a task inside an asset or environment."""
    _ensure(entity_dir)
    return os.path.join(entity_dir, TASK_DIRS[task])


def asset_file_stem(name, task):
    return LAYOUT["asset_file"].format(asset=name, task=task)


def env_file_stem(env, task):
    label = (env_task(task)[1] if task in ENV_TASK_IDS else task).replace(" ", "")
    return LAYOUT["env_file"].format(env=env, task=label)


def asset_library_file(root):
    _ensure(root)
    return os.path.join(root, *LAYOUT["asset_library"].split("/"))

TASK_LABELS = {"MDL": "Modeling", "TEX": "Texturing", "RIG": "Rigging", "ANIM": "Animation"}
TASK_LABELS.update({t[0]: t[1] for t in ENV_TASKS})

# (id, label, default mesh type, tasks, makes a model .blend)
CATEGORIES = [
    ("Character",    "Character",    "SKELETAL", ["MDL", "TEX", "RIG", "ANIM"], True),
    ("Weapon",       "Weapon",       "STATIC",   ["MDL", "TEX"],               True),
    ("Vehicle",      "Vehicle",      "STATIC",   ["MDL", "TEX"],               True),
    ("Prop",         "Prop",         "STATIC",   ["MDL", "TEX"],               True),
    ("Foliage",      "Foliage",      "STATIC",   ["MDL", "TEX"],               True),
    ("Rock",         "Rock",         "STATIC",   ["MDL", "TEX"],               True),
    ("Architecture", "Architecture", "STATIC",   ["MDL", "TEX"],               True),
    ("ModularKit",   "Modular Kit",  "STATIC",   ["MDL", "TEX"],               True),
    ("Terrain",      "Terrain",      "STATIC",   ["MDL", "TEX"],               True),
    ("Decal",        "Decal",        "STATIC",   ["TEX"],                      False),
    ("Material",     "Material",     "STATIC",   ["TEX"],                      False),
    ("VFXMesh",      "VFX Mesh",     "STATIC",   ["MDL", "TEX"],               True),
    ("Lighting",     "Lighting",     "STATIC",   [],                           False),
]
CATEGORY_IDS = [c[0] for c in CATEGORIES]
TEXTURE_SIZES = [512, 1024, 2048, 4096]
TEXEL_DENSITY_TARGET = 512

# Task statuses: ShotGrid set + Kitsu "Retake". (id, label, short code, colour)
STATUSES = [
    ("not_started", "Not Started", "wtg", "#6b7280"),
    ("ready",       "Ready",       "rdy", "#14b8a6"),
    ("wip",         "In Progress", "ip",  "#3b82f6"),
    ("review",      "Review",      "rev", "#f59e0b"),
    ("retake",      "Retake",      "ret", "#ef4444"),
    ("approved",    "Approved",    "apr", "#22c55e"),
    ("on_hold",     "On Hold",     "hld", "#a855f7"),
    ("omitted",     "Omitted",     "omt", "#52525b"),
]
# VFX adds Delivered after Approved (the effect went out to the client).
DELIVERED = ("delivered", "Delivered", "dlv", "#15803d")
VFX_STATUSES = STATUSES[:6] + [DELIVERED] + STATUSES[6:]
STATUS_IDS = [s[0] for s in VFX_STATUSES]          # every status, in display order
STATUS_LABEL = {s[0]: s[1] for s in VFX_STATUSES}
STATUS_CODE = {s[0]: s[2] for s in VFX_STATUSES}
STATUS_COLOR = {s[0]: s[3] for s in VFX_STATUSES}
# What each status means, in plain words (tooltips and the status key in GM's Screen).
STATUS_HELP = {
    "not_started": "Nobody has started this task yet. Waiting to be picked up.",
    "ready": "Everything this task needs is in place. An artist can start now.",
    "wip": "Someone is working on it right now.",
    "review": "Done for now and waiting for a lead to look at it.",
    "retake": "Reviewed and needs changes. Read the latest note, then fix it.",
    "approved": "Signed off. Only change it if a lead asks.",
    "delivered": "Approved and sent to the client.",
    "on_hold": "Paused on purpose. Don't work on it until it is set back.",
    "omitted": "Cut from the project. Kept only for the record.",
}

# Project modes (GM's Screen .gmscreen/project.json "mode"; a project without one is a game project)
MODE_GAME = "game"
MODE_VFX = "vfx"
MODES = [(MODE_GAME, "Game"), (MODE_VFX, "VFX")]

NAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]*$")
VERSION_RE = re.compile(r"_v(\d{3,})\.(blend|spp|sbs)$", re.IGNORECASE)
TEX_FILE_RE = re.compile(r"^T_(?P<set>.+)_(?P<map>BC|N|ORM|E)\.(png|tga|tif|tiff|jpg|jpeg|exr)$",
                         re.IGNORECASE)
IMAGE_EXT = (".png", ".jpg", ".jpeg", ".tga", ".tif", ".tiff", ".bmp", ".webp", ".exr")


# ---------------------------------------------------------------------------
# Basics
# ---------------------------------------------------------------------------
def category(cat_id):
    for c in CATEGORIES:
        if c[0] == cat_id:
            return c
    return CATEGORIES[3]


def statuses_for(mode):
    """Task statuses offered in a project of this mode."""
    return VFX_STATUSES if mode == MODE_VFX else STATUSES


def now_iso():
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def os_user():
    return os.environ.get("USERNAME") or os.environ.get("USER") or "user"


def read_json(path, default=None):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def write_json(path, data):
    """Atomic write (temp + rename), 2-space indent, trailing newline: readers never see half a
    file, and version control merges line by line."""
    folder = os.path.dirname(path)
    if folder:
        os.makedirs(folder, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
        f.write("\n")
    os.replace(tmp, path)


def rel(path, start):
    return os.path.relpath(path, start).replace("\\", "/")


def validate_name(name):
    """'' if valid, else the reason."""
    if not name:
        return "Name is empty"
    if not NAME_RE.match(name):
        return "Start with a letter; letters, digits and _ only"
    return ""


def engine_asset_name(name, mesh_type):
    return ("SK_" if mesh_type.upper() == "SKELETAL" else "SM_") + name


def tasks_for(cat_id, mesh_type):
    tasks = list(category(cat_id)[3])
    if mesh_type.upper() == "SKELETAL":
        for t in ("RIG", "ANIM"):
            if t not in tasks:
                tasks.append(t)
    return tasks


# ---------------------------------------------------------------------------
# Status rollup (asset status is derived from its tasks)
# ---------------------------------------------------------------------------
def rollup_status(statuses):
    """ShotGrid-style rollup. Omitted tasks are ignored. Delivered only when everything is delivered;
    a mix of Approved and Delivered is Approved."""
    active = [s for s in statuses if s != "omitted"]
    if not statuses:
        return "not_started"
    if not active:
        return "omitted"
    if all(s == "delivered" for s in active):
        return "delivered"
    if all(s in ("approved", "delivered") for s in active):
        return "approved"
    for s in ("retake", "review"):
        if s in active:
            return s
    if "wip" in active or "approved" in active or "delivered" in active:
        return "wip"
    if all(s == "on_hold" for s in active):
        return "on_hold"
    if "ready" in active:
        return "ready"
    if "on_hold" in active:
        return "on_hold"
    return "not_started"


# ---------------------------------------------------------------------------
# Project root
# ---------------------------------------------------------------------------
def find_project_root(folder):
    """Walk up to the folder holding .blender_project (or Library/Environments)."""
    folder = os.path.normpath(os.path.abspath(folder))
    while True:
        if os.path.isdir(os.path.join(folder, BLENDER_PROJECT_MARKER)):
            return folder
        parent = os.path.dirname(folder)
        if parent == folder:
            return None
        folder = parent


def project_mode(root):
    """MODE_GAME / MODE_VFX from GM's Screen's .gmscreen/project.json; None when GM's Screen never opened it."""
    data = read_json(os.path.join(root, ".gmscreen", "project.json")) if root else None
    if not isinstance(data, dict):
        return None
    return data.get("mode") or MODE_GAME


def team_info(root, entity_dir, task=""):
    """What GM's Screen knows about one task, for the Blender panels:
    {"status", "assignee" (name), "note": {"author", "time", "text"} or None}. Never raises."""
    out = {"status": "", "assignee": "", "note": None}
    try:
        data = read_json(os.path.join(entity_dir, "asset.json")) or \
            read_json(os.path.join(entity_dir, "environment.json")) or {}
        t = (data.get("tasks") or {}).get(task) or {}
        users = {u.get("id"): u for u in (read_json(os.path.join(root, ".gmscreen", "users.json")) or {})
                 .get("users", []) if isinstance(u, dict)}

        def name(uid):
            return (users.get(uid) or {}).get("name") or uid or ""
        out["status"] = t.get("status", "")
        out["assignee"] = name(t.get("assignee", ""))
        key = os.path.relpath(entity_dir, root).replace("\\", "/")
        nd = os.path.join(root, ".gmscreen", "notes", re.sub(r"[^A-Za-z0-9_.-]", "__", key))
        best = None
        for fn in (os.listdir(nd) if os.path.isdir(nd) else []):
            if not fn.lower().endswith(".json"):
                continue
            n = read_json(os.path.join(nd, fn))
            if not isinstance(n, dict) or (task and n.get("task") not in ("", None, task)):
                continue
            if best is None or n.get("time", "") > best.get("time", ""):
                best = n
        if best:
            out["note"] = {"author": name(best.get("author", "")), "time": best.get("time", ""),
                           "text": best.get("text", "")}
    except (OSError, ValueError, AttributeError):
        pass
    return out


def task_checkin_paths(entity_dir, task):
    """What "Check in" sends for one task: its work folder plus the tracker json (statuses, assignees).
    Personal exports live in .local, which Plastic ignores."""
    is_env = os.path.isfile(os.path.join(entity_dir, "environment.json"))
    meta = os.path.join(entity_dir, "environment.json" if is_env else "asset.json")
    folder = TASK_DIRS.get(task, "")
    paths = [os.path.join(entity_dir, folder)] if folder else []
    return [p for p in paths + [meta] if os.path.exists(p)]


def default_checkin_comment(entity_dir, task):
    return f"{os.path.basename(os.path.normpath(entity_dir))} {TASK_LABELS.get(task, task)}: update"


def project_name(root):
    cfg = os.path.join(root, BLENDER_PROJECT_MARKER, "project.toml")
    try:
        with open(cfg, "r", encoding="utf-8") as f:
            for line in f:
                m = re.match(r'\s*name\s*=\s*"(.*)"\s*$', line)
                if m:
                    return m.group(1).replace('\\"', '"').replace("\\\\", "\\")
    except OSError:
        pass
    return os.path.basename(os.path.normpath(root))


def create_blender_project(root, name):
    """Same marker Blender 5.x writes for a project."""
    marker = os.path.join(root, BLENDER_PROJECT_MARKER)
    os.makedirs(marker, exist_ok=True)
    cfg = os.path.join(marker, "project.toml")
    if not os.path.exists(cfg):
        safe = name.replace("\\", "\\\\").replace('"', '\\"')
        with open(cfg, "w", encoding="utf-8") as f:
            f.write(f'schema_version = 1\nname = "{safe}"\n')


# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------
def asset_dir_for(root, name, cat_id, env=""):
    _ensure(root)
    if env:
        return os.path.join(root, ENV_DIR, env, ENV_UNIQUE_DIR, name)
    return os.path.join(root, LIBRARY_DIR, cat_id, name)


def env_dir_for(root, env):
    _ensure(root)
    return os.path.join(root, ENV_DIR, env)


def find_asset_dir(path):
    """Walk up from a file or folder to the folder holding asset.json."""
    if not path:
        return None
    _ensure(path)
    folder = os.path.dirname(path) if os.path.splitext(path)[1] else path
    folder = os.path.normpath(folder)
    for _ in range(5):
        if os.path.isfile(os.path.join(folder, ASSET_JSON)):
            return folder
        parent = os.path.dirname(folder)
        if parent == folder:
            break
        folder = parent
    return None


def tex_export_dir(asset_dir):
    """Folder of the T_<Set>_<Map> textures Painter exports for this asset (per person, not checked in)."""
    _ensure(asset_dir)
    return os.path.normpath(os.path.join(asset_dir, TASK_DIRS["TEX"], TEX_EXPORT_DIR))


def export_dir(asset_dir):
    """Per-person mesh/animation exports (Live in Unreal, Push now). Not checked in: Publish is the team's copy."""
    return os.path.normpath(os.path.join(asset_dir, EXPORT_DIR))


def ref_dir(entity_dir):
    """Reference images folder of an asset or environment (follows the project's layout)."""
    _ensure(entity_dir)
    return os.path.join(entity_dir, REF_DIR)


def task_file(asset_dir, name, task, version=None, ext="blend"):
    """The work file of a task: <Task>/<Name>_<Task>.<ext>. One file per task; Plastic keeps its history.
    version is ignored (layout 1 had _v### files; see versions())."""
    _ensure(asset_dir)
    return os.path.join(asset_dir, TASK_DIRS[task], f"{asset_file_stem(name, task)}.{ext}")


def painter_project(asset_dir, name):
    _ensure(asset_dir)
    return os.path.join(asset_dir, TASK_DIRS["TEX"], LAYOUT["painter_file"].format(asset=name) + ".spp")


def versions(asset_dir, name, task, ext="blend", folder=None, stem=None):
    """[(version, path)] sorted ascending: the work file <name>_<task>.<ext> (version CURRENT_VERSION) and any
    layout 1 <name>_<task>_v###.<ext> files still in the folder (projects not upgraded yet)."""
    _ensure(asset_dir)
    folder = folder or os.path.join(asset_dir, TASK_DIRS[task])
    stem = (stem or asset_file_stem(name, task)).lower()
    out = []
    if os.path.isdir(folder):
        for f in os.listdir(folder):
            low = f.lower()
            if low == f"{stem}.{ext}":
                out.append((CURRENT_VERSION, os.path.join(folder, f)))
            elif low.startswith(stem + "_") and low.endswith("." + ext):
                m = VERSION_RE.search(f)
                if m:
                    out.append((int(m.group(1)), os.path.join(folder, f)))
    return sorted(out)


def version_label(version, path=""):
    """What the UI shows for a work file: "v003" for layout 1 files, else the file name."""
    if version and version < CURRENT_VERSION:
        return f"v{version:03d}"
    return os.path.basename(path) if path else "current"


def latest_task_file(asset_dir, name, task, ext="blend"):
    v = versions(asset_dir, name, task, ext)
    return v[-1][1] if v else None


def next_version_path(path):
    m = VERSION_RE.search(path)
    if not m:
        return None
    width = len(m.group(1))
    v = int(m.group(1)) + 1
    while True:
        new = path[:m.start()] + f"_v{v:0{width}d}.{m.group(2)}"
        if not os.path.exists(new):
            return new
        v += 1


def asset_folders(cat_id, mesh_type):
    folders = [REF_DIR]
    for t in tasks_for(cat_id, mesh_type):
        folders.append(TASK_DIRS[t])
    tex = TASK_DIRS["TEX"]
    if "TEX" in tasks_for(cat_id, mesh_type):
        folders += [f"{tex}/{TEX_BAKE_DIR}", f"{tex}/{PIPELINE_DIR}"]
    if cat_id == "Material":
        folders.append(f"{tex}/{TEX_DESIGNER_DIR}")
    return folders


def texture_sets(asset_dir):
    """{set_name: {map: path}} from the texture export folder (tex_export_dir)."""
    d = tex_export_dir(asset_dir)
    sets = {}
    if os.path.isdir(d):
        for f in sorted(os.listdir(d)):
            m = TEX_FILE_RE.match(f)
            if m:
                sets.setdefault(m.group("set"), {})[m.group("map").upper()] = os.path.join(d, f)
    return sets


# ---------------------------------------------------------------------------
# Metadata
# ---------------------------------------------------------------------------
def new_task_entry(status="not_started"):
    return {"status": status, "assignee": "", "file": "", "updated": ""}


def new_asset_json(name, cat_id, mesh_type, env="", tex_size=2048, user=None, description=""):
    cat = category(cat_id)
    t = now_iso()
    return {
        "schema": SCHEMA_VERSION,
        "type": "asset",
        "name": name,
        "category": cat_id,
        "kind": "unique" if env else "library",
        "environment": env or "",
        "mesh_type": mesh_type.lower(),
        "engine_name": engine_asset_name(name, mesh_type) if cat[4] else "",
        "texture_size": int(tex_size),
        "texel_density_target": TEXEL_DENSITY_TARGET,
        "description": description,
        "tags": [],
        "created": t,
        "created_by": user or os_user(),
        "updated": t,
        "tasks": {k: new_task_entry() for k in tasks_for(cat_id, mesh_type)},
        "exports": {},
    }


def new_env_json(name, user=None, description="", assignee=""):
    t = now_iso()
    tasks = {k: new_task_entry() for k in ENV_TASK_IDS}
    for v in tasks.values():
        v["assignee"] = assignee or ""
    return {
        "schema": SCHEMA_VERSION, "type": "environment", "name": name, "description": description,
        "created": t, "created_by": user or os_user(), "updated": t,
        "tasks": tasks,
        "ue_level": "",   # Unreal level, e.g. /Game/MyGame/Maps/Forest; empty = <content root>/Maps/<Env>
    }


def env_task(task_id):
    for t in ENV_TASKS:
        if t[0] == task_id:
            return t
    return (task_id, task_id.title(), "", task_id[:3], "blender")


def _time_key(iso):
    try:
        d = datetime.fromisoformat(iso)
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return datetime.min.replace(tzinfo=timezone.utc)


def env_task_entries(data):
    """Ordered [(task_id, dict)] of an environment.json. Files from before the environment tasks (CORE_VERSION 2)
    have only "layout": that is the LAYOUT task. When both exist (an older add-on wrote "layout" after the
    upgrade), the more recently updated one wins."""
    tasks = data.get("tasks") if isinstance(data.get("tasks"), dict) else {}
    legacy = data.get("layout") if isinstance(data.get("layout"), dict) else None
    out = []
    for tid in ENV_TASK_IDS:
        t = tasks.get(tid) if isinstance(tasks.get(tid), dict) else None
        if tid == "LAYOUT" and legacy is not None and (
                t is None or _time_key(legacy.get("updated", "")) > _time_key(t.get("updated", ""))):
            t = legacy
        out.append((tid, t if t is not None else new_task_entry()))
    out += [(k, v) for k, v in tasks.items() if k not in ENV_TASK_IDS and isinstance(v, dict)]
    return out


def migrate_env_json(data):
    """In place: an environment.json gets every environment task, and an old "layout" entry becomes the LAYOUT
    task. Returns True when something changed."""
    if data.get("type") != "environment":
        return False
    entries = env_task_entries(data)
    tasks = data.get("tasks") if isinstance(data.get("tasks"), dict) else None
    changed = "layout" in data or tasks is None or any(k not in tasks for k, _ in entries)
    data["tasks"] = {k: v for k, v in entries}
    data.pop("layout", None)
    data.setdefault("ue_level", "")
    return changed


def env_task_file(env_dir, name, task, version=None):
    """Blender work file of an environment task: <Env>/<Folder>/<Env>_<Label>.blend (Blockout, Layout)."""
    _ensure(env_dir)
    t = env_task(task)
    return os.path.join(env_dir, t[2] or task, f"{env_file_stem(name, task)}.blend")


def env_versions(env_dir, name, task):
    _ensure(env_dir)
    t = env_task(task)
    return versions(env_dir, name, task, "blend", folder=os.path.join(env_dir, t[2] or task),
                    stem=env_file_stem(name, task))


def create_asset_folders(root, name, cat_id, mesh_type, env="", tex_size=2048, user=None,
                         description=""):
    """Folders + asset.json. Returns asset_dir. Raises FileExistsError / ValueError / OSError."""
    err = validate_name(name)
    if err:
        raise ValueError(err)
    if cat_id not in CATEGORY_IDS:
        raise ValueError(f"Unknown category {cat_id}")
    if env and not os.path.isfile(os.path.join(env_dir_for(root, env), ENV_JSON)):
        raise ValueError(f"Environment {env} does not exist")
    d = asset_dir_for(root, name, cat_id, env)
    if os.path.exists(d):
        raise FileExistsError(d)
    for f in asset_folders(cat_id, mesh_type):
        os.makedirs(os.path.join(d, *f.split("/")), exist_ok=True)
    write_json(os.path.join(d, ASSET_JSON),
               new_asset_json(name, cat_id, mesh_type, env, tex_size, user, description))
    return d


def create_env_folders(root, name, user=None, description="", assignee=""):
    """Folders + environment.json. Returns env_dir. Raises FileExistsError / ValueError / OSError."""
    err = validate_name(name)
    if err:
        raise ValueError(err)
    d = env_dir_for(root, name)
    if os.path.exists(d):
        raise FileExistsError(d)
    for sub in (ENV_BLOCKOUT_DIR, ENV_LAYOUT_DIR, ENV_UNIQUE_DIR, REF_DIR):
        os.makedirs(os.path.join(d, sub), exist_ok=True)
    write_json(os.path.join(d, ENV_JSON), new_env_json(name, user, description, assignee))
    return d


def update_json(path, fn):
    """Read-modify-write that keeps unknown keys (other tools' data). Returns the new data."""
    data = read_json(path)
    if data is None:
        raise OSError(f"Cannot read {path}")
    fn(data)
    data["updated"] = now_iso()
    write_json(path, data)
    return data


def _task_dict(data, task):
    if data.get("type") == "environment":
        migrate_env_json(data)
    return data.setdefault("tasks", {}).setdefault(task, new_task_entry())


def set_task(entity_dir, task, status=None, file_path=None, assignee=None):
    """Update one task in asset.json / environment.json. Returns the previous task dict copy."""
    path = os.path.join(entity_dir, ASSET_JSON)
    if not os.path.isfile(path):
        path = os.path.join(entity_dir, ENV_JSON)
    before = {}

    def fn(data):
        t = _task_dict(data, task)
        before.update(t)
        if status is not None:
            t["status"] = status
        if assignee is not None:
            t["assignee"] = assignee
        if file_path:
            t["file"] = rel(file_path, entity_dir)
        t["updated"] = now_iso()

    update_json(path, fn)
    return before


def record_export(asset_dir, key, value):
    def fn(data):
        data.setdefault("exports", {})[key] = value
    return update_json(os.path.join(asset_dir, ASSET_JSON), fn)


# ---------------------------------------------------------------------------
# DCC user folders
# ---------------------------------------------------------------------------
PAINTER_STARTUP_REL = ("Adobe", "Adobe Substance 3D Painter", "python", "startup")


def documents_dir():
    """The user's Documents folder. On Windows this follows OneDrive / folder redirection, the same way
    Painter finds it (Known Folder API), instead of assuming ~/Documents."""
    if sys.platform.startswith("win"):
        try:
            import ctypes
            from ctypes import wintypes

            class GUID(ctypes.Structure):
                _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD), ("Data3", wintypes.WORD),
                            ("Data4", ctypes.c_ubyte * 8)]

            # FOLDERID_Documents {FDD39AD0-238F-46AF-ADB4-6C85480369C7}
            fid = GUID(0xFDD39AD0, 0x238F, 0x46AF, (ctypes.c_ubyte * 8)(0xAD, 0xB4, 0x6C, 0x85, 0x48, 0x03, 0x69, 0xC7))
            out = ctypes.c_wchar_p()
            if ctypes.windll.shell32.SHGetKnownFolderPath(ctypes.byref(fid), 0, None, ctypes.byref(out)) == 0:
                try:
                    if out.value:
                        return out.value
                finally:
                    ctypes.windll.ole32.CoTaskMemFree(out)
        except Exception:  # noqa: BLE001  (fall back to the usual place)
            pass
    return os.path.join(os.path.expanduser("~"), "Documents")


def painter_startup_dir():
    """Painter's user startup-plugins folder: Documents/Adobe/Adobe Substance 3D Painter/python/startup."""
    return os.path.join(documents_dir(), *PAINTER_STARTUP_REL)



# ===========================================================================
# VFX projects: shots -> effects -> tasks, plus a shared asset library
# (GM's Screen VFX mode and the Shot Setup add-on)
# ===========================================================================
# <root>/<SHOT>/                      shot folder = shot code exactly (3-5 letters + 3-5 digits)
#     shot.json                       description, due date, frame range / fps (optional)
#     Source/                         plates, track folders (<SHOT>_<plate>_track_vNN), ref movies
#     [EffectName]/                   template placeholder, kept for manual work
#     <Effect>/effect.json            task statuses, assignees, cast assets
#     <Effect>/CG/<Task>/<SHOT>_<Effect>_<Task>_v001.blend   (renders in CG/<Task>/Output)
#     <Effect>/Comp/<SHOT>_<Effect>_Comp_v001.nk              (renders in Comp/Output)
#     <Effect>/Delivery/
# <root>/Assets/<Type>/<Asset>/asset.json, Ref, Publish, <Task>/<Asset>_<Task>_v001.blend
SHOTCODE_RE = re.compile(r"(?<![A-Za-z0-9])([A-Za-z]{3,5}\d{3,5})(?![0-9])")
SHOT_DIR_RE = re.compile(r"^[A-Za-z]{3,5}\d{3,5}$")
SHOT_JSON = "shot.json"
EFFECT_JSON = "effect.json"
SOURCE_DIR = "Source"
PLACEHOLDER_EFFECT = "[EffectName]"
OUTPUT_DIR = "Output"

# Structure of the [EffectName] template folder (hard-coded; a template folder is never read or written).
EFFECT_DIRS = [
    "CG/Anim/Output",
    "CG/Assets/Output",
    "CG/FX/Output",
    "CG/Lighting/Output",
    "CG/Tracking/Output",
    "Comp/Output",
    "Delivery",
]
EFFECT_FILES = [
    "Delivery/MultimangoSubmisionPrompt.txt",  # empty file, as in the template
]

# Effect tasks in pipeline order: (id, label used in file names, folder inside the effect, short code, app)
SHOT_TASKS = [
    ("TRACKING", "Tracking", "CG/Tracking", "TRK", "blender"),
    ("ASSETS",   "Assets",   "CG/Assets",   "AST", "blender"),
    ("ANIM",     "Anim",     "CG/Anim",     "ANM", "blender"),
    ("FX",       "FX",       "CG/FX",       "FX",  "blender"),
    ("LIGHTING", "Lighting", "CG/Lighting", "LGT", "blender"),
    ("COMP",     "Comp",     "Comp",        "CMP", "nuke"),
]
SHOT_TASK_IDS = [t[0] for t in SHOT_TASKS]
APP_EXT = {"blender": "blend", "nuke": "nk"}
SHOT_VERSION_RE = re.compile(r"_v(\d{2,})\.(blend|nk)$", re.IGNORECASE)

# Tracking: <SHOT>/Source/<SHOT>_<plate>_track_vNN/ (newest version per plate is used)
TRACK_DIR_RE = re.compile(r"^(?P<shot>[A-Za-z]{3,5}\d{3,5})_(?P<plate>[^_]+)_track_v(?P<ver>\d+)$", re.IGNORECASE)
# Reference movie: <SHOT>/Source/<SHOT>_<plate>_ref_HD_vNN.mp4
REF_RE = re.compile(r"^(?P<shot>[A-Za-z]{3,5}\d{3,5})_(?P<plate>[^_]+)_ref_HD_v(?P<ver>\d+)\.(mp4|mov)$",
                    re.IGNORECASE)
TRACK_IMPORT_EXT = (".abc", ".fbx", ".usd", ".usda", ".usdc", ".obj")
MOVIE_EXT = (".mp4", ".mov", ".m4v", ".mxf", ".avi", ".mkv")
TRACKING_COLLECTION = "Tracking"
INVALID_NAME_CHARS = set('<>:"/\\|?*')

# Shared VFX asset library: (id, label used for the folder and file names, short code)
VFX_ASSET_DIR = "Assets"
VFX_ASSET_TASKS = [
    ("MODEL",   "Model",   "MOD"),
    ("TEXTURE", "Texture", "TEX"),
    ("RIG",     "Rig",     "RIG"),
    ("LOOKDEV", "LookDev", "LKD"),
    ("FX",      "FX",      "FX"),
]
VFX_ASSET_TASK_IDS = [t[0] for t in VFX_ASSET_TASKS]
# (id, label, tasks)
VFX_ASSET_TYPES = [
    ("Character",   "Character",   ["MODEL", "TEXTURE", "RIG", "LOOKDEV"]),
    ("Creature",    "Creature",    ["MODEL", "TEXTURE", "RIG", "LOOKDEV"]),
    ("Vehicle",     "Vehicle",     ["MODEL", "TEXTURE", "RIG", "LOOKDEV"]),
    ("Prop",        "Prop",        ["MODEL", "TEXTURE", "LOOKDEV"]),
    ("Environment", "Environment", ["MODEL", "TEXTURE", "LOOKDEV"]),
    ("FX",          "FX",          ["FX", "LOOKDEV"]),
]
VFX_ASSET_TYPE_IDS = [t[0] for t in VFX_ASSET_TYPES]
VFX_REF_DIR = "Ref"
VFX_PUBLISH_DIR = "Publish"
VFX_ASSET_VERSION_RE = re.compile(r"_v(\d{2,})\.(blend|spp)$", re.IGNORECASE)


# ---------------------------------------------------------------------------
# Shot codes and folders
# ---------------------------------------------------------------------------
def parse_shotcode(path):
    """Shot code from a path (e.g. SHOT0001). With several matches the deepest folder wins. None if none."""
    parts = [p for p in re.split(r"[\\/]+", os.path.normpath(path or "")) if p]
    for part in reversed(parts):
        matches = SHOTCODE_RE.findall(part)
        if matches:
            return matches[-1].upper()
    return None


def is_shot_dir(path):
    return os.path.isdir(path) and (bool(SHOT_DIR_RE.match(os.path.basename(path)))
                                    or os.path.isfile(os.path.join(path, SHOT_JSON)))


def shot_dir_for(root, shot):
    return os.path.join(root, shot)


def effect_dir_for(root, shot, effect):
    return os.path.join(root, shot, effect)


def validate_effect_name(name):
    """'' if valid, else the reason."""
    if not name:
        return "Effect name is empty"
    if any(c in INVALID_NAME_CHARS for c in name) or name in (PLACEHOLDER_EFFECT, SOURCE_DIR) \
            or name.strip() != name or name.endswith("."):
        return f"Invalid effect name: {name}"
    return ""


def is_effect_dir(path):
    """An effect folder: anything in a shot folder except Source and the placeholder, with CG, Comp or
    effect.json inside."""
    name = os.path.basename(path)
    if name in (SOURCE_DIR, PLACEHOLDER_EFFECT) or name.startswith(".") or not os.path.isdir(path):
        return False
    return any(os.path.exists(os.path.join(path, x)) for x in (EFFECT_JSON, "CG", "Comp"))


def list_effects(shot_dir):
    try:
        names = sorted(os.listdir(shot_dir), key=str.lower)
    except OSError:
        return []
    return [n for n in names if is_effect_dir(os.path.join(shot_dir, n))]


def build_effect_tree(effect_dir):
    for rel_path in EFFECT_DIRS:
        os.makedirs(os.path.join(effect_dir, *rel_path.split("/")), exist_ok=True)
    for rel_path in EFFECT_FILES:
        f = os.path.join(effect_dir, *rel_path.split("/"))
        if not os.path.exists(f):
            open(f, "a").close()


def build_shot_tree(shot_dir):
    """A new shot folder: Source + the [EffectName] placeholder (for manual work)."""
    os.makedirs(os.path.join(shot_dir, SOURCE_DIR), exist_ok=True)
    build_effect_tree(os.path.join(shot_dir, PLACEHOLDER_EFFECT))


# ---------------------------------------------------------------------------
# Effect tasks and their files
# ---------------------------------------------------------------------------
def shot_task(task_id):
    for t in SHOT_TASKS:
        if t[0] == task_id:
            return t
    raise KeyError(task_id)


def shot_task_dir(effect_dir, task_id):
    return os.path.join(effect_dir, *shot_task(task_id)[2].split("/"))


def shot_task_ext(task_id):
    return APP_EXT[shot_task(task_id)[4]]


def shot_file_name(shot, effect, task_id, version=1):
    return f"{shot}_{effect}_{shot_task(task_id)[1]}_v{version:03d}.{shot_task_ext(task_id)}"


def shot_task_file(effect_dir, shot, effect, task_id, version=1):
    return os.path.join(shot_task_dir(effect_dir, task_id), shot_file_name(shot, effect, task_id, version))


def shot_versions(effect_dir, task_id):
    """[(version, path)] oldest first: the task's work files (.blend / .nk) in its folder and its Output
    folder (older shots saved there). Files without _vNNN count as version 0."""
    ext = "." + shot_task_ext(task_id)
    folder = shot_task_dir(effect_dir, task_id)
    out = []
    for d in (folder, os.path.join(folder, OUTPUT_DIR)):
        try:
            names = os.listdir(d)
        except OSError:
            continue
        for f in names:
            if f.lower().endswith(ext) and not f.startswith("."):
                m = SHOT_VERSION_RE.search(f)
                path = os.path.join(d, f)
                try:
                    mtime = os.path.getmtime(path)
                except OSError:
                    mtime = 0
                out.append((int(m.group(1)) if m else 0, mtime, path))
    return [(v, p) for v, _m, p in sorted(out)]


def latest_shot_file(effect_dir, task_id):
    v = shot_versions(effect_dir, task_id)
    return v[-1][1] if v else None


def next_shot_version(effect_dir, shot, effect, task_id):
    v = shot_versions(effect_dir, task_id)
    n = max([x[0] for x in v] + [0]) + 1
    path = shot_task_file(effect_dir, shot, effect, task_id, n)
    while os.path.exists(path):
        n += 1
        path = shot_task_file(effect_dir, shot, effect, task_id, n)
    return path


def find_shot_location(path):
    """(root, shot, effect, task_id) for a file inside an effect, else None. The root is the folder that
    holds the shot folder."""
    folder = os.path.dirname(os.path.abspath(path)) if os.path.splitext(path)[1] else os.path.abspath(path)
    parts = os.path.normpath(folder).split(os.sep)
    for i in range(len(parts) - 1, 0, -1):
        if SHOT_DIR_RE.match(parts[i]) and i + 1 < len(parts):
            root = os.sep.join(parts[:i]) or os.sep
            effect = parts[i + 1]
            if effect in (SOURCE_DIR, PLACEHOLDER_EFFECT):
                return None
            inner = "/".join(parts[i + 2:])
            task_id = None
            for t in SHOT_TASKS:
                if inner == t[2] or inner.startswith(t[2] + "/"):
                    task_id = t[0]
            return root, parts[i], effect, task_id
    return None


# ---------------------------------------------------------------------------
# Tracking and reference movies in <SHOT>/Source
# ---------------------------------------------------------------------------
def find_track_dirs(source_dir):
    """Newest track folder per plate: {plate: path}."""
    best = {}
    try:
        names = os.listdir(source_dir)
    except OSError:
        return {}
    for name in names:
        full = os.path.join(source_dir, name)
        m = TRACK_DIR_RE.match(name)
        if m and os.path.isdir(full):
            plate, ver = m["plate"].lower(), int(m["ver"])
            if plate not in best or ver > best[plate][0]:
                best[plate] = (ver, full)
    return {k: v[1] for k, v in best.items()}


def track_files(source_dir):
    """[(plate, path)]: importable files (top level) of the newest track folder per plate."""
    out = []
    for plate, tdir in sorted(find_track_dirs(source_dir).items()):
        try:
            names = sorted(os.listdir(tdir), key=str.lower)
        except OSError:
            continue
        for name in names:
            full = os.path.join(tdir, name)
            if name.lower().endswith(TRACK_IMPORT_EXT) and os.path.isfile(full):
                out.append((plate, full))
    return out


def find_refs(source_dir):
    """Newest ref movie per plate: {plate: path}."""
    best = {}
    try:
        names = os.listdir(source_dir)
    except OSError:
        return {}
    for name in names:
        m = REF_RE.match(name)
        if m:
            plate, ver = m["plate"].lower(), int(m["ver"])
            if plate not in best or ver > best[plate][0]:
                best[plate] = (ver, os.path.join(source_dir, name))
    return {k: v[1] for k, v in best.items()}


def find_ref(source_dir, plate=None):
    """Newest ref movie for the plate (any plate if None, first plate first). None if there is none."""
    refs = find_refs(source_dir)
    if plate:
        return refs.get(plate.lower())
    return refs[sorted(refs)[0]] if refs else None


def shot_plates(source_dir):
    return sorted(set(find_track_dirs(source_dir)) | set(find_refs(source_dir)))


# ---------------------------------------------------------------------------
# shot.json / effect.json
# ---------------------------------------------------------------------------
def new_shot_json(code, user=None, description="", due="", source=""):
    t = now_iso()
    return {
        "schema": SCHEMA_VERSION, "type": "shot", "code": code, "description": description, "due": due,
        "tags": [], "source": source, "created": t, "created_by": user or os_user(), "updated": t,
    }


def new_effect_json(shot, name, user=None, description=""):
    t = now_iso()
    return {
        "schema": SCHEMA_VERSION, "type": "effect", "shot": shot, "name": name, "description": description,
        "tags": [], "assets": [], "created": t, "created_by": user or os_user(), "updated": t,
        "tasks": {k: new_task_entry() for k in SHOT_TASK_IDS},
    }


def ensure_shot_json(shot_dir, user=None, **fields):
    """Create shot.json if missing (keeps an existing one). Returns its path."""
    path = os.path.join(shot_dir, SHOT_JSON)
    if not os.path.isfile(path):
        data = new_shot_json(os.path.basename(os.path.normpath(shot_dir)), user)
        data.update(fields)
        write_json(path, data)
    return path


def ensure_effect_json(effect_dir, user=None):
    """Create effect.json if missing. Tasks of an existing effect are left out, so their status keeps
    coming from the files until someone sets one. Returns its path."""
    path = os.path.join(effect_dir, EFFECT_JSON)
    if not os.path.isfile(path):
        shot = os.path.basename(os.path.dirname(os.path.normpath(effect_dir)))
        data = new_effect_json(shot, os.path.basename(os.path.normpath(effect_dir)), user)
        data["tasks"] = {}
        write_json(path, data)
    return path


def set_shot_task(effect_dir, task, status=None, file_path=None, assignee=None, user=None):
    """Update one task in effect.json (created if missing). Returns the previous task dict copy."""
    path = ensure_effect_json(effect_dir, user)
    before = {}

    def fn(data):
        t = data.setdefault("tasks", {}).setdefault(task, new_task_entry())
        before.update(t)
        if status is not None:
            t["status"] = status
        if assignee is not None:
            t["assignee"] = assignee
        if file_path:
            t["file"] = rel(file_path, effect_dir)
        t["updated"] = now_iso()

    update_json(path, fn)
    return before


def create_shot_effect(root, shot, effect, user=None, shot_fields=None, effect_fields=None):
    """Shot folder (new or reused) + effect folder + json. Returns (shot_dir, effect_dir).
    Raises ValueError / FileExistsError / OSError."""
    if not SHOT_DIR_RE.match(shot or ""):
        raise ValueError(f"Not a shot code: {shot}")
    err = validate_effect_name(effect)
    if err:
        raise ValueError(err)
    shot_dir = shot_dir_for(root, shot)
    effect_dir = os.path.join(shot_dir, effect)
    if os.path.exists(effect_dir):
        raise FileExistsError(f"Effect already exists: {effect_dir}")
    if not os.path.isdir(shot_dir):
        build_shot_tree(shot_dir)
    ensure_shot_json(shot_dir, user, **(shot_fields or {}))
    build_effect_tree(effect_dir)
    data = new_effect_json(shot, effect, user)
    data.update(effect_fields or {})
    write_json(os.path.join(effect_dir, EFFECT_JSON), data)
    return shot_dir, effect_dir


# ---------------------------------------------------------------------------
# VFX asset library
# ---------------------------------------------------------------------------
def vfx_asset_type(type_id):
    for t in VFX_ASSET_TYPES:
        if t[0] == type_id:
            return t
    return VFX_ASSET_TYPES[3]


def vfx_asset_task(task_id):
    for t in VFX_ASSET_TASKS:
        if t[0] == task_id:
            return t
    raise KeyError(task_id)


def vfx_asset_dir_for(root, type_id, name):
    return os.path.join(root, VFX_ASSET_DIR, type_id, name)


def vfx_asset_task_dir(asset_dir, task_id):
    return os.path.join(asset_dir, vfx_asset_task(task_id)[1])


def vfx_asset_task_file(asset_dir, name, task_id, version=1, ext="blend"):
    label = vfx_asset_task(task_id)[1]
    return os.path.join(asset_dir, label, f"{name}_{label}_v{version:03d}.{ext}")


def vfx_asset_versions(asset_dir, task_id):
    """[(version, path, ext)] oldest first: .blend files (and .spp for Texture) in the task folder."""
    exts = (".blend", ".spp") if task_id == "TEXTURE" else (".blend",)
    folder = vfx_asset_task_dir(asset_dir, task_id)
    out = []
    try:
        names = os.listdir(folder)
    except OSError:
        return []
    for f in names:
        low = f.lower()
        if low.endswith(exts) and not f.startswith("."):
            m = VFX_ASSET_VERSION_RE.search(f)
            path = os.path.join(folder, f)
            try:
                mtime = os.path.getmtime(path)
            except OSError:
                mtime = 0
            out.append((int(m.group(1)) if m else 0, mtime, path, os.path.splitext(low)[1][1:]))
    return [(v, p, e) for v, _m, p, e in sorted(out)]


def vfx_asset_folders(type_id):
    return [VFX_REF_DIR, VFX_PUBLISH_DIR] + [vfx_asset_task(t)[1] for t in vfx_asset_type(type_id)[2]] + \
        ([vfx_asset_task("TEXTURE")[1] + "/Export"] if "TEXTURE" in vfx_asset_type(type_id)[2] else [])


def new_vfx_asset_json(name, type_id, user=None, description=""):
    t = now_iso()
    return {
        "schema": SCHEMA_VERSION, "type": "asset", "domain": MODE_VFX, "name": name, "category": type_id,
        "description": description, "tags": [], "created": t, "created_by": user or os_user(), "updated": t,
        "tasks": {k: new_task_entry() for k in vfx_asset_type(type_id)[2]},
    }


def create_vfx_asset_folders(root, name, type_id, user=None, description=""):
    err = validate_name(name)
    if err:
        raise ValueError(err)
    if type_id not in VFX_ASSET_TYPE_IDS:
        raise ValueError(f"Unknown asset type {type_id}")
    d = vfx_asset_dir_for(root, type_id, name)
    if os.path.exists(d):
        raise FileExistsError(d)
    for f in vfx_asset_folders(type_id):
        os.makedirs(os.path.join(d, *f.split("/")), exist_ok=True)
    write_json(os.path.join(d, ASSET_JSON), new_vfx_asset_json(name, type_id, user, description))
    return d
