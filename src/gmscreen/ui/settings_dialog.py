import os
import sys

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (QCheckBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QHBoxLayout,
                               QInputDialog, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMessageBox,
                               QPushButton, QTabWidget, QVBoxLayout, QWidget)

from ..core import integrations
from ..core import roundtrip as rt
from ..core.launch import plastic_cm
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


LOCK_RULES_HELP = (
    "Locks stop two people editing the same file. Set them once (Unity Cloud org admin):\n\n"
    "Unity Dashboard > Development > Version Control > Settings > Lock Rules > Repository lock rules > "
    "Configure (or Organization lock rule):\n"
    "    Branches: *\n"
    "    File extensions: *.blend, *.spp, *.sbs, *.uasset, *.umap\n"
    "Save.\n\n"
    "Then opening a file (GM's Screen, Blender, Painter) checks it out and takes the lock; anyone else gets "
    "\"locked by <name>\" and can only look.")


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
        self.nuke = PathEdit(settings["nuke_exe"], "Nuke executable")
        self.nuke_args = QLineEdit(settings["nuke_args"] or "")
        self.nuke_args.setPlaceholderText("optional, e.g. --nukex or --indie")
        f.addRow("Blender 5.3", self.blender)
        f.addRow("Painter", self.painter)
        f.addRow("Designer", self.designer)
        f.addRow("Unreal Editor", self.ue)
        f.addRow("Nuke (VFX comp)", self.nuke)
        f.addRow("Nuke arguments", self.nuke_args)
        self.checkout = QCheckBox("VFX projects in Plastic: check out files before opening them")
        self.checkout.setToolTip("Game projects in a Plastic workspace always check out (take the lock on) a work "
                                 "file when you open it, so two people never edit the same file. This switch does "
                                 "the same for VFX projects.")
        self.checkout.setChecked(bool(settings["plastic_checkout_on_open"]))
        cm = plastic_cm()
        f.addRow("", self.checkout)
        f.addRow("", QLabel(f"Plastic cm: {cm or 'not found'}"))
        self.auto_wip = QCheckBox("Set a task to In Progress when I open it (if Not Started or Ready)")
        self.auto_wip.setChecked(settings.data.get("auto_wip_on_open", True))
        f.addRow("", self.auto_wip)
        self.addon_path = PathEdit(settings.data.get("addon_dev_path", ""),
                                   "Folder containing game_art_setup/ and shot_setup/", folder=True)
        f.addRow("Add-on path (optional)", self.addon_path)
        tabs.addTab(apps, "Applications")

        iw = QWidget()
        il = QVBoxLayout(iw)
        il.addWidget(QLabel("GM's Screen ships two Blender 5.3+ add-ons (Game Art Setup, Shot Setup) and the Substance "
                            "3D Painter plugin.\nInstall / update copies them into every Blender 5.3+ user folder and "
                            "Painter's startup folder,\nand enables the add-ons in Blender's preferences (when Blender "
                            "is closed)."))
        self.integ = QListWidget()
        il.addWidget(self.integ)
        row = QHBoxLayout()
        b_inst = QPushButton("Install / update")
        b_inst.setObjectName("Primary")
        b_inst.clicked.connect(self._install_integrations)
        b_inst.setEnabled(bool(integrations.bundled_addons()))
        b_ref = QPushButton("Refresh")
        b_ref.clicked.connect(self._fill_integrations)
        row.addWidget(b_inst)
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
            ue = project.config.get("ue", {})
            self.p_content = QLineEdit(ue.get("content_root", ""))
            self.p_master = QLineEdit(ue.get("master_material", ""))
            self.p_master.setPlaceholderText(f"{ue.get('content_root', '/Game/Project')}/Materials/M_Master_Standard")
            self.uproject = PathEdit(settings.project(project.root).get("uproject", ""), "Unreal project",
                                     "Unreal project (*.uproject)")
            pf.addRow("Project name", self.p_name)
            pf.addRow("Project type", QLabel("VFX (shots)" if project.vfx else "Game"))
            pf.addRow("Folder", QLabel(project.root))
            if not project.vfx:
                pf.addRow("Issue key prefix", self.p_prefix)
                pf.addRow("UE content root", self.p_content)
                pf.addRow("UE master material", self.p_master)
                pf.addRow("UE project (this PC)", self.uproject)
                b_setup = QPushButton("Set up Unreal project")
                b_setup.setToolTip("Enables the Python Editor Script Plugin, Editor Scripting Utilities and Python "
                                   "remote execution in the .uproject / Config/DefaultEngine.ini, and writes "
                                   "GMScreen.json next to the .uproject. Check these files in to Plastic.")
                b_setup.clicked.connect(self._setup_ue)
                pf.addRow("", b_setup)
                rtp = rt.prefs(project.root)
                self.rt_tex = QCheckBox("Painter: push textures to Unreal after each save")
                self.rt_tex.setChecked(bool(rtp.get("auto_push_textures", True)))
                self.rt_del = QCheckBox("Level sync: tick deletes in the review list by default")
                self.rt_del.setChecked(bool(rtp.get("sync_deletes", False)))
                self.rt_eng = QCheckBox("Asset library: include all /Engine content (BasicShapes are always in)")
                self.rt_eng.setChecked(bool(rtp.get("library_engine_content", False)))
                for w in (self.rt_tex, self.rt_del, self.rt_eng):
                    pf.addRow("Round trip" if w is self.rt_tex else "", w)
                self.pub_state = QLabel("…")
                self.pub_state.setWordWrap(True)
                b_trig = QPushButton("Install check-in trigger")
                b_trig.setToolTip("Registers Plastic's after-clientcheckin trigger for this PC, so every check-in "
                                  "of a work file publishes it in the background.")
                b_trig.clicked.connect(self._install_trigger)
                b_lock = QPushButton("Lock rules…")
                b_lock.clicked.connect(self._lock_rules)
                prow = QHBoxLayout()
                prow.addWidget(b_trig)
                prow.addWidget(b_lock)
                prow.addStretch(1)
                pf.addRow("Publishing", self.pub_state)
                pf.addRow("", prow)
                QTimer.singleShot(0, self._fill_publishing)
                pf.addRow("", QLabel("Content root, master material and round-trip options are shared with the team "
                                     "(.gmscreen/project.json).\nThe .uproject path is stored on this PC only."))
            tabs.addTab(pw, "Project")
            self.layout_request = None
            if not project.vfx:
                from .layout_page import FolderLayoutPage
                self.layout_page = FolderLayoutPage(project)
                self.layout_page.apply_requested.connect(self._layout_apply)
                tabs.addTab(self.layout_page, "Folder Layout")

            uw = QWidget()
            ul = QVBoxLayout(uw)
            self.users = QListWidget()
            ul.addWidget(self.users)
            row = QHBoxLayout()
            for text, fn in (("Add user", self._add_user), ("Rename", self._rename_user),
                             ("Set role", self._role_user), ("This is me", self._me),
                             ("Deactivate / activate", self._toggle_user)):
                b = QPushButton(text)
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
                  "ue_editor_exe": (0, "ue"), "nuke_exe": (0, "nuke"), "uproject": ("Project", "uproject"),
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

    def _fill_publishing(self):
        from ..core import plastic
        root = self.project.root
        ws = plastic.workspace_root(root)
        if not plastic.available():
            self.pub_state.setText("Off: Plastic's cm command was not found on this PC.")
        elif not ws:
            self.pub_state.setText("Off: the project is not in a Plastic workspace.")
        else:
            trig = plastic.trigger_installed(ws)
            self.pub_state.setText(
                "On: check-ins publish to <asset>/Publish.\n"
                + ("Check-in trigger installed." if trig else
                   "No check-in trigger yet: GM's Screen publishes while open."))
            self.pub_state.setToolTip(f"Plastic workspace: {ws}\nWithout the trigger, check-ins are published by "
                                      "GM's Screen within a minute while it is open.")

    def _install_trigger(self):
        from ..core import plastic, publisher
        ws = plastic.workspace_root(self.project.root)
        if not ws:
            QMessageBox.information(self, "Publishing", "The project is not in a Plastic workspace.")
            return
        ok, msg = plastic.install_trigger(publisher.app_command(), ws)
        (QMessageBox.information if ok else QMessageBox.warning)(self, "Check-in trigger", msg)
        self._fill_publishing()

    def _lock_rules(self):
        QMessageBox.information(self, "Lock rules", LOCK_RULES_HELP)

    def _fill_integrations(self):
        self.integ.clear()
        for what, have, bundled in integrations.status():
            if not have:
                state = "not installed"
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

        JobDialog("Install Blender add-ons and Painter plugin", run, self).exec()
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
            changed = rt.setup_ue_project(up, self.project.root, log=lines.append)
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, "Set up Unreal project", str(e))
            return
        self.settings.project(self.project.root)["uproject"] = up
        self.settings.save()
        QMessageBox.information(
            self, "Set up Unreal project",
            ("\n".join(lines) + "\n\n" if lines else "") + "Files written (check them in to Plastic):\n" +
            "\n".join(changed) + "\n\nRestart Unreal Editor if it is open. The menus come from GM's Screen > "
            "Settings > Integrations (Unreal Editor menus), installed per user.")

    def _save(self):
        s = self.settings
        s.data["blender_exe"] = self.blender.text()
        s.data["painter_exe"] = self.painter.text()
        s.data["designer_exe"] = self.designer.text()
        s.data["ue_editor_exe"] = self.ue.text()
        s.data["nuke_exe"] = self.nuke.text()
        s.data["nuke_args"] = self.nuke_args.text().strip()
        s.data["plastic_checkout_on_open"] = self.checkout.isChecked()
        s.data["auto_wip_on_open"] = self.auto_wip.isChecked()
        s.data["addon_dev_path"] = self.addon_path.text()
        if self.project:
            s.project(self.project.root)["uproject"] = self.uproject.text()
            c = self.project.config
            c["name"] = self.p_name.text().strip() or c.get("name")
            c["issue_prefix"] = (self.p_prefix.text().strip() or "GMS").upper()
            if self.project.vfx:
                self.project.save_config()
                s.save()
                self.accept()
                return
            c.setdefault("roundtrip", {}).update(auto_push_textures=self.rt_tex.isChecked(),
                                                 sync_deletes=self.rt_del.isChecked(),
                                                 library_engine_content=self.rt_eng.isChecked())
            ue = c.setdefault("ue", {})
            ue["content_root"] = self.p_content.text().strip().rstrip("/") or ue.get("content_root")
            if self.p_master.text().strip():
                ue["master_material"] = self.p_master.text().strip()
            else:
                ue.pop("master_material", None)
            self.project.save_config()
        s.save()
        self.accept()
