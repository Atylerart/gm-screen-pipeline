# Runs INSIDE the Unreal Editor. The bridge imports it (gms_bridge.ops); gms_core.unreal.level_code() also pastes
# this file's text into the script it sends to an editor that has no bridge, so it must stay self-contained (no
# relative imports, nothing but json/os/re and unreal).
"""Create an environment's level in Unreal, trying every way Unreal offers before giving up, and saying why."""
import os
import re

import unreal

BASIC_TEMPLATE = "/Engine/Maps/Templates/Template_Default"
# Characters Unreal refuses in a package path (FPackageName INVALID_LONGPACKAGE_CHARACTERS)
BAD_CHARS = re.compile(r"[\\:*?\"<>|' ,.&!~@#\t\r\n]")


def current_level():
    try:
        world = unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem).get_editor_world()
        return world.get_outermost().get_name() if world else ""
    except Exception:
        return ""


def path_problem(level):
    """Why Unreal would refuse this level path, or ""."""
    if not level.startswith("/Game/"):
        return f"{level} is not under /Game/ (Content)."
    bad = sorted(set(BAD_CHARS.findall(level[1:])))
    if bad:
        return f"{level} has characters Unreal doesn't allow in asset paths: {' '.join(repr(c) for c in bad)}. " \
               "Rename the environment or change the level path."
    name = level.rsplit("/", 1)[-1]
    if not name or name[0].isdigit():
        return f"The level name '{name}' must start with a letter."
    if len(level) > 200:
        return f"{level} is too long for Unreal (keep paths under 200 characters)."
    return ""


def _dirty():
    s = unreal.EditorLoadingAndSavingUtils
    return bool(s.get_dirty_map_packages() or s.get_dirty_content_packages())


def save_changes_first():
    """Unreal's own Save Content dialog when anything is unsaved (switching levels with an unsaved level open is
    refused when a script asks). Returns False when the user cancelled."""
    if not _dirty():
        return True
    return bool(unreal.EditorLoadingAndSavingUtils.save_dirty_packages_with_dialog(True, True))


def _log_tail(since):
    """Unreal's own warnings written since `since` (bytes into the project log): the real reason a call failed."""
    try:
        unreal.SystemLibrary.execute_console_command(None, "FlushLog")
        log_dir = unreal.Paths.convert_relative_path_to_full(unreal.Paths.project_log_dir())
        path = os.path.join(log_dir, unreal.SystemLibrary.get_game_name() + ".log")
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            f.seek(since)
            lines = f.read().splitlines()
        keep = [ln.split("]", 2)[-1].strip() for ln in lines
                if re.search(r"Warning|Error", ln) and re.search(r"Level|World|Map|Package|Asset|Script", ln)]
        return keep[-6:]
    except Exception:
        return []


def _log_size():
    try:
        log_dir = unreal.Paths.convert_relative_path_to_full(unreal.Paths.project_log_dir())
        return os.path.getsize(os.path.join(log_dir, unreal.SystemLibrary.get_game_name() + ".log"))
    except Exception:
        return 0


def create_level(level, template=BASIC_TEMPLATE, partitioned=False, save_first=True):
    """Make `level` (a /Game/... package path) and leave it open. template "" = an empty level.
    Returns {"ok", "created", "method"?, "error"?, "details"?: [Unreal's own warnings]}."""
    eal = unreal.EditorAssetLibrary
    les = unreal.get_editor_subsystem(unreal.LevelEditorSubsystem)
    if eal.does_asset_exist(level):
        return {"ok": True, "created": False}
    problem = path_problem(level)
    if problem:
        return {"ok": False, "created": False, "error": problem}
    try:
        if unreal.EditorLevelLibrary.get_game_world():
            return {"ok": False, "created": False, "error": "Stop Play In Editor first, then try again."}
    except Exception:
        pass
    if save_first and not save_changes_first():
        return {"ok": False, "created": False, "error": "Cancelled in Unreal (unsaved changes)"}
    start = _log_size()
    if template and not eal.does_asset_exist(template):
        template = BASIC_TEMPLATE if eal.does_asset_exist(BASIC_TEMPLATE) else ""
    tries = []
    if template:
        tries.append(("template", lambda: les.new_level_from_template(level, template)))
    tries.append(("new", lambda: les.new_level(level, bool(partitioned))))
    if template and not partitioned:
        tries.append(("copy", lambda: bool(eal.duplicate_asset(template, level)) and les.load_level(level)))
    for method, fn in tries:
        try:
            ok = bool(fn())
        except Exception as e:  # noqa: BLE001  (an API missing in this engine version: try the next way)
            unreal.log_warning(f"[GM's Screen] create level ({method}): {e}")
            ok = False
        if ok and eal.does_asset_exist(level):
            try:
                if current_level() != level:
                    les.load_level(level)
                les.save_current_level()
            except Exception:
                pass
            return {"ok": True, "created": True, "method": method}
    details = _log_tail(start)
    err = f"Unreal could not create the level {level}."
    if details:
        err += " Unreal said: " + " | ".join(details)
    else:
        err += " Look in Unreal's Output Log (Window > Output Log) for lines with 'NewLevel' or 'LevelEditorSubsystem'."
    return {"ok": False, "created": False, "error": err, "details": details}


