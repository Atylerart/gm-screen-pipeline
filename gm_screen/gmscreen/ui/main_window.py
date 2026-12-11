import os
import time

from PySide6.QtCore import QTimer, Qt
from PySide6.QtGui import QKeySequence
from PySide6.QtWidgets import (QFileDialog, QHBoxLayout, QInputDialog, QLabel, QListWidget, QListWidgetItem,
                               QMainWindow, QMessageBox, QSplitter, QStackedWidget, QToolButton, QVBoxLayout,
                               QWidget)

from ..core import jobs, launch, pipeline_core as pc, ue
from ..core import roundtrip as rt
from ..core.constants import APP_NAME, APP_VERSION
from ..core.project import Project
from ..core.util import open_path
from .browser import Browser
from .dashboard import ActivityPage, Dashboard
from .widgets import filter_state, restore_filters
from .detail import DetailPanel
from .devtracker import DevTracker
from .dialogs import (CastDialog, NewAssetDialog, NewEnvDialog, NewProjectDialog, NewShotDialog, NewVfxAssetDialog,
                      ProjectModeDialog)
from .scanner import Scanner
from .settings_dialog import SettingsDialog
from .shots import ShotDetail, ShotsPage
from .notices import JobTray, NoticeBar
from .widgets import ThumbCache, button, label

POLL_MS = (3000, 10000, 30000, 60000)   # change checks: more often on fast drives
FULL_SCAN_MIN_S = 180                   # full re-read (new renders, work files) at most this often

GAME_PAGES = [("dashboard", "Dashboard"), ("assets", "Assets"), ("envs", "Environments"), ("dev", "Dev Tracker"),
              ("activity", "Activity")]
VFX_PAGES = [("dashboard", "Dashboard"), ("shots", "Shots"), ("vfx_assets", "Assets"), ("activity", "Activity")]
PageRole = Qt.UserRole + 1


class Welcome(QWidget):
    def __init__(self, win):
        super().__init__()
        lay = QVBoxLayout(self)
        lay.addStretch(1)
        t = label(APP_NAME, "Title")
        t.setAlignment(Qt.AlignCenter)
        t.setStyleSheet("font-size:28pt; font-weight:700; color:#f59e0b;")
        lay.addWidget(t)
        s = label("Asset, shot, task and dev tracking for games and VFX", "Muted")
        s.setAlignment(Qt.AlignCenter)
        lay.addWidget(s)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(button("Open Project…", win.open_project_dialog, primary=True))
        row.addWidget(button("New Project…", win.new_project))
        row.addStretch(1)
        lay.addLayout(row)
        self.recent_title = label("Recent projects (click to open)", "H2")
        self.recent_title.setAlignment(Qt.AlignCenter)
        self.recent = QListWidget()
        self.recent.setMaximumWidth(640)
        self.recent.setToolTip("Click a project to open it")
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
        from ..core.util import read_json
        self.recent.clear()
        for r in recent:
            if not os.path.isdir(r):
                continue
            cfg = read_json(os.path.join(r, ".gmscreen", "project.json"), {}) or {}
            kind = "VFX" if cfg.get("mode") == pc.MODE_VFX else "Game"
            it = QListWidgetItem(f"{cfg.get('name') or os.path.basename(r)}   ·   {kind}\n{r}")
            it.setData(Qt.UserRole, r)
            it.setToolTip(r)
            self.recent.addItem(it)
        has = self.recent.count() > 0
        self.recent.setVisible(has)
        self.recent_title.setVisible(has)
        self.recent.setFixedHeight(min(6, max(1, self.recent.count())) * 44 + 6)


