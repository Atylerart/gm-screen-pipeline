"""Where pipeline assets and environment levels live in Unreal, and the link between the two projects.

Unreal mirrors Explorer: an item's Unreal folder is the content root plus its folder path in the project.
    content root        /Game/<Project> (the .uproject's name); store and sample packs stay outside it
    asset               <content root>/Props/<Category>/<Asset>/SM_<Asset>, MI_<Set>, T_<Set>_<Map>, Anim/AS_...
                        (Characters/<Asset>, Materials/<Asset> the same way)
    environment asset   <content root>/Environments/<Env>/<Asset>/...
    environment mesh    <content root>/Environments/<Env>/Blockout/SM_<Env>_<Mesh>   (meshes made in <Env>.blend)
    level               <content root>/Maps/<Env>/<Env>
project.json "ue.content_root" records the content root (written when the Unreal project is set up).
Folder names come from the project's layout (Settings > Folder Layout), so renaming a folder there moves the Unreal
side too (gms_core.structure).

The Unreal project points at the pipeline project with <UE project>/GMScreen.json, and the pipeline project records
the .uproject in project.json "ue.uproject_rel" (both shared with the team). Each user can also set the .uproject in
GM's Screen > Settings > Project (per computer).
"""
import json
import os
import re
import shutil
import stat

from . import layout, model, project
from .util import IS_WIN, norm, read_json, write_json

UE_LINK_FILE = "GMScreen.json"
ASSET_TAG = "gms.asset"          # Unreal metadata: asset folder, relative to the project root
ROOT_TAG = "gms.root"            # Unreal metadata: project name
IMPORTED_TAG = "gms.imported"    # Unreal metadata: time of the last pipeline import (epoch seconds)

# Made under the content root when the Unreal project is set up (UE style guide top level): the mirrored Characters,
# Props, Materials and Environments folders (their names come from the layout) plus these. project.json
# "ue.starter_folders" replaces the list.
MAPS_FOLDER = "Maps"
STARTER_FOLDERS = [MAPS_FOLDER, "Blueprints", "Core", "UI", "Audio", "VFX", "Animations", "Data"]
ENV_MESH_FOLDER = "Blockout"


def ue_config(root):
    return project.config(root).get("ue") or {}


def default_content_root(root):
    """/Game/<name of the .uproject> (the project's name when no Unreal project is set)."""
    up = uproject_for_root(root)
    name = os.path.splitext(os.path.basename(up))[0] if up else project.name(root)
    name = "".join(c for c in name if c.isalnum() or c in "_-") or "Game"
    return "/Game/" + name


def content_root(root):
    """Unreal folder the project's structure starts in: project.json "ue.content_root", else /Game/<Project>."""
    cr = (ue_config(root).get("content_root") or "").rstrip("/")
    return cr if cr.startswith("/Game") else default_content_root(root)


def ue_dir_for(root, folder):
    """Unreal folder that mirrors a folder of the project: content root + its path in the project."""
    r = os.path.relpath(os.path.normpath(folder), os.path.normpath(root)).replace("\\", "/")
    if r in (".", ""):
        return content_root(root)
    if r.startswith(".."):
        raise ValueError(f"{folder} is not inside the project {root}")
    return content_root(root) + "/" + r


def disk_for_ue_dir(root, ue_dir):
    """Project folder that an Unreal folder under the content root mirrors, or "" when it is outside it."""
    cr = content_root(root)
    ue_dir = ue_dir.split(".")[0].rstrip("/")
    if ue_dir == cr:
        return os.path.normpath(root)
    if not ue_dir.startswith(cr + "/"):
        return ""
    return os.path.normpath(os.path.join(root, ue_dir[len(cr) + 1:].replace("/", os.sep)))


def master_material(root):
    return ue_config(root).get("master_material") or content_root(root) + "/Materials/M_Master_Standard"


# ---------------------------------------------------------------------------
# Assets
# ---------------------------------------------------------------------------
def asset_ue_dir(root, asset_dir, data=None):
    """The asset's Unreal folder: the mirror of its folder on disk."""
    return ue_dir_for(root, asset_dir)


def asset_engine_name(data):
    return data.get("engine_name") or model.engine_asset_name(data.get("name", ""), data.get("mesh_type", "static"))


def asset_ue_mesh(root, asset_dir, data=None):
    data = data if data is not None else model.entity_data(asset_dir)
    return asset_ue_dir(root, asset_dir, data) + "/" + asset_engine_name(data)


