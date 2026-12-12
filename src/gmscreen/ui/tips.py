"""Tooltips for every control, so nobody needs training.

Most widgets set their own tooltip where they are made. This module fills in the rest when a window or dialog
opens: an application-wide event filter looks at every button, field, list box and check box that has no
tooltip and finds one here, by the control's text, its placeholder, or the label next to it in a form.
Keys are matched case-insensitively, without a trailing "…" or ":".
"""
from PySide6.QtCore import QEvent, QObject
from PySide6.QtWidgets import (QAbstractButton, QApplication, QComboBox, QFormLayout, QLabel, QLineEdit,
                               QSpinBox, QWidget)

TIPS = {
    # common buttons
    "ok": "Accept and close",
    "cancel": "Close without changing anything",
    "close": "Close this window",
    "save": "Save these changes",
    "create": "Create it now. You can watch it in Background jobs (bottom left)",
    "browse": "Pick it in a file browser",
    "refresh": "Read it again from disk",
    "post": "Add your note. Everyone in the project sees it (on this item and in Activity)",
    "open folder": "Show this item's folder in Explorer / Finder",
    "open project": "Open a project folder you or a teammate already made (Ctrl+O)",
    "new project": "Make a new project in an empty folder",
    "install / update": "Install or update the GM's Screen add-ons in Blender, the Painter plugin and the "
                        "Unreal menus on this PC. Close Blender and Painter first",
    "set up unreal project": "Prepare the chosen .uproject for GM's Screen (Python plugins, remote execution, "
                             "GMScreen.json). Check the changed files in afterwards",
    "add user": "Add a teammate so you can assign tasks to them",
    "rename": "Change the selected person's name",
    "set role": "Change the selected person's role (e.g. Modeler, Lead). Only shown as information",
    "this is me": "Tell GM's Screen which person in the list you are (your statuses and notes use this name)",
    "deactivate / activate": "Hide someone who left the project from the assignee lists (their history stays), "
                             "or bring them back",
    "+ new issue": "Log a bug, task or idea for the dev team (Ctrl+I)",
    "list": "Show a table you can sort by clicking a column title",
    "board": "Show columns per status; drag cards between them to change the status",
    "grid": "Show thumbnails",
    # dev tracker filters
    "search issues": "Type to show only issues whose key, title or description contains this text",
    "all milestones": "Show issues of one milestone only",
    "all types": "Show one type only (bug, task, feature…)",
    "any priority": "Show issues of one priority only",
    "open (not done/canceled)": "Which issues to show, by status",
    "anyone": "Show only work assigned to this person",
    # notes / info
    "general": "Which task this note is about (General = the whole item)",
    "comma separated": "Tags for searching, separated by commas (e.g. wood, hero, set01)",
    # new asset / environment dialogs
    "e.g. crate_wood_a": "The asset's name: letters, numbers and _ only, starting with a letter. It is used for "
                         "folders, files and the Unreal asset name",
    "pascalcase, e.g. desertoutpost": "The environment's name: letters, numbers and _ only, starting with a "
                                      "letter. Also used for its Unreal level",
    "optional folder of reference images": "Images in this folder are copied to the asset's Ref folder and shown "
                                           "in Blender's front / side / top views",
    "assign all tasks to me": "Put your name on every task of the new asset",
    "assign the tasks to me": "Put your name on the environment's tasks",
    "build the mdl file in blender now (background)": "Make the modeling file right away in a hidden Blender "
                                                      "(scale reference, collections, exporter) and open it",
    "build the blockout file in blender now (background)": "Make the Blockout file right away in a hidden "
                                                           "Blender and open it",
    "category": "What kind of asset it is: decides its tasks (e.g. Characters get RIG and ANIM) and its folder",
    "destination": "Shared assets can be used in any environment. Pick an environment for an asset only it uses",
    "mesh type": "Static mesh (SM_) for props; skeletal mesh (SK_) for anything with bones",
    "approx. height": "Roughly how tall it is in meters: sizes the scale reference in Blender",
    "references": "Optional folder of reference images, copied into the asset's Ref folder",
    "description": "A few words for the team about what this is (shown in GM's Screen, searchable)",
    "name": "Letters, numbers and _ only, starting with a letter. Used for folders, files and in Unreal",
    "folder": "The project's folder (on the shared drive or in your version control workspace)",
    "texture size": "Texture resolution Painter starts with (you can change it later)",
    # settings
    "set a task to in progress when i open it (if not started or ready)":
        "Opening a task's file also marks it In Progress, so the team sees you started",
    "painter: push textures to unreal after each save": "While Live update UE is on, every save in Painter "
                                                        "re-exports the textures and updates them in your open "
                                                        "Unreal Editor",
    "live update ue": "On: each save in Blender or Painter goes straight to YOUR open Unreal, and layouts show work "
                      "files. Off: Unreal and layouts use publishes (turning it off puts your Unreal back to the "
                      "publishes). One switch, shared with Blender and Painter",
    "publish": "Make this task's current work the shared version: checked, exported, and sent to Unreal. "
               "Layouts and the Blender asset library use it",
    "level sync: tick deletes in the review list by default": "When syncing a level, objects deleted on one side "
                                                              "are pre-selected for deletion on the other",
    "asset library: include all /engine content (basicshapes are always in)":
        "Also list Unreal's own /Engine meshes in the Blender asset library (slow, rarely needed)",
    "project name": "The name shown in GM's Screen and used for new Unreal content folders",
    "issue key prefix": "Letters in front of issue numbers (e.g. DEM-12)",
    "ue content root": "Unreal folder this project's assets go to (e.g. /Game/MyGame)",
    "ue master material": "Material that new material instances are made from when assets are sent to Unreal",
    "blender": "Where Blender is installed (5.3 or newer)",
    "substance 3d painter": "Where Substance 3D Painter is installed",
    "painter": "Where Substance 3D Painter is installed",
    "substance 3d designer": "Where Substance 3D Designer is installed (only for Material assets)",
    "designer": "Where Substance 3D Designer is installed (only for Material assets)",
    "unreal editor": "Where UnrealEditor.exe is installed",
    "blender 5.3": "Where Blender is installed (5.3 or newer)",
    "add-on path (optional)": "Use the Blender add-ons from this folder instead of the ones GM's Screen installs "
                              "(for testing a newer version)",
    "ue project (this pc)": "This project's .uproject on this PC (each person can have it in a different place)",
}


