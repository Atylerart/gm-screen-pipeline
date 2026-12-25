"""Google Drive link (File > Link to Google Drive): pick the account, copy the project's folders, tracker data, task
pictures and references to it, and keep that copy up to date. Mixed into the main window. The link is kept per project on this PC."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QLabel, QListWidget, QListWidgetItem, QVBoxLayout

from gms_core.util import open_path
from ..core import drive
from .widgets import Job

LINK_KEY = "gdrive"          # settings.json > projects > <root>: {"my_drive", "account"}


class LinkDriveDialog(QDialog):
    """choice after exec(): "link" (with account()), "unlink", "again" (look for accounts again) or ""."""

    def __init__(self, root, accounts, linked, parent=None):
        super().__init__(parent)
        self.root, self.choice = root, ""
        self.setWindowTitle("Link to Google Drive")
        self.resize(560, 300)
        lay = QVBoxLayout(self)
        intro = QLabel()
        intro.setWordWrap(True)
        lay.addWidget(intro)
        self.list = QListWidget()
        self.target = QLabel()
        self.target.setObjectName("Muted")
        self.target.setWordWrap(True)
        self.target.setTextInteractionFlags(Qt.TextSelectableByMouse)
        bb = QDialogButtonBox(QDialogButtonBox.Cancel)
        bb.rejected.connect(self.reject)
        if accounts:
            intro.setText("Pick the Google account. Its My Drive gets this project's folders, with the tracker data, "
                          "task pictures and Ref files in them, and follows changes made here while GM's Screen is "
                          "open. Work files (.blend, .spp, Export) are not copied. Nothing is deleted, here or in "
                          "Drive.")
            for a in accounts:
                it = QListWidgetItem(f"{a['account'] or 'Google Drive'}   ({a['my_drive']})")
                it.setData(Qt.UserRole, a)
                self.list.addItem(it)
                if a == linked:
                    self.list.setCurrentItem(it)
            self.list.currentItemChanged.connect(lambda *_: self._show_target())
            self.list.itemDoubleClicked.connect(lambda *_: self._choose("link"))
            lay.addWidget(self.list)
            lay.addWidget(self.target)
            self.b_link = bb.addButton("Link", QDialogButtonBox.AcceptRole)
            self.b_link.setToolTip("Copy the project to this account's Drive.")
            self.b_link.clicked.connect(lambda: self._choose("link"))
            if self.list.currentItem() is None and len(accounts) == 1:
                self.list.setCurrentRow(0)
            self._show_target()
        else:
            installed = bool(drive.google_app())
            intro.setText("No Google account is signed in to Google Drive for desktop on this computer.\n\n" + (
                "Open it, sign in, then click Check again." if installed else
                "Install Google's app, sign in, then click Check again."))
            lay.addStretch(1)
            b = bb.addButton("Open Google Drive" if installed else "Get Google Drive for desktop",
                             QDialogButtonBox.ActionRole)
            b.clicked.connect(drive.open_google_app)
        again = bb.addButton("Check again", QDialogButtonBox.ActionRole)
        again.setToolTip("Look again for signed-in Google accounts.")
        again.clicked.connect(lambda: self._choose("again"))
        if linked:
            un = bb.addButton("Unlink", QDialogButtonBox.DestructiveRole)
            un.setToolTip("Stop updating the copy. What is in Drive stays there.")
            un.clicked.connect(lambda: self._choose("unlink"))
        lay.addWidget(bb)

    def account(self):
        it = self.list.currentItem()
        return it.data(Qt.UserRole) if it else None

    def _show_target(self):
        a = self.account()
        self.b_link.setEnabled(a is not None)
        self.target.setText(f"Goes to: {drive.target_folder(self.root, a['my_drive'])}" if a else "")

    def _choose(self, choice):
        self.choice = choice
        self.accept()


class DriveActions:
    _drive_known = {}        # root -> what the last copy put in Drive (drive.copy_project "items")
    _drive_job = None        # the running background update
    _drive_again = False     # something changed while it ran

    def link_drive(self):
        """File > Link to Google Drive: find the signed-in accounts (background), then ask."""
        if not self.project:
            self.notices.show_notice("Open a project first, then link it to Google Drive.", "warn", key="gdrive")
            return
        root = self.project.root

        def ask(accounts):
            if not isinstance(accounts, list) or not self.project or self.project.root != root:
                return
            dlg = LinkDriveDialog(root, accounts, self.settings.project(root).get(LINK_KEY), self)
            dlg.exec()
            if dlg.choice == "link":
                self._link_drive_to(root, dlg.account())
            elif dlg.choice == "unlink":
                self.settings.set_project(root, LINK_KEY, None)
                self.notices.show_notice("Unlinked from Google Drive. What is in Drive stays there.", "ok",
                                         key="gdrive")
            elif dlg.choice == "again":
                self.link_drive()
        self.jobs.run("Looking for Google Drive", lambda _l, _c: drive.find_accounts(), on_done=ask, quiet=True)

    def _link_drive_to(self, root, link):
        """First copy, with its log in the job list; the link is saved once it is done."""
        def done(res):
            if not isinstance(res, dict) or "target" not in res:
                return
            self._drive_known[root] = res["items"]
            self.settings.set_project(root, LINK_KEY, link)
            text = (f"Linked to Google Drive ({link['account'] or link['my_drive']}): made {res['folders']} folders and "
                    f"copied {res['files']} files to {res['target']}. Google Drive uploads them in the background.")
            if res["failed"]:
                text += f" {len(res['failed'])} could not be copied (tried again later): {res['failed'][0]}"
            self.notices.show_notice(text, "warn" if res["failed"] else "ok",
                                     [("Open in Drive", lambda: open_path(res["target"]),
                                       "Show the project's Drive folder")], key="gdrive")
        self.jobs.run("Copying to Google Drive",
                      lambda log, cancelled: drive.copy_project(root, link, None, log, cancelled),
                      on_done=done, quiet=True)

    def update_drive(self):
        """After the project was read: copy what changed to the linked Drive. Runs outside the job list (it is
        frequent and usually finds little); a problem becomes one notice."""
        p = self.project
        link = self.settings.project(p.root).get(LINK_KEY) if p else None
        if not link:
            return
        if self._drive_job is not None:
            self._drive_again = True
            return
        root = p.root
        known = self._drive_known.get(root)
        self._drive_again = False

        def problem(text):
            if self.project and self.project.root == root:
                self.notices.show_notice(
                    f"Google Drive is not up to date: {text}", "warn",
                    [("Google Drive link…", self.link_drive, "See the signed-in accounts, or link again")],
                    key="gdrive_problem")

        def done(res):
            self._drive_job = None
            self._drive_known[root] = res["items"]
            if res["failed"]:
                problem(f"{len(res['failed'])} files could not be copied, {res['failed'][0]}")
            else:
                self.notices.remove_key("gdrive_problem")
            if self._drive_again:
                self.update_drive()

        def failed(message):
            self._drive_job = None
            problem(message.split(": ", 1)[-1])
        job = self._drive_job = Job(lambda log, cancelled: drive.copy_project(root, link, known, log, cancelled))
        job.finished.connect(done)
        job.failed.connect(failed)
        job.start()
