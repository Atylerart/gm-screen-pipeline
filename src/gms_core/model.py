"""Assets, environments and their tasks: categories, statuses, folders, work files and the json files.

asset.json (one per asset folder):
    {"schema": 1, "type": "asset", "name", "category", "kind": "library" | "unique", "environment",
     "mesh_type": "static" | "skeletal", "engine_name": "SM_<Name>", "texture_size", "texel_density_target",
     "description", "tags", "thumbnail", "created", "created_by", "updated",
     "tasks": {TASK: {"status", "assignee", "file", "updated"}},
     "exports": {...}, "publish": {PART: {...}} (gms_core.publish), "ue": {"skeleton", "anim_dir", "anims"}}
environment.json:
    {"schema": 1, "type": "environment", "name", "description", "created", "created_by", "updated",
     "tasks": {CONCEPT, BLOCKOUT, LAYOUT, DRESSING, LIGHTING, POLISH}}
Work files, no version numbers (version control keeps the history):
    <Asset>.blend                       Modeling and Rigging (Blockout / High / Low / Collision collections)
    <Asset>.spp                         Texturing
    Animations/<Asset>_Anim.blend       Animation
    Images/                             a 2D / UI asset's finished images
    <Env>.blend                         an environment's Blockout and Layout
"""
import os
import re

from . import layout
from .util import now_iso, os_user, read_json, rel, update_json, write_json

SCHEMA_VERSION = 1
ASSET_JSON = "asset.json"
ENV_JSON = "environment.json"
THUMBNAIL_FILE = "thumbnail.png"

# ---------------------------------------------------------------------------
# Tasks
# ---------------------------------------------------------------------------
# Asset tasks in pipeline order (the asset type decides which it has, see CATEGORIES):
#   CONCEPT    reference and concept images in Ref/; optionally <Name>_Concept.blend, a 3D base to paint over
#              (assets and environments; never published)
#   SCULPT     <Asset>_Sculpt.blend (characters and hero assets)
#   MDL        <Asset>.blend: Blockout, High, Low, Collision (model only)
#   TEX        <Asset>_Tex.blend (Blender): links the model read-only and applies its materials (trim sheets,
#              Painter's maps, images made in Blender); Publish sends the mesh with these materials + every map.
#              Painter is part of it (Open in Painter in the Texturing file): <Asset>.spp, its maps wired in by name
#   RIG        <Asset>_Rig.blend (skeletal)
#   ANIM       Animations/<Asset>_Anim.blend (skeletal)
#   IMAGES     a 2D / UI asset's finished images in Images/; Publish imports each one into Unreal as a texture
#              (gms_core.images)
#   IMPLEMENT  in Unreal: materials, Blueprint, collision, LODs (the asset's Unreal folder)
ASSET_TASKS = ["CONCEPT", "SCULPT", "MDL", "TEX", "RIG", "ANIM", "IMAGES", "IMPLEMENT"]
# Environment tasks in pipeline order: (id, label, short code, file suffix). Every step has its own Blender file
# (<Env>_<Suffix>.blend) and its own Unreal sublevel (<Env>_<Suffix>) under the environment's main level; each pair
# is synced both ways (Sync Level).
ENV_TASKS = [
    ("BLOCKOUT", "Blockout",     "BLK", "Blockout"),
    ("LAYOUT",   "Layout",       "LAY", "Layout"),
    ("DRESSING", "Set Dressing", "DRS", "Dressing"),
    ("LIGHTING", "Lighting",     "LGT", "Lighting"),
    ("POLISH",   "Polish",       "POL", "Polish"),
]
ENV_TASK_IDS = [t[0] for t in ENV_TASKS]
ENV_STEP = {t[0]: t[3] for t in ENV_TASKS}
# Everything an environment tracks: Concept (images in Ref/, no Blender file or sublevel) before its Blender steps.
ENV_ALL_TASKS = ["CONCEPT"] + ENV_TASK_IDS
TASK_ORDER = ASSET_TASKS + ENV_TASK_IDS
TASK_LABELS = {"CONCEPT": "Concept", "SCULPT": "Sculpting", "MDL": "Modeling", "TEX": "Texturing",
               "RIG": "Rigging", "ANIM": "Animation", "IMAGES": "Images", "IMPLEMENT": "Implementation"}
