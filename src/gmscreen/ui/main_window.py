"""The window: sidebar pages (Dashboard, Assets, Environments, Dev Tracker, Activity), the project that is open,
reading it in the background, and picking up changes. What the buttons do is in actions.py."""
import os
import sys
import time

from PySide6.QtCore import QByteArray, Qt, QTimer
from PySide6.QtGui import QKeySequence
from PySide6.QtWidgets import (QPushButton, QFileDialog, QHBoxLayout, QLabel, QListWidget, QListWidgetItem,
                               QMainWindow, QMessageBox, QSplitter, QStackedWidget, QVBoxLayout, QWidget)

from gms_core import apps, layout
from gms_core.util import now_iso, open_path, read_json
from .. import APP_NAME, APP_VERSION
from ..core.integrations import app_root
from ..core.store import Store
from . import tips
from .actions import Actions
from .browser import Browser
from .dashboard import ActivityPage, Dashboard
from .detail import DetailPanel
from .devtracker import DevTracker
from .dialogs import NewProjectDialog
from .notices import JobTray, NoticeBar
from .scanner import Scanner
from .widgets import ThumbCache, button, filter_state, label, restore_filters

POLL_MS = (3000, 10000, 30000, 60000)   # change checks: more often on fast drives
FULL_SCAN_MIN_S = 180                   # full re-read (new work files) at most this often
PAGES = [("dashboard", "Dashboard"), ("assets", "Assets"), ("envs", "Environments"), ("dev", "Dev Tracker"),
         ("activity", "Activity")]
PAGE_TIPS = {"dashboard": "Overview: counts, progress, your open work, what waits for review, recent activity",
             "assets": "Every asset: filter, see its tasks, open and publish them",
             "envs": "Every environment: its steps (Blockout to Polish), open them in Blender or Unreal",
             "dev": "Code and design issues: list or board, like Jira / Linear",
             "activity": "Everything that happened in the project, newest first"}
PageRole = Qt.UserRole + 1


def app_command():
    """[program, args...] that starts this GM's Screen (the installed launcher, else Python + gm_screen.py).
    Blender and Unreal use it for Show in GM's Screen when the app is closed."""
    app = app_root()
    if sys.platform.startswith("win"):
        exe = os.path.join(os.path.dirname(app), "GMScreen.exe")
    elif sys.platform == "darwin":
        exe = os.path.join(os.path.dirname(os.path.dirname(app)), "MacOS", "GMScreen")
    else:
        exe = ""
    if exe and os.path.isfile(exe):
        return [exe]
    return [sys.executable, os.path.join(app, "gm_screen.py")]


class Welcome(QWidget):
    def __init__(self, win):
        super().__init__()
        lay = QVBoxLayout(self)
        lay.addStretch(1)
        t = label(APP_NAME, "Title")
        t.setAlignment(Qt.AlignCenter)
        t.setStyleSheet("font-size:28pt; font-weight:700; color:#f59e0b;")
        lay.addWidget(t)
        s = label("Folder structure, round trip and publishing for game art, with a tracker", "Muted")
        s.setAlignment(Qt.AlignCenter)
        lay.addWidget(s)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(button("Open Project…", win.open_project_dialog, primary=True,
                             tip="Open a folder that is a GM's Screen project (has a .gmscreen folder)."))
        row.addWidget(button("New Project…", win.new_project, tip="Make a new project in a folder you pick."))
        row.addWidget(button("Set up from a folder…", win.setup_from_folder,
                             tip="Turn an existing folder (for example a workspace you just got from version "
                                 "control) into a project: links its Unreal project, turns on what Unreal needs, "
                                 "installs the add-ons, then Convert moves the existing art into place."))
        row.addStretch(1)
        lay.addLayout(row)
        self.recent_title = label("Recent projects (click to open)", "H2")
        self.recent_title.setAlignment(Qt.AlignCenter)
        self.recent = QListWidget()
        self.recent.setMaximumWidth(640)
        self.recent.setToolTip("Click a project to open it.")
        self.recent.itemClicked.connect(lambda it: win.open_project(it.data(Qt.UserRole)))
        lay.addSpacing(16)
        lay.addWidget(self.recent_title)
        r2 = QHBoxLayout()
        r2.addStretch(1)
        r2.addWidget(self.recent)
        r2.addStretch(1)
        lay.addLayout(r2)
        lay.addStretch(2)

    def fill(self, recent):
        self.recent.clear()
        for r in recent:
            cfg_path = os.path.join(r, layout.GMS_DIR, "project.json")
            if not os.path.isfile(cfg_path):
                continue
            cfg = read_json(cfg_path, {}) or {}
            it = QListWidgetItem(f"{cfg.get('name') or os.path.basename(r)}\n{r}")
            it.setData(Qt.UserRole, r)
            it.setToolTip(r)
            self.recent.addItem(it)
        has = self.recent.count() > 0
        self.recent.setVisible(has)
        self.recent_title.setVisible(has)
        self.recent.setFixedHeight(min(6, max(1, self.recent.count())) * 44 + 6)