def _tag_candidates(root, tag):
    """A project-relative path from an Unreal tag, plus the same path under the project's earlier top folder names
    (Settings > Folder Layout renames), so assets tagged before a rename still resolve."""
    tag = tag.replace("\\", "/")
    out = [tag]
    lay = layout.load(root)
    parts = tag.split("/")
    for prev in reversed(layout.previous(root)):
        q = list(parts)
        for role in layout.ENTITY_ROOT_ROLES:
            if q and q[0] == prev.get(role):
                q[0] = lay[role]
                break
        t = "/".join(q)
        if t not in out:
            out.append(t)
    return out


def asset_for_ue_path(root, ue_path, tag=""):
    """Asset folder for an Unreal asset (mesh, material instance, texture, animation), or ""."""
    if tag:
        for t in _tag_candidates(root, tag):
            d = os.path.normpath(os.path.join(root, t))
            if os.path.isfile(os.path.join(d, model.ASSET_JSON)):
                return d
    folder = ue_path.split(".")[0].rsplit("/", 1)[0]
    for d in model.iter_assets(root):
        ue_dir = asset_ue_dir(root, d)
        if folder == ue_dir or folder.startswith(ue_dir + "/"):
            return d
    return ""


# ---------------------------------------------------------------------------
# Environments
# ---------------------------------------------------------------------------
def default_level(root, env):
    """The environment's level: <content root>/Maps/<Env>/L_<Env> (<Env> for environments made before the L_
    naming). env: the environment folder or its name."""
    name = os.path.basename(os.path.normpath(env)) if os.path.isabs(env) else env
    env_dir = env if os.path.isabs(env) else model.env_dir_for(root, env)
    level = ("L_" if model.prefixed(model.entity_data(env_dir)) else "") + name
    return f"{content_root(root)}/{MAPS_FOLDER}/{name}/{level}"


def env_level(root, env_dir):
    """The environment's main (persistent) level; each task's sublevel streams into it."""
    return default_level(root, env_dir)


def env_sublevel(root, env_dir, task):
    """<content root>/Maps/<Env>/L_<Env>_<Step>: the Unreal side of <Env>_<Step>.blend."""
    main = env_level(root, env_dir)
    return f"{main}_{model.ENV_STEP.get(task, task)}"


def env_sublevels(root, env_dir):
    return {t: env_sublevel(root, env_dir, t) for t in model.ENV_TASK_IDS}


def env_mesh_dir(root, env):
    """Unreal folder for meshes made in an environment's Blender file. env: folder or name."""
    env_dir = env if os.path.isabs(env) else model.env_dir_for(root, env)
    return ue_dir_for(root, env_dir) + "/" + ENV_MESH_FOLDER


def env_for_level(root, level_path):
    """(environment folder, task) whose main level ("" task) or sublevel is level_path; ("", "") if none."""
    want = level_path.split(".")[0]
    for d in model.iter_envs(root):
        if env_level(root, d).split(".")[0] == want:
            return d, ""
        for t, sub in env_sublevels(root, d).items():
            if sub == want:
                return d, t
    return "", ""


def env_layout_file(env_dir, task=""):
    """The step's Blender file (task ""; the latest step that has one), or "" when none exists yet."""
    if task:
        f = model.env_file(env_dir, task)
        return f if os.path.isfile(f) else ""
    have = [model.env_file(env_dir, t) for t in model.ENV_TASK_IDS if os.path.isfile(model.env_file(env_dir, t))]
    return have[-1] if have else ""


# ---------------------------------------------------------------------------
# Unreal project <-> pipeline project
# ---------------------------------------------------------------------------
def uproject_for_root(root):
    """The .uproject: this user's setting, else the one recorded in project.json."""
    up = project.project_settings(root).get("uproject", "")
    if up and os.path.isfile(up):
        return up
    rel_path = ue_config(root).get("uproject_rel", "")
    if rel_path:
        p = os.path.normpath(os.path.join(root, rel_path))
        if os.path.isfile(p):
            return p
    return ""


def root_for_uproject(uproject):
    """Pipeline project root for an Unreal project (GMScreen.json next to the .uproject, else GM's Screen
    settings), or ""."""
    ue_dir = os.path.dirname(uproject) if uproject.lower().endswith(".uproject") else uproject
    link = read_json(os.path.join(ue_dir, UE_LINK_FILE), {}) or {}
    r = link.get("pipeline_root", "")
    if r:
        r = r if os.path.isabs(r) else os.path.normpath(os.path.join(ue_dir, r))
        if os.path.isdir(r):
            return r
    for root, d in (project.user_settings().get("projects") or {}).items():
        up = (d or {}).get("uproject", "")
        if up and norm(os.path.dirname(up)) == norm(ue_dir) and os.path.isdir(root):
            return root
    return ""


