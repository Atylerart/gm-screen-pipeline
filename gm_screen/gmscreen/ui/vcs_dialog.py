"""Connect a project to version control: pick a provider from the list (Plastic for now), then a repository."""
import os
import webbrowser

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QGroupBox, QHBoxLayout,
                               QInputDialog, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMessageBox,
                               QPushButton, QVBoxLayout, QWidget)

from ..core import plastic, vcs
from .widgets import Job, JobDialog


class VcsDialog(QDialog):
    def __init__(self, project, parent=None, settings=None):
        super().__init__(parent)
        self.project = project
        self.settings = settings
        self.new_root = ""             # set when the project moved / another project should open
        self.setWindowTitle("Connect to version control")
        self.resize(640, 520)
        self._jobs = []
        lay = QVBoxLayout(self)
        intro = QLabel("Version control shares this project with the team, keeps every version, and stops two "
                       "people editing the same file. Choose the system your team uses:")
        intro.setWordWrap(True)
        lay.addWidget(intro)

        self.list = QListWidget()
        self.list.setToolTip("The version control systems GM's Screen can work with")
        self.list.setMaximumHeight(110)
        for p in vcs.PROVIDERS:
            it = QListWidgetItem(p.name)
            it.setData(Qt.UserRole, p.id)
            it.setToolTip(p.description)
            self.list.addItem(it)
        it = QListWidgetItem("None: keep this project on this PC only")
        it.setData(Qt.UserRole, vcs.NONE)
        it.setToolTip("Nothing is shared, locked or published. You can connect later from Help > Setup check.")
        self.list.addItem(it)
        lay.addWidget(self.list)

        self.desc = QLabel()
        self.desc.setWordWrap(True)
        self.desc.setStyleSheet("color:#a1a1aa;")
        lay.addWidget(self.desc)

        # Plastic panel
        self.pl = QGroupBox("Plastic (Unity Version Control)")
        f = QFormLayout(self.pl)
        self.client = QLabel()
        self.client.setWordWrap(True)
        self.get_client = QPushButton("Download Plastic…")
        self.get_client.setToolTip("Open the Unity Version Control download page. Install it, sign in once, "
                                   "then click Check again.")
        self.get_client.clicked.connect(lambda: webbrowser.open(vcs.provider("plastic").install_url))
        self.recheck = QPushButton("Check again")
        self.recheck.setToolTip("Look for the Plastic client and your sign-in again")
        self.recheck.clicked.connect(self._plastic_state)
        row = QHBoxLayout()
        row.addWidget(self.client, 1)
        row.addWidget(self.get_client)
        row.addWidget(self.recheck)
        cw = QWidget()
        cw.setLayout(row)
        row.setContentsMargins(0, 0, 0, 0)
        f.addRow("Client:", cw)
        self.server = QComboBox()
        self.server.setEditable(True)
        self.server.setInsertPolicy(QComboBox.NoInsert)
        self.server.lineEdit().setPlaceholderText("e.g. myorganization@cloud, or myserver:8087")
        self.server.setToolTip("Your Plastic server. For Unity Cloud it is <organization>@cloud.\n"
                               "The list holds every organization/server your Plastic client knows (old ones too).\n"
                               "Not in the list? Type it, then click List repositories.")
        self.server.activated.connect(lambda _i: self._load_repos())
        self.server.lineEdit().returnPressed.connect(self._load_repos)
        load = QPushButton("List repositories")
        load.setToolTip("Read the repositories on this server")
        load.clicked.connect(self._load_repos)
        srow = QHBoxLayout()
        srow.setContentsMargins(0, 0, 0, 0)
        srow.addWidget(self.server, 1)
        srow.addWidget(load)
        sw = QWidget()
        sw.setLayout(srow)
        f.addRow("Server:", sw)
        self.signin = QLabel("Choose a server to check your sign-in.")
        self.signin.setWordWrap(True)
        self.signin_btn = QPushButton("Sign in…")
        self.signin_btn.setToolTip("Open the Plastic (Unity Version Control) app to sign in to this organization, "
                                   "then click List repositories")
        self.signin_btn.clicked.connect(self._open_client)
        self.signin_btn.hide()
        irow = QHBoxLayout()
        irow.setContentsMargins(0, 0, 0, 0)
        irow.addWidget(self.signin, 1)
        irow.addWidget(self.signin_btn)
        iw = QWidget()
        iw.setLayout(irow)
        f.addRow("Sign-in:", iw)
        manage = QPushButton("Remove an old organization…")
        manage.setFlat(True)
        manage.setToolTip("Delete a connection profile you no longer use from your Plastic client, so it stops "
                          "showing up here and in Plastic")
        manage.clicked.connect(self._remove_profile)
        f.addRow("", manage)
        self.wk = QComboBox()
        self.wk.setToolTip("Where the project lives in Plastic.\nNew workspace: this project folder becomes a "
                           "workspace.\nExisting workspace: move the project into one you already have (or open "
                           "the project that is already there).")
        self.wk.addItem("New workspace in this project folder", "")
        self.wk_name = QLineEdit(vcs.PlasticProvider.default_workspace_name(project.root))
        self.wk_name.setToolTip("Name of the new workspace (only letters, digits, - and _). It is how Plastic "
                                "lists it on this PC.")
        wrow = QHBoxLayout()
        wrow.setContentsMargins(0, 0, 0, 0)
        wrow.addWidget(self.wk, 2)
        wrow.addWidget(self.wk_name, 1)
        ww = QWidget()
        ww.setLayout(wrow)
        f.addRow("Workspace:", ww)
        self.wk.currentIndexChanged.connect(self._wk_changed)
        self.repo = QComboBox()
        self.repo.setToolTip("The repository this project goes into. Pick an empty one or make a new one.")
        new = QPushButton("New repository…")
        new.setToolTip("Create a new, empty repository on the server for this project")
        new.clicked.connect(self._new_repo)
        rrow = QHBoxLayout()
        rrow.setContentsMargins(0, 0, 0, 0)
        rrow.addWidget(self.repo, 1)
        rrow.addWidget(new)
        rw = QWidget()
        rw.setLayout(rrow)
        self.repo_row = rw
        f.addRow("Repository:", rw)
        self.checkin = QCheckBox("Check in the project's files now (first check-in)")
        self.checkin.setChecked(True)
        self.checkin.setToolTip("Adds every project file to Plastic and checks it in, so the team can get it. "
                                "Personal folders (.local) are ignored.")
        f.addRow("", self.checkin)
        self.connected = QLabel()
        self.connected.setWordWrap(True)
        f.addRow("", self.connected)
        lay.addWidget(self.pl, 1)

        bb = QDialogButtonBox()
        self.go = bb.addButton("Connect", QDialogButtonBox.AcceptRole)
        self.go.setObjectName("Primary")
        self.go.setToolTip("Connect this project folder to the chosen version control")
        self.go.clicked.connect(self._connect)
        cancel = bb.addButton("Cancel", QDialogButtonBox.RejectRole)
        cancel.clicked.connect(self.reject)
        lay.addWidget(bb)

        self.list.currentItemChanged.connect(self._choice)
        cur = vcs.chosen(project) or "plastic"
        for i in range(self.list.count()):
            if self.list.item(i).data(Qt.UserRole) == cur:
                self.list.setCurrentRow(i)
        self._plastic_state()

    # ------------------------------------------------------------------ state
    def _bg(self, fn, done):
        job = Job(lambda _log, _c: fn())
        job.finished.connect(done)
        job.failed.connect(lambda msg: done({"error": msg}))
        self._jobs.append(job)
        job.start()

    def pid(self):
        it = self.list.currentItem()
        return it.data(Qt.UserRole) if it else ""

    def _choice(self, *_):
        pid = self.pid()
        p = vcs.provider(pid)
        self.desc.setText(p.description if p else
                          "This project stays on this PC. Nothing is shared, locked or published.")
        self.pl.setVisible(pid == "plastic")
        self.go.setText("Connect" if pid != vcs.NONE else "Use no version control")
        self._update_go()

    def _wk_changed(self, *_):
        existing = bool(self.wk.currentData())
        self.wk_name.setVisible(not existing)
        self.repo_row.setEnabled(not existing)       # an existing workspace already has its repository
        self._update_go()

    def _update_go(self):
        if self.pid() != "plastic":
            self.go.setEnabled(True)
            return
        ws = plastic.workspace_root(self.project.root)
        existing = bool(self.wk.currentData())
        self.go.setEnabled(bool(plastic.available()) and (bool(ws) or existing or
                                                         bool(self.repo.currentText().strip())))

    def _plastic_state(self):
        prov = vcs.provider("plastic")
        plastic._cm_cache.clear()
        plastic._me.clear()
        ws = plastic.workspace_root(self.project.root)
        if not prov.available():
            self.client.setText("<b style='color:#ef4444'>Not installed.</b> Install Unity Version Control "
                                "(Plastic), sign in once, then click Check again.")
            self.get_client.show()
            self._update_go()
            return
        self.get_client.hide()
        self.client.setText("Installed.")

        remembered = list((self.settings["vcs_servers"] if self.settings else None) or [])

        def got(servers):
            servers = servers if isinstance(servers, list) else []
            typed = self.server.currentText().strip()
            self.server.clear()
            self.server.addItems(servers)
            if typed:
                self.server.setCurrentText(typed)
            elif len(servers) == 1:
                self.server.setCurrentIndex(0)
                self._load_repos()
            else:                         # several (or none): let the person choose, never assume
                self.server.setCurrentIndex(-1)
                self.server.lineEdit().setPlaceholderText("Choose your organization/server, or type it")
        self._bg(lambda: prov.servers(remembered), got)

        def got_wks(wks):
            while self.wk.count() > 1:
                self.wk.removeItem(1)
            for name, path in (wks if isinstance(wks, list) else []):
                self.wk.addItem(f"Existing: {name}  ({path})", path)
        self._bg(prov.list_workspaces, got_wks)
        if ws:
            self.connected.setText(f"<b>Already connected.</b> This folder is the Plastic workspace {ws}. "
                                   "Click Connect to keep it.")
            self.checkin.hide()
        self._update_go()

    def _open_client(self):
        if not vcs.provider("plastic").open_client():
            QMessageBox.information(self, "Plastic", "Open the Unity Version Control (Plastic) app yourself, sign "
                                    "in to your organization, then click List repositories.")

    def _remove_profile(self):
        prov = vcs.provider("plastic")
        profs = prov.profiles()
        if not profs:
            QMessageBox.information(self, "Plastic", "No connection profiles were found (or cm could not list "
                                    "them). In Plastic: Preferences > Connection profiles.")
            return
        labels = [f"{srv}  ({user})" if user else srv for _i, _n, srv, user in profs]
        choice, ok = QInputDialog.getItem(self, "Remove an old organization",
                                          "Connection profile to remove from your Plastic client:", labels, 0, False)
        if not ok:
            return
        _idx, name, srv, _user = profs[labels.index(choice)]
        if QMessageBox.question(self, "Remove", f"Remove {srv} from your Plastic client?\n\nNothing on the server "
                                "is deleted; you can add it again by signing in to it.") != QMessageBox.Yes:
            return
        try:
            prov.remove_profile(name)
        except plastic.PlasticError as e:
            QMessageBox.warning(self, "Plastic", f"Could not remove it:\n{e}\n\nIn Plastic: Preferences > "
                                "Connection profiles.")
            return
        if self.settings:
            self.settings["vcs_servers"] = [s for s in (self.settings["vcs_servers"] or []) if s != srv]
        if self.server.currentText().strip() == srv:
            self.server.setCurrentText("")
        self._plastic_state()

    def _load_repos(self):
        server = self.server.currentText().strip()
        self.repo.clear()
        self.repo.addItem("Loading…")
        self.repo.setEnabled(False)

        self.signin.setText(f"Checking {server or 'the default server'}…")
        self.signin_btn.hide()
        prov = vcs.provider("plastic")

        def work():
            ok, user, err, repos = prov.sign_in(server)
            return {"ok": ok, "user": user, "err": err, "repos": repos}

        def got(res):
            self.repo.clear()
            self.repo.setEnabled(True)
            if not isinstance(res, dict) or "repos" not in res:
                res = {"ok": False, "user": "", "err": (res or {}).get("error", "unknown error"), "repos": []}
            if res["ok"]:
                who = f" as <b>{res['user']}</b>" if res["user"] else ""
                self.signin.setText(f"<span style='color:#22c55e'>Signed in</span> to {server or 'the server'}{who}.")
                self.repo.addItems(res["repos"])
                if not res["repos"]:
                    self.repo.setPlaceholderText("No repositories yet: click New repository…")
            else:
                self.signin.setText(f"<b style='color:#f59e0b'>Can't reach {server or 'the server'}.</b> Usually "
                                    "this means you are not signed in to it. Click Sign in…, sign in to this "
                                    f"organization in Plastic, then List repositories.<br><span style='color:"
                                    f"#a1a1aa'>Plastic said: {res['err'][:300]}</span>")
                self.signin_btn.show()
                self.repo.setPlaceholderText("Could not list repositories")
            self._update_go()
        self._bg(work, got)

    def _new_repo(self):
        server = self.server.currentText().strip()
        base = os.path.basename(os.path.normpath(self.project.root))
        name, ok = QInputDialog.getText(self, "New repository",
                                        f"Name of the new repository on {server or 'the default server'}:",
                                        text=base)
        if not ok or not name.strip():
            return
        try:
            spec = vcs.provider("plastic").create_repo(server, name.strip())
        except plastic.PlasticError as e:
            QMessageBox.warning(self, "Plastic", f"Could not create the repository:\n{e}")
            return
        self.repo.addItem(spec)
        self.repo.setCurrentText(spec)
        self._update_go()

    # ------------------------------------------------------------------ connect
    def _connect(self):
        pid = self.pid()
        if pid == vcs.NONE:
            vcs.set_choice(self.project, vcs.NONE)
            self.accept()
            return
        prov = vcs.provider(pid)
        root = self.project.root
        if prov.workspace(root):
            vcs.set_choice(self.project, pid)
            self.accept()
            return
        wk_path = self.wk.currentData()
        if wk_path:
            self._use_existing(prov, root, wk_path)
            return
        spec = self.repo.currentText().strip()
        if not spec or spec == "Loading…":
            return
        has = prov.repo_has_content(spec)
        if has is not False:
            msg = ("That repository already has files in it." if has else
                   "GM's Screen couldn't tell whether that repository is empty.")
            if QMessageBox.question(
                    self, "Repository not empty", msg + "\n\nConnecting a project folder to a repository that "
                    "holds another project mixes the two. To join a project a teammate already checked in, get it "
                    "with Plastic into an empty folder and open that folder in GM's Screen instead.\n\n"
                    "Connect anyway?", QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
                return
        do_ci = self.checkin.isChecked()
        server = self.server.currentText().strip()
        if self.settings and server:
            self.settings["vcs_servers"] = [server] + [s for s in (self.settings["vcs_servers"] or []) if s != server]
        def work(log, _cancelled):
            msg = prov.connect(root, spec, log, check_in=do_ci, ws_name=self.wk_name.text())
            log(msg)
            return {"ok": True, "message": msg}
        dlg = JobDialog(f"Connecting to {spec}", work, self, auto_close=lambda r: bool(r and r.get("ok")))
        dlg.exec()
        res = dlg.result_value or {}
        if res.get("ok"):
            vcs.set_choice(self.project, pid)
            self.accept()

    def _use_existing(self, prov, root, wk_path):
        """Existing workspace: open the GM's Screen project already in it, or move this project into it."""
        self.new_root = ""
        if os.path.isfile(os.path.join(wk_path, ".gmscreen", "project.json")):
            if QMessageBox.question(self, "Open the project in that workspace?",
                                    f"{wk_path} already holds a GM's Screen project.\n\nOpen that project instead "
                                    "of this one? (Nothing is moved.)") == QMessageBox.Yes:
                self.new_root = wk_path
                self.accept()
            return
        dst = os.path.join(wk_path, os.path.basename(os.path.normpath(root)))
        if QMessageBox.question(
                self, "Move the project into the workspace?",
                f"This project folder is not inside that workspace. GM's Screen can move it there:\n\n"
                f"{root}\n→ {dst}\n\nClose Blender, Painter and Unreal files from this project first. "
                + ("The project is then checked in." if self.checkin.isChecked() else ""),
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        do_ci = self.checkin.isChecked()

        def work(log, _cancelled):
            new = prov.move_into(root, wk_path, log, check_in=do_ci)
            return {"ok": True, "root": new}
        dlg = JobDialog("Moving the project into the workspace", work, self,
                        auto_close=lambda r: bool(r and r.get("ok")))
        dlg.exec()
        res = dlg.result_value or {}
        if res.get("ok"):
            self.new_root = res["root"]
            self.accept()