TASK_LABELS.update({t[0]: t[1] for t in ENV_TASKS})
TASK_CODES = {"CONCEPT": "CPT", "SCULPT": "SCL", "MDL": "MDL", "TEX": "TEX", "RIG": "RIG",
              "ANIM": "ANM", "IMAGES": "IMG",
              "IMPLEMENT": "IMP"}
TASK_CODES.update({t[0]: t[2] for t in ENV_TASKS})
TASK_APPS = {"CONCEPT": "files", "SCULPT": "blender", "MDL": "blender", "TEX": "blender",
             "RIG": "blender",
             "ANIM": "blender", "IMAGES": "files", "IMPLEMENT": "unreal"}
TASK_APPS.update({t[0]: "blender" for t in ENV_TASKS})
UE_TASKS = ("MDL", "RIG", "ANIM", "TEX", "IMAGES")     # asset tasks whose Publish exports to Unreal
PRIORITIES = ["low", "medium", "high", "urgent"]
PRIORITY_LABEL = {"low": "Low", "medium": "Medium", "high": "High", "urgent": "Urgent"}

# ---------------------------------------------------------------------------
# Categories: (id, label, default mesh type, tasks, has a model file). Characters go in Characters/<Asset>,
# Material and Decal in Materials/<Asset> (or the environment's folder), everything else in Props/<Category>/<Asset>.
# A trim sheet is a Material asset: its <Name>_Tex.blend holds the material <Name> that models link (Load Trim Sheet).
# ---------------------------------------------------------------------------
CATEGORIES = [
    ("Character",    "Character",    "SKELETAL", ["CONCEPT", "SCULPT", "MDL", "TEX", "RIG", "ANIM", "IMPLEMENT"], True),
    ("Weapon",       "Weapon",       "STATIC",   ["CONCEPT", "MDL", "TEX", "IMPLEMENT"], True),
    ("Vehicle",      "Vehicle",      "STATIC",   ["CONCEPT", "MDL", "TEX", "IMPLEMENT"], True),
    ("Prop",         "Prop",         "STATIC",   ["CONCEPT", "MDL", "TEX", "IMPLEMENT"], True),
    ("Foliage",      "Foliage",      "STATIC",   ["CONCEPT", "MDL", "TEX", "IMPLEMENT"], True),
    ("Rock",         "Rock",         "STATIC",   ["CONCEPT", "MDL", "TEX", "IMPLEMENT"], True),
    ("Architecture", "Architecture", "STATIC",   ["CONCEPT", "MDL", "TEX", "IMPLEMENT"], True),
    ("ModularKit",   "Modular Kit",  "STATIC",   ["CONCEPT", "MDL", "TEX", "IMPLEMENT"], True),
    ("Terrain",      "Terrain",      "STATIC",   ["CONCEPT", "MDL", "TEX", "IMPLEMENT"], True),
    ("Decal",        "Decal",        "STATIC",   ["CONCEPT", "TEX", "IMPLEMENT"], False),
    ("Material",     "Material",     "STATIC",   ["CONCEPT", "TEX", "IMPLEMENT"], False),
    ("VFXMesh",      "VFX Mesh",     "STATIC",   ["CONCEPT", "MDL", "TEX", "IMPLEMENT"], True),
    ("Lighting",     "Lighting",     "STATIC",   ["CONCEPT", "IMPLEMENT"],               False),
    ("UI",           "2D / UI",      "STATIC",   ["IMAGES"],                             False),
]
CATEGORY_IDS = [c[0] for c in CATEGORIES]
CATEGORY_TOP = {"Character": "characters", "Material": "materials", "Decal": "materials"}   # else "props"
CATEGORY_LABEL = {c[0]: c[1] for c in CATEGORIES}
TEXTURE_SIZES = [512, 1024, 2048, 4096]
TEXEL_DENSITY_TARGET = 512

