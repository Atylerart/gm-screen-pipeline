import os
import sys

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QHBoxLayout,
                               QInputDialog, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMessageBox,
                               QPushButton, QTabWidget, QVBoxLayout, QWidget)

from gms_core import apps as gapps
from gms_core import project as gproject
from gms_core import ue_paths
from ..core import integrations
from .widgets import JobDialog


class PathEdit(QWidget):
    def __init__(self, value, title, filt="Programs (*.exe *.app);;All files (*)", folder=False):
        super().__init__()
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.edit = QLineEdit(value or "")
        b = QPushButton("Browse…")
        b.setToolTip("Pick it in a file browser")
        b.clicked.connect(lambda: self._browse(title, filt, folder))
        lay.addWidget(self.edit)
        lay.addWidget(b)

    def _browse(self, title, filt, folder):
        start = self.text() or ("/Applications" if sys.platform == "darwin" else "")
        p = QFileDialog.getExistingDirectory(self, title, start) if folder else \
            QFileDialog.getOpenFileName(self, title, start, filt)[0]
        if p:
            self.edit.setText(p)

    def text(self):
        return self.edit.text().strip()


class SettingsDialog(QDialog):
    def __init__(self, settings, project, parent=None, focus=None):
        super().__init__(parent)
        self.settings, self.project = settings, project
        self.setWindowTitle("Settings")
        self.resize(720, 480)
        lay = QVBoxLayout(self)
        tabs = QTabWidget()

        apps = QWidget()
        f = QFormLayout(apps)
        self.blender = PathEdit(settings["blender_exe"], "Blender executable")
        self.painter = PathEdit(settings["painter_exe"], "Substance 3D Painter executable")
        self.designer = PathEdit(settings["designer_exe"], "Substance 3D Designer executable")
        self.ue = PathEdit(settings["ue_editor_exe"], "UnrealEditor executable")
        self.photoshop = PathEdit(settings["photoshop_exe"], "Photoshop executable")
        self.moko = PathEdit(settings["moko_exe"], "Moko executable")
        for text, w, tip in (
                ("Blender 5.3", self.blender, "blender.exe (Windows) or Blender.app (Mac). Used to open .blend work "
                                              "files and for background jobs (new files, publishing)."),
                ("Painter", self.painter, "Substance 3D Painter. Opens the TEX task."),
                ("Designer", self.designer, "Substance 3D Designer (optional). Opens .sbs graphs of Material "
                                            "assets."),
                ("Unreal Editor", self.ue, "UnrealEditor.exe (UE5). Opens environment levels and updates Unreal "
                                           "from publishes (in the background when Unreal is closed)."),
                ("Photoshop", self.photoshop, "Photoshop.exe (Windows) or Adobe Photoshop.app (Mac). Opens Concept "
                                              "paintings (.psd)."),
                ("Moko", self.moko, "Moko.exe (Windows) or Moko.app (Mac). Opens Concept paintings (.psd).")):
            w.edit.setToolTip(tip)
            f.addRow(text, w)
        self.concept_app = QComboBox()
        for k in gapps.CONCEPT_APPS:
            self.concept_app.addItem(gapps.app_label(k), k)
        self.concept_app.setCurrentIndex(gapps.CONCEPT_APPS.index(gapps.concept_app(settings.data)))
        self.concept_app.setToolTip("Where the Concept task's Open button opens your concept art: a .psd painting in "
                                    "Photoshop or Moko, or the <Name>_Concept.blend 3D base in Blender. The other "
                                    "apps stay in the task's Open in menu. This is your own setting, on this PC.")
        f.addRow("Concept opens in", self.concept_app)
        self.auto_wip = QCheckBox("Set a task to In Progress when I open it (if Not Started or Ready)")
        self.auto_wip.setChecked(bool(settings["auto_wip_on_open"]))
        f.addRow("", self.auto_wip)
        tabs.addTab(apps, "Applications")

        iw = QWidget()
        il = QVBoxLayout(iw)
        il.addWidget(QLabel("GM's Screen ships the Game Art Setup add-on for Blender 5.3+, the Substance 3D Painter "
                            "plugin and the Unreal Editor menus.\nInstall / update copies them into every Blender "
                            "5.3+ user folder, Painter's Python folder and your Unreal Python folder,\nand switches "
                            "the add-on on in Blender's preferences (when Blender is closed)."))
        self.integ = QListWidget()
        il.addWidget(self.integ)
        row = QHBoxLayout()
        b_inst = QPushButton("Install / update")
        b_inst.setObjectName("Primary")
        b_inst.clicked.connect(self._install_integrations)
        b_inst.setEnabled(bool(integrations.bundled_addons()))
        b_inst.setToolTip("Copy the bundled add-on, plugin and Unreal menus into place (only changed files).")
        b_claude = QPushButton("Connect to Claude")
        b_claude.setToolTip("Add GM's Screen's tools to Claude Desktop and Claude Code on this PC, so you can ask "
                            "Claude in any chat to work in your GM's Screen projects. Restart Claude Desktop after.")
        b_claude.clicked.connect(self._connect_claude)
        b_ref = QPushButton("Refresh")
        b_ref.setToolTip("Check the installed versions again.")
        b_ref.clicked.connect(self._fill_integrations)
        row.addWidget(b_inst)
        row.addWidget(b_claude)
        row.addWidget(b_ref)
        row.addStretch(1)
        il.addLayout(row)
        tabs.addTab(iw, "Integrations")
        self._fill_integrations()

        if project:
            pw = QWidget()
            pf = QFormLayout(pw)
            self.p_name = QLineEdit(project.name)
            self.p_prefix = QLineEdit(project.config.get("issue_prefix", "GMS"))
            self.p_prefix.setToolTip("Dev Tracker issue keys start with this (e.g. GMS-12).")
            ue = project.config.get("ue", {})
            self.p_content = QLineEdit(ue.get("content_root", ""))
            self.p_content.setPlaceholderText(ue_paths.content_root(project.root))
            self.p_content.setToolTip("The project's folder in Unreal's Content Browser. Every asset and level of "
                                      "this project goes under it. Empty: /Game/<project folder name>.")
            self.p_master = QLineEdit(ue.get("master_material", ""))
            self.p_master.setPlaceholderText(ue_paths.master_material(project.root))
            self.p_master.setToolTip("The material every imported asset gets an instance of (BC / N / ORM "
                                     "parameters). Made on first import if missing.")
            self.uproject = PathEdit(settings.project(project.root).get("uproject", ""), "Unreal project",
                                     "Unreal project (*.uproject)")
            self.uproject.edit.setToolTip("This project's .uproject on this computer.")
            pf.addRow("Project name", self.p_name)
            pf.addRow("Folder", QLabel(project.root))
            pf.addRow("Issue key prefix", self.p_prefix)
            pf.addRow("UE content root", self.p_content)
            pf.addRow("UE master material", self.p_master)
            pf.addRow("UE project (this PC)", self.uproject)
            b_setup = QPushButton("Set up Unreal project")
            b_setup.setToolTip("Switches on the Python Editor Script Plugin, Editor Scripting Utilities and Python "
                               "remote execution in the .uproject / Config/DefaultEngine.ini, writes GMScreen.json "
                               "next to the .uproject and makes the project's Content folders.")
            b_setup.clicked.connect(self._setup_ue)
            pf.addRow("", b_setup)
            rtp = gproject.roundtrip_prefs(project.root)
            self.rt_del = QCheckBox("Level sync: tick deletes in the review list by default")
            self.rt_del.setChecked(bool(rtp.get("sync_deletes", False)))
            pf.addRow("Round trip", self.rt_del)
            pf.addRow("", QLabel("Name, prefix, Unreal folders and round-trip options are shared with the team "
                                 "(.gmscreen/project.json).\nThe .uproject path is stored on this PC only."))
            tabs.addTab(pw, "Project")
            from .layout_page import FolderLayoutPage
            self.layout_request = None
            self.layout_page = FolderLayoutPage(project)
            self.layout_page.apply_requested.connect(self._layout_apply)
            tabs.addTab(self.layout_page, "Folder Layout")

            uw = QWidget()
            ul = QVBoxLayout(uw)
            self.users = QListWidget()
            ul.addWidget(self.users)
            row = QHBoxLayout()
            for text, fn, tip in (
                    ("Add user", self._add_user, "Add a team member so tasks can be assigned to them."),
                    ("Rename", self._rename_user, "Change the selected person's name."),
                    ("Set role", self._role_user, "E.g. Artist, Programmer, Lead (shown in the list only)."),
                    ("This is me", self._me, "Mark the selected person as you on this computer."),
                    ("Deactivate / activate", self._toggle_user,
                     "Hide someone who left from the assignee lists (their history stays).")):
                b = QPushButton(text)
                b.setToolTip(tip)
                b.clicked.connect(fn)
                row.addWidget(b)
            ul.addLayout(row)
            tabs.addTab(uw, "Users")
            self._fill_users()
        lay.addWidget(tabs)
        self.tabs = tabs
        if focus:
            QTimer.singleShot(0, lambda: self.focus_field(focus))
        bb = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        bb.accepted.connect(self._save)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def focus_field(self, key):
        """Show the tab holding a setting and put the cursor in it (from "Set it in Settings" buttons)."""
        fields = {"blender_exe": (0, "blender"), "painter_exe": (0, "painter"), "designer_exe": (0, "designer"),
                  "ue_editor_exe": (0, "ue"), "photoshop_exe": (0, "photoshop"), "moko_exe": (0, "moko"),
                  "uproject": ("Project", "uproject"),
                  "layout": ("Folder Layout", None)}
        tab, attr = fields.get(key, (None, None))
        if tab is None:
            return
        if isinstance(tab, str):
            tab = next((i for i in range(self.tabs.count()) if self.tabs.tabText(i) == tab), 0)
        self.tabs.setCurrentIndex(tab)
        w = getattr(self, attr, None) if attr else None
        if w is not None:
            edit = getattr(w, "edit", w)
            edit.setFocus()
            edit.setStyleSheet("border: 1px solid #f59e0b;")

    def _fill_integrations(self):
        self.integ.clear()
        for what, have, bundled in integrations.status():
            if not have:
                state = "not connected" if what.startswith("Claude") else "not installed"
            elif bundled and have != bundled:
                state = f"{have}  (update available: {bundled})"
            else:
                state = have
            self.integ.addItem(f"{what}:  {state}")
        if not integrations.bundled_addons():
            self.integ.addItem("(This copy of GM's Screen has no bundled add-ons: it was not installed with the installer.)")

    def _install_integrations(self):
        blender = self.blender.text()

        def run(log, cancelled):
            ok = integrations.install_blender(log, settings_exe=blender)
            ok = integrations.install_painter(log) and ok
            ok = integrations.install_unreal(log) and ok
            return {"ok": ok}

        JobDialog("Install the Blender add-on, Painter plugin and Unreal menus", run, self).exec()
        self._fill_integrations()

    def _connect_claude(self):
        from ..mcp import connect

        def run(log, cancelled):
            return {"ok": connect.connect(log)}

        JobDialog("Connect GM's Screen to Claude Desktop and Claude Code", run, self).exec()
        self._fill_integrations()

    def _fill_users(self):
        self.users.clear()
        for uid, u in sorted(self.project.users.items()):
            me = "  (me on this PC)" if uid == self.project.user_id else ""
            off = "  [inactive]" if not u.get("active", True) else ""
            it = QListWidgetItem(f"{u.get('name')}  ·  {uid}  ·  {u.get('role') or 'no role'}{me}{off}")
            it.setData(256, uid)
            self.users.addItem(it)

    def _cur(self):
        it = self.users.currentItem()
        return it.data(256) if it else None

    def _add_user(self):
        name, ok = QInputDialog.getText(self, "Add user", "Full name:")
        if ok and name.strip():
            self.project.add_user(name.strip())
            self._fill_users()

    def _rename_user(self):
        uid = self._cur()
        if uid:
            name, ok = QInputDialog.getText(self, "Rename", "Name:", text=self.project.users[uid]["name"])
            if ok and name.strip():
                self.project.users[uid]["name"] = name.strip()
                self.project.users[uid]["initials"] = "".join(w[0] for w in name.split()[:2]).upper()
                self.project.save_users()
                self._fill_users()

    def _role_user(self):
        uid = self._cur()
        if uid:
            role, ok = QInputDialog.getText(self, "Role", "Role (e.g. Artist, Programmer, Lead):",
                                            text=self.project.users[uid].get("role", ""))
            if ok:
                self.project.users[uid]["role"] = role.strip()
                self.project.save_users()
                self._fill_users()

    def _toggle_user(self):
        uid = self._cur()
        if uid:
            u = self.project.users[uid]
            u["active"] = not u.get("active", True)
            self.project.save_users()
            self._fill_users()

    def _me(self):
        uid = self._cur()
        if uid:
            self.project.user_id = uid
            self.settings.set_project(self.project.root, "user_id", uid)
            self._fill_users()

    def _layout_apply(self, old, new):
        """Close Settings (saving the other tabs) and let the main window review and apply the new layout."""
        self.layout_request = (old, new)
        self.accept()

    def _setup_ue(self):
        up = self.uproject.text().strip()
        if not up or not os.path.isfile(up):
            QMessageBox.warning(self, "Set up Unreal project", "Choose the project's .uproject file first.")
            return
        lines = []
        try:
            changed = ue_paths.setup_ue_project(up, self.project.root, log=lines.append)
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, "Set up Unreal project", str(e))
            return
        self.settings.project(self.project.root)["uproject"] = up
        self.settings.save()
        QMessageBox.information(
            self, "Set up Unreal project",
            ("\n".join(lines) + "\n\n" if lines else "") + "Files written (check them in to your version control):\n" +
            "\n".join(changed) + "\n\nRestart Unreal Editor if it is open. The menus come from GM's Screen > "
            "Settings > Integrations (Unreal Editor menus), installed per user.")

    def _save(self):
        s = self.settings
        s.data["blender_exe"] = self.blender.text()
        s.data["painter_exe"] = self.painter.text()
        s.data["designer_exe"] = self.designer.text()
        s.data["ue_editor_exe"] = self.ue.text()
        s.data["photoshop_exe"] = self.photoshop.text()
        s.data["moko_exe"] = self.moko.text()
        s.data["painting_app"] = self.concept_app.currentData()
        s.data["auto_wip_on_open"] = self.auto_wip.isChecked()
        if self.project:
            s.project(self.project.root)["uproject"] = self.uproject.text()
            c = self.project.config
            c["name"] = self.p_name.text().strip() or c.get("name")
            c["issue_prefix"] = (self.p_prefix.text().strip() or "GMS").upper()
            c.setdefault("roundtrip", {}).update(sync_deletes=self.rt_del.isChecked())
            ue = c.setdefault("ue", {})
            if self.p_content.text().strip():
                ue["content_root"] = self.p_content.text().strip().rstrip("/")
            else:
                ue.pop("content_root", None)
            if self.p_master.text().strip():
                ue["master_material"] = self.p_master.text().strip()
            else:
                ue.pop("master_material", None)
            self.project.save_config()
        s.save()
        self.accept()
