"""Setup check: is everything this PC needs for this project in place? Plain-words rows, each with a fix.

run(settings, project) reads files and runs `cm` (seconds on a slow drive): call it off the UI thread.
Each row: {"id", "title", "ok", "level", "detail", "fix", "fix_text"}
  level: "required" (the pipeline breaks without it), "recommended", "info" (can't be checked from here)
  fix:   what the Fix button does (main_window.setup_fix), "" = nothing to click
"""
import os

from . import integrations, plastic
from . import pipeline_core as pc
from . import roundtrip as rt

APPS = [  # (settings key, name, needed in game, needed in vfx, what for)
    ("blender_exe", "Blender", "required", "required", "opens and creates every .blend work file"),
    ("painter_exe", "Substance 3D Painter", "required", "", "texturing (TEX tasks)"),
    ("designer_exe", "Substance 3D Designer", "recommended", "", "Material assets (.sbs)"),
    ("ue_editor_exe", "Unreal Editor", "required", "", "Push to Unreal, environment levels, publishing"),
    ("nuke_exe", "Nuke", "", "recommended", "Comp tasks"),
]


def _row(rid, title, ok, level, detail, fix="", fix_text="Fix"):
    return {"id": rid, "title": title, "ok": bool(ok), "level": level, "detail": detail, "fix": fix,
            "fix_text": fix_text}


def name_confirmed(project):
    u = project.users.get(project.user_id) or {}
    return bool(u.get("name_confirmed"))


def run(settings, project):
    rows = []
    game = project is not None and not project.vfx
    if project is not None:
        u = project.users.get(project.user_id) or {}
        rows.append(_row("name", "Your name", name_confirmed(project), "required",
                         f"Shown to the team on statuses, notes and check-ins. Now: {u.get('name') or '?'}"
                         if name_confirmed(project) else
                         "Tell the team who you are (shown on statuses, notes and assignments).",
                         "name", "Set my name"))
    for key, name, g, v, why in APPS:
        level = g if game or project is None else v
        if not level:
            continue
        path = settings[key] or ""
        ok = bool(path) and (os.path.exists(path))
        rows.append(_row(key, name, ok, level,
                         f"Found: {path}" if ok else (f"Not found at {path}" if path else "Path not set")
                         + f". Used for: {why}.", f"settings:{key}", "Set path…"))
    # add-ons / plugins installed and current
    try:
        st = integrations.status()
    except Exception:  # noqa: BLE001
        st = []
    for what, have, bundled in st:
        if not bundled:
            continue
        if not game and ("Painter" in what or "Unreal" in what or "Game Art" in what):
            continue
        if game and "Shot Setup" in what:
            continue
        ok = bool(have) and have == bundled
        rows.append(_row(f"int:{what}", what, ok, "required",
                         f"Installed {have}." if ok else (f"Installed {have}, this GM's Screen has {bundled}."
                                                          if have else "Not installed."),
                         "install", "Install / update"))
    if game and project is not None:
        up = settings.project(project.root).get("uproject", "")
        if up and os.path.isfile(up):
            linked = os.path.isfile(os.path.join(os.path.dirname(up), rt.UE_LINK_FILE))
            rows.append(_row("uproject", "Unreal project", linked, "required",
                             f"{os.path.basename(up)} is set up." if linked else
                             f"{os.path.basename(up)} is chosen but not set up for GM's Screen yet "
                             "(Python plugins, remote execution, GMScreen.json).", "ue_setup", "Set it up"))
        else:
            rows.append(_row("uproject", "Unreal project", False, "required",
                             "Choose this project's .uproject so Push to Unreal and levels know where to go.",
                             "settings:uproject", "Choose…"))
    # Plastic
    have_cm = plastic.available()
    rows.append(_row("cm", "Plastic (Unity Version Control)", have_cm, "recommended",
                     "The cm command line was found." if have_cm else
                     "Not found. Install the Unity Version Control client to share work, lock files and "
                     "publish.", "", ""))
    if have_cm and project is not None:
        ws = plastic.workspace_root(project.root)
        rows.append(_row("ws", "Project in a Plastic workspace", bool(ws), "recommended",
                         f"Workspace: {ws}" if ws else "This project folder is not in a Plastic workspace, so "
                         "nothing is shared, locked or published.", "", ""))
        if ws and game:
            trig = plastic.trigger_installed(ws)
            rows.append(_row("trigger", "Publish on check-in", trig, "recommended",
                             "Every check-in publishes, even while GM's Screen is closed." if trig else
                             "Without it, check-ins are published only while GM's Screen is open.",
                             "trigger", "Install"))
            rows.append(_row("locks", "Lock rules", True, "info",
                             "Can't be checked from here: an org admin sets them once on the Unity dashboard "
                             "(*.blend, *.spp, *.sbs, *.uasset, *.umap).", "locks", "How?"))
    return rows


def problems(rows):
    return [r for r in rows if not r["ok"] and r["level"] == "required"]