# ---------------------------------------------------------------------------
# Statuses: ShotGrid's set plus Kitsu's Retake. (id, label, short code, colour)
# ---------------------------------------------------------------------------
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
STATUS_IDS = [s[0] for s in STATUSES]
STATUS_LABEL = {s[0]: s[1] for s in STATUSES}
STATUS_CODE = {s[0]: s[2] for s in STATUSES}
STATUS_COLOR = {s[0]: s[3] for s in STATUSES}
STATUS_HELP = {
    "not_started": "Nobody has started this task yet. Waiting to be picked up.",
    "ready": "Everything this task needs is in place. An artist can start now.",
    "wip": "Someone is working on it right now.",
    "review": "Done for now and waiting for a lead to look at it.",
    "retake": "Reviewed and needs changes. Read the latest note, then fix it.",
    "approved": "Signed off. Only change it if a lead asks.",
    "on_hold": "Paused on purpose. Don't work on it until it is set back.",
    "omitted": "Cut from the project. Kept only for the record.",
}

NAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]*$")
TEX_FILE_RE = re.compile(r"^T_(?P<set>.+)_(?P<map>BC|N|ORM|E)\.(png|tga|tif|tiff|jpg|jpeg|exr)$", re.IGNORECASE)
IMAGE_EXT = (".png", ".jpg", ".jpeg", ".tga", ".tif", ".tiff", ".bmp", ".webp", ".exr")


def category(cat_id):
    for c in CATEGORIES:
        if c[0] == cat_id:
            return c
    return CATEGORIES[3]


def validate_name(name):
    """"" if the name is valid, else the reason."""
    if not name:
        return "The name is empty."
    if not NAME_RE.match(name):
        return "Start with a letter, then use only letters, digits and _."
    return ""


def engine_asset_name(name, mesh_type):
    return ("SK_" if str(mesh_type).upper() == "SKELETAL" else "SM_") + name


# Industry naming inside the Blender files (Allar / Epic style), for assets and environments made from 2.0's naming
# on: materials M_<Asset>[_<Part>], mesh objects SM_<Asset> / SM_<Asset>_high, the library entry SM_ / SK_<Asset>,
# levels L_<Env>. Older ones keep the names they were made with. Unreal names drop M_ (MI_<Asset>, T_<Asset>_BC).
NAMING = "ue"
MATERIAL_PREFIX = "M_"


def prefixed(data):
    """True for an entity made with the industry naming (asset.json / environment.json "naming")."""
    return (data or {}).get("naming") == NAMING


def material_name(base, data=None):
    """The Blender material for an asset (or one of its parts: base "Crate_Metal")."""
    if prefixed(data) and not base.startswith(MATERIAL_PREFIX):
        return MATERIAL_PREFIX + base
    return base


def material_base(name):
    """A material's name without M_: its texture set and Unreal name (MI_<base>, T_<base>_BC)."""
    return name[len(MATERIAL_PREFIX):] if name.startswith(MATERIAL_PREFIX) and len(name) > 2 else name


def library_entry_name(asset_dir, data=None):
    """The collection that is the asset in Blender's asset library (in its model file)."""
    data = data if data is not None else entity_data(asset_dir)
    name = entity_name(asset_dir, data)
    return engine_asset_name(name, data.get("mesh_type", "static")) if prefixed(data) else name