def ue_content_dir(uproject, ue_path):
    """Disk folder of a /Game/... path."""
    rel_path = ue_path.strip("/")
    if rel_path == "Game":
        rel_path = ""
    elif rel_path.startswith("Game/"):
        rel_path = rel_path[5:]
    return os.path.join(os.path.dirname(uproject), "Content", rel_path.replace("/", os.sep))


def level_file(uproject, level):
    """The .umap file of a /Game/... level path."""
    return ue_content_dir(uproject, level.split(".")[0]) + ".umap"


def level_from_file(uproject, path):
    """/Game/... level path of a .umap inside the project's Content folder, or ""."""
    content = os.path.join(os.path.dirname(uproject), "Content")
    try:
        r = os.path.relpath(os.path.splitext(path)[0], content)
    except ValueError:
        return ""
    if r.startswith(".."):
        return ""
    return "/Game/" + r.replace("\\", "/")


def write_ue_link(uproject, root):
    """Point the Unreal project at the pipeline project (relative when possible, so it works for everyone), and
    record the .uproject in project.json."""
    ue_dir = os.path.dirname(uproject)
    try:
        r = os.path.relpath(root, ue_dir)
    except ValueError:              # another drive
        r = root
    data = read_json(os.path.join(ue_dir, UE_LINK_FILE), {}) or {}
    data.update({"pipeline_root": r.replace("\\", "/"), "project": project.name(root)})
    write_json(os.path.join(ue_dir, UE_LINK_FILE), data)

    def fn(cfg):
        ue = cfg.setdefault("ue", {})
        try:
            ue["uproject_rel"] = os.path.relpath(uproject, root).replace("\\", "/")
        except ValueError:
            ue["uproject_rel"] = uproject
        if not str(ue.get("content_root") or "").startswith("/Game/"):
            stem = "".join(c for c in os.path.splitext(os.path.basename(uproject))[0] if c.isalnum() or c in "_-")
            ue["content_root"] = "/Game/" + (stem or "Game")
    project.update_config(root, fn)


def read_uproject(uproject):
    """The .uproject as a dict. Reads what Unreal itself accepts: a UTF-8 byte order mark, comments-free JSON with
    trailing commas. Raises RuntimeError saying what is wrong (missing, empty, locked, or the JSON error's line)."""
    if not os.path.isfile(uproject):
        raise RuntimeError(f"{uproject} does not exist (was it moved or renamed?)")
    try:
        with open(uproject, "r", encoding="utf-8-sig") as f:
            text = f.read()
    except OSError as e:
        raise RuntimeError(f"Cannot open {uproject}: {e.strerror or e} (is it read-only, locked or still "
                           "downloading?)") from e
    if not text.strip():
        raise RuntimeError(f"{uproject} is empty. Restore it from version control or open the project once in Unreal.")
    try:
        data = json.loads(text)
    except ValueError:
        try:
            data = json.loads(re.sub(r",(\s*[}\]])", r"\1", text))      # trailing commas: Unreal allows them
        except ValueError as e:
            raise RuntimeError(f"{uproject} is not valid JSON (line {getattr(e, 'lineno', '?')}: "
                               f"{getattr(e, 'msg', e)}). Open it in a text editor and fix that line.") from e
    if not isinstance(data, dict):
        raise RuntimeError(f"{uproject} does not look like an Unreal project file")
    return data


def setup_ue_project(uproject, root, log=print):
    """Turn on what the pipeline needs in the Unreal project: the Python Editor Script Plugin, Editor Scripting
    Utilities and Python remote execution; write GMScreen.json. Returns the changed files."""
    changed = []
    data = read_uproject(uproject)
    plugins = data.setdefault("Plugins", [])
    for name in ("PythonScriptPlugin", "EditorScriptingUtilities"):
        hit = next((p for p in plugins if p.get("Name") == name), None)
        if hit is None:
            plugins.append({"Name": name, "Enabled": True})
        elif not hit.get("Enabled"):
            hit["Enabled"] = True
        else:
            continue
        log(f"Turned on the plugin {name}")
        if uproject not in changed:
            changed.append(uproject)
    if uproject in changed:
        make_writable(uproject)
        with open(uproject, "w", encoding="utf-8", newline="\r\n" if IS_WIN else "\n") as f:
            json.dump(data, f, indent="\t")
            f.write("\n")
    ini = os.path.join(os.path.dirname(uproject), "Config", "DefaultEngine.ini")
    if ini_set(ini, "/Script/PythonScriptPlugin.PythonScriptPluginSettings", "bRemoteExecution", "True"):
        log("Turned on Python remote execution in Config/DefaultEngine.ini")
        changed.append(ini)
    write_ue_link(uproject, root)
    changed.append(os.path.join(os.path.dirname(uproject), UE_LINK_FILE))
    made = make_starter_folders(uproject, root)
    if made:
        log(f"Made {len(made)} folder(s) under {content_root(root)}: " + ", ".join(made))
    gone = remove_empty_content_folders(uproject, root)
    if gone:
        log("Removed empty folder(s) from Content: " + ", ".join(gone))
    return changed


