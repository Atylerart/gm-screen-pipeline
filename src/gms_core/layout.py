"""Folder and file names of a project.

Every name can be changed per project in <root>/.gmscreen/layout.json (GM's Screen > Settings > Folder Layout).
Code never hard-codes a folder name: it asks the Layout of the project that holds the path it works on:

    lay = layout.for_path(some_file)        # finds the project root, reads layout.json (cached)
    lay.asset_file("Crate")                 # "Crate"  (Crate.blend, the asset's one Blender file)

Default layout (UE style guide; Unreal's Content/<Project>/ mirrors it path for path, see ue_paths):
    <Project>/                           the art folder (source files; Unreal imports only from Export/)
      Characters/<Asset>/                <Asset>.blend, <Asset>.spp, Animations/<Asset>_Anim.blend, Ref/, Export/
      Props/<Category>/<Asset>/          (same)
      Props/UI/<Asset>/                  2D / UI assets: Images/, Ref/, Export/
      Materials/<Asset>/                 material and decal assets (.spp / Designer graphs)
      Environments/<Env>/                <Env>.blend, Ref/, Export/, and the assets only this environment uses
      Ref/  Documents/  Story/           project-wide material
      blender_assets.cats.txt            the Blender asset library's catalogs (the project folder is the library)
      .pipeline/ue_cache/                Unreal meshes exported for level sync (generated)
      .gmscreen/                         tracker data (project.json, layout.json, users, notes, issues, activity)
In <Asset>.blend: Blockout, High, Low and Collision collections, and the asset library entry (a collection named
<Asset>, not in the scene, holding the Blockout until a finished mesh is published, then EXPORT_). Export/ holds what Unreal imports (SM_/SK_ FBX,
T_ textures, Anim/AS_ FBX); publishing writes it, and checking it in is what shares it.
"""
import os
import re
import time

from .util import norm, read_json, write_json

GMS_DIR = ".gmscreen"
LAYOUT_FILE = "layout.json"
BLENDER_PROJECT_MARKER = ".blender_project"     # Blender 5.x project marker; also written for every project

# role: (default, what it is, kind). kind: "top" = folder in the project root, "entity" = folder inside every asset /
# environment, "file" = file name pattern, "path" = path in the project.
ROLES = [
    ("characters",    "Characters",     "Characters (one folder per character)", "top"),
    ("props",         "Props",          "Props, weapons, vehicles, foliage, kits... (one folder per category, then "
                                        "per asset)", "top"),
    ("materials",     "Materials",      "Material and decal assets", "top"),
    ("environments",  "Environments",   "Environments (one folder each)", "top"),
    ("project_ref",   "Ref",            "Project reference (mood boards, concept art, style guides)", "top"),
    ("documents",     "Documents",      "Project documents (design docs, schedules, briefs)", "top"),
    ("story",         "Story",          "Story (script, storyboards, lore)", "top"),
    ("ref",           "Ref",            "Reference images (in every asset and environment)", "entity"),
    ("export",        "Export",         "What Unreal imports (written by Publish)", "entity"),
    ("animations",    "Animations",     "Animation files of an asset", "entity"),
    ("asset_file",    "{asset}",        "Asset Blender file ({asset}; .blend is added)", "file"),
    ("sculpt_file",   "{asset}_Sculpt", "Sculpt file ({asset}; .blend is added)", "file"),
    ("rig_file",      "{asset}_Rig",    "Rig file of a skeletal asset ({asset}; .blend is added)", "file"),
    ("tex_file",      "{asset}_Tex",    "Texturing file: links the model and holds its materials ({asset}; .blend "
                                        "is added)", "file"),
    ("anim_file",     "{asset}_Anim",   "Animation file name ({asset}; .blend is added)", "file"),
    ("env_file",      "{env}_{step}",   "Environment step file ({env}, {step}: Blockout, Layout, Dressing, Lighting, "
                                        "Polish; .blend is added)", "file"),
    ("painter_file",  "{asset}",        "Painter project name ({asset}; .spp is added)", "file"),
    ("concept_file",  "{asset}_Concept", "Concept file of an asset or environment, a 3D base to paint over ({asset}; "
                                        ".blend is added)", "file"),
    ("ue_cache", ".pipeline/ue_cache", "Unreal meshes exported for level sync (generated)", "path"),
]
DEFAULTS = {r[0]: r[1] for r in ROLES}
ROLE_KIND = {r[0]: r[3] for r in ROLES}
ROLE_HELP = {r[0]: r[2] for r in ROLES}
PROJECT_FOLDER_ROLES = ("project_ref", "documents", "story")
ENTITY_ROOT_ROLES = ("characters", "props", "materials", "environments")
_FILE_NEEDS = {"asset_file": ("{asset}",), "sculpt_file": ("{asset}",), "rig_file": ("{asset}",),
               "tex_file": ("{asset}",),
               "anim_file": ("{asset}",), "env_file": ("{env}", "{step}"),
               "painter_file": ("{asset}",), "concept_file": ("{asset}",)}