def tasks_for(cat_id, mesh_type, sculpt=None):
    """The asset type's tasks in pipeline order. Skeletal meshes get Rigging and Animation; sculpt=True / False
    adds / removes Sculpting (default: characters sculpt)."""
    tasks = list(category(cat_id)[3])
    if str(mesh_type).upper() == "SKELETAL":
        tasks += [t for t in ("RIG", "ANIM") if t not in tasks]
    if sculpt is True and "MDL" in tasks and "SCULPT" not in tasks:
        tasks.append("SCULPT")
    if sculpt is False and "SCULPT" in tasks:
        tasks.remove("SCULPT")
    return sorted(tasks, key=ASSET_TASKS.index)


def steps(entity_dir, data=None, skip_apps=()):
    """The entity's tasks in pipeline order (what Next step / Previous step walk through). skip_apps: leave out
    tasks done in these apps (Blender leaves out "unreal": Implementation is Unreal work)."""
    data = data if data is not None else entity_data(entity_dir)
    if entity_kind(entity_dir) == "environment":
        return list(ENV_TASK_IDS)
    have = list((data.get("tasks") or {}).keys()) or tasks_for(data.get("category", "Prop"),
                                                               data.get("mesh_type", "static"))
    return sorted([t for t in have if t in ASSET_TASKS and TASK_APPS.get(t) not in skip_apps],
                  key=ASSET_TASKS.index)


def next_step(entity_dir, task, direction=1, data=None, skip_apps=()):
    """The task after (direction 1) or before (-1) task, skipping omitted ones; "" at either end."""
    data = data if data is not None else entity_data(entity_dir)
    order = steps(entity_dir, data, skip_apps)
    if task not in order:
        return ""
    st = data.get("tasks") or {}
    i = order.index(task) + direction
    while 0 <= i < len(order):
        if (st.get(order[i]) or {}).get("status") != "omitted":
            return order[i]
        i += direction
    return ""


def env_task(task_id):
    for t in ENV_TASKS:
        if t[0] == task_id:
            return t
    if task_id == "CONCEPT":
        return ("CONCEPT", TASK_LABELS["CONCEPT"], TASK_CODES["CONCEPT"], "")
    return (task_id, task_id.title(), task_id[:3], "blender")


def rollup_status(statuses):
    """Asset status from its task statuses (ShotGrid style). Omitted tasks are ignored."""
    active = [s for s in statuses if s != "omitted"]
    if not statuses:
        return "not_started"
    if not active:
        return "omitted"
    if all(s == "approved" for s in active):
        return "approved"
    for s in ("retake", "review"):
        if s in active:
            return s
    if "wip" in active or "approved" in active:
        return "wip"
    if all(s == "on_hold" for s in active):
        return "on_hold"
    if "ready" in active:
        return "ready"
    if "on_hold" in active:
        return "on_hold"
    return "not_started"


# ---------------------------------------------------------------------------
# Finding things
# ---------------------------------------------------------------------------
def entity_json_path(entity_dir):
    """asset.json or environment.json of a folder, or ""."""
    for n in (ASSET_JSON, ENV_JSON):
        p = os.path.join(entity_dir, n)
        if os.path.isfile(p):
            return p
    return ""


def entity_kind(entity_dir):
    """"asset", "environment" or ""."""
    p = entity_json_path(entity_dir)
    return "" if not p else ("environment" if os.path.basename(p) == ENV_JSON else "asset")


def entity_data(entity_dir):
    return read_json(entity_json_path(entity_dir), {}) or {} if entity_dir else {}


def entity_name(entity_dir, data=None):
    data = data if data is not None else entity_data(entity_dir)
    return data.get("name") or os.path.basename(os.path.normpath(entity_dir))


def find_entity_dir(path, stop_at=""):
    """Nearest folder at or above path with an asset.json or environment.json, or ""."""
    if not path:
        return ""
    d = path if os.path.isdir(path) else os.path.dirname(path)
    d = os.path.normpath(os.path.abspath(d))
    for _ in range(12):
        if entity_json_path(d):
            return d
        if stop_at and os.path.normcase(d) == os.path.normcase(os.path.normpath(stop_at)):
            break
        parent = os.path.dirname(d)
        if parent == d:
            break
        d = parent
    return ""


