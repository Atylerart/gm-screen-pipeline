"""Setup check: is everything this computer needs for this project in place? Plain-words rows, each with a fix.

run(settings, store) reads files (seconds on a slow drive): call it off the UI thread.
Each row: {"id", "title", "ok", "level", "detail", "fix", "fix_text"}
  level: "required" (the pipeline breaks without it) or "recommended"
  fix:   what the Fix button does (ui.actions.setup_fix), "" = nothing to click
"""
import os

from gms_core import ue_paths

from . import integrations

APPS = [  # (settings key, name, level, what for)
    ("blender_exe", "Blender", "required", "opens and creates every .blend work file"),
    ("painter_exe", "Substance 3D Painter", "required", "texturing (Texturing tasks)"),
    ("designer_exe", "Substance 3D Designer", "recommended", "Material assets (.sbs)"),
    ("ue_editor_exe", "Unreal Editor", "required", "publishing to Unreal, Live update UE, environment levels"),
]


def _row(rid, title, ok, level, detail, fix="", fix_text="Fix"):
    return {"id": rid, "title": title, "ok": bool(ok), "level": level, "detail": detail, "fix": fix,
            "fix_text": fix_text}


def name_confirmed(store):
    return bool((store.users.get(store.user_id) or {}).get("name_confirmed"))


def run(settings, store):
    rows = []
    if store is not None:
        u = store.users.get(store.user_id) or {}
        ok = name_confirmed(store)
        rows.append(_row("name", "Your name", ok, "required",
                         f"Shown to the team on statuses, notes and publishes. Now: {u.get('name') or '?'}" if ok
                         else "Tell the team who you are (shown on statuses, notes and assignments).",
                         "name", "Set my name"))
    for key, name, level, why in APPS:
        path = settings[key] or ""
        ok = bool(path) and os.path.exists(path)
        rows.append(_row(key, name, ok, level,
                         (f"Found: {path}" if ok else (f"Not found at {path}" if path else "Path not set"))
                         + f". Used for: {why}.", f"settings:{key}", "Set path…"))
    try:
        st = integrations.status()
    except Exception:  # noqa: BLE001
        st = []
    for what, have, bundled in st:
        if not bundled:
            continue
        ok = bool(have) and have == bundled
        rows.append(_row(f"int:{what}", what, ok, "required",
                         f"Installed {have}." if ok else (f"Installed {have}, this GM's Screen has {bundled}."
                                                          if have else "Not installed."),
                         "install", "Install / update"))
    if store is not None:
        up = ue_paths.uproject_for_root(store.root)
        if up and os.path.isfile(up):
            linked = os.path.isfile(os.path.join(os.path.dirname(up), ue_paths.UE_LINK_FILE))
            rows.append(_row("uproject", "Unreal project", linked, "required",
                             f"{os.path.basename(up)} is set up." if linked else
                             f"{os.path.basename(up)} is chosen but not set up for GM's Screen yet "
                             "(Python plugins, remote execution, GMScreen.json).", "ue_setup", "Set it up"))
        else:
            rows.append(_row("uproject", "Unreal project", False, "required",
                             "Choose this project's .uproject so publishing and levels know where to go.",
                             "settings:uproject", "Choose…"))
    return rows


def problems(rows):
    return [r for r in rows if not r["ok"] and r["level"] == "required"]
