"""Folder and file names of a project.

Every name can be changed per project in <root>/.gmscreen/layout.json (GM's Screen > Settings > Folder Layout).
Code never hard-codes a folder name: it asks the Layout of the project that holds the path it works on:

    lay = layout.for_path(some_file)        # finds the project root, reads layout.json (cached)
    lay.task_dir(asset_dir, "MDL")          # <asset>/MDL
    lay.asset_file("Crate", "MDL")          # "Crate_MDL"

Default layout:
    <Project>/
      Assets/<Category>/<Asset>/       asset.json, Ref/, MDL/, TEX/, RIG/, ANIM/, Publish/<TASK>/, .local/
      Environments/<Env>/              environment.json, Ref/, Blockout/, Layout/, Assets/<Asset>/, Publish/
      Ref/  Documents/  Story/         project-wide material
      .pipeline/BlenderAssetLibrary.blend
      .gmscreen/                       tracker data (project.json, layout.json, users, notes, issues, activity)
"""
import os
import re
import time

from .util import norm, read_json, write_json

GMS_DIR = ".gmscreen"
LAYOUT_FILE = "layout.json"
BLENDER_PROJECT_MARKER = ".blender_project"     # Blender 5.x project marker; also written for every project

# role: (default, what it is, kind). kind: "top" = folder in the project root, "entity" = folder inside every asset /
# environment, "task" = a task's folder, "file" = file name pattern, "path" = path in the project.
ROLES = [
    ("assets",        "Assets",         "Shared assets (one folder per category, then per asset)", "top"),
    ("environments",  "Environments",   "Environments (one folder each)", "top"),
    ("project_ref",   "Ref",            "Project reference (mood boards, concept art, style guides)", "top"),
    ("documents",     "Documents",      "Project documents (design docs, schedules, briefs)", "top"),
    ("story",         "Story",          "Story (script, storyboards, lore)", "top"),
    ("env_assets",    "Assets",         "Inside an environment: the assets only it uses", "entity"),
    ("ref",           "Ref",            "Reference images (in every asset and environment)", "entity"),
    ("publish",       "Publish",        "Published files (what Unreal and the asset library use)", "entity"),
    ("MDL",           "MDL",            "Modeling task folder", "task"),
    ("TEX",           "TEX",            "Texturing task folder (Painter / Designer files)", "task"),
    ("RIG",           "RIG",            "Rigging task folder", "task"),
    ("ANIM",          "ANIM",           "Animation task folder", "task"),
    ("BLOCKOUT",      "Blockout",       "Environment Blockout task folder", "task"),
    ("LAYOUT",        "Layout",         "Environment Layout task folder", "task"),
    ("asset_file",    "{asset}_{task}", "Asset work file name ({asset}, {task}; the extension is added)", "file"),
    ("env_file",      "{env}_{task}",   "Environment work file name ({env}, {task} = Blockout / Layout)", "file"),
    ("painter_file",  "{asset}",        "Painter project name ({asset}; .spp is added)", "file"),
    ("asset_library", ".pipeline/BlenderAssetLibrary.blend", "Blender asset library file (generated)", "path"),
]
DEFAULTS = {r[0]: r[1] for r in ROLES}
ROLE_KIND = {r[0]: r[3] for r in ROLES}
ROLE_HELP = {r[0]: r[2] for r in ROLES}
PROJECT_FOLDER_ROLES = ("project_ref", "documents", "story")
TASK_ROLES = ("MDL", "TEX", "RIG", "ANIM", "BLOCKOUT", "LAYOUT")
_FILE_NEEDS = {"asset_file": ("{asset}", "{task}"), "env_file": ("{env}", "{task}"), "painter_file": ("{asset}",)}

# Fixed names (not part of the editable layout)
LOCAL_DIR = ".local"              # per-person output (live exports, Painter textures); never shared
EXPORT_SUBDIR = "Export"          # <asset>/.local/Export: mesh / animation exports for Live update UE
TEXTURES_SUBDIR = "Textures"      # <asset>/.local/Textures: Painter's T_<Set>_<Map> exports
TEX_BAKE_DIR = "Bake"             # TEX/Bake: low / high FBX for Painter's bake
TEX_DESIGNER_DIR = "Designer"     # TEX/Designer: Substance Designer graphs (Material category)
PIPELINE_DIR = ".pipeline"        # TEX/.pipeline: Painter job; <Env>/.pipeline: level sync state