def find_asset_dir(path):
    d = find_entity_dir(path)
    return d if d and entity_kind(d) == "asset" else ""


def find_env_dir(path):
    d = find_entity_dir(path)
    return d if d and entity_kind(d) == "environment" else ""


def file_tasks(path):
    """(entity_dir, [tasks]) a work file serves: <Asset>.blend -> MDL, <Asset>_Rig.blend -> RIG, <Asset>_Tex.blend -> TEX,
    <Asset>.spp -> TEX, the animation file
    -> ANIM, <Env>.blend -> BLOCKOUT, LAYOUT. ("", []) for anything else (Export, .local, other files)."""
    ed = find_entity_dir(path)
    if not ed:
        return "", []
    kind = entity_kind(ed)
    p = os.path.normcase(os.path.normpath(path))
    if p == os.path.normcase(concept_file(ed)):
        return ed, ["CONCEPT"]
    if kind == "environment":
        return ed, [t for t in ENV_TASK_IDS if p == os.path.normcase(env_file(ed, t))]
    if p == os.path.normcase(asset_file(ed)):
        return ed, ["MDL"]
    if p == os.path.normcase(rig_file(ed)):
        return ed, ["RIG"]
    if p == os.path.normcase(sculpt_file(ed)):
        return ed, ["SCULPT"]
    if p == os.path.normcase(tex_file(ed)):
        return ed, ["TEX"]
    if p == os.path.normcase(painter_project(ed)):
        return ed, ["TEX"]
    if p == os.path.normcase(anim_file(ed)):
        return ed, ["ANIM"]
    return ed, []


def task_of_path(path):
    """(entity_dir, task) of a work file: the first task it serves that isn't approved yet (a file can serve two,
    e.g. Modeling and Rigging); ("", "") for files that are no work file."""
    ed, tasks = file_tasks(path)
    if not tasks:
        return ed, ""
    st = entity_data(ed).get("tasks") or {}
    open_ = [t for t in tasks if (st.get(t) or {}).get("status") not in ("approved", "omitted")]
    return ed, (open_ or tasks)[0]


def asset_dir_for(root, name, cat_id, env=""):
    lay = layout.load(root)
    if env:
        return os.path.join(root, lay.environments, env, name)
    top = CATEGORY_TOP.get(cat_id, "props")
    if top == "props":
        return os.path.join(root, lay[top], cat_id, name)
    return os.path.join(root, lay[top], name)


def env_dir_for(root, env):
    return os.path.join(root, layout.load(root).environments, env)


def iter_assets(root):
    """Every asset folder of a project: Characters, Props, Materials and the environments' own assets."""
    lay = layout.load(root)
    skip = lay.reserved()
    for base in lay.entity_roots(root):
        if not os.path.isdir(base):
            continue
        for dirpath, dirnames, filenames in os.walk(base):
            if ASSET_JSON in filenames:
                yield dirpath
                dirnames[:] = []
            else:
                dirnames[:] = sorted(d for d in dirnames if not d.startswith(".") and d.lower() not in skip)


def iter_envs(root):
    base = os.path.join(root, layout.load(root).environments)
    if not os.path.isdir(base):
        return
    for n in sorted(os.listdir(base)):
        d = os.path.join(base, n)
        if os.path.isfile(os.path.join(d, ENV_JSON)):
            yield d


# ---------------------------------------------------------------------------
# Folders and work files of one asset / environment
# ---------------------------------------------------------------------------
def ref_dir(entity_dir):
    return os.path.join(entity_dir, layout.for_path(entity_dir).ref)


def images_dir(asset_dir):
    """<asset>/Images: a 2D / UI asset's finished images (what its Publish sends)."""
    return os.path.join(asset_dir, layout.IMAGES_DIR)


def files_dir(entity_dir, task):
    """The folder a task without an app works in (TASK_APPS "files"): Images, or Ref for Concept."""
    return images_dir(entity_dir) if task == "IMAGES" else ref_dir(entity_dir)