# ---------------------------------------------------------------------------
# Step sublevels: every environment task has its own sublevel, always loaded into the main level
# ---------------------------------------------------------------------------
def package_of(obj):
    """/Game/... package of a level or of an actor's level ("/Game/M/E_Blockout.E_Blockout:PersistentLevel.X")."""
    try:
        return obj.get_path_name().split(".")[0]
    except Exception:
        return ""


def _world():
    return unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem).get_editor_world()


def loaded_levels():
    """{package: ULevel} of the main level and every sublevel loaded in the editor world."""
    out = {}
    try:
        for lvl in unreal.EditorLevelUtils.get_levels(_world()):
            out[package_of(lvl)] = lvl
    except Exception as e:  # noqa: BLE001
        unreal.log_warning(f"[GM's Screen] listing levels: {e}")
    return out


def ensure_sublevels(subs):
    """Add each /Game/... sublevel to the open (main) level, making the ones that don't exist yet.
    Returns {"ok", "added": [...], "made": [...], "error"?}."""
    eal = unreal.EditorAssetLibrary
    world = _world()
    have = loaded_levels()
    added, made, errors = [], [], []
    streaming = getattr(unreal, "LevelStreamingAlwaysLoaded", None)
    for sub in subs:
        if sub in have:
            continue
        problem = path_problem(sub)
        if problem:
            errors.append(problem)
            continue
        try:
            if eal.does_asset_exist(sub):
                unreal.EditorLevelUtils.add_level_to_world(world, sub, streaming)
                added.append(sub)
            else:
                unreal.EditorLevelUtils.create_new_streaming_level(streaming, sub, False)
                made.append(sub)
        except Exception as e:  # noqa: BLE001
            errors.append(f"{sub}: {e}")
    if made or added:
        try:
            unreal.EditorLoadingAndSavingUtils.save_dirty_packages(True, True)
        except Exception as e:  # noqa: BLE001
            unreal.log_warning(f"[GM's Screen] saving sublevels: {e}")
    return {"ok": not errors, "added": added, "made": made, "error": "; ".join(errors)}


def make_current(sub):
    """New actors go into this sublevel (Unreal's 'current level'). Returns True when it is current."""
    lvl = loaded_levels().get(sub)
    if lvl is None:
        return False
    try:
        unreal.EditorLevelUtils.make_level_current(lvl)
        return True
    except Exception:
        pass
    try:
        les = unreal.get_editor_subsystem(unreal.LevelEditorSubsystem)
        return bool(les.set_current_level_by_name(sub.rsplit("/", 1)[-1]))
    except Exception as e:  # noqa: BLE001
        unreal.log_warning(f"[GM's Screen] current level {sub}: {e}")
        return False


def actors_in(sub, actors):
    """The actors that live in one sublevel."""
    return [a for a in actors if package_of(a) == sub]


def current_sublevel():
    """Package of Unreal's current level (where new actors go): a step sublevel, or the main level."""
    try:
        les = unreal.get_editor_subsystem(unreal.LevelEditorSubsystem)
        return package_of(les.get_current_level())
    except Exception:
        return ""