class MainWindow(QMainWindow, Actions):
    def __init__(self, settings):
        super().__init__()
        self.settings = settings
        self.project = None
        self.thumbs = ThumbCache()
        self.scanner = Scanner(self)
        self.scanner.finished.connect(self._scan_finished)
        self.scanner.partial.connect(self._scan_partial)
        self.scanner.progress.connect(self._scan_progress)
        self.scanner.polled.connect(self._polled)
        self.scanner.failed.connect(self._scan_failed)
        self._poll_ms = POLL_MS[0]
        self._last_full = 0.0
        self._scan_seconds = 0.0
        self.setWindowTitle(APP_NAME)
        self.resize(1600, 950)
        tips.install()
        geo = settings["window_geometry"]
        if geo:
            try:
                self.restoreGeometry(QByteArray.fromHex(geo.encode()))
            except (TypeError, ValueError):
                pass

        central = QWidget()
        h = QHBoxLayout(central)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(0)
        self.sidebar = QListWidget()
        self.sidebar.setObjectName("Sidebar")
        self.sidebar.setFixedWidth(190)
        self.sidebar.currentRowChanged.connect(self._page)
        side = QWidget()
        side.setObjectName("SidebarWrap")
        side.setFixedWidth(190)
        sl = QVBoxLayout(side)
        sl.setContentsMargins(0, 0, 0, 0)
        sl.setSpacing(0)
        brand = QLabel(APP_NAME)
        brand.setObjectName("Brand")
        brand.setToolTip(f"{APP_NAME} {APP_VERSION}")
        sl.addWidget(brand)
        sl.addWidget(self.sidebar, 1)
        self.ue_button = QPushButton("Open Unreal")
        self.ue_button.setObjectName("OpenUnreal")
        self.ue_button.setToolTip("Open this project's Unreal project (.uproject) in Unreal Editor.")
        self.ue_button.clicked.connect(self.open_ue)
        self.ue_button.setVisible(False)
        sl.addWidget(self.ue_button)
        h.addWidget(side)
        self.stack = QStackedWidget()
        wrap = QWidget()
        wl = QVBoxLayout(wrap)
        wl.setContentsMargins(14, 12, 14, 12)
        self.notices = NoticeBar()
        wl.addWidget(self.notices)
        wl.addWidget(self.stack)
        h.addWidget(wrap, 1)
        self.setCentralWidget(central)

        self.welcome = Welcome(self)
        self.dashboard = Dashboard()
        self.dashboard.goto_entity.connect(self.goto_entity)
        self.dashboard.goto_issue.connect(self.goto_issue)
        self.assets = Browser("asset", self.thumbs)
        self.asset_detail = DetailPanel(self, self.thumbs)
        self.envs = Browser("env", self.thumbs)
        self.env_detail = DetailPanel(self, self.thumbs)
        self.dev = DevTracker()
        self.dev.changed.connect(self.refresh_light)
        self.activity_page = ActivityPage()
        self.activity_page.goto_entity.connect(self.goto_entity)
        for b, d in ((self.assets, self.asset_detail), (self.envs, self.env_detail)):
            b.selection_changed.connect(lambda e, d=d: d.show_entity(self.project, e))
            b.open_requested.connect(self.open_requested)
            b.bulk_status.connect(self.set_status)
            b.delete_requested.connect(self.delete_entities)
            b.skeletal_requested.connect(self.change_to_skeletal)
            b.bulk_assign.connect(self.set_assignee)
        self.assets.new_requested.connect(self.new_asset)
        self.assets.publish_requested.connect(self.choose_publish)
        self.envs.new_requested.connect(self.new_env)
        self.pages = {
            "dashboard": self.dashboard,
            "assets": self._split(self.assets, self.asset_detail),
            "envs": self._split(self.envs, self.env_detail),
            "dev": self.dev,
            "activity": self.activity_page,
        }
        self.stack.addWidget(self.welcome)
        for w in self.pages.values():
            self.stack.addWidget(w)
        self._fill_sidebar()

        self._menus()
        self.status_label = QLabel()
        self.jobs = JobTray(self.notices)
        self.statusBar().addWidget(self.jobs)
        self.statusBar().addPermanentWidget(self.status_label)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._poll)
        self.timer.start(self._poll_ms)

        last = settings["last_project"]
        if last and os.path.isfile(os.path.join(last, layout.GMS_DIR, "project.json")):
            self.open_project(last)
        else:
            self._show_welcome()

    # ------------------------------------------------------------------ layout
    @staticmethod
    def _split(a, b, sizes=(860, 640)):
        s = QSplitter()
        s.setHandleWidth(7)
        s.setChildrenCollapsible(False)
        s.addWidget(a)
        s.addWidget(b)
        s.handle(1).setToolTip("Drag to make the panels wider or narrower.")
        s.setStretchFactor(0, 3)
        s.setStretchFactor(1, 2)
        s.setSizes(list(sizes))
        return s

    def _fill_sidebar(self):
        self.sidebar.blockSignals(True)
        self.sidebar.clear()
        for n, (key, text) in enumerate(PAGES, 1):
            it = QListWidgetItem(text)
            it.setData(PageRole, key)
            it.setToolTip(f"{PAGE_TIPS.get(key, text)} (Ctrl+{n})")
            self.sidebar.addItem(it)
        self.sidebar.blockSignals(False)

    def _menus(self):
        mb = self.menuBar()
        fm = mb.addMenu("&File")
        fm.addAction("New Project…", self.new_project)
        fm.addAction("Open Project…", self.open_project_dialog, QKeySequence.Open)
        self.recent_menu = fm.addMenu("Recent Projects")
        fm.addSeparator()
        fm.addAction("Link to Google Drive…", self.link_drive)
        fm.addSeparator()
        fm.addAction("Settings…", self.open_settings, QKeySequence("Ctrl+,"))
        fm.addSeparator()
        fm.addAction("Quit", self.close, QKeySequence.Quit)
        cm = mb.addMenu("&Create")
        cm.addAction("New Asset…", self.new_asset, QKeySequence("Ctrl+N"))
        cm.addAction("New Environment…", self.new_env, QKeySequence("Ctrl+Shift+N"))
        cm.addAction("New Issue…", lambda: (self.goto_page("dev"), self.dev.new_issue()), QKeySequence("Ctrl+I"))
        tm = mb.addMenu("&Tools")
        tm.setToolTipsVisible(True)
        tm.addAction("Search this page", self.focus_search, QKeySequence.Find)
        tm.addAction("Refresh", self.refresh, QKeySequence.Refresh)
        tm.addAction("My tasks", self.my_tasks, QKeySequence("Ctrl+M"))
        tm.addSeparator()
        a = tm.addAction("Choose files to publish…", self.choose_publish, QKeySequence("Ctrl+Shift+P"))
        a.setToolTip("List every file saved after its last publish; tick the ones to publish, or Publish all.")
        tm.addAction("Open Unreal project", self.open_ue)
        a = tm.addAction("Convert / check structure…", self.convert_project)
        a.setToolTip("Move art files and Unreal content that aren't in the pipeline yet into assets and "
                     "environments (references kept), then list anything else where Unreal doesn't match Explorer. "
                     "Run it again any time to check.")
        tm.addSeparator()
        tm.addAction("Open project folder", lambda: self.project and open_path(self.project.root))
        self.folders_menu = tm.addMenu("Open folder")
        self.folders_menu.setToolTip("Open one of the project-wide folders (Ref, Documents, Story).")
        self.folders_menu.aboutToShow.connect(self._fill_folders_menu)
        vm = mb.addMenu("&Go")
        for n, (_key, text) in enumerate(PAGES, 1):
            vm.addAction(text, lambda n=n: self.sidebar.setCurrentRow(n - 1), QKeySequence(f"Ctrl+{n}"))
        hm = mb.addMenu("&Help")
        hm.setToolTipsVisible(True)
        a = hm.addAction("Setup check…", lambda: self.setup_check(show=True))
        a.setToolTip("Is everything this project needs installed and set on this PC? Each problem has a Fix button.")
        hm.addAction("Status key…", self.status_key)
        a = hm.addAction("Folder layout…", lambda: self.open_settings(focus="layout"))
        a.setToolTip("Every folder and file name of this project.")
        hm.addSeparator()
        hm.addAction("About", lambda: QMessageBox.about(self, APP_NAME, f"{APP_NAME} {APP_VERSION}"))
        for menu in (fm, cm, tm, vm, hm, self.recent_menu, self.folders_menu):
            menu.setToolTipsVisible(True)
        menu_tips = {
            "New Project…": "Make a new project in a folder you pick.",
            "Open Project…": "Open a folder that is a GM's Screen project (has a .gmscreen folder).",
            "Link to Google Drive…": "Keep a copy of this project's folders, tracker data, task pictures and "
                                     "references in your Google Drive.",
            "Settings…": "Applications, integrations, project settings, folder layout and users.",
            "Quit": "Close GM's Screen.",
            "New Asset…": "Create a new asset: makes its folders and first work file.",
            "New Environment…": "Create a new environment: its folders, step files and Unreal level.",
            "New Issue…": "Log a bug, task or idea in the Dev Tracker.",
            "Search this page": "Jump to the search box of the page you are on.",
            "Refresh": "Read the project from disk again (new files, changes made elsewhere).",
            "My tasks": "Show only the tasks assigned to you.",
            "Open Unreal project": "Open this project's .uproject in Unreal Editor.",
            "Open project folder": "Show the project's top folder in Explorer / Finder.",
            "Status key…": "What each status and its short code mean.",
            "About": "Version of GM's Screen.",
        }
        menu_tips.update({text: PAGE_TIPS[key] for key, text in PAGES})
        for menu in (fm, cm, tm, vm, hm):
            for act in menu.actions():
                if not act.toolTip() or act.toolTip() == act.text().replace("&", ""):
                    if act.text() in menu_tips:
                        act.setToolTip(menu_tips[act.text()])
        self.recent_menu.setToolTip("Projects you opened before.")
        self._fill_recent()

    def _fill_recent(self):
        self.recent_menu.clear()
        for r in self.settings["recent_projects"]:
            self.recent_menu.addAction(r, lambda r=r: self.open_project(r)).setToolTip(f"Open {r}")

    def _page_key(self, row=None):
        it = self.sidebar.item(self.sidebar.currentRow() if row is None else row)
        return it.data(PageRole) if it else None

    def _page(self, row):
        key = self._page_key(row)
        if not self.project or not key:
            return
        self.stack.setCurrentWidget(self.pages[key])
        if key == "dashboard":
            self.dashboard.refresh(self.project)
        elif key == "activity":
            self.activity_page.refresh(self.project)

    def focus_search(self):
        page = self.pages.get(self._page_key())
        for w in ([page] + page.findChildren(QWidget)) if page is not None else []:
            if getattr(w, "search", None) is not None:
                w.search.setFocus()
                w.search.selectAll()
                return

    def goto_page(self, key):
        for row in range(self.sidebar.count()):
            if self.sidebar.item(row).data(PageRole) == key:
                self.sidebar.setCurrentRow(row)
                return True
        return False

    def _show_welcome(self):
        self.welcome.fill(self.settings["recent_projects"])
        self.stack.setCurrentWidget(self.welcome)
        self.sidebar.setEnabled(False)
        self.ue_button.setVisible(False)

    # ------------------------------------------------------------------ project
    def open_project_dialog(self):
        d = QFileDialog.getExistingDirectory(self, "Open project folder")
        if not d:
            return
        root = layout.find_root(d)
        if not root:
            if QMessageBox.question(self, APP_NAME, f"{d}\nis not a GM's Screen project yet.\n\nMake it one? "
                                    "GM's Screen adds Assets, Environments, Ref, Documents, Story and a .gmscreen "
                                    "folder. Nothing that is there now is changed.") != QMessageBox.Yes:
                return
            root = d
        self.open_project(root)

    def new_project(self):
        dlg = NewProjectDialog(self)
        if not dlg.exec():
            return
        root = dlg.root()
        if not root:
            return
        try:
            os.makedirs(root, exist_ok=True)
            from gms_core import project as gproject
            if not os.path.isfile(gproject.config_path(root)):
                gproject.create(root, dlg.name.text().strip() or os.path.basename(root))
        except OSError as e:
            QMessageBox.warning(self, APP_NAME, f"Cannot create the project: {e}")
            return
        self.open_project(root)

    def _filter_pages(self):
        return {"assets": self.assets, "envs": self.envs}

    def save_ui_state(self):
        """Window size, and for the open project: page, splitter positions, filters, list/grid view."""
        self.settings["window_geometry"] = bytes(self.saveGeometry().toHex()).decode()
        p = self.project
        if p:
            st = self.settings.project(p.root)
            st["page"] = self._page_key() or "dashboard"
            st["splitters"] = {k: w.sizes() for k, w in self.pages.items() if isinstance(w, QSplitter)}
            st["filters"] = {k: filter_state(w) for k, w in self._filter_pages().items()}
            st["list_view"] = {k: bool(w.table_mode) for k, w in self._filter_pages().items()}
            st["last_seen"] = now_iso()
        try:
            self.settings.save()
        except OSError:
            pass

    def _restore_ui_state(self, p):
        st = self.settings.project(p.root)
        for k, sizes in (st.get("splitters") or {}).items():
            w = self.pages.get(k)
            if isinstance(w, QSplitter) and sizes and sum(sizes) > 0:
                w.setSizes(sizes)
        for k, f in (st.get("filters") or {}).items():
            w = self._filter_pages().get(k)
            if w is not None:
                restore_filters(w, f)
        for k, on in (st.get("list_view") or {}).items():
            w = self._filter_pages().get(k)
            if w is not None and on:
                w.btn_list.setChecked(True)
        return st.get("page") or "dashboard"

    def closeEvent(self, ev):
        self.save_ui_state()
        super().closeEvent(ev)

    def open_project(self, root):
        if not os.path.isdir(root):
            QMessageBox.warning(self, APP_NAME, f"Folder not found:\n{root}")
            return
        print(f"[{time.strftime('%H:%M:%S')}] open project {root}", flush=True)
        try:
            p = Store(root, self.settings.project(root).get("user_id"))
        except OSError as e:
            QMessageBox.warning(self, APP_NAME, f"Cannot open project: {e}")
            return
        if self.project is not None:
            self.save_ui_state()               # remember the project we are leaving
        uid = p.ensure_current_user()
        p.read_on_demand = False              # everything is read on the scan thread
        self.settings.set_project(p.root, "user_id", uid)
        self.scanner.cancel()
        self.project = p
        self.thumbs.reset()
        self.settings.add_recent(p.root)
        self._fill_recent()
        self.setWindowTitle(f"{APP_NAME}  ·  {p.name}")
        self.sidebar.setEnabled(True)
        self.ue_button.setVisible(True)
        self._last_full = 0.0
        self._apply_ui()                      # empty pages until the first read arrives
        self.dashboard.last_seen = self.settings.project(p.root).get("last_seen", "")
        self.settings.set_project(p.root, "last_seen", now_iso())
        page = self._restore_ui_state(p)
        self.refresh()
        self.goto_page("dashboard")
        self.stack.setCurrentWidget(self.dashboard)
        self.dashboard.refresh(p)
        if page != "dashboard":
            self.goto_page(page)
        self.notices.clear()
        self.auto_link_uproject()
        QTimer.singleShot(1500, self.setup_check)

    def _fill_folders_menu(self):
        m = self.folders_menu
        m.clear()
        m.setToolTipsVisible(True)
        if not self.project:
            m.addAction("(open a project first)").setEnabled(False)
            return
        for _role, what, path in layout.load(self.project.root).project_folders(self.project.root):
            a = m.addAction(os.path.basename(path), lambda path=path: self._open_project_folder(path))
            a.setToolTip(f"{what}\n{path}")

    def _open_project_folder(self, path):
        try:
            os.makedirs(path, exist_ok=True)
        except OSError as e:
            QMessageBox.warning(self, APP_NAME, f"Cannot create {path}:\n{e}")
            return
        open_path(path)

    def refresh_light(self):
        p = self.project
        if not p:
            return
        me = p.users.get(p.user_id, {}).get("name", p.user_id)
        what = f"{len(p.assets)} assets, {len(p.envs)} environments" + ("" if p.loaded else "  (reading…)")
        self.status_label.setText(f"{p.root}   ·   {me}   ·   {what}")
        key = self._page_key()
        if key == "dashboard":
            self.dashboard.refresh(p)
        elif key == "activity":
            self.activity_page.refresh(p)

    def _apply_ui(self):
        """Fill the pages from memory (no disk access)."""
        p = self.project
        if not p:
            return
        self.thumbs.forget()
        self.assets.set_project(p, p.assets.values())
        self.envs.set_project(p, p.envs.values())
        self.dev.set_project(p)
        self.asset_detail.show_entity(p, self.assets.current())
        self.env_detail.show_entity(p, self.envs.current())
        self.refresh_light()

    # ------------------------------------------------------------------ other apps
    def _alive(self):
        """Tell Unreal / Blender that GM's Screen runs (and how to start it), and pick up their "Show in GM's
        Screen" requests."""
        try:
            apps.mark_gmscreen_alive(app_command())
            path = apps.take_show_request()
        except OSError:
            path = ""
        if path:
            self.show_path(path)

    def show_path(self, path):
        """Select the asset or environment holding path, opening its project first if needed."""
        from gms_core import model
        root = layout.find_root(path)
        if not root:
            self.warn(f"{path} is not inside a GM's Screen project.")
            return
        if not self.project or os.path.normcase(self.project.root) != os.path.normcase(os.path.normpath(root)):
            self.open_project(root)
        ed = model.find_entity_dir(path, root)
        self.showNormal()
        self.raise_()
        self.activateWindow()
        if ed and self.project:
            key = os.path.relpath(ed, self.project.root).replace("\\", "/")
            QTimer.singleShot(800, lambda: self.goto_entity(key))

    # ------------------------------------------------------------------ reading
    def _poll(self):
        """Pick up changes from Blender, Painter, a teammate on the shared drive or a version-control update.
        The check runs on the scan thread; _polled gets the result."""
        self._alive()
        p = self.project
        if not p or not p.loaded:
            return
        if time.monotonic() - self._last_full > max(FULL_SCAN_MIN_S, 20 * self._scan_seconds):
            self.scanner.scan(p)
            return
        self.scanner.poll(p)

    def _polled(self, project, sig, seconds):
        if project is not self.project:
            return
        want = POLL_MS[0] if seconds < 0.3 else POLL_MS[1] if seconds < 1.5 else POLL_MS[2] if seconds < 6 \
            else POLL_MS[3]                  # slow drive (network / cloud): check less often
        if want != self._poll_ms:
            self._poll_ms = want
            self.timer.start(want)
        if project.loaded and sig != project.sig:
            self.scanner.scan(project)

    def _scan_progress(self, project, done, total):
        if project is self.project and total:
            self.statusBar().showMessage(f"Reading project… {done} of {total} items")

    def _scan_partial(self, project, snap):
        if project is self.project and not project.loaded and project.apply_snapshot(snap):
            self._apply_ui()

    def _scan_finished(self, project, snap):
        if project is not self.project:
            return
        self.statusBar().clearMessage()
        print(f"[{time.strftime('%H:%M:%S')}] read {len(snap.assets) + len(snap.envs)} assets/environments: "
              f"{snap.folders} folders in {snap.seconds:.1f} s", flush=True)
        self._last_full = time.monotonic()
        self._scan_seconds = snap.seconds
        if project.loaded and snap.gen == project._gen and snap.fingerprint == project.fingerprint:
            project.sig = snap.sig            # nothing changed: keep what the views show
            self.queue_task_thumbs()
            self.update_drive()               # the views don't show every file it copies
            return
        if not project.apply_snapshot(snap):
            self.scanner.scan(project)        # written to while it was read: read again
            return
        self._apply_ui()
        self.queue_task_thumbs()
        self.update_drive()

    def _scan_failed(self, project, message):
        print(f"[{time.strftime('%H:%M:%S')}] project read failed: {message}", flush=True)
        if project is self.project:
            self.statusBar().showMessage("Could not read the project folder (see the log). Retrying…", 8000)
            if not project.loaded:
                QTimer.singleShot(10000, lambda: project is self.project and self.scanner.scan(project))

    # ------------------------------------------------------------------ navigation
    def goto_entity(self, key):
        if key and key.startswith("issue:"):
            return self.goto_issue(key[6:])
        e = self.project.entity(key) if self.project else None
        if not e:
            return
        browser = self.assets if e.type == "asset" else self.envs
        self.goto_page("assets" if e.type == "asset" else "envs")
        if not browser.select_key(key):
            browser.search.clear()
            browser.select_key(key)

    def goto_issue(self, key):
        self.goto_page("dev")
        self.dev.edit_issue(key)

    def my_tasks(self):
        if self.project:
            self.goto_page("assets")
            self.assets.filter_assignee(self.project.user_id)