def validate(names):
    """Problems with a layout dict, as sentences ([] = fine)."""
    errs = []
    bad = re.compile(r'[<>:"|?*\\]')
    for role, _default, what, kind in ROLES:
        v = str(names.get(role, "")).strip()
        if not v:
            errs.append(f"{what}: can't be empty.")
            continue
        if bad.search(v) or (v.startswith(("/", ".")) and kind != "path") or ".." in v.split("/"):
            errs.append(f"{what}: '{v}' has characters that can't be in a folder or file name.")
        if kind in ("top", "entity", "task") and "/" in v:
            errs.append(f"{what}: '{v}' must be a single folder name (no /).")
        if kind == "file":
            for n in _FILE_NEEDS[role]:
                if n not in v:
                    errs.append(f"{what}: must contain {n}.")
            try:
                v.format(asset="A", env="E", task="T")
            except (KeyError, IndexError, ValueError):
                errs.append(f"{what}: only {{asset}}, {{env}} and {{task}} can be used in braces.")
        if kind == "path" and not v.lower().endswith(".blend"):
            errs.append(f"{what}: must end in .blend.")
    tops = [str(names.get(r, "")).strip().lower() for r, k in ROLE_KIND.items() if k == "top"]
    tops = [t for t in tops if t]
    if len(set(tops)) != len(tops):
        errs.append("The top folders (Assets, Environments, Ref, Documents, Story) need different names.")
    env_inside = [names.get(r) for r in ("env_assets", "ref", "publish", "BLOCKOUT", "LAYOUT")]
    if len(set(env_inside)) != len(env_inside):
        errs.append("Inside an environment, Assets, Ref, Publish, Blockout and Layout need different names.")
    asset_inside = [names.get(r) for r in ("ref", "publish", "MDL", "TEX", "RIG", "ANIM")]
    if len(set(asset_inside)) != len(asset_inside):
        errs.append("Inside an asset, Ref, Publish and the task folders need different names.")
    return errs


class Layout:
    """The names one project uses. Read-only; GM's Screen saves changes with save()."""

    def __init__(self, names=None, root=""):
        lay = dict(DEFAULTS)
        lay.update({k: str(v).strip() for k, v in (names or {}).items() if k in DEFAULTS and str(v).strip()})
        if validate(lay):
            lay = dict(DEFAULTS)          # a broken file never breaks the tools: use the defaults
        self.names = lay
        self.root = root

    def __getitem__(self, role):
        return self.names[role]

    # top folders
    @property
    def assets(self):
        return self.names["assets"]

    @property
    def environments(self):
        return self.names["environments"]

    @property
    def env_assets(self):
        return self.names["env_assets"]

    @property
    def ref(self):
        return self.names["ref"]

    @property
    def publish(self):
        return self.names["publish"]

    def task_folder(self, task):
        """Folder name of a task (MDL, TEX, RIG, ANIM, BLOCKOUT, LAYOUT); "" for Unreal-only tasks."""
        return self.names.get(task, "") if task in TASK_ROLES else ""

    def task_dir(self, entity_dir, task):
        return os.path.join(entity_dir, self.task_folder(task))

    def task_of_folder(self, folder):
        """Task id of a task folder name, or ""."""
        for t in TASK_ROLES:
            if self.names[t] == folder:
                return t
        return ""

    # file names (no extension)
    def asset_file(self, asset, task):
        return self.names["asset_file"].format(asset=asset, task=task)

    def env_file(self, env, task_label):
        return self.names["env_file"].format(env=env, task=task_label.replace(" ", ""))

    def painter_file(self, asset):
        return self.names["painter_file"].format(asset=asset)

    def library_file(self, root=None):
        return os.path.join(root or self.root, *self.names["asset_library"].split("/"))

    def project_folders(self, root=None):
        """[(role, description, path)] of the plain project folders (Ref, Documents, Story by default)."""
        r = root or self.root
        return [(role, ROLE_HELP[role], os.path.join(r, self.names[role])) for role in PROJECT_FOLDER_ROLES]