class MainWindow(QMainWindow):
    def __init__(self, settings):
        super().__init__()
        self.settings = settings
        self.project = None
        self.thumbs = ThumbCache()
        self.thumbs.media.info_ready.connect(self._info_ready)
        self.scanner = Scanner(self)
        self.scanner.finished.connect(self._scan_finished)
        self.scanner.partial.connect(self._scan_partial)
        self.scanner.progress.connect(self._scan_progress)
        self.scanner.polled.connect(self._polled)
        self.scanner.failed.connect(self._scan_failed)
        self._poll_ms = POLL_MS[0]
        self._last_full = 0.0
        self._scan_seconds = 0.0
        self._scan_started = 0.0
        self._info_timer = QTimer(self)
        self._info_timer.setSingleShot(True)
        self._info_timer.timeout.connect(self._refresh_shots_info)
        self.setWindowTitle(APP_NAME)
        self.resize(1600, 950)
        from . import tips
        tips.install()
        geo = settings["window_geometry"]
        if geo:
            from PySide6.QtCore import QByteArray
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
        h.addWidget(self.sidebar)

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
        # game
        self.assets = Browser("asset", self.thumbs)
        self.asset_detail = DetailPanel(self, self.thumbs)
        self.envs = Browser("env", self.thumbs)
        self.env_detail = DetailPanel(self, self.thumbs)
        self.dev = DevTracker()
        self.dev.changed.connect(self.refresh_light)
        # vfx
        self.shots = ShotsPage(self.thumbs)
        self.shot_detail = ShotDetail(self, self.thumbs)
        self.vfx_assets = Browser("vfx", self.thumbs)
        self.vfx_asset_detail = DetailPanel(self, self.thumbs)
        self.activity_page = ActivityPage()
        self.activity_page.goto_entity.connect(self.goto_entity)
        for b, d in ((self.assets, self.asset_detail), (self.envs, self.env_detail),
                     (self.vfx_assets, self.vfx_asset_detail)):
            b.selection_changed.connect(lambda e, d=d: d.show_entity(self.project, e))
            b.open_requested.connect(self._open_requested)
            b.bulk_status.connect(self.set_status)
            b.delete_requested.connect(self.delete_entities)
            b.bulk_assign.connect(self.set_assignee)
        self.assets.new_requested.connect(self.new_asset)
        self.envs.new_requested.connect(self.new_env)
        self.vfx_assets.new_requested.connect(self.new_vfx_asset)
        self.shots.selection_changed.connect(lambda o: self.shot_detail.show_obj(self.project, o))
        self.shots.open_requested.connect(self._open_requested)
        self.shots.new_requested.connect(self.new_shot)
        self.shots.bulk_status.connect(self.set_status)
        self.shots.bulk_assign.connect(self.set_assignee)

        self.pages = {
            "dashboard": self.dashboard,
            "assets": self._split(self.assets, self.asset_detail),
            "envs": self._split(self.envs, self.env_detail),
            "dev": self.dev,
            "shots": self._split(self.shots, self.shot_detail, (980, 620)),
            "vfx_assets": self._split(self.vfx_assets, self.vfx_asset_detail),
            "activity": self.activity_page,
        }
        self.stack.addWidget(self.welcome)
        for w in self.pages.values():
            self.stack.addWidget(w)
        self._fill_sidebar(pc.MODE_GAME)

        self._menus()
        self.status_label = QLabel()
        self.jobs = JobTray(self.notices)
        self.statusBar().addWidget(self.jobs)
        self.statusBar().addPermanentWidget(self.status_label)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._poll)
        self.timer.start(self._poll_ms)
        from .publishing import PublishService
        self.publishing = PublishService(settings, self)
        self.publishing.changed.connect(lambda: self.project and self.scanner.scan(self.project))
        self.publishing.results.connect(self._publish_results)
        from .teamsync import TeamSync
        self.team = TeamSync(self)
        self.team.incoming_changed.connect(self._incoming)
        self.team.tracker_failed.connect(lambda msg: self.notices.show_notice(
            f"Your status and note changes could not be shared through Plastic: {msg}", "warn",
            [("Update workspace", self.update_workspace,
              "Get your teammates' latest check-ins first, then GM's Screen tries again by itself.")],
            key="tracker"))
        self.incoming_btn = QToolButton()
        self.incoming_btn.setAutoRaise(True)
        self.incoming_btn.hide()
        self.incoming_btn.clicked.connect(self.update_workspace)
        self.statusBar().addWidget(self.incoming_btn)

        last = settings["last_project"]
        if last and os.path.isdir(last) and os.path.isfile(os.path.join(last, ".gmscreen", "project.json")):
            self.open_project(last)
        else:
            self._show_welcome()

    # ------------------------------------------------------------------ layout
    @staticmethod
    def _split(a, b, sizes=(860, 640)):
        s = QSplitter()
        s.addWidget(a)
        s.addWidget(b)
        s.setStretchFactor(0, 3)
        s.setStretchFactor(1, 2)
        s.setSizes(list(sizes))
        return s

    def _fill_sidebar(self, mode):
        self.sidebar.blockSignals(True)
        self.sidebar.clear()
        brand = QListWidgetItem("GM's Screen" + ("  ·  VFX" if mode == pc.MODE_VFX else ""))
        brand.setFlags(Qt.NoItemFlags)
        brand.setForeground(Qt.GlobalColor.yellow)
        self.sidebar.addItem(brand)
        for key, text in (VFX_PAGES if mode == pc.MODE_VFX else GAME_PAGES):
            it = QListWidgetItem(text)
            it.setData(PageRole, key)
            self.sidebar.addItem(it)
        self.sidebar.blockSignals(False)

    def _menus(self):
        mb = self.menuBar()
        fm = mb.addMenu("&File")
        fm.addAction("New Project…", self.new_project)
        fm.addAction("Open Project…", self.open_project_dialog, QKeySequence.Open)
        self.recent_menu = fm.addMenu("Recent Projects")
        fm.addSeparator()
        fm.addAction("Settings…", self.open_settings, QKeySequence("Ctrl+,"))
        fm.addSeparator()
        fm.addAction("Quit", self.close, QKeySequence.Quit)
        cm = mb.addMenu("&Create")
        self.act_new_shot = cm.addAction("New Shot / Effect…", lambda: self.new_shot(None))
        self.act_new_vfx_asset = cm.addAction("New Asset…", self.new_vfx_asset)
        self.act_new_asset = cm.addAction("New Asset…", self.new_asset)
        self.act_new_env = cm.addAction("New Environment…", self.new_env)
        self.act_new_issue = cm.addAction("New Issue…", lambda: (self.goto_page("dev"), self.dev.new_issue()))
        tm = mb.addMenu("&Tools")
        tm.addAction("Search this page", self.focus_search, QKeySequence.Find)
        tm.addAction("Refresh", self.refresh, QKeySequence.Refresh)
        tm.addAction("My tasks", self.my_tasks, QKeySequence("Ctrl+M"))
        tm.addAction("Open project folder", lambda: self.project and open_path(self.project.root))
        self.folders_menu = tm.addMenu("Open folder")
        self.folders_menu.setToolTip("Open one of the project-wide folders (Ref, Documents, Story) in your file browser")
        self.folders_menu.aboutToShow.connect(self._fill_folders_menu)
        tm.setToolTipsVisible(True)
        self.act_open_ue = tm.addAction("Open Unreal project", self.open_ue)
        vm = mb.addMenu("&Go")
        for n in range(1, 6):
            vm.addAction(f"Page {n}", lambda n=n: self.sidebar.setCurrentRow(n), QKeySequence(f"Ctrl+{n}"))
        hm = mb.addMenu("&Help")
        a = hm.addAction("Setup check…", lambda: self.setup_check(show=True))
        a.setToolTip("Is everything this project needs installed and set on this PC? Each problem has a Fix button.")
        hm.addAction("Status key…", self._status_key)
        a = hm.addAction("Folder layout…", lambda: self.open_settings(focus="layout"))
        a.setToolTip("Every folder and file name of this project (Game projects)")
        hm.setToolTipsVisible(True)
        hm.addSeparator()
        hm.addAction("About", lambda: QMessageBox.about(
            self, APP_NAME, f"{APP_NAME} {APP_VERSION}\npipeline_core v{pc.CORE_VERSION}"))
        self._fill_recent()
        self._mode_actions(pc.MODE_GAME)

    def _mode_actions(self, mode):
        vfx = mode == pc.MODE_VFX
        keys = {self.act_new_shot: (vfx, "Ctrl+N"), self.act_new_vfx_asset: (vfx, "Ctrl+Shift+N"),
                self.act_new_asset: (not vfx, "Ctrl+N"), self.act_new_env: (not vfx, "Ctrl+Shift+N"),
                self.act_new_issue: (not vfx, "Ctrl+I"), self.act_open_ue: (not vfx, "")}
        for act, (on, key) in keys.items():
            act.setVisible(on)
            act.setShortcut(QKeySequence(key) if on and key else QKeySequence())

    def _fill_recent(self):
        self.recent_menu.clear()
        for r in self.settings["recent_projects"]:
            self.recent_menu.addAction(r, lambda r=r: self.open_project(r))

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

    # ------------------------------------------------------------------ project
    def open_project_dialog(self):
        d = QFileDialog.getExistingDirectory(self, "Open project folder")
        if d:
            root = pc.find_project_root(d) or d
            if not os.path.isfile(os.path.join(root, ".gmscreen", "project.json")) and \
                    os.path.isfile(os.path.join(d, ".gmscreen", "project.json")):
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
            if not pc.find_project_root(root):
                pc.create_blender_project(root, dlg.name.text().strip() or os.path.basename(root))
            if dlg.mode() == pc.MODE_GAME:
                pc.ensure_project_folders(root)
        except OSError as e:
            QMessageBox.warning(self, APP_NAME, f"Cannot create the project: {e}")
            return
        self.open_project(root, mode=dlg.mode())

    # ------------------------------------------------------------------ remembered layout
    def _filter_pages(self):
        return {"assets": self.assets, "envs": self.envs, "vfx_assets": self.vfx_assets, "shots": self.shots}

    def save_ui_state(self):
        """Window size, and for the open project: page, splitter positions, filters, list/grid view."""
        self.settings["window_geometry"] = bytes(self.saveGeometry().toHex()).decode()
        p = self.project
        if p:
            st = self.settings.project(p.root)
            st["page"] = self._page_key() or "dashboard"
            st["splitters"] = {k: w.sizes() for k, w in self.pages.items() if isinstance(w, QSplitter)}
            st["filters"] = {k: filter_state(w) for k, w in self._filter_pages().items()}
            st["list_view"] = {k: bool(getattr(w, "table_mode", False)) for k, w in self._filter_pages().items()
                               if hasattr(w, "btn_list")}
            st["last_seen"] = pc.now_iso()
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
            if w is not None and on and hasattr(w, "btn_list"):
                w.btn_list.setChecked(True)
        return st.get("page") or "dashboard"

    def closeEvent(self, ev):
        self.save_ui_state()
        super().closeEvent(ev)

    def open_project(self, root, mode=None):
        if not os.path.isdir(root):
            QMessageBox.warning(self, APP_NAME, f"Folder not found:\n{root}")
            return
        print(f"[{time.strftime('%H:%M:%S')}] open project {root}", flush=True)
        if not os.path.isfile(os.path.join(root, ".gmscreen", "project.json")) and mode is None:
            dlg = ProjectModeDialog(root, self)
            if not dlg.exec():
                return
            mode = dlg.mode()
        try:
            p = Project(root, self.settings.project(root).get("user_id"), mode=mode)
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
        self.thumbs.media.set_project(p.root)
        self.settings.add_recent(p.root)
        self._fill_recent()
        self.setWindowTitle(f"{APP_NAME}  ·  {p.name}" + ("  ·  VFX" if p.vfx else ""))
        self._fill_sidebar(p.mode)
        self._mode_actions(p.mode)
        self.publishing.set_project(p)
        self.team.set_project(p)
        self.sidebar.setEnabled(True)
        self._last_full = 0.0
        self._apply_ui()                      # empty pages until the first read arrives
        self.dashboard.last_seen = self.settings.project(p.root).get("last_seen", "")
        self.settings.set_project(p.root, "last_seen", pc.now_iso())
        page = self._restore_ui_state(p)
        self.refresh()
        self.goto_page("dashboard")
        self.stack.setCurrentWidget(self.dashboard)
        self.dashboard.refresh(p)
        if page != "dashboard":
            self.goto_page(page)
        self.notices.clear()
        if not p.vfx:
            self._check_upgrade(p)
        QTimer.singleShot(1500, self.setup_check)

    def _fill_folders_menu(self):
        m = self.folders_menu
        m.clear()
        m.setToolTipsVisible(True)
        p = self.project
        if not p or p.vfx:
            a = m.addAction("(Game projects only)")
            a.setEnabled(False)
            return
        for _role, what, path in pc.project_folders(p.root):
            a = m.addAction(os.path.basename(path), lambda path=path: self._open_project_folder(path))
            a.setToolTip(f"{what}\n{path}")

    def _open_project_folder(self, path):
        try:
            os.makedirs(path, exist_ok=True)
        except OSError as e:
            QMessageBox.warning(self, APP_NAME, f"Cannot create {path}:\n{e}")
            return
        open_path(path)

    # ------------------------------------------------------------------ upgrade (projects from GM's Screen 1.5-)
    def _check_upgrade(self, p):
        from ..core import upgrade

        def found(res):
            if p is not self.project or not res or not res.get("moves"):
                return
            self.notices.show_notice(
                "This project was made by an older GM's Screen. Upgrade its folders to the new layout "
                "(clearer names, one work file per task)?", "warn",
                [("Review upgrade…", lambda: self._review_upgrade(p, res["moves"]),
                  "See every change before anything is moved")], key="upgrade")

        def look(_log, _c):
            if upgrade.detect(p.root):
                return {"moves": upgrade.plan(p.root)["moves"]}
            pc.ensure_project_folders(p.root)       # Ref / Documents / Story for projects made before they existed
            return {}
        self.jobs.run("Checking the project's folder layout", look, on_done=found, quiet=True)

    def _review_upgrade(self, p, moves):
        from ..core import upgrade
        from .upgrade_dialog import UpgradeDialog
        if not UpgradeDialog(p.root, moves, bool(self.settings["blender_exe"]), self).exec():
            return
        remap = None
        if self.settings["blender_exe"]:
            def remap(job, log=None):
                return jobs.remap_blend_paths(self.settings, job, log or (lambda *_: None))

        def work(log, cancelled):
            r = upgrade.apply(p.root, moves, log, cancelled,
                              remap_blend=(lambda job: remap(job, log)) if remap else None)
            if r["errors"]:
                return {"ok": False, "error": r["errors"][0] + (f" (+{len(r['errors']) - 1} more)"
                                                                 if len(r["errors"]) > 1 else "")}
            rm = r.get("remap")
            if rm is not None and not rm.get("ok"):
                return {"ok": False, "error": "Folders moved, but some Blender links could not be fixed: " +
                        (rm.get("error") or "see the log")}
            return {"ok": True}

        def done(res):
            if p is self.project:
                self.scanner.scan(p)
            if res.get("ok"):
                self.notices.show_notice("Project upgraded. Check in the changes in Plastic so the team gets the "
                                         "new layout in one go.", "ok", timeout_s=0)
        self.jobs.run("Upgrade project folders", work, on_done=done, quiet=True)

    def refresh_light(self):
        p = self.project
        if not p:
            return
        me = p.users.get(p.user_id, {}).get("name", p.user_id)
        if p.vfx:
            what = f"{len(p.shots)} shots, {len(p.effects)} effects, {len(p.assets)} assets"
        else:
            what = f"{len(p.assets)} assets, {len(p.envs)} environments"
        if not p.loaded:
            what += "  (reading…)"
        self.status_label.setText(f"{p.root}   ·   {me}   ·   {what}")
        key = self._page_key()
        if key == "dashboard":
            self.dashboard.refresh(p)
        elif key == "activity":
            self.activity_page.refresh(p)

    def _alive(self):
        """Tell Unreal / Blender that GM's Screen is running (and how to start it), and pick up their
        "Show in GM's Screen" requests."""
        from ..core import publisher
        try:
            rt.write_json(os.path.join(rt.app_data_dir(), rt.APP_ALIVE),
                          {"time": time.time(), "command": publisher.app_command()})
            path = rt.take_show_request()
        except OSError:
            path = ""
        if path:
            self.show_path(path)

    def show_path(self, path):
        """Select whatever holds path (asset, environment, effect), opening its project first if needed."""
        from ..core import publish as pub
        root = pc.find_project_root(path) or ""
        probe = os.path.dirname(path) if os.path.splitext(path)[1] else path
        while probe and not os.path.isdir(os.path.join(probe, ".gmscreen")):
            nxt = os.path.dirname(probe)
            if nxt == probe:
                probe = ""
                break
            probe = nxt
        root = probe or root
        if not root:
            self.warn(f"{path} is not inside a GM's Screen project.")
            return
        if not self.project or os.path.normcase(self.project.root) != os.path.normcase(os.path.normpath(root)):
            self.open_project(root)
        ed = pub.find_entity_dir(path, root)
        self.showNormal()
        self.raise_()
        self.activateWindow()
        if ed and self.project:
            key = os.path.relpath(ed, self.project.root).replace("\\", "/")
            QTimer.singleShot(800, lambda: self.goto_entity(key))

    def _poll(self):
        """Pick up changes from Blender, Painter, a teammate on the shared drive or a version-control update.
        The check runs on the scan thread; _polled gets the result."""
        self._alive()
        p = self.project
        if not p or not p.loaded:
            return
        if time.monotonic() - self._last_full > max(FULL_SCAN_MIN_S, 20 * self._scan_seconds):
            self.scanner.scan(p)              # also new renders and files the quick check does not see
            return
        self.scanner.poll(p)

    def _polled(self, project, sig, seconds):
        if project is not self.project:
            return
        # slow drive (network / cloud): check less often
        want = POLL_MS[0] if seconds < 0.3 else POLL_MS[1] if seconds < 1.5 else POLL_MS[2] if seconds < 6 else POLL_MS[3]
        if want != self._poll_ms:
            self._poll_ms = want
            self.timer.start(want)
        if project.loaded and sig != project.sig:
            self.scanner.scan(project)

    # ------------------------------------------------------------------ reading (results of the scan thread)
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
        print(f"[{time.strftime('%H:%M:%S')}] read {len(snap.shots)} shots, {len(snap.assets) + len(snap.envs)} "
              f"assets/environments: {snap.folders} folders in {snap.seconds:.1f} s", flush=True)
        self._last_full = time.monotonic()
        self._scan_seconds = snap.seconds
        if project.loaded and snap.gen == project._gen and snap.fingerprint == project.fingerprint:
            project.sig = snap.sig            # nothing changed: keep what the views show
            return
        if not project.apply_snapshot(snap):
            self.scanner.scan(project)        # written to while it was read: read again
            return
        self._apply_ui()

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
        p = self.project
        e = p.entity(key) if p else None
        if not e:
            return
        if e.type in ("shot", "effect"):
            self.goto_page("shots")
            if not self.shots.select_key(key):
                for w in (self.shots.search, ):
                    w.clear()
                self.shots.select_key(key)
        elif e.type == "asset":
            if e.vfx or p.vfx:
                self.goto_page("vfx_assets")
                self.vfx_assets.select_key(key)
            else:
                self.goto_page("assets")
                self.assets.select_key(key)
        else:
            self.goto_page("envs")
            self.envs.select_key(key)

    def goto_issue(self, key):
        self.goto_page("dev")
        self.dev.edit_issue(key)

    def my_tasks(self):
        if not self.project:
            return
        if self.project.vfx:
            self.goto_page("shots")
            self.shots.filter_assignee(self.project.user_id)
        else:
            self.goto_page("assets")
            self.assets.filter_assignee(self.project.user_id)

    def _open_requested(self, what):
        if isinstance(what, tuple):
            open_path(what[1].dir)
            return
        e = what
        first = next((k for k, t in e.tasks() if t.get("status") not in ("approved", "delivered", "omitted")), None) \
            or (e.tasks()[0][0] if e.tasks() else None)
        if e.type == "effect":
            self.open_shot_task(e, first or "TRACKING")
        elif first:
            self.open_task(e, first)
        else:
            open_path(e.dir)

    # ------------------------------------------------------------------ actions (used by panels)
    def _after_change(self, entity_key=None):
        """After a write: show it now (the project updated itself in memory), then read the files again in the
        background (a job may have added work files)."""
        self._apply_ui()
        if self.project:
            self.scanner.scan(self.project)
        if entity_key:
            if self.project and self.project.vfx:
                if not self.shots.select_key(entity_key, scroll=False):
                    self.vfx_assets.select_key(entity_key)
            else:
                for b in (self.assets, self.envs):
                    b.select_key(entity_key)

    def _write_error(self, ex):
        QMessageBox.warning(self, APP_NAME, f"Could not write: {ex}\n(Read-only, offline drive, or checked in? "
                            "Check the folder and try again.)")

    def set_status(self, ents, task, status):
        try:
            for e in ents:
                if task:
                    tasks = [task]
                else:   # every task of the effect (omitted ones stay omitted)
                    tasks = [k for k, t in e.tasks() if status == "omitted" or t.get("status") != "omitted"]
                for t in tasks:
                    if e.task(t) is not None or e.type == "asset":
                        self.project.set_task_status(e.key, t, status)
        except OSError as ex:
            self._write_error(ex)
        self._after_change(ents[0].key if len(ents) == 1 else None)

    def set_assignee(self, ents, task, uid):
        try:
            for e in ents:
                for t in ([task] if task else [k for k, _t in e.tasks()]):
                    self.project.set_task_assignee(e.key, t, uid)
        except OSError as ex:
            self._write_error(ex)
        self._after_change(ents[0].key if len(ents) == 1 else None)

    def mark_delivered(self, effects):
        names = ", ".join(e.key for e in effects[:4]) + ("…" if len(effects) > 4 else "")
        if QMessageBox.question(self, "Mark delivered", f"Set every task of {names} to Delivered?\n"
                                "(Omitted tasks stay omitted.)") == QMessageBox.Yes:
            self.set_status(effects, "", "delivered")

    def set_fields(self, e, **fields):
        try:
            self.project.set_fields(e.key, **fields)
        except OSError as ex:
            self._write_error(ex)
        self._after_change(e.key)

    def refresh(self):
        """Read the project again (in the background)."""
        if self.project:
            self.statusBar().showMessage("Reading project…")
            self.scanner.scan(self.project)

    def _apply_ui(self):
        """Fill the pages from memory (no disk access)."""
        p = self.project
        if not p:
            return
        self.thumbs.forget()
        if p.vfx:
            for s in p.shots.values():
                s.info = self.thumbs.media.shot_info(s)
            self.shots.set_project(p)
            self.vfx_assets.set_project(p, p.assets.values())
            self.shot_detail.show_obj(p, self.shots.current())
            self.vfx_asset_detail.show_entity(p, self.vfx_assets.current())
        else:
            self.assets.set_project(p, p.assets.values())
            self.envs.set_project(p, p.envs.values())
            self.dev.set_project(p)
            self.asset_detail.show_entity(p, self.assets.current())
            self.env_detail.show_entity(p, self.envs.current())
        self.refresh_light()

    def _info_ready(self, _shot_dir):
        self._info_timer.start(400)      # several shots finish together: refresh once

    def _refresh_shots_info(self):
        p = self.project
        if not p or not p.vfx:
            return
        for s in p.shots.values():
            s.info = self.thumbs.media.shot_info(s)
        self.shots.set_project(p)
        cur = self.shots.current()
        if cur is not None and self.shot_detail.obj is not None and cur.key == self.shot_detail.obj.key:
            self.shot_detail.show_obj(p, cur)

    def _checkout(self, path):
        """Game projects in a Plastic workspace: opening a work file checks it out (takes the lock). Someone
        else's lock -> offer a read-only look."""
        from ..core import plastic
        game = self.project is not None and not self.project.vfx
        if game and plastic.enabled(path):
            ok, owner, msg = plastic.checkout(path)
            if ok:
                return True
            if owner:
                return QMessageBox.question(
                    self, "Locked", f"{owner} is working on {os.path.basename(path)}.\n\nOpen it read-only? "
                    "Your changes could not be checked in.") == QMessageBox.Yes
            return QMessageBox.question(self, "Plastic SCM", f"Checkout failed:\n{msg}\n\nOpen anyway?") == \
                QMessageBox.Yes
        if not self.settings["plastic_checkout_on_open"]:
            return True
        ok, msg = launch.plastic_checkout(path)
        if ok:
            return True
        return QMessageBox.question(self, "Plastic SCM", f"Checkout failed:\n{msg}\n\nOpen anyway?") == QMessageBox.Yes

    def update_unreal_from_publish(self, e, task):
        """Task menu: reimport the shared Unreal assets from the publish (after "waiting on <name>")."""
        from ..core import publisher
        root, d, settings = self.project.root, e.dir, self.settings

        def fn(log, _cancelled):
            publisher._sinks.append(log)
            try:
                msg = publisher.update_unreal_now(root, d, task, settings)
            finally:
                publisher._sinks.remove(log)
            log(msg)
            return msg
        self.jobs.run(f"Updating Unreal: {e.name}", fn, on_done=lambda _r: self._after_change(e.key))

    def publish_now(self, e, task):
        """"Try again" on a failed-publish notice: publish what is checked in now (same as a check-in would).
        Publishing is otherwise automatic, so there is no publish button anywhere."""
        from ..core import plastic, publisher
        if plastic.enabled(e.dir) and plastic.has_pending(e.task_dir(task)):
            QMessageBox.information(self, "Publish", f"{e.name} {task} has changes that are not checked in.\n\n"
                                    "Check them in: that publishes them. (Publishing them from here would share "
                                    "work the team has not got in Plastic.)")
            return

        root, settings = self.project.root, self.settings

        def fn(log, _cancelled):
            publisher._sinks.append(log)
            try:
                res = publisher.publish_task(root, e.dir, task, settings, comment="Published from GM's Screen")
            finally:
                publisher._sinks.remove(log)
            msg = res.get("message") or ("Published." if res.get("ok") else "Not published (see the task).")
            log(msg)
            return res
        self.jobs.run(f"Publishing {e.name} {task}", fn, on_done=lambda _r: self._after_change(e.key))

    # ------------------------------------------------------------------ Plastic
    def _incoming(self, n):
        if not n:
            self.incoming_btn.hide()
            self.notices.remove_key("incoming")
            return
        self.incoming_btn.setText(f"⬇ {n} new from the team")
        self.incoming_btn.setToolTip(f"Teammates checked in {n} change{'s' if n != 1 else ''} you don't have yet.\n"
                                     "Click to update your workspace (same as Update Workspace in Plastic).\n"
                                     "Your own unsaved or unchecked-in work is kept.")
        self.incoming_btn.show()
        self.notices.show_notice(f"Teammates checked in {n} new change{'s' if n != 1 else ''}.", "info",
                                 [("Update workspace", self.update_workspace,
                                   "Download them now. Your own work in progress is kept.")],
                                 key="incoming")

    def update_workspace(self):
        """Get teammates' check-ins (cm update), in the background."""
        from ..core import plastic
        if not self.project:
            return
        root = self.project.root

        def fn(log, _cancelled):
            log("Updating the Plastic workspace…")
            out = plastic.update_workspace(root)
            log(out or "Up to date.")
            return out
        self.notices.remove_key("incoming")
        self.jobs.run("Updating workspace", fn, success_text="Workspace updated: you have the team's latest work.",
                      on_done=lambda _r: (self._incoming(0), self.team.tick(), self.refresh()))

    def _publish_results(self, results):
        names = {"ok": "ok", "warning": "warn", "failed": "error", "waiting": "warn"}
        for r in results[-5:]:
            who = f"{r.get('entity', '?')} {pc.TASK_LABELS.get(r.get('task'), r.get('task', ''))}"
            kind = r.get("kind")
            if kind == "ok":
                text = f"{who}: {r.get('message') or 'published'}. Unreal and the asset library use it now."
            elif kind == "failed":
                text = f"{who} was not published: {r.get('message')}. The previous publish stays in use."
            else:
                text = f"{who}: {r.get('message')}"
            actions = []
            if kind == "failed":
                actions = [("Try again", lambda d=r.get("dir"), t=r.get("task"): self._retry_publish(d, t),
                            "Publish the checked-in version of this task again (after fixing the problem)")]
            self.notices.show_notice(text, names.get(kind, "info"), actions,
                                     key=f"pub:{r.get('dir')}:{r.get('task')}")

    def _retry_publish(self, d, task):
        p = self.project
        e = next((x for x in list(p.assets.values()) + list(p.envs.values())
                  if os.path.normcase(x.dir) == os.path.normcase(d or "")), None) if p else None
        if e is None:
            QMessageBox.information(self, "Publish", "That item is not in the open project any more.")
            return
        self.publish_now(e, task)

    def delete_entities(self, ents):
        """Delete assets / environments from the project, after a clear confirmation."""
        from ..core import plastic
        ents = [e for e in ents if e.type in ("asset", "environment")]
        if not ents or not self.project:
            return
        names = "\n".join(f"  • {e.name} ({e.key})" for e in ents[:12]) + ("\n  …" if len(ents) > 12 else "")
        in_plastic = plastic.enabled(ents[0].dir)
        lines = [f"Delete {'these' if len(ents) > 1 else 'this'} from the project?\n\n{names}\n"]
        if in_plastic:
            lines.append("• It is removed in Plastic. Until you check in, you can get it back with Undo in Plastic. "
                         "After the check-in it is still in Plastic's history.")
        lines.append("• Files Plastic doesn't track (personal exports, files never checked in) go to "
                     ".local/Deleted in the project folder.")
        if any(e.type == "environment" for e in ents):
            lines.append("• An environment's own assets (its Assets folder) are deleted with it.")
        if any(e.vfx and self.project.used_in(e.key) for e in ents):
            lines.append("• It is taken out of every effect that uses it.")
        if not ents[0].vfx:
            lines.append("• Layouts that link it show it as missing in Blender. In Unreal its assets stay: delete "
                         "them there if no level uses them.")
        box = QMessageBox(QMessageBox.Warning, "Delete from project", "\n".join(lines),
                          QMessageBox.Cancel, self)
        go = box.addButton(f"Delete {len(ents)}" if len(ents) > 1 else "Delete", QMessageBox.DestructiveRole)
        box.setDefaultButton(QMessageBox.Cancel)
        box.exec()
        if box.clickedButton() is not go:
            return
        project, keys = self.project, [e.key for e in ents]

        def fn(log, _cancelled):
            return project.delete_entities(keys, log)
        for d in (self.asset_detail, self.env_detail, self.vfx_asset_detail):
            if getattr(d, "entity", None) is not None and d.entity.key in keys:
                d.show_entity(self.project, None)
        self.jobs.run(f"Deleting {len(keys)} item{'s' if len(keys) != 1 else ''}", fn,
                      success_text=("Deleted. Check in to make it final for the team." if in_plastic else "Deleted."),
                      on_done=lambda _r: self.refresh())

    def rollback_task_file(self, e, path, cs, lbl, when, who):
        """Versions tab: make an older check-in current again (a new check-in; history keeps everything)."""
        from ..core import plastic
        r = QMessageBox.question(
            self, "Roll back",
            f"Make {e.name} {lbl} the version {who} checked in on {when} (#{cs}) again?\n\n"
            "• This is a new check-in with the old content. Nothing is lost: newer versions stay in the "
            "history and you can roll back to them the same way.\n"
            "• Close the file in Blender / Painter first, and check in or undo any changes you have in it.\n"
            + ("• The task is published again automatically, so Unreal and the asset library follow." if not e.vfx
               else ""),
            QMessageBox.Yes | QMessageBox.Cancel, QMessageBox.Cancel)
        if r != QMessageBox.Yes:
            return

        def fn(log, _cancelled):
            log(f"Rolling back {path} to cs:{cs}")
            new = plastic.rollback(path, cs, f"Roll back {e.name} {lbl} to #{cs}")
            log(f"New check-in: cs:{new}" if new else "It was already the same as that version.")
            return new
        self.jobs.run(f"Rolling back {e.name} {lbl}", fn,
                      success_text=f"{e.name} {lbl} is back to the version from {when}.",
                      on_done=lambda _r: (self.publishing.run_now(), self._after_change(e.key)))

    def check_in_task(self, e, task, paths=None, label=None):
        """Task menu: check in this task's files (and its status) so the team gets them."""
        from ..core import plastic
        if not plastic.enabled(e.dir):
            self.warn(f"{e.name} is not in a Plastic workspace, so there is nothing to check in.")
            return
        vfx = getattr(e, "vfx", True)
        paths = [p for p in (paths or pc.task_checkin_paths(e.dir, task)) if os.path.exists(p)]
        label = label or f"{e.name} {e.task_label(task) if hasattr(e, 'task_label') else task}"
        comment, ok = QInputDialog.getText(
            self, f"Check in {label}",
            "What did you change? (a short note for the team; leave empty for a generic one)\n\n"
            "This sends the task's files and status to Plastic. It also releases your lock, so a teammate can\n"
            "take over. Still working on it in Blender? Use Check In in Blender's Pipeline panel instead:\n"
            "it keeps your lock." + ("\n\nIt is published automatically afterwards." if not vfx else ""))
        if not ok:
            return
        comment = comment.strip() or pc.default_checkin_comment(e.dir, task)

        def fn(log, _cancelled):
            log("Checking in:\n  " + "\n  ".join(paths))
            cs = plastic.checkin(paths, comment)
            log(f"Changeset {cs}" if cs else "Nothing new to check in.")
            return cs
        self.jobs.run(f"Checking in {label}", fn,
                      success_text=f"{label} checked in." + (" Publishing it next." if not vfx else ""),
                      on_done=lambda _r: (self.publishing.run_now(), self._after_change(e.key)))

    # ------------------------------------------------------------------ helpers
    APP_NAMES = {"blender_exe": "Blender", "painter_exe": "Substance 3D Painter", "designer_exe": "Substance 3D "
                 "Designer", "ue_editor_exe": "Unreal Editor", "nuke_exe": "Nuke"}

    def need_app(self, key):
        """True if the application path is set; else a notice with a button to the right Settings field."""
        if self.settings[key]:
            return True
        what = self.APP_NAMES.get(key, key)
        self.notices.show_notice(f"GM's Screen doesn't know where {what} is installed yet.", "warn",
                                 [("Set it in Settings", lambda: self.open_settings(focus=key),
                                   f"Settings > Applications > {what}")], key="need_" + key)
        return False

    def warn(self, text, title=None):
        self.notices.show_notice(text, "error")

    def _started(self, entity, task, path_or_text):
        """Bookkeeping after something was opened for a task: activity log, Not Started/Ready -> In Progress."""
        if not entity:
            return
        self.project.log("open", entity.key, task=task or "", text=os.path.basename(path_or_text))
        if task and self.settings.data.get("auto_wip_on_open", True):
            t = entity.task(task) or {}
            if t.get("status", "not_started") in ("not_started", "ready") or t.get("derived"):
                if t.get("status") != "wip" or t.get("derived"):
                    self.project.set_task_status(entity.key, task, "wip")
                self._after_change(entity.key)

    def open_file(self, path, entity=None, task=None):
        """Open a work file in its application. A .blend goes to the Blender that is already running (it asks to
        save the open file first) and only starts a new Blender when none is running."""
        key = launch.app_for(path)
        if key and not self.need_app(key):
            return False
        if not self._checkout(path):
            return False
        try:
            if path.lower().endswith(".blend"):
                from ..core import roundtrip as rt
                how = rt.blender_do({"op": "open_file", "path": path}, path)
                self.statusBar().showMessage(f"{os.path.basename(path)}: " + (
                    "opened in your running Blender" if how == "sent to Blender" else "starting Blender…"), 8000)
            else:
                launch.open_file(self.settings, path)
        except (launch.LaunchError, RuntimeError) as ex:
            self.warn(f"Could not open {os.path.basename(path)}: {ex}")
            return False
        self._started(entity, task, path)
        return True

    # ------------------------------------------------------------------ VFX: shots
    def open_shot_task(self, e, task_id):
        f = e.latest_file(task_id)
        if f:
            self.open_file(f, e, task_id)
            return
        t = pc.shot_task(task_id)
        if t[4] == "nuke":
            self._new_comp(e)
            return
        if not self.need_app("blender_exe"):
            return
        tracks = pc.track_files(e.shot.source_dir)
        pick = self._preferred_track(tracks)
        what = f"with {os.path.basename(pick[1])} imported" if pick else "(no track found in Source)"
        out = pc.shot_task_file(e.dir, e.code, e.name, task_id, 1)
        if QMessageBox.question(self, f"No {t[1]} file yet",
                                f"Create {os.path.basename(out)} in Blender (background) from your startup scene, "
                                f"{what}, and open it?") != QMessageBox.Yes:
            return
        addon = self.settings.data.get("addon_dev_path", "")

        def done(res):
            self._store_frames(e.shot.key, res, pick)
            self._after_change(e.key)
            if isinstance(res, dict) and res.get("ok") and os.path.isfile(out):
                ne = self.project.entity(e.key) or e
                self.open_file(out, ne, task_id)

        self.jobs.run(f"Creating {os.path.basename(out)}", lambda log, c: jobs.build_shot_file(
            self.settings, e, task_id, pick[1] if pick else "", pick[0] if pick else "", log, c, addon, out),
            on_done=done, success_text=f"{os.path.basename(out)} created; opening it in Blender")

    @staticmethod
    def _preferred_track(tracks):
        """(plate, path) of the best file to import: Alembic, then USD, then FBX, then anything."""
        for ext in (".abc", ".usd", ".usdc", ".usda", ".fbx", ".obj"):
            for plate, path in tracks:
                if path.lower().endswith(ext):
                    return plate, path
        return None

    def _store_frames(self, shot_key, res, pick):
        """Frame range / fps from the tracking import, into shot.json (unless the shot already has them)."""
        if not (isinstance(res, dict) and res.get("ok") and pick and res.get("frame_start") is not None):
            return
        s = self.project.entity(shot_key)
        if s is None or s.data.get("frame_in") is not None:
            return
        try:
            self.project.set_fields(shot_key, frame_in=int(res["frame_start"]), frame_out=int(res["frame_end"]),
                                    fps=res.get("fps"), frames_from=os.path.basename(pick[1]))
        except OSError:
            pass

    def _new_comp(self, e):
        s = e.shot
        out = pc.shot_task_file(e.dir, e.code, e.name, "COMP", 1)
        first, last, fps, _o = s.frame_range()
        ref = s.ref()
        if QMessageBox.question(self, "No comp script yet",
                                f"Create {os.path.basename(out)} (frame range, fps and format of the shot"
                                + (", and a Read node for the ref movie" if ref else "") + ") and open it in Nuke?"
                                ) != QMessageBox.Yes:
            return
        try:
            jobs.write_comp_script(out, s.code, e.name, first, last, fps, ref, s.info, APP_VERSION)
            self.project.set_task_file(e.key, "COMP", out)
        except (OSError, RuntimeError) as ex:
            QMessageBox.warning(self, APP_NAME, f"Could not write the comp script: {ex}")
            return
        self._after_change(e.key)
        ne = self.project.entity(e.key) or e
        if not self.need_app("nuke_exe"):
            self.notices.show_notice(f"Created {os.path.basename(out)}.", "ok")
            return
        self.open_file(out, ne, "COMP")

    def new_shot(self, shot=None):
        p = self.project
        if not p or not p.vfx:
            return
        dlg = NewShotDialog(p, self.settings, self, shot)
        if not dlg.exec():
            return
        v = dlg.values()
        code = v["shot"]
        shot_dir = pc.shot_dir_for(p.root, code)
        new_shot = not os.path.isfile(os.path.join(shot_dir, pc.SHOT_JSON))
        shot_fields = {"source": v["src"]} if v["src"] else {}
        if v["due"]:
            shot_fields["due"] = v["due"]
        try:
            e = p.create_shot_effect(code, v["effect"], shot_fields,
                                     {"description": v["description"]} if v["description"] else None)
            if v["due"] and not new_shot:
                p.set_fields(code, due=v["due"])
            if v["task"] and v["assign_me"]:
                p.set_task_assignee(e.key, v["task"], p.user_id)
        except (OSError, ValueError) as ex:
            QMessageBox.warning(self, "New Shot / Effect", str(ex))
            return
        shot_src = os.path.join(shot_dir, pc.SOURCE_DIR)
        pairs, skipped = jobs.plan_copy(v["src"], v["items"], shot_src, v["overwrite"]) if v["src"] else ([], [])
        build = bool(v["task"] and self.settings["blender_exe"])
        addon = self.settings.data.get("addon_dev_path", "")
        pick = (v["plate"], v["track"]) if v["track"] else None

        def work(log, cancelled):
            log(f"Created {e.dir}")
            if pairs:
                log(f"Copying {len(pairs)} item(s) to {shot_src} …")
                copied, failed = jobs.copy_items(pairs, log, cancelled)
                for f in failed:
                    log(f"FAILED: {f}")
                log(f"Copied {len(copied)}, skipped {len(skipped)}, failed {len(failed)}")
            elif skipped:
                log(f"Skipped {len(skipped)} item(s) that are already in Source")
            if skipped:
                log("Skipped: " + ", ".join(skipped))
            if build:
                if v["track"] and not os.path.isfile(v["track"]):
                    log(f"Tracking file not found after the copy: {v['track']} (not imported)")
                    return jobs.build_shot_file(self.settings, e, v["task"], "", "", log, cancelled, addon)
                return jobs.build_shot_file(self.settings, e, v["task"], v["track"], v["plate"], log, cancelled, addon)
            return {"ok": True}

        result = {}

        def done(res):
            result["res"] = res
            if pairs:
                self.project.log("copy", code, text=f"{len(pairs)} item(s) from {v['src']}")
            self._store_frames(code, res, pick)
            self._after_change(e.key)
            f = isinstance(res, dict) and res.get("ok") and build and (res.get("file") or "")
            if f and os.path.isfile(f):
                self.open_file(f, self.project.entity(e.key) or e, v["task"])

        self._after_change(e.key)
        self.goto_entity(e.key)
        if pairs or build:
            self.jobs.run(f"Setting up {e.key}", work, on_done=done,
                          success_text=f"{e.key} is ready" + ("; opening the first file in Blender" if build else ""))

    def cast_dialog(self, effect):
        dlg = CastDialog(self.project, effect, self)
        if not dlg.exec():
            return
        new = set(dlg.selected())
        cur = set(effect.assets())
        try:
            if new - cur:
                self.project.cast_assets(effect.key, sorted(new - cur), True)
            if cur - new:
                self.project.cast_assets(effect.key, sorted(cur - new), False)
        except OSError as ex:
            self._write_error(ex)
        self._after_change(effect.key)

    def uncast(self, effect, keys):
        if not keys:
            return
        try:
            self.project.cast_assets(effect.key, keys, False)
        except OSError as ex:
            self._write_error(ex)
        self._after_change(effect.key)

    # ------------------------------------------------------------------ game + VFX assets
    def open_task(self, e, task, app=None):
        """Open a task's work file. A missing file is created first (asked once), then opened."""
        if e.vfx:
            self._open_vfx_asset_task(e, task)
            return
        if e.type == "environment":
            self._open_env_task(e, task)
            return
        if task == "TEX":
            if app == "designer" or (app is None and e.category == "Material"):
                if not self.need_app("designer_exe"):
                    return
                sbs = e.latest_file("TEX", "sbs")
                try:
                    if sbs:
                        self.open_file(sbs, e, task)
                    else:
                        launch.launch(self.settings["designer_exe"])
                        self._started(e, task, "Designer")
                except launch.LaunchError as ex:
                    self.warn(str(ex))
                return
            spp = e.latest_file("TEX", "spp")
            if spp:
                self.open_file(spp, e, task)
                return
            mdl = e.latest_file("MDL")
            if e.has_model() and mdl:
                if not (self.need_app("blender_exe") and self.need_app("painter_exe")):
                    return
                if QMessageBox.question(
                        self, "No Painter project yet",
                        f"{e.name} has no Painter project yet.\n\nGM's Screen will export the low and high meshes "
                        f"from {os.path.basename(mdl)}, bake them, create {e.name}.spp and open it in Painter. "
                        "This runs in the background and takes a minute or two.\n\nGo ahead?") != QMessageBox.Yes:
                    return
                self._send_to_painter(e, mdl)
                return
            if not self.need_app("painter_exe"):
                return
            try:
                launch.launch(self.settings["painter_exe"])
                self._started(e, task, "Painter")
            except launch.LaunchError as ex:
                self.warn(str(ex))
            return
        f = e.latest_file(task)
        if f:
            self.open_file(f, e, task)
            return
        if not self.need_app("blender_exe"):
            return
        if task == "MDL":
            out = pc.task_file(e.dir, e.name, "MDL")
            if QMessageBox.question(self, "No Modeling file yet",
                                    f"Create {os.path.basename(out)} (scale reference, collections and your "
                                    "reference images) and open it in Blender?") == QMessageBox.Yes:
                self.build_scene(e, open_after=True)
            return
        # RIG starts as a copy of the MDL file; ANIM links the RIG (made first if it is missing).
        src = e.latest_file("MDL")
        if not src:
            self.warn(f"{e.name} has no Modeling file yet. Create the MDL file first: the {e.task_label(task)} file "
                      "starts from it.")
            return
        what = "a copy of the Modeling file" if task == "RIG" else \
            ("the Rigging file (made first from the Modeling file)" if not e.latest_file("RIG") else
             "the Rigging file, linked")
        out = pc.task_file(e.dir, e.name, task)
        if QMessageBox.question(self, f"No {e.task_label(task)} file yet",
                                f"Create {os.path.basename(out)} from {what} and open it in Blender?") != QMessageBox.Yes:
            return
        if not self._checkout(src):
            return
        from ..core import roundtrip as rt
        try:
            how = rt.blender_do({"op": "open_asset", "root": self.project.root, "asset_dir": e.dir, "task": task,
                                 "create": True}, src)
        except RuntimeError as ex:
            self.warn(f"Could not create the {e.task_label(task)} file: {ex}")
            return
        self.statusBar().showMessage(f"{os.path.basename(out)}: " + (
            "being created in your running Blender" if how == "sent to Blender" else "starting Blender…"), 8000)
        self._started(e, task, out)

    def _send_to_painter(self, e, mdl):
        """Background Blender: export low/high, bake, create the .spp and open Painter (the add-on's Send to
        Painter, the same thing Unreal's Edit in Substance runs)."""
        from ..core import roundtrip as rt
        root = self.project.root

        def work(log, cancelled):
            p = rt.launch_blender({"op": "send_to_painter", "root": root, "asset_dir": e.dir}, mdl,
                                  background=True, capture=True)
            for raw in p.stdout:
                line = raw.decode("utf-8", "replace").rstrip() if isinstance(raw, bytes) else raw.rstrip()
                if line:
                    log(line)
                if cancelled():
                    p.kill()
                    return {"ok": False, "error": "cancelled"}
            p.wait()
            return {"ok": p.returncode == 0, "error": "" if p.returncode == 0 else
                    f"Blender stopped with code {p.returncode} (see the log)"}

        def done(res):
            self._after_change(e.key)
            if res.get("ok"):
                self._started(self.project.entity(e.key) or e, "TEX", f"{e.name}.spp")
        self.jobs.run(f"Preparing {e.name} for Painter (export + bake)", work, on_done=done,
                      success_text=f"{e.name}: Painter is opening with the new project")

    # ------------------------------------------------------------------ game environments
    def _open_env_task(self, e, task):
        """Blockout / Layout: the latest .blend (none yet: build it in background Blender). Set Dressing,
        Lighting, Polish: the environment's level in Unreal."""
        if e.task_app(task) == "unreal":
            self.open_env_level(e, task)
            return
        f = e.latest_file(task)
        if f:
            self.open_file(f, e, task)
            return
        out = pc.env_task_file(e.dir, e.name, task)
        extra = ""
        if task == "LAYOUT":
            blk = e.latest_file("BLOCKOUT")
            extra = f", with {os.path.basename(blk)} linked as a wireframe guide" if blk else \
                " (there is no Blockout file to link as a guide yet)"
        if not self.need_app("blender_exe"):
            return
        if QMessageBox.question(self, f"No {e.task_label(task)} file yet",
                                f"Create {os.path.basename(out)}{extra}, and open it in Blender?") \
                != QMessageBox.Yes:
            return
        self._build_env_file(e, task, open_after=True)

    def _build_env_file(self, e, task, open_after=False):
        if not self.need_app("blender_exe"):
            return
        addon = self.settings.data.get("addon_dev_path", "")
        out = pc.env_task_file(e.dir, e.name, task)

        def work(log, cancelled):
            return jobs.build_env_scene(self.settings, e, log, cancelled, addon, task=task)

        def done(res):
            self._after_change(e.key)
            if open_after and isinstance(res, dict) and res.get("ok"):
                self.open_file(out, self.project.entity(e.key) or e, task)

        self.jobs.run(f"Creating {os.path.basename(out)}", work, on_done=done,
                      success_text=f"{os.path.basename(out)} created" + ("; opening it in Blender" if open_after else ""))

    def _ue_project(self):
        """(UnrealEditor path, .uproject) or None after telling the user what to set."""
        if not self.need_app("ue_editor_exe"):
            return None
        up = self.settings.project(self.project.root).get("uproject", "")
        if not up or not os.path.isfile(up):
            self.notices.show_notice("This project isn't linked to an Unreal project (.uproject) yet.", "warn",
                                     [("Link it in Settings", lambda: self.open_settings(focus="uproject"),
                                       "Settings > Project > Unreal project")], key="need_uproject")
            return None
        return self.settings["ue_editor_exe"], up

    def open_env_level(self, e, task=None):
        """Open the environment's level in Unreal: in the editor that has the project open, else a new editor. A
        level that does not exist yet is created first from a template the user picks."""
        got = self._ue_project()
        if not got:
            return
        level = ue.env_level_path(self.project, e)
        umap = ue.level_file(got[1], level)
        template = None
        if umap is not None and not os.path.isfile(umap):
            labels = [f"{t[1]}: {t[4]}" for t in ue.LEVEL_TEMPLATES]
            pick, ok = QInputDialog.getItem(self, "New level", f"{level} does not exist yet.\n\n"
                                            "Create it from Unreal's level template:", labels, 0, False)
            if not ok:
                return
            template = ue.LEVEL_TEMPLATES[labels.index(pick)][0]
        self._run_open_level(e, task, template, allow_second=False)

    def _run_open_level(self, e, task, template, allow_second):
        def work(log, cancelled):
            res = ue.open_level(self.project, e, self.settings, template, log, cancelled, allow_second=allow_second)
            if isinstance(res, dict) and res.get("running"):
                res = dict(res, ok=True, _ask=True)        # not a failure: we ask below
            return res

        def done(res):
            if not isinstance(res, dict):
                return
            if res.get("_ask") and not allow_second:
                if QMessageBox.question(self, "Unreal Editor is open", res.get("error", "") +
                                        "\n\nStart another Unreal Editor anyway?") == QMessageBox.Yes:
                    self._run_open_level(e, task, template, allow_second=True)
                return
            if res.get("ok"):
                self._level_opened(e, task, res)
        self.jobs.run(f"Opening {e.name} in Unreal", work, on_done=done, quiet=True)

    def _level_opened(self, e, task, res):
        level = res.get("level", "")
        p = self.project
        if level and (e.data.get("ue_level") or "") != level:
            p.set_fields(e.key, ue_level=level)     # keeps the level even if the content root changes later
        p.log("open", e.key, task=task or "", text=f"Unreal: {level}" + (" (created)" if res.get("created") else ""))
        if task and self.settings.data.get("auto_wip_on_open", True):
            t = (p.entity(e.key) or e).task(task) or {}
            if t.get("status", "not_started") in ("not_started", "ready"):
                p.set_task_status(e.key, task, "wip")
        self._after_change(e.key)

    def choose_env_level(self, e):
        got = self._ue_project()
        if not got:
            return
        content = os.path.join(os.path.dirname(got[1]), "Content")
        path, _ = QFileDialog.getOpenFileName(self, f"Level for {e.name}", content, "Unreal level (*.umap)")
        if not path:
            return
        level = ue.level_from_file(got[1], path)
        if not level:
            QMessageBox.warning(self, "Unreal", "Pick a level inside the project's Content folder.")
            return
        self.project.set_fields(e.key, ue_level=level)
        self._after_change(e.key)

    def reset_env_level(self, e):
        self.project.set_fields(e.key, ue_level="")
        self._after_change(e.key)

    def _open_vfx_asset_task(self, e, task):
        label_ = e.task_label(task)
        if task == "TEXTURE":
            spp = e.latest_file(task, "spp")
            if spp:
                self.open_file(spp, e, task)
                return
            target = pc.vfx_asset_task_file(e.dir, e.name, task, 1, "spp")
            if not self.need_app("painter_exe"):
                return
            QMessageBox.information(self, "No Painter project yet",
                                    f"Painter opens now. Save the project as\n{target}\nso GM's Screen finds it.")
            try:
                launch.launch(self.settings["painter_exe"])
                self.project.log("open", e.key, task=task, text="Painter")
            except launch.LaunchError as ex:
                QMessageBox.warning(self, APP_NAME, str(ex))
            return
        f = e.latest_file(task, "blend")
        if f:
            self.open_file(f, e, task)
            return
        out = pc.vfx_asset_task_file(e.dir, e.name, task, 1)
        if not self.need_app("blender_exe"):
            return
        if QMessageBox.question(self, f"No {label_} file yet",
                                f"Create {os.path.basename(out)} from your Blender startup scene and open it?"
                                ) != QMessageBox.Yes:
            return
        self._build_vfx_asset_file(e, task, open_after=True)

    def _build_vfx_asset_file(self, e, task, open_after=False):
        if not self.need_app("blender_exe"):
            return
        out = pc.vfx_asset_task_file(e.dir, e.name, task, 1)

        def work(log, cancelled):
            res = jobs.build_blank_file(self.settings, out, log, cancelled)
            if res.get("ok"):
                pc.set_task(e.dir, task, status="wip", file_path=out)
            return res

        def done(res):
            self._after_change(e.key)
            if open_after and isinstance(res, dict) and res.get("ok"):
                self.open_file(out, self.project.entity(e.key) or e, task)

        self.jobs.run(f"Creating {os.path.basename(out)}", work, on_done=done,
                      success_text=f"{os.path.basename(out)} created" + ("; opening it in Blender" if open_after else ""))

    def build_scene(self, e, open_after=True, engine=None, height=None):
        """Create the first work file (asset: MDL; environment: Blockout; VFX asset: its first Blender task) and,
        by default, open it when it is ready."""
        if e.vfx:
            first = e.tasks()[0][0] if e.tasks() else None
            if first and first != "TEXTURE":
                self._build_vfx_asset_file(e, first, open_after)
            return
        if e.type == "environment":
            self._build_env_file(e, "BLOCKOUT", open_after)
            return
        if not self.need_app("blender_exe"):
            return
        addon = self.settings.data.get("addon_dev_path", "")
        out = pc.task_file(e.dir, e.name, "MDL")

        def work(log, cancelled):
            kw = {}
            if engine:
                kw["engine"] = engine
            if height:
                kw["approx_height"] = height
            return jobs.build_asset_scene(self.settings, e, e.mesh_type.upper(), log=log, cancelled=cancelled,
                                          addon_path=addon, **kw)

        def done(res):
            self._after_change(e.key)
            if open_after and isinstance(res, dict) and res.get("ok") and os.path.isfile(out):
                self.open_file(out, self.project.entity(e.key) or e, "MDL")
        self.jobs.run(f"Creating {os.path.basename(out)}", work, on_done=done,
                      success_text=f"{os.path.basename(out)} created" + ("; opening it in Blender" if open_after else ""))

    def push_ue(self, e):
        if not self.need_app("ue_editor_exe"):
            return
        self.jobs.run(f"Sending {e.name} to Unreal", lambda log, c: ue.push_entity(self.project, e, self.settings, log),
                      on_done=lambda _r: self._after_change(e.key), success_text=f"{e.name} is up to date in Unreal")

    def open_ue(self):
        if not self.project:
            return
        up = self.settings.project(self.project.root).get("uproject", "")
        if not up:
            QMessageBox.information(self, APP_NAME, "Set the UE project (.uproject) in Settings > Project.")
            return
        try:
            launch.launch(self.settings["ue_editor_exe"], up)
        except launch.LaunchError as ex:
            QMessageBox.warning(self, APP_NAME, str(ex))

    # ------------------------------------------------------------------ create
    def new_asset(self, env=""):
        if not self.project:
            return
        if self.project.vfx:
            self.new_vfx_asset()
            return
        cur_env = self.envs.current().name if self._page_key() == "envs" and self.envs.current() else ""
        dlg = NewAssetDialog(self.project, self, env or cur_env)
        if not dlg.exec():
            return
        v = dlg.values()
        try:
            e = self.project.create_asset(v["name"], v["cat"], v["mesh_type"], v["env"], v["tex_size"], v["description"])
            if v["assign_me"]:
                for k, _t in e.tasks():
                    self.project.set_task_assignee(e.key, k, self.project.user_id)
        except (OSError, ValueError) as ex:
            QMessageBox.warning(self, "New Asset", str(ex))
            return
        addon = self.settings.data.get("addon_dev_path", "")
        build = v["build"] and self.need_app("blender_exe")
        out = pc.task_file(e.dir, e.name, "MDL")

        def work(log, cancelled):
            n = jobs.copy_refs(v["refs"], os.path.join(e.dir, pc.REF_DIR), log, cancelled) if v["refs"] else 0
            log(f"Created {e.dir} ({n} refs)")
            if build:
                return jobs.build_asset_scene(self.settings, e, v["mesh_type"], v["engine"], v["height"], log,
                                              cancelled, addon)
            return {"ok": True}

        def done(res):
            self._after_change(e.key)
            if build and isinstance(res, dict) and res.get("ok") and os.path.isfile(out):
                self.open_file(out, self.project.entity(e.key) or e, "MDL")
        self._after_change(e.key)
        self.goto_entity(e.key)
        if v["refs"] or build:
            self.jobs.run(f"Setting up {e.name}", work, on_done=done,
                          success_text=f"{e.name} created" + ("; opening it in Blender" if build else ""))

    def new_vfx_asset(self):
        if not self.project or not self.project.vfx:
            return
        dlg = NewVfxAssetDialog(self.project, self)
        if not dlg.exec():
            return
        v = dlg.values()
        p = self.project
        try:
            e = p.create_vfx_asset(v["name"], v["type"], v["description"])
            if v["assign_me"]:
                for k, _t in e.tasks():
                    p.set_task_assignee(e.key, k, p.user_id)
        except (OSError, ValueError) as ex:
            QMessageBox.warning(self, "New Asset", str(ex))
            return
        build = v["build"] and v["first_task"] != "TEXTURE" and self.need_app("blender_exe")
        out = pc.vfx_asset_task_file(e.dir, e.name, v["first_task"], 1)

        def work(log, cancelled):
            n = jobs.copy_refs(v["refs"], os.path.join(e.dir, pc.VFX_REF_DIR), log, cancelled) if v["refs"] else 0
            log(f"Created {e.dir} ({n} refs)")
            if build:
                res = jobs.build_blank_file(self.settings, out, log, cancelled)
                if res.get("ok"):
                    pc.set_task(e.dir, v["first_task"], status="wip", file_path=out)
                return res
            return {"ok": True}

        def done(res):
            self._after_change(e.key)
            if build and isinstance(res, dict) and res.get("ok") and os.path.isfile(out):
                self.open_file(out, p.entity(e.key) or e, v["first_task"])
        self._after_change(e.key)
        self.goto_entity(e.key)
        if v["refs"] or build:
            self.jobs.run(f"Setting up {e.name}", work, on_done=done,
                          success_text=f"{e.name} created" + ("; opening it in Blender" if build else ""))

    def new_env(self):
        if not self.project or self.project.vfx:
            return
        dlg = NewEnvDialog(self.project, self)
        if not dlg.exec():
            return
        v = dlg.values()
        try:
            e = self.project.create_env(v["name"], v["description"],
                                        assignee=self.project.user_id if v["assign_me"] else "")
        except (OSError, ValueError) as ex:
            QMessageBox.warning(self, "New Environment", str(ex))
            return
        self._after_change(e.key)
        self.goto_entity(e.key)
        if v["build"]:
            self._build_env_file(e, "BLOCKOUT", open_after=True)

    def _status_key(self):
        from .widgets import status_legend_html
        box = QMessageBox(self)
        box.setWindowTitle("Status key")
        box.setTextFormat(Qt.RichText)
        box.setText(status_legend_html(self.project.mode if self.project else None))
        box.exec()

    # ------------------------------------------------------------------ setup check
    def setup_check(self, show=False, dialog=None, auto_open=True):
        """Check this PC's setup for the open project in the background. show=True: always open the dialog;
        otherwise it opens only when your name is not set yet, and other problems become a notice."""
        from ..core import setupcheck
        settings, project = self.settings, self.project

        def work(_log, _cancelled):
            return setupcheck.run(settings, project)

        def done(rows):
            if not isinstance(rows, list) or project is not self.project:
                return
            bad = setupcheck.problems(rows)
            if not bad:
                self.notices.remove_key("setup")
            need_name = any(r["id"] == "name" and not r["ok"] for r in rows)
            unattended = os.environ.get("GMS_SELFTEST") or os.environ.get("GMS_NO_SETUP_CHECK")
            if dialog is not None:                # an open setup check window: update it in place
                try:
                    dialog.set_rows(rows)
                except RuntimeError:              # closed meanwhile
                    pass
            elif show or (need_name and not unattended and auto_open):
                from .setup_dialog import SetupCheckDialog
                SetupCheckDialog(self, rows).exec()
                self.setup_check(auto_open=False)  # refresh the notice with the result
            elif bad:
                self.notices.show_notice(
                    f"Setup: {len(bad)} thing{'s' if len(bad) != 1 else ''} to fix on this PC ("
                    + ", ".join(r["title"] for r in bad[:3]) + ("…" if len(bad) > 3 else "") + ").", "warn",
                    [("Open setup check", lambda: self.setup_check(show=True), "See what's missing and fix it")],
                    key="setup")
            else:
                self.notices.remove_key("setup")
        self.jobs.run("Checking setup", work, on_done=done, quiet=True)

    def setup_fix(self, fix, parent=None):
        """Run one Fix from the setup check. parent: the setup check window, so dialogs open on top of it.
        The caller checks again afterwards."""
        from ..core import plastic, publisher
        p = self.project
        par = parent or self
        if fix == "name" and p:
            u = p.users.get(p.user_id) or {}
            name, ok = QInputDialog.getText(
                par, "Your name", "Your name as the team should see it (on statuses, notes, assignments):",
                text=u.get("name", ""))
            if ok and name.strip():
                u["name"] = name.strip()
                u["name_confirmed"] = True
                parts = name.split()
                u["initials"] = "".join(x[0] for x in parts[:2]).upper() or u.get("initials", "")
                p.save_users()
                self.refresh()
        elif fix.startswith("settings:"):
            self.open_settings(focus=fix.split(":", 1)[1], parent=par)
        elif fix == "install":
            from .first_run import install_all
            install_all(self.settings, par)
        elif fix == "ue_setup":
            self.open_settings(focus="uproject", parent=par)
        elif fix == "trigger" and p:
            ws = plastic.workspace_root(p.root)
            ok, msg = plastic.install_trigger(publisher.app_command(), ws)
            (QMessageBox.information if ok else QMessageBox.warning)(par, "Publish on check-in", msg)
        elif fix == "vcs" and p:
            from .vcs_dialog import VcsDialog
            dlg = VcsDialog(p, par, self.settings)
            if dlg.exec() and dlg.new_root:
                if parent is not None:
                    parent.close()        # the setup check belongs to the old folder
                vcs_choice = p.config.get("vcs")
                self.open_project(dlg.new_root)
                if self.project and vcs_choice is None:
                    from ..core import vcs as _vcs
                    _vcs.set_choice(self.project, "plastic")
                return
            if dlg.result():
                self.publishing.set_project(p)
                self.team.set_project(p)
                self.refresh()
        elif fix == "locks":
            from .settings_dialog import LOCK_RULES_HELP
            QMessageBox.information(par, "Lock rules", LOCK_RULES_HELP)
        if parent is None:
            self.setup_check()

    def open_settings(self, focus=None, parent=None):
        dlg = SettingsDialog(self.settings, self.project, parent or self, focus=focus)
        if dlg.exec():
            self.refresh()
            req = getattr(dlg, "layout_request", None)
            if req:
                self.change_layout(*req)

    def change_layout(self, old, new):
        """Settings > Folder Layout: list the moves (background), review them, then move, save and check in."""
        from ..core import plastic, upgrade
        p = self.project
        if not p:
            return
        root = p.root

        def plan(_log, _cancelled):
            busy = []
            if plastic.enabled(root):
                busy = [x for x in plastic.controlled_changes(root) if not plastic.is_tracker_file(root, x)]
            return {"moves": upgrade.plan_layout_change(root, old, new)["moves"], "busy": busy}

        def review(res):
            if not isinstance(res, dict) or "moves" not in res:
                return
            if res["busy"]:
                QMessageBox.warning(
                    self, "Folder layout",
                    "These files have changes that are not checked in:\n\n  " + "\n  ".join(
                        os.path.relpath(x, root) for x in res["busy"][:15]) +
                    "\n\nCheck them in (or undo them) first, so the layout change goes in on its own and "
                    "nothing of yours gets mixed into it. Ask the team to check in and close their files too.")
                return
            from .upgrade_dialog import UpgradeDialog
            changed = [r[2].split(" (")[0] + f": {old[r[0]]} → {new[r[0]]}"
                       for r in pc.LAYOUT_ROLES if old.get(r[0]) != new.get(r[0])]
            intro = ("<b>Change the folder layout</b><br>" + "<br>".join("• " + c for c in changed) +
                     f"<br><br>{len(res['moves'])} file(s) or folder(s) move as listed below. Links inside .blend "
                     "files are fixed by Blender in the background. "
                     + ("It is then checked in as one change, so the whole team switches at once. "
                        if plastic.enabled(root) else "")
                     + "<br><br><b>Before you start:</b> everyone closes Blender, Painter and Unreal and checks in.")
            dlg = UpgradeDialog(root, res["moves"], bool(self.settings["blender_exe"]), self, intro_html=intro,
                                title="Change folder layout", go_text="Move files and apply")
            if not dlg.exec():
                return
            settings, moves = self.settings, res["moves"]

            def run(log, cancelled):
                remap = (lambda job: jobs.remap_blend_paths(settings, job, log, cancelled)) \
                    if settings["blender_exe"] else None
                out = upgrade.apply_layout_change(root, old, new, moves, log, cancelled, remap)
                if not out["ok"]:
                    raise RuntimeError("; ".join(out["errors"][:3]))
                return out
            self.jobs.run("Changing folder layout", run,
                          success_text="Folder layout changed" + (" and checked in." if plastic.enabled(root)
                                                                   else "."),
                          on_done=lambda _r: (pc.use_layout(root), self.refresh()))
        self.jobs.run("Listing files to move", plan, on_done=review, quiet=True)