# Fixed names (not part of the editable layout)
LOCAL_DIR = ".local"              # per-person scratch (Painter's bake meshes, its texture exports); never shared
TEXTURES_SUBDIR = "Textures"      # <asset>/.local/Textures: Painter's T_<Set>_<Map> exports (Publish copies them)
TEX_BAKE_DIR = "Bake"             # <asset>/.local/Bake: low / high FBX for Painter's bake
TEX_DESIGNER_DIR = "Designer"     # <asset>/Designer: Substance Designer graphs (Material category)
IMAGES_DIR = "Images"             # <asset>/Images: a 2D / UI asset's finished images (Publish sends them)
PIPELINE_DIR = ".pipeline"        # <asset>/.pipeline: Painter job; <Env>/.pipeline: level sync state
ANIM_EXPORT_DIR = "Anim"          # <asset>/Export/Anim: AS_ animation FBX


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
        if kind in ("top", "entity") and "/" in v:
            errs.append(f"{what}: '{v}' must be a single folder name (no /).")
        if kind == "file":
            for n in _FILE_NEEDS[role]:
                if n not in v:
                    errs.append(f"{what}: must contain {n}.")
            try:
                v.format(asset="A", env="E", step="S")
            except (KeyError, IndexError, ValueError):
                errs.append(f"{what}: only {{asset}}, {{env}} and {{step}} can be used in braces.")
    tops = [str(names.get(r, "")).strip().lower() for r, k in ROLE_KIND.items() if k == "top"]
    tops = [t for t in tops if t]
    if len(set(tops)) != len(tops):
        errs.append("The top folders (Characters, Props, Materials, Environments, Ref, Documents, Story) need "
                    "different names.")
    inside = [str(names.get(r, "")).strip().lower() for r in ("ref", "export", "animations")]
    if len(set(inside)) != len(inside):
        errs.append("Inside an asset, Ref, Export and Animations need different names.")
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

    # folders
    @property
    def environments(self):
        return self.names["environments"]

    @property
    def ref(self):
        return self.names["ref"]

    @property
    def export(self):
        return self.names["export"]

    @property
    def animations(self):
        return self.names["animations"]

    def entity_roots(self, root=None):
        """Top folders that hold assets / environments (Characters, Props, Materials, Environments)."""
        r = root or self.root
        return [os.path.join(r, self.names[k]) for k in ENTITY_ROOT_ROLES]

    def reserved(self):
        """Names an asset can't have (they are folders inside assets and environments)."""
        return {self.names[k].lower() for k in ("ref", "export", "animations")} | {".local", ".pipeline"}

    # file names (no extension)
    def asset_file(self, asset):
        return self.names["asset_file"].format(asset=asset)

    def rig_file(self, asset):
        return self.names["rig_file"].format(asset=asset)

    def tex_file(self, asset):
        return self.names["tex_file"].format(asset=asset)

    def anim_file(self, asset):
        return self.names["anim_file"].format(asset=asset)

    def env_file(self, env, step="Blockout"):
        t = self.names["env_file"]
        if "{step}" not in t:            # a name without the step would give every step the same file
            t += "_{step}"
        return t.format(env=env, step=step)

    def sculpt_file(self, asset):
        return self.names["sculpt_file"].format(asset=asset)

    def painter_file(self, asset):
        return self.names["painter_file"].format(asset=asset)

    def concept_file(self, name):
        return self.names["concept_file"].format(asset=name)

    def ue_cache_dir(self, root=None):
        return os.path.join(root or self.root, *self.names["ue_cache"].split("/"))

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
    "characters": ("characters", "character", "chars"),
    "props": ("props", "prop"),
    "materials": ("materials", "material", "mats"),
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
