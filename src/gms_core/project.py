"""A project: its root folder, .gmscreen/project.json, users, and the per-user settings every app shares.

Project data (in the project folder, shared with the team):
    .gmscreen/project.json   {"name", "issue_prefix", "ue": {"content_root", "uproject_rel", "master_material"},
                              "roundtrip": {prefs}}
    .gmscreen/users.json     {"users": [{"id", "name", "role"}]}
Per-user data (this computer only), in util.app_data_dir():
    settings.json            app paths, recent projects, {"projects": {root: {"user_id", "uproject"}}}
"""
import json
import os
import re

from . import layout
from .util import app_data_dir, norm, now_iso, os_user, read_json, rel, write_json

ACTIVITY_DIR = "activity"

PROJECT_JSON = "project.json"
USERS_JSON = "users.json"

ROUNDTRIP_DEFAULTS = {
    "sync_deletes": False,            # level sync: deletes start ticked in the review list
    "library_engine_content": False,  # asset library: also list /Engine content
}


# ---------------------------------------------------------------------------
# Root
# ---------------------------------------------------------------------------
def find_root(path):
    return layout.find_root(path)


def create(root, name, issue_prefix=""):
    """Make root a project: .gmscreen/project.json, the Blender project marker, the top folders. Returns root."""
    os.makedirs(os.path.join(root, layout.GMS_DIR), exist_ok=True)
    cfg_path = os.path.join(root, layout.GMS_DIR, PROJECT_JSON)
    cfg = read_json(cfg_path, {}) or {}
    cfg.setdefault("schema", 2)
    cfg.setdefault("name", name)
    cfg.setdefault("issue_prefix", issue_prefix or default_issue_prefix(name))
    write_json(cfg_path, cfg)
    _write_blender_marker(root, name)
    layout.forget_roots()
    layout.adopt_existing(root)
    ensure_folders(root)
    return root


def _write_blender_marker(root, name):
    """Blender 5.x treats the folder as a project (File > Project), which the add-on uses as the asset library
    root."""
    marker = os.path.join(root, layout.BLENDER_PROJECT_MARKER)
    os.makedirs(marker, exist_ok=True)
    toml = os.path.join(marker, "project.toml")
    if not os.path.exists(toml):
        safe = name.replace("\\", "\\\\").replace('"', '\\"')
        with open(toml, "w", encoding="utf-8") as f:
            f.write(f'schema_version = 1\nname = "{safe}"\n')


def ensure_folders(root):
    """Create the Characters, Props, Materials and Environments folders when missing (Ref / Documents / Story are
    made when first used, so a project made from an existing folder doesn't get folders it has its own versions
    of). Returns the folders created."""
    lay = layout.load(root)
    made = []
    for role in layout.ENTITY_ROOT_ROLES:
        d = os.path.join(root, lay[role])
        if not os.path.isdir(d):
            try:
                os.makedirs(d, exist_ok=True)
                made.append(d)
            except OSError:
                pass
    return made


def default_issue_prefix(name):
    letters = re.sub(r"[^A-Za-z]", "", name).upper()
    return (letters[:3] or "GMS")


# ---------------------------------------------------------------------------
# project.json
# ---------------------------------------------------------------------------
def config_path(root):
    return os.path.join(root, layout.GMS_DIR, PROJECT_JSON)


def config(root):
    if not root:
        return {}
    return read_json(config_path(root), {}) or {}


def save_config(root, cfg):
    write_json(config_path(root), cfg)


def update_config(root, fn):
    cfg = config(root)
    fn(cfg)
    save_config(root, cfg)
    return cfg


def name(root):
    return config(root).get("name") or os.path.basename(os.path.normpath(root))


def roundtrip_prefs(root):
    p = dict(ROUNDTRIP_DEFAULTS)
    p.update(config(root).get("roundtrip") or {})
    return p


def set_roundtrip_pref(root, key, value):
    update_config(root, lambda c: c.setdefault("roundtrip", {}).__setitem__(key, value))


# ---------------------------------------------------------------------------
# Users (the team list, shared)
# ---------------------------------------------------------------------------
def users(root):
    data = read_json(os.path.join(root, layout.GMS_DIR, USERS_JSON), {}) or {}
    return [u for u in data.get("users", []) if isinstance(u, dict) and u.get("id")]


def save_users(root, user_list):
    write_json(os.path.join(root, layout.GMS_DIR, USERS_JSON), {"users": user_list})


def user_name(root, uid, user_list=None):
    for u in (user_list if user_list is not None else users(root)):
        if u.get("id") == uid:
            return u.get("name") or uid
    return uid or ""


def current_user(root):
    """This computer's user id for the project (settings), else the OS login."""
    return (user_settings().get("projects", {}).get(_key(root), {}) or {}).get("user_id") or os_user()


# ---------------------------------------------------------------------------
# Activity (.gmscreen/activity/<user>.jsonl, one json object per line; every app appends to it)
# ---------------------------------------------------------------------------
def activity_path(root, uid):
    return os.path.join(root, layout.GMS_DIR, ACTIVITY_DIR, f"{uid}.jsonl")


def log_activity(root, action, entity, task="", frm="", to="", text="", uid=""):
    """Append one activity entry. entity: an entity folder or its key (path relative to the root).
    Returns the entry. Never raises on a write error (activity is informative only)."""
    uid = uid or current_user(root)
    if os.path.isabs(entity):
        entity = rel(entity, root)
    entry = {"time": now_iso(), "user": uid, "action": action, "entity": entity}
    for k, v in (("task", task), ("from", frm), ("to", to), ("text", text)):
        if v:
            entry[k] = v
    path = activity_path(root, uid)
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "a", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except OSError:
        pass
    return entry


# ---------------------------------------------------------------------------
# Per-user settings (settings.json in the app data folder). GM's Screen owns the file; the plugins read it and
# change only their own keys.
# ---------------------------------------------------------------------------
def settings_path():
    return os.environ.get("GMS_SETTINGS") or os.path.join(app_data_dir(), "settings.json")


def user_settings():
    return read_json(settings_path(), {}) or {}


def set_user_setting(key, value):
    s = user_settings()
    s[key] = value
    write_json(settings_path(), s)


def tool(key):
    """Path of an app from GM's Screen settings: blender_exe, painter_exe, designer_exe, ue_editor_exe."""
    return user_settings().get(key, "") or ""


def _key(root):
    return os.path.normpath(root)


def _merged(projects, root):
    """Every entry for root (paths compare without capitals), merged: the entry saved under root's exact
    key wins, so an old duplicate (D:\\Projects\\Test vs TEST) can't override current values."""
    exact = _key(root)
    merged = {}
    for r, d in projects.items():
        if r != exact and norm(r) == norm(root):
            merged.update(d or {})
    merged.update(projects.get(exact) or {})
    return merged


def project_settings(root):
    """This user's settings for one project: {"user_id", "uproject"}."""
    return _merged(user_settings().get("projects") or {}, root)


def set_project_setting(root, key, value):
    s = user_settings()
    projects = s.setdefault("projects", {})
    merged = _merged(projects, root)
    for r in list(projects):
        if norm(r) == norm(root):
            del projects[r]
    merged[key] = value
    projects[_key(root)] = merged
    write_json(settings_path(), s)