def export_dir(entity_dir):
    """<entity>/Export: what Unreal imports (written by Publish, shared by checking it in)."""
    return os.path.join(entity_dir, layout.for_path(entity_dir).export)


TASK_THUMBS_DIR = "thumbs"         # <entity>/.pipeline/thumbs/<TASK>.png: picture of the task's work (Blender, on save)


def task_thumb(entity_dir, task):
    """<entity>/.pipeline/thumbs/<TASK>.png: a picture of the task's work file, made by Blender every time it is
    saved. GM's Screen shows the latest task's picture as the item's thumbnail."""
    return os.path.join(entity_dir, layout.PIPELINE_DIR, TASK_THUMBS_DIR, f"{task}.png")


def local_dir(entity_dir, *sub):
    """<entity>/.local/...: this person's scratch output, never shared."""
    return os.path.join(entity_dir, layout.LOCAL_DIR, *sub)


def tex_export_dir(asset_dir):
    """Painter's T_<Set>_<Map> exports (per person; Publish copies them into Export)."""
    return local_dir(asset_dir, layout.TEXTURES_SUBDIR)


def bake_dir(asset_dir):
    """Low / high FBX for Painter's bake (per person)."""
    return local_dir(asset_dir, layout.TEX_BAKE_DIR)


def asset_file(asset_dir, name=None):
    """<Asset>.blend: Modeling only (the rig is never in this file)."""
    name = name or entity_name(asset_dir)
    return os.path.join(asset_dir, layout.for_path(asset_dir).asset_file(name) + ".blend")


def rig_file(asset_dir, name=None):
    """<Asset>_Rig.blend: Rigging of a skeletal asset (armature + the skinned copy of the model's Low mesh)."""
    name = name or entity_name(asset_dir)
    return os.path.join(asset_dir, layout.for_path(asset_dir).rig_file(name) + ".blend")


def tex_file(asset_dir, name=None):
    """<Asset>_Tex.blend: Texturing (materials on the linked model; a Material asset's own material)."""
    name = name or entity_name(asset_dir)
    return os.path.join(asset_dir, layout.for_path(asset_dir).tex_file(name) + ".blend")


def is_trim_sheet(data):
    """Material assets are trim sheets / shared materials other assets link."""
    return (data or {}).get("category") == "Material"


def is_skeletal(data):
    return str((data or {}).get("mesh_type", "static")).upper() == "SKELETAL"


def anim_file(asset_dir, name=None):
    """Animations/<Asset>_Anim.blend."""
    name = name or entity_name(asset_dir)
    lay = layout.for_path(asset_dir)
    return os.path.join(asset_dir, lay.animations, lay.anim_file(name) + ".blend")


def env_file(env_dir, task="BLOCKOUT", name=None):
    """<Env>_<Step>.blend: one Blender file per environment task (it mirrors the step's Unreal sublevel)."""
    name = name or entity_name(env_dir)
    return os.path.join(env_dir, layout.for_path(env_dir).env_file(name, ENV_STEP.get(task, task)) + ".blend")


def sculpt_file(asset_dir, name=None):
    """<Asset>_Sculpt.blend: high-res sculpt (characters, hero assets); Modeling bakes from it."""
    name = name or entity_name(asset_dir)
    return os.path.join(asset_dir, layout.for_path(asset_dir).sculpt_file(name) + ".blend")


def concept_file(entity_dir, name=None):
    """<Name>_Concept.blend: an asset's or environment's Concept file, a 3D base to paint concept art over (the
    finished images go in Ref/). Optional, and never published."""
    name = name or entity_name(entity_dir)
    return os.path.join(entity_dir, layout.for_path(entity_dir).concept_file(name) + ".blend")


def blender_file(entity_dir, task):
    """The .blend a task opens in Blender (Concept: its optional Concept file), or ""."""
    if task == "CONCEPT":
        return concept_file(entity_dir)
    f = work_file(entity_dir, task)
    return f if f.endswith(".blend") else ""