def _key(text):
    return (text or "").replace("&", "").strip().rstrip("…:. ").strip().lower()


def _form_label(w):
    """Text of the label next to w (or next to its row widget) in any form layout of its window part."""
    for target in (w, w.parentWidget()):
        p = target.parentWidget() if target is not None else None
        if p is None:
            continue
        for lay in p.findChildren(QFormLayout):
            lbl = lay.labelForField(target)
            if isinstance(lbl, QLabel) and lbl.text():
                return lbl.text()
    return ""


def tip_for(w):
    cands = []
    if isinstance(w, QAbstractButton):
        cands.append(w.text())
    if isinstance(w, QLineEdit):
        cands.append(w.placeholderText())
    if isinstance(w, QComboBox) and w.count():
        cands.append(w.itemText(0))
    cands.append(_form_label(w))
    for c in cands:
        t = TIPS.get(_key(c))
        if t:
            return t
    return ""


def fill(root):
    """Give every control under root that has no tooltip one from TIPS (if known). Returns how many."""
    n = 0
    for c in root.findChildren(QWidget):
        if not isinstance(c, (QAbstractButton, QComboBox, QLineEdit, QSpinBox)) or c.toolTip():
            continue
        if isinstance(c, QLineEdit) and isinstance(c.parentWidget(), (QComboBox, QSpinBox)):
            continue
        t = tip_for(c)
        if t:
            c.setToolTip(t)
            n += 1
    return n


class _Filler(QObject):
    def eventFilter(self, obj, ev):
        if ev.type() == QEvent.Show and isinstance(obj, QWidget):
            if obj.isWindow():
                fill(obj)
            elif isinstance(obj, (QAbstractButton, QComboBox, QLineEdit, QSpinBox)) and not obj.toolTip():
                t = tip_for(obj)           # made after its window opened (e.g. the task rows)
                if t:
                    obj.setToolTip(t)
        return False


_filler = None


def install(app=None):
    """Fill tooltips in every window and dialog when it is shown (call once at start)."""
    global _filler
    app = app or QApplication.instance()
    if app is not None and _filler is None:
        _filler = _Filler(app)
        app.installEventFilter(_filler)