def remove_empty_content_folders(uproject, root):
    """Folders in Content that hold no files at all (at any depth), other than the pipeline's own: leftovers such
    as a project folder an earlier setup made. Returns the /Game paths removed."""
    content = os.path.join(os.path.dirname(uproject), "Content")
    cr_dir = ue_content_dir(uproject, content_root(root))
    keep = {os.path.normcase(os.path.normpath(os.path.join(cr_dir, n))) for n in starter_folders(root)}
    keep.add(os.path.normcase(os.path.normpath(cr_dir)))
    gone = []
    if not os.path.isdir(content):
        return gone
    for name in sorted(os.listdir(content)):
        d = os.path.join(content, name)
        if not os.path.isdir(d) or name.startswith("__") or _has_kept(d, keep) or _has_files(d):
            continue
        try:
            shutil.rmtree(d)
            gone.append("/Game/" + name)
        except OSError:
            pass
    return gone


def _has_files(d):
    for _dp, _dn, fn in os.walk(d):
        if fn:
            return True
    return False


def _has_kept(d, keep):
    k = os.path.normcase(os.path.normpath(d))
    return any(x == k or x.startswith(k + os.sep) for x in keep)


def starter_folders(root):
    lay = layout.load(root)
    return [lay[r] for r in layout.ENTITY_ROOT_ROLES] + list(ue_config(root).get("starter_folders")
                                                             or STARTER_FOLDERS)


def make_starter_folders(uproject, root):
    """Create the content root and its starter folders on disk (Unreal shows them). Returns the new names."""
    made = []
    base = ue_content_dir(uproject, content_root(root))
    for name in starter_folders(root):
        d = os.path.join(base, name.replace("/", os.sep))
        if not os.path.isdir(d):
            os.makedirs(d, exist_ok=True)
            made.append(name)
    return made


def remote_execution_on(uproject):
    """True when the project's DefaultEngine.ini turns on Python remote execution."""
    ini = os.path.join(os.path.dirname(uproject), "Config", "DefaultEngine.ini")
    try:
        with open(ini, "r", encoding="utf-8-sig") as f:
            text = f.read()
    except OSError:
        return False
    return "bRemoteExecution=True" in text.replace(" ", "")


def ini_set(path, section, key, value):
    """Set key=value in an Unreal .ini section, keeping everything else. Returns True when the file changed."""
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            lines = f.read().splitlines()
    except OSError:
        lines = []
    head = f"[{section}]"
    out, in_sec, found, done = [], False, False, False
    for line in lines:
        s = line.strip()
        if s.startswith("[") and s.endswith("]"):
            if in_sec and not done:
                out.append(f"{key}={value}")
                done = True
            in_sec = s == head
            found = found or in_sec
            out.append(line)
            continue
        if in_sec and s.split("=", 1)[0].strip() == key:
            if s == f"{key}={value}":
                return False
            out.append(f"{key}={value}")
            done = True
            continue
        out.append(line)
    if in_sec and not done:
        out.append(f"{key}={value}")
    if not found:
        if out and out[-1].strip():
            out.append("")
        out += [head, f"{key}={value}"]
    os.makedirs(os.path.dirname(path), exist_ok=True)
    make_writable(path)
    with open(path, "w", encoding="utf-8", newline="\r\n" if IS_WIN else "\n") as f:
        f.write("\n".join(out) + "\n")
    return True


def make_writable(path):
    """Version control can leave files read-only until they are checked out: clear the
    flag so setup can write; the change then shows as a pending change to check in."""
    if os.path.isfile(path) and not os.access(path, os.W_OK):
        try:
            os.chmod(path, stat.S_IREAD | stat.S_IWRITE)
        except OSError as e:
            raise RuntimeError(f"{path} is read-only and could not be made writable ({e.strerror or e}). Check it "
                               "out in your version control, then try again.") from e