def painter_project(asset_dir, name=None):
    name = name or entity_name(asset_dir)
    return os.path.join(asset_dir, layout.for_path(asset_dir).painter_file(name) + ".spp")


def work_file(entity_dir, task):
    """Work file of any Blender / Painter task (it may not exist yet); "" for Unreal tasks. Concept: its optional
    <Name>_Concept.blend (the paintings are concept.paintings)."""
    if task == "CONCEPT":
        return concept_file(entity_dir)
    if entity_kind(entity_dir) == "environment":
        return env_file(entity_dir, task) if task in ENV_TASK_IDS else ""
    if task == "TEX":
        return tex_file(entity_dir)
    if task == "ANIM":
        return anim_file(entity_dir)
    if task == "RIG":
        return rig_file(entity_dir)
    if task == "SCULPT":
        return sculpt_file(entity_dir)
    if task == "MDL":
        return asset_file(entity_dir)
    return ""


def existing_work_file(entity_dir, task):
    f = work_file(entity_dir, task)
    return f if f and os.path.isfile(f) else ""


def designer_dir(asset_dir):
    return os.path.join(asset_dir, layout.TEX_DESIGNER_DIR)


def latest_sbs(asset_dir):
    d = designer_dir(asset_dir)
    try:
        files = [os.path.join(d, f) for f in os.listdir(d) if f.lower().endswith(".sbs")]
    except OSError:
        return ""
    return max(files, key=os.path.getmtime) if files else ""


def painter_job_path(asset_dir):
    return os.path.join(asset_dir, layout.PIPELINE_DIR, "painter_job.json")


def asset_folders(asset_dir_or_root, cat_id, mesh_type):
    """Folders inside a new asset, relative to it."""
    lay = layout.for_path(asset_dir_or_root)
    tasks = tasks_for(cat_id, mesh_type)
    folders = [lay.ref, lay.export]
    if "ANIM" in tasks:
        folders.append(lay.animations)
    if cat_id == "Material":
        folders.append(layout.TEX_DESIGNER_DIR)
    if "IMAGES" in tasks:
        folders.append(layout.IMAGES_DIR)
    return folders


def texture_sets(asset_dir, folder=None):
    """{set: {map: path}} of the T_<Set>_<Map> files in a folder (default: this person's Painter exports)."""
    d = folder or tex_export_dir(asset_dir)
    sets = {}
    try:
        names = sorted(os.listdir(d))
    except OSError:
        return sets
    for f in names:
        m = TEX_FILE_RE.match(f)
        if m:
            sets.setdefault(m.group("set"), {})[m.group("map").upper()] = os.path.join(d, f)
    return sets


# ---------------------------------------------------------------------------
# Creating
# ---------------------------------------------------------------------------
def new_task_entry(status="not_started", assignee=""):
    return {"status": status, "assignee": assignee, "file": "", "updated": ""}


def new_asset_json(name, cat_id, mesh_type, env="", tex_size=2048, user=None, description="", assignee=""):
    t = now_iso()
    return {
        "schema": SCHEMA_VERSION, "type": "asset", "name": name, "category": cat_id,
        "kind": "unique" if env else "library", "environment": env or "",
        "mesh_type": str(mesh_type).lower(),
        "engine_name": engine_asset_name(name, mesh_type) if category(cat_id)[4] else "",
        "texture_size": int(tex_size), "texel_density_target": TEXEL_DENSITY_TARGET,
        "description": description, "tags": [], "created": t, "created_by": user or os_user(), "updated": t,
        "naming": NAMING,
        "tasks": {k: new_task_entry(assignee=assignee) for k in tasks_for(cat_id, mesh_type)},
        "exports": {},
    }