DEFAULT = Layout()


# ---------------------------------------------------------------------------
# Reading and saving
# ---------------------------------------------------------------------------
def layout_path(root):
    return os.path.join(root, GMS_DIR, LAYOUT_FILE)


def read_names(root):
    """The names saved for a project (defaults for anything missing)."""
    lay = dict(DEFAULTS)
    data = read_json(layout_path(root), {}) if root else {}
    if isinstance(data, dict):
        lay.update({k: v for k, v in (data.get("names") or {}).items() if k in DEFAULTS and v})
    return lay


def previous(root):
    """Names the project used before a rename (newest last), so older Unreal tags and links still resolve."""
    data = read_json(layout_path(root), {}) if root else {}
    return [p for p in (data.get("previous") or []) if isinstance(p, dict)] if isinstance(data, dict) else []


# Existing top folders that already serve a role (matched without case): a project made from an existing folder
# uses them under their own names instead of adding a second folder next to them.
ROLE_SYNONYMS = {
    "assets": ("assets", "asset"),
    "environments": ("environments", "environment", "envs", "env", "levels"),
    "project_ref": ("ref", "refs", "reference", "references", "concept", "concepts", "concept art", "moodboards"),
    "documents": ("documents", "docs", "doc", "design", "gdd"),
    "story": ("story", "script", "scripts", "lore", "narrative", "storyboards"),
}


def adopt_existing(root):
    """Before a folder becomes a project: name each top-level role after the folder that already plays it.
    Returns {role: folder name} for the roles it took over."""
    try:
        have = {n.lower(): n for n in os.listdir(root) if os.path.isdir(os.path.join(root, n))}
    except OSError:
        return {}
    names, taken = read_names(root), {}
    for role, words in ROLE_SYNONYMS.items():
        if names[role].lower() in have:
            continue
        hit = next((have[w] for w in words if w in have and have[w] not in taken.values()), "")
        if hit:
            names[role] = hit
            taken[role] = hit
    if taken and not validate(names):
        save(root, names)
    return taken


def save(root, names, replaced=None):
    """Write the project's layout. replaced: the names it replaces (kept as history, last 10)."""
    hist = previous(root)
    if replaced and replaced != names:
        hist = (hist + [{k: replaced.get(k) for k in DEFAULTS}])[-10:]
    write_json(layout_path(root), {"schema": 1, "names": {k: names[k] for k in DEFAULTS if k in names},
                                   "previous": hist})
    _cache.pop(norm(root), None)


_cache = {}             # norm(root) -> (mtime, Layout, time checked)
_root_cache = {}        # norm(folder) -> root ("" = none)


def load(root):
    """Layout of a project root. Cached; layout.json is checked for changes at most every 2 s."""
    if not root:
        return DEFAULT
    key = norm(root)
    hit = _cache.get(key)
    now = time.monotonic()
    if hit and now - hit[2] < 2.0:
        return hit[1]
    try:
        mt = os.path.getmtime(layout_path(root))
    except OSError:
        mt = None
    if hit and hit[0] == mt:
        _cache[key] = (mt, hit[1], now)
        return hit[1]
    lay = Layout(read_names(root), root)
    _cache[key] = (mt, lay, now)
    return lay


def is_project_root(folder):
    return os.path.isdir(os.path.join(folder, GMS_DIR)) or os.path.isdir(os.path.join(folder, BLENDER_PROJECT_MARKER))


def find_root(path):
    """Project root holding path (the folder with .gmscreen or .blender_project), or ""."""
    if not path:
        return ""
    p = os.path.abspath(path)
    d = p if os.path.isdir(p) else os.path.dirname(p)
    key = norm(d)
    if key in _root_cache:
        return _root_cache[key]
    probe, found = d, ""
    for _ in range(32):
        if is_project_root(probe):
            found = probe
            break
        parent = os.path.dirname(probe)
        if parent == probe:
            break
        probe = parent
    _root_cache[key] = found
    return found


def for_path(path):
    """Layout of the project holding path (the defaults outside a project)."""
    return load(find_root(path))


def forget_roots():
    """Clear the root cache (after a project is created or moved)."""
    _root_cache.clear()