def new_env_json(name, user=None, description="", assignee=""):
    t = now_iso()
    return {
        "schema": SCHEMA_VERSION, "type": "environment", "name": name, "description": description,
        "created": t, "created_by": user or os_user(), "updated": t, "naming": NAMING,
        "tasks": {k: new_task_entry(assignee=assignee) for k in ENV_ALL_TASKS},
    }


def create_asset(root, name, cat_id, mesh_type, env="", tex_size=2048, user=None, description="", assignee=""):
    """Folders + asset.json. Returns the asset folder. Raises ValueError / FileExistsError / OSError."""
    err = validate_name(name)
    if err:
        raise ValueError(err)
    if cat_id not in CATEGORY_IDS:
        raise ValueError(f"Unknown category {cat_id}")
    if name.lower() in layout.load(root).reserved():
        raise ValueError(f"{name} is the name of a pipeline folder: pick another name.")
    if env and not os.path.isfile(os.path.join(env_dir_for(root, env), ENV_JSON)):
        raise ValueError(f"The environment {env} does not exist.")
    d = asset_dir_for(root, name, cat_id, env)
    if os.path.exists(d):
        raise FileExistsError(d)
    for f in asset_folders(root, cat_id, mesh_type):
        os.makedirs(os.path.join(d, *f.split("/")), exist_ok=True)
    write_json(os.path.join(d, ASSET_JSON),
               new_asset_json(name, cat_id, mesh_type, env, tex_size, user, description, assignee))
    return d


def create_env(root, name, user=None, description="", assignee=""):
    """Folders + environment.json. Returns the environment folder."""
    err = validate_name(name)
    if err:
        raise ValueError(err)
    d = env_dir_for(root, name)
    if os.path.exists(d):
        raise FileExistsError(d)
    lay = layout.load(root)
    for sub in (lay.ref, lay.export):
        os.makedirs(os.path.join(d, sub), exist_ok=True)
    write_json(os.path.join(d, ENV_JSON), new_env_json(name, user, description, assignee))
    return d


# ---------------------------------------------------------------------------
# Changing
# ---------------------------------------------------------------------------
def update_entity(entity_dir, fn):
    path = entity_json_path(entity_dir)
    if not path:
        raise OSError(f"No asset.json or environment.json in {entity_dir}")
    return update_json(path, fn)


def set_task(entity_dir, task, status=None, file_path=None, assignee=None):
    """Change one task. Returns a copy of the task as it was."""
    before = {}

    def fn(data):
        t = data.setdefault("tasks", {}).setdefault(task, new_task_entry())
        before.update(t)
        if status is not None:
            t["status"] = status
        if assignee is not None:
            t["assignee"] = assignee
        if file_path:
            t["file"] = rel(file_path, entity_dir)
        t["updated"] = now_iso()

    update_entity(entity_dir, fn)
    return before


def record_export(asset_dir, key, value):
    return update_entity(asset_dir, lambda d: d.setdefault("exports", {}).__setitem__(key, value))


# ---------------------------------------------------------------------------
# What the team knows about a task (Blender panel)
# ---------------------------------------------------------------------------
def note_key(root, entity_dir):
    """Folder name of an item's notes in .gmscreen/notes."""
    return re.sub(r"[^A-Za-z0-9_.-]", "__", rel(entity_dir, root))


def task_info(root, entity_dir, task=""):
    """{"status", "assignee" (name), "note": {"author", "time", "text"} | None} for the Blender panel."""
    from . import project
    out = {"status": "", "assignee": "", "note": None}
    try:
        data = entity_data(entity_dir)
        t = (data.get("tasks") or {}).get(task) or {}
        team = project.users(root)
        out["status"] = t.get("status", "")
        out["assignee"] = project.user_name(root, t.get("assignee", ""), team)
        nd = os.path.join(root, layout.GMS_DIR, "notes", note_key(root, entity_dir))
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
            out["note"] = {"author": project.user_name(root, best.get("author", ""), team),
                           "time": best.get("time", ""), "text": best.get("text", "")}
    except (OSError, ValueError, AttributeError):
        pass
    return out
