"""Right-hand detail panel for an asset or environment: tasks (sub-trackers), versions, notes, info."""
import os
import threading

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (QFileDialog, QFormLayout, QFrame, QGridLayout, QHBoxLayout, QLabel,
                               QLineEdit, QMenu, QPlainTextEdit, QPushButton, QScrollArea, QTabWidget,
                               QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget, QMessageBox)

from ..core import pipeline_core as pc
from ..core import ue
from ..core.util import open_path
from .widgets import ChoiceCombo, Pill, button, hbox, label, status_choices, status_tip, user_choices


def fmt_time(iso):
    return (iso or "")[:16].replace("T", " ")


class _HistoryLoader(QObject):
    """Reads Plastic histories on a worker thread (cm can take seconds) and hands them to the UI thread."""
    loaded = Signal(str, list, bool)          # entity key, [(task, label, path, [history])], in Plastic

    def load(self, key, files):
        def work():
            from ..core import plastic
            in_plastic = bool(files) and plastic.enabled(files[0][2])
            res = [(k, lbl, path, plastic.history(path, 50) if in_plastic else []) for k, lbl, path in files]
            self.loaded.emit(key, res, in_plastic)
        threading.Thread(target=work, daemon=True).start()


class NotesWidget(QWidget):
    """Notes thread for one entity (optionally filtered by task)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.project = None
        self.key = None
        self.tasks = []
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.view = QScrollArea()
        self.view.setWidgetResizable(True)
        self.inner = QWidget()
        self.inner_lay = QVBoxLayout(self.inner)
        self.inner_lay.addStretch(1)
        self.view.setWidget(self.inner)
        lay.addWidget(self.view, 1)
        self.task_combo = ChoiceCombo([], allow_any="General")
        self.edit = QPlainTextEdit(placeholderText="Write a note… (Ctrl+Enter to post)")
        self.edit.setFixedHeight(70)
        self.edit.installEventFilter(self)
        post = button("Post", self.post, primary=True)
        row = QHBoxLayout()
        row.addWidget(self.task_combo)
        row.addStretch(1)
        row.addWidget(post)
        lay.addWidget(self.edit)
        lay.addLayout(row)

    def eventFilter(self, obj, ev):
        from PySide6.QtCore import QEvent
        if obj is self.edit and ev.type() == QEvent.KeyPress and ev.key() in (Qt.Key_Return, Qt.Key_Enter) \
                and ev.modifiers() & Qt.ControlModifier:
            self.post()
            return True
        return False

    def load(self, project, key, tasks=()):
        self.project, self.key = project, key
        self.task_combo.set_choices([(t, t) for t in tasks], allow_any="General")
        while self.inner_lay.count() > 1:
            w = self.inner_lay.takeAt(0).widget()
            if w:
                w.setParent(None)
                w.deleteLater()
        for n in project.notes(key):
            self.inner_lay.insertWidget(self.inner_lay.count() - 1, self._note_widget(n))
        self.view.verticalScrollBar().setValue(self.view.verticalScrollBar().maximum())

    def _note_widget(self, n):
        f = QFrame()
        f.setObjectName("Card")
        v = QVBoxLayout(f)
        v.setContentsMargins(10, 8, 10, 8)
        u = self.project.users.get(n.get("author"), {})
        head = QLabel(f"<b style='color:{u.get('color', '#e4e4e7')}'>{u.get('name', n.get('author'))}</b>"
                      f"  <span style='color:#a1a1aa'>{fmt_time(n.get('time'))}"
                      f"{'  ·  ' + n['task'] if n.get('task') else ''}</span>")
        body = QLabel(n.get("text", ""))
        body.setWordWrap(True)
        body.setTextInteractionFlags(Qt.TextSelectableByMouse)
        v.addWidget(head)
        v.addWidget(body)
        if n.get("author") == self.project.user_id:
            f.setContextMenuPolicy(Qt.CustomContextMenu)
            f.customContextMenuRequested.connect(lambda pos, n=n, f=f: self._note_menu(n, f, pos))
        return f

    def _note_menu(self, n, f, pos):
        m = QMenu(self)
        m.addAction("Delete note", lambda: (self.project.delete_note(n), self.load(
            self.project, self.key, [self.task_combo.itemData(i) for i in range(1, self.task_combo.count())])))
        m.exec(f.mapToGlobal(pos))

    def post(self):
        text = self.edit.toPlainText().strip()
        if not text or not self.project:
            return
        self.project.add_note(self.key, text, self.task_combo.value())
        self.edit.clear()
        self.load(self.project, self.key, [self.task_combo.itemData(i) for i in range(1, self.task_combo.count())])


class DetailPanel(QWidget):
    def __init__(self, actions, thumbs, parent=None):
        super().__init__(parent)
        self.actions = actions
        self.thumbs = thumbs
        self.project = None
        self.entity = None
        self._shown_key = None
        thumbs.changed.connect(self._thumbs_changed)
        self.setMinimumWidth(420)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 0, 0, 0)

        head = QHBoxLayout()
        self.thumb = QLabel()
        self.thumb.setFixedSize(128, 128)
        self.thumb.setAlignment(Qt.AlignCenter)
        self.thumb.setStyleSheet("background:#27272a; border-radius:8px;")
        self.thumb.setContextMenuPolicy(Qt.CustomContextMenu)
        self.thumb.customContextMenuRequested.connect(self._thumb_menu)
        self.thumb.setToolTip("Right-click to set or clear the thumbnail")
        head.addWidget(self.thumb)
        info = QVBoxLayout()
        self.title = label("", "Title")
        self.title.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.status = Pill()
        self.meta = label("", "Muted", wrap=True)
        info.addWidget(self.title)
        r = QHBoxLayout()
        r.addWidget(self.status)
        r.addStretch(1)
        info.addLayout(r)
        info.addWidget(self.meta)
        info.addStretch(1)
        head.addLayout(info, 1)
        lay.addLayout(head)

        btns = QHBoxLayout()
        self.b_folder = button("Open Folder", lambda: open_path(self.entity.dir))
        self.b_ue = button("Push to UE5", lambda: self.actions.push_ue(self.entity),
                           tip="Import mesh, textures and animations into the open Unreal project")
        self.b_scene = button("Create MDL File", lambda: self.actions.build_scene(self.entity),
                              tip="Run Blender in the background to build and save the first file")
        for b in (self.b_folder, self.b_ue, self.b_scene):
            btns.addWidget(b)
        btns.addStretch(1)
        lay.addLayout(btns)

        self.tabs = QTabWidget()
        # Tasks
        self.tasks_w = QWidget()
        self.tasks_grid = QGridLayout(self.tasks_w)
        self.tasks_grid.setColumnStretch(0, 1)
        tw = QWidget()
        tl = QVBoxLayout(tw)
        tl.setContentsMargins(0, 6, 0, 0)
        tl.addWidget(self.tasks_w)
        tl.addStretch(1)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setWidget(tw)
        self.tabs.addTab(scroll, "Tasks")
        # Versions: Plastic check-in history per task (game), or the v### files (VFX)
        vw = QWidget()
        vl = QVBoxLayout(vw)
        vl.setContentsMargins(0, 6, 0, 0)
        self.versions_note = label("", wrap=True)
        self.versions_note.setStyleSheet("color:#a1a1aa;")
        vl.addWidget(self.versions_note)
        self.versions = QTreeWidget()
        self.versions.setHeaderLabels(["File", "Modified", "Size"])
        self.versions.setRootIsDecorated(True)
        self.versions.itemDoubleClicked.connect(self._open_version)
        self.versions.itemSelectionChanged.connect(self._version_selected)
        self.versions.setColumnWidth(0, 240)
        vl.addWidget(self.versions, 1)
        self.b_rollback = button("Roll back to this version", self._rollback, tip=(
            "Make the selected check-in the current version again. This is a new check-in with the old "
            "content, so nothing is lost: you can roll forward again the same way. The task is published "
            "again automatically."))
        self.b_rollback.setEnabled(False)
        self.b_hist_refresh = button("Refresh", lambda: self._fill_versions(), tip="Read the history again")
        vl.addLayout(hbox(self.b_rollback, self.b_hist_refresh, stretch_at=2))
        self._hist = _HistoryLoader(self)
        self._hist.loaded.connect(self._history_loaded)
        self.tabs.addTab(vw, "Versions")
        # Notes
        self.notes = NotesWidget()
        self.tabs.addTab(self.notes, "Notes")
        # Info
        iw = QWidget()
        form = QFormLayout(iw)
        self.desc = QPlainTextEdit()
        self.desc.setFixedHeight(90)
        self.tags = QLineEdit(placeholderText="comma separated")
        self.exports = label("", "Muted", wrap=True)
        self.exports.setTextInteractionFlags(Qt.TextSelectableByMouse)
        save = button("Save", self._save_info)
        form.addRow("Description", self.desc)
        form.addRow("Tags", self.tags)
        form.addRow("", save)
        form.addRow("Exports", self.exports)
        self.tabs.addTab(iw, "Info")
        # Used in (VFX assets: the effects that list this asset in their breakdown)
        self.used = QTreeWidget()
        self.used.setHeaderLabels(["Shot / Effect", "Status"])
        self.used.setRootIsDecorated(False)
        self.used.setColumnWidth(0, 240)
        self.used.itemDoubleClicked.connect(lambda it, _c: self.actions.goto_entity(it.data(0, Qt.UserRole)))
        self.used_tab = self.tabs.addTab(self.used, "Used in")
        # Activity
        self.activity = QTreeWidget()
        self.activity.setHeaderLabels(["Time", "Who", "What"])
        self.activity.setRootIsDecorated(False)
        self.activity.setColumnWidth(0, 130)
        self.tabs.addTab(self.activity, "Activity")
        lay.addWidget(self.tabs, 1)
        self.empty = label("Select something on the left to see its tasks, files and notes.", "Muted", wrap=True)
        self.empty.setAlignment(Qt.AlignCenter)
        lay.addWidget(self.empty, 1)
        self._content = [self.thumb, self.title, self.status, self.meta, self.b_folder, self.b_ue, self.b_scene,
                         self.tabs]
        self._set_empty(True)

    def _set_empty(self, empty):
        """Nothing selected: show only a short hint (no greyed-out leftovers of the last selection)."""
        for w in self._content:
            w.setVisible(not empty)
        self.empty.setVisible(empty)

    # ------------------------------------------------------------------
    def _thumbs_changed(self):
        if self.entity is not None:
            self.thumb.setPixmap(self.thumbs.get(self.entity).scaled(128, 128, Qt.KeepAspectRatio,
                                                                     Qt.SmoothTransformation))

    @staticmethod
    def _view_key(project, e):
        """Everything the panel shows: when it did not change, the panel is not rebuilt (a re-read of the project
        then does not wipe text being typed)."""
        if e is None:
            return None
        return (e.key, e.type, repr(e.data), repr(sorted(project.users.items())),
                [(k, e.task_versions(k), [e.file_info(x[1]) for x in e.task_versions(k)]) for k, _t in e.tasks()],
                e.thumbnail_sources(), repr(e.texture_sets()),
                [(x.key, x.status()) for x in project.used_in(e.key)] if e.vfx else
                sorted(a.key for a in project.assets.values() if a.data.get("environment") == e.name),
                [(n.get("time"), n.get("text"), n.get("author")) for n in project.notes(e.key)],
                [repr(a) for a in project.activity(100, e.key)])

    def show_entity(self, project, entity, force=False):
        key = self._view_key(project, entity) if project is not None else None
        if not force and entity is not None and key == self._shown_key:
            self.project, self.entity = project, entity     # same content: keep the widgets
            return
        self._shown_key = key
        self.project, self.entity = project, entity
        self._set_empty(entity is None)
        if entity is None:
            self.title.setText("")
            self.meta.setText("")
            self.thumb.clear()
            return
        e = entity
        self.title.setText(e.name)
        st = e.status()
        self.status.set(pc.STATUS_LABEL.get(st, st), pc.STATUS_COLOR.get(st, "#6b7280"))
        self.status.setToolTip(status_tip(st) + '<br><i>Overall status, worked out from the tasks.</i>')
        if e.vfx:
            n = len(project.used_in(e.key))
            bits = [e.type_label(), f"used in {n} effect{'s' if n != 1 else ''}"]
        elif e.type == "asset":
            bits = [pc.category(e.category)[1], e.mesh_type, e.data.get("engine_name", ""),
                    f"{e.data.get('texture_size', '')} px", e.data.get("environment") and f"Only in {e.data['environment']}"
                    or "Shared asset"]
        else:
            n = sum(1 for a in project.assets.values() if a.data.get("environment") == e.name)
            bits = ["Environment", f"{n} unique asset(s)"]
        self.meta.setText("  ·  ".join(b for b in bits if b) + f"\n{e.key}\nCreated {fmt_time(e.data.get('created'))}"
                          f" by {project.user_name(e.data.get('created_by', ''))}")
        self.thumb.setPixmap(self.thumbs.get(e).scaled(128, 128, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        self.b_ue.setVisible(e.type == "asset" and not e.vfx)
        if e.vfx:
            first = e.tasks()[0][0] if e.tasks() else None
            missing_scene = first and first != "TEXTURE" and not e.latest_file(first)
            self.b_scene.setText(f"Create {e.task_label(first)} File" if first else "")
        elif e.type == "environment":
            missing_scene = not any(e.latest_file(t) for t in pc.ENV_BLENDER_TASKS)
            self.b_scene.setText("Create Blockout File")
        else:
            missing_scene = e.has_model() and not e.latest_file("MDL")
            self.b_scene.setText("Create MDL File")
        self.b_scene.setVisible(bool(missing_scene))
        self.tabs.setTabVisible(self.used_tab, e.vfx)
        self.used.clear()
        if e.vfx:
            for eff in project.used_in(e.key):
                st = eff.status()
                it = QTreeWidgetItem([eff.key, pc.STATUS_LABEL.get(st, st)])
                it.setData(0, Qt.UserRole, eff.key)
                self.used.addTopLevelItem(it)
        self._fill_tasks()
        self._fill_versions()
        self.notes.load(project, e.key, [k for k, _ in e.tasks()])
        self.desc.setPlainText(e.description)
        self.tags.setText(", ".join(e.tags))
        ex = e.data.get("exports", {})
        lines = []
        if ex.get("mesh"):
            lines.append(f"Mesh: {ex['mesh'].get('file')}  ({fmt_time(ex['mesh'].get('time'))})")
        if ex.get("anims"):
            lines.append(f"Animations: {len(ex['anims'].get('files', []))}  ({fmt_time(ex['anims'].get('time'))})")
        sets = e.texture_sets() if not e.vfx else {}
        if sets:
            lines.append("Texture sets: " + ", ".join(f"{k} ({'/'.join(sorted(v))})" for k, v in sets.items()))
        if ex.get("ue"):
            lines.append(f"UE5: {ex['ue'].get('path')}  ({fmt_time(ex['ue'].get('time'))})")
        self.exports.setText("\n".join(lines) or "Nothing exported yet")
        self._fill_activity()

    def _fill_tasks(self):
        g = self.tasks_grid
        while g.count():
            w = g.takeAt(0).widget()
            if w:
                w.setParent(None)
                w.deleteLater()
        e = self.entity
        row = -1
        for k, t in e.tasks():
            row += 1
            in_ue = e.task_app(k) == "unreal"
            if in_ue:
                latest = ue.env_level_path(self.project, e)
                short = "Unreal: " + latest
            else:
                latest = e.latest_file(k)
                if e.vfx:
                    m = pc.VFX_ASSET_VERSION_RE.search(latest or "")
                    short = (f"v{m.group(1)}" if m else os.path.basename(latest)) if latest else "no file yet"
                else:
                    short = os.path.basename(latest) if latest else "no file yet"
            publine = "" if e.vfx or in_ue else publish_line(e.data, k)
            name = label(f"<b>{e.task_code(k)}</b>&nbsp; {e.task_label(k)}"
                         f"&nbsp;&nbsp;<span style='color:#71717a'>{short}</span>", wrap=True)
            name.setToolTip(latest or "No work file yet: Open creates it")
            st = ChoiceCombo(status_choices(self.project.mode))
            st.setToolTip("Task status. Not Started → Ready → In Progress → Review → Approved (or Retake: "
                          "changes asked for). The item's status is worked out from its tasks.")
            st.set_value(t.get("status", "not_started"))
            st.picked.connect(lambda v, k=k: self.actions.set_status([self.entity], k, v))
            us = ChoiceCombo(user_choices(self.project))
            us.setToolTip("Who works on this task")
            us.set_value(t.get("assignee", ""))
            us.picked.connect(lambda v, k=k: self.actions.set_assignee([self.entity], k, v))
            open_btn = QPushButton("Open")
            open_btn.setObjectName("Primary")
            open_btn.setToolTip("Open the work file in its app (creates it first if there is none yet)")
            open_btn.clicked.connect(lambda _=False, k=k: self.actions.open_task(self.entity, k))
            if in_ue:
                open_btn.setToolTip("Open the environment's level in Unreal")
            menu = QMenu(open_btn)
            menu.setToolTipsVisible(True)
            if in_ue:
                menu.addAction("Open level in Unreal", lambda k=k: self.actions.open_task(self.entity, k))
                menu.addAction("Use another level…", lambda: self.actions.choose_env_level(self.entity))
                if (e.data.get("ue_level") or "").strip():
                    menu.addAction("Use the default level path", lambda: self.actions.reset_env_level(self.entity))
                menu.addAction("Copy level path", lambda lvl=latest: QGuiApplication.clipboard().setText(lvl))
            elif k == "TEXTURE":
                menu.addAction("Open in Painter", lambda k=k: self.actions.open_task(self.entity, k, "painter"))
                menu.addAction("Open Texture/Export folder", lambda k=k: self._open_dir(
                    os.path.join(self.entity.task_dir(k), "Export")))
            elif k == "TEX":
                menu.addAction("Open in Painter", lambda k=k: self.actions.open_task(self.entity, k, "painter"))
                menu.addAction("Open in Designer", lambda k=k: self.actions.open_task(self.entity, k, "designer"))
                menu.addAction("Open exported textures folder", lambda: self._open_dir(pc.tex_export_dir(self.entity.dir)))
            else:
                menu.addAction("Open latest in Blender", lambda k=k: self.actions.open_task(self.entity, k))
            if not in_ue:
                menu.addAction("Open task folder", lambda k=k: self._open_dir(self.entity.task_dir(k)))
                menu.addSeparator()
                ci = menu.addAction("Check in to Plastic…", lambda k=k: self.actions.check_in_task(self.entity, k))
                ci.setToolTip("Send this task's files and status to the team (Plastic check-in)")
            if not e.vfx and not in_ue:
                menu.addSeparator()
                pub_dir = os.path.join(e.dir, pc.PUBLISH_DIR, k)
                if os.path.isdir(pub_dir):
                    menu.addAction("Open published files", lambda d=pub_dir: open_path(d))
                if e.type == "asset" and k in ("MDL", "RIG", "ANIM", "TEX") and os.path.isdir(pub_dir):
                    menu.addAction("Update Unreal from the publish",
                                   lambda k=k: self.actions.update_unreal_from_publish(self.entity, k))
                menu.addAction("Publish the checked-in version now",
                               lambda k=k: self.actions.publish_now(self.entity, k))
            more = QPushButton("More")
            more.setToolTip("Check in to Plastic, other ways to open this task, its folders and its publish")
            more.setMenu(menu)
            # Two lines per task so nothing is cut off in a narrow panel: name + file, then the controls.
            box = QFrame()
            box.setObjectName("TaskRow")
            box.setStyleSheet("#TaskRow { background: #232327; border-radius: 6px; }")
            bl = QVBoxLayout(box)
            bl.setContentsMargins(10, 6, 8, 6)
            bl.setSpacing(4)
            bl.addWidget(name)
            ctl = QHBoxLayout()
            ctl.setSpacing(6)
            ctl.addWidget(st, 1)
            ctl.addWidget(us, 1)
            ctl.addWidget(open_btn)
            ctl.addWidget(more)
            bl.addLayout(ctl)
            if publine:
                pl = label(publine, wrap=True)
                pl.setStyleSheet("font-size:11px;")
                bl.addWidget(pl)
            g.addWidget(box, row, 0)

    @staticmethod
    def _open_dir(d):
        os.makedirs(d, exist_ok=True)
        open_path(d)

    def _fill_versions(self):
        self.b_rollback.setEnabled(False)
        game = not self.entity.vfx
        self.b_rollback.setVisible(game)
        self.b_hist_refresh.setVisible(game)
        if game:
            return self._fill_history()
        self.versions_note.setText("Every saved version of each task. Double-click one to open it.")
        self.versions.setHeaderLabels(["File", "Modified", "Size"])
        self.versions.clear()
        for k, _t in self.entity.tasks():
            if self.entity.task_app(k) == "unreal":
                continue                                   # no files here: the work is in the Unreal level
            vs = self.entity.task_versions(k)
            named = self.entity.vfx or self.entity.type == "environment"
            top = QTreeWidgetItem([f"{self.entity.task_label(k) if named else k}  ({len(vs)})", "", ""])
            self.versions.addTopLevelItem(top)
            for v, path, ext in reversed(vs):
                info = self.entity.file_info(path)        # from the scan
                try:
                    mod = fmt_time(__import__("datetime").datetime.fromtimestamp(info[0]).isoformat()) if info else ""
                    size = f"{info[1] / 1e6:.1f} MB" if info else ""
                except (OSError, OverflowError, ValueError):
                    mod, size = "", ""
                it = QTreeWidgetItem([os.path.basename(path), mod, size])
                it.setData(0, Qt.UserRole, path)
                it.setToolTip(0, path)
                top.addChild(it)
            top.setExpanded(True)

    # -------------------------------------------------------------- Plastic history (game projects)
    def _history_files(self):
        """[(task id, label, work file)] for the tasks that have a work file here."""
        out = []
        for k, _t in self.entity.tasks():
            if self.entity.task_app(k) == "unreal":
                continue
            vs = self.entity.task_versions(k)
            if vs:
                out.append((k, self.entity.task_label(k), vs[-1][1]))
        return out

    def _fill_history(self):
        self.versions.clear()
        self.versions.setHeaderLabels(["Check-in", "When", "Who", "Comment"])
        self.versions.setColumnWidth(0, 150)
        files = self._history_files()
        self.versions_note.setText("Reading the check-in history from Plastic…")
        for k, lbl, path in files:
            top = QTreeWidgetItem([f"{lbl}", "", "", os.path.basename(path)])
            top.setToolTip(0, path)
            self.versions.addTopLevelItem(top)
        if not files:
            self.versions_note.setText("No work files yet. Each task's check-ins show here once it has a file.")
            return
        self._hist.load(self.entity.key, files)

    def _history_loaded(self, key, results, in_plastic):
        if not self.entity or key != self.entity.key:
            return                                         # the selection changed while reading
        if not in_plastic:
            self.versions_note.setText(
                "This project is not in a Plastic workspace, so there is no check-in history. Each task keeps "
                "one work file; put the project in Plastic to get history and rollback.")
        else:
            self.versions_note.setText(
                "Every check-in of each task's work file, newest first. Select one and click Roll back to "
                "make it current again. Double-click the task to open its file.")
        for i in range(self.versions.topLevelItemCount()):
            top = self.versions.topLevelItem(i)
            k, lbl, path = results[i][0], results[i][1], results[i][2]
            hist = results[i][3]
            top.setData(0, Qt.UserRole, path)
            top.setText(0, f"{lbl}  ({len(hist)})" if in_plastic else lbl)
            if in_plastic and not hist:
                ch = QTreeWidgetItem(["Not checked in yet", "", "", "Use Check in (task menu or Blender) to "
                                                                    "share it"])
                ch.setFlags(Qt.ItemIsEnabled)
                top.addChild(ch)
            for n, h in enumerate(hist):
                ch = QTreeWidgetItem([f"#{h['changeset']}" + ("  (current)" if n == 0 else ""),
                                      fmt_time(h.get("date", "")), h.get("owner", ""), h.get("comment", "")])
                ch.setData(0, Qt.UserRole + 1, (path, h["changeset"], n == 0, lbl))
                ch.setToolTip(3, h.get("comment", ""))
                ch.setToolTip(0, f"Changeset {h['changeset']}" + (": the version you have now" if n == 0 else ""))
                top.addChild(ch)
            top.setExpanded(True)

    def _version_selected(self):
        it = self.versions.currentItem()
        d = it.data(0, Qt.UserRole + 1) if it else None
        self.b_rollback.setEnabled(bool(d) and not d[2])
        self.b_rollback.setToolTip(
            "Select an older check-in first" if not d or d[2] else
            f"Make check-in #{d[1]} the current {d[3]} version again (as a new check-in; nothing is lost)")

    def _rollback(self):
        it = self.versions.currentItem()
        d = it.data(0, Qt.UserRole + 1) if it else None
        if not d or d[2]:
            return
        path, cs, _cur, lbl = d
        self.actions.rollback_task_file(self.entity, path, cs, lbl, it.text(1), it.text(2))

    def _fill_activity(self):
        self.activity.clear()
        for a in self.project.activity(100, self.entity.key):
            self.activity.addTopLevelItem(QTreeWidgetItem([fmt_time(a.get("time")), self.project.user_name(a.get("user")),
                                                           describe_activity(a, short=True)]))

    def _open_version(self, item, _col):
        if item.data(0, Qt.UserRole + 1):
            return                         # a check-in: select it and use Roll back (opening it is not possible)
        path = item.data(0, Qt.UserRole)
        if path:
            self.actions.open_file(path, self.entity)

    def _save_info(self):
        tags = [t.strip() for t in self.tags.text().split(",") if t.strip()]
        self.actions.set_fields(self.entity, description=self.desc.toPlainText().strip(), tags=tags)

    def _thumb_menu(self, pos):
        if not self.entity:
            return
        m = QMenu(self)
        m.addAction("Set thumbnail from image…", self._set_thumb)
        if any(os.path.basename(x[1]).lower() == pc.THUMBNAIL_FILE for x in self.entity.thumbnail_sources()):
            m.addAction("Clear custom thumbnail", self._clear_thumb)
        m.exec(self.thumb.mapToGlobal(pos))

    def _set_thumb(self):
        path, _ = QFileDialog.getOpenFileName(self, "Thumbnail image", self.entity.dir,
                                              "Images (*.png *.jpg *.jpeg *.tga *.bmp *.webp)")
        if not path:
            return
        from PySide6.QtGui import QImage
        img = QImage(path)
        if img.isNull():
            QMessageBox.warning(self, "Thumbnail", "Could not read that image.")
            return
        img.scaled(512, 512, Qt.KeepAspectRatio, Qt.SmoothTransformation).save(
            os.path.join(self.entity.dir, pc.THUMBNAIL_FILE))
        self.actions.refresh()

    def _clear_thumb(self):
        try:
            os.remove(os.path.join(self.entity.dir, pc.THUMBNAIL_FILE))
        except OSError:
            pass
        self.actions.refresh()


ACTION_TEXT = {"status": "changed status", "assign": "assigned", "note": "wrote a note on", "create": "created",
               "edit": "edited", "open": "opened", "ue_push": "pushed to Unreal", "delete": "deleted",
               "version": "versioned up", "cast": "added assets to", "uncast": "removed assets from",
               "copy": "copied the source of"}


def ago(iso):
    """"just now", "5 min ago", "3 h ago", "yesterday", else the date (for activity lists)."""
    from datetime import datetime, timezone
    try:
        t = datetime.fromisoformat(iso)
        t = t if t.tzinfo else t.replace(tzinfo=timezone.utc)
        s = (datetime.now(timezone.utc) - t).total_seconds()
    except (TypeError, ValueError):
        return fmt_time(iso)
    if s < 60:
        return "just now"
    if s < 3600:
        return f"{int(s // 60)} min ago"
    if s < 86400:
        return f"{int(s // 3600)} h ago"
    if s < 172800:
        return "yesterday"
    return fmt_time(iso)[:10]


PUBLISH_COLORS = {"ok": "#22c55e", "warning": "#f59e0b", "failed": "#ef4444", "waiting": "#3b82f6"}


def publish_line(data, task):
    """One line of HTML for a task's publish state (from the entity json's "publish" block), or ""."""
    st = ((data or {}).get("publish") or {}).get(task) or {}
    if not st:
        return ""
    state = st.get("state", "")
    col = PUBLISH_COLORS.get(state, "#a1a1aa")
    when = fmt_time(st.get("time", "")) if st.get("time") else ""
    msg = (st.get("message") or "").replace("<", "&lt;")
    if state == "failed":
        text = f"Publish failed: {msg}" + (f" (#{st['version']} still live)" if st.get("version") else "")
    elif state == "waiting":
        text = msg or "Waiting"
    else:
        text = f"Published #{st.get('version', '?')} · {st.get('user', '')} · {when}"
        if state == "warning" and msg:
            text += f" · ⚠ {msg}"
    return f"<span style='color:{col}'>{text}</span>"


def describe_activity(a, short=False, project=None):
    """One plain sentence (without who/when): "Crate Modeling: In Progress → Review"."""
    key = a.get("entity", "")
    if key.startswith("issue:"):
        key = "issue " + key[6:]
    game = key.split("/")[0] in (pc.LIBRARY_DIR, pc.ENV_DIR, pc.OLD_LIBRARY_DIR)
    ent = "" if short else (key.split("/")[-1] if game else key) + " "
    tid = a.get("task") or ""
    tl = pc.TASK_LABELS.get(tid) or (pc.env_task(tid)[1] if tid in pc.ENV_TASK_IDS else tid)
    task = f"{tl} " if tid else ""
    act = a.get("action")
    who = (lambda uid: project.user_name(uid) or uid) if project else (lambda uid: uid)
    if act == "status":
        frm, to = a.get("from", ""), a.get("to", "")
        lab = pc.STATUS_LABEL
        from ..core.constants import ISSUE_STATUS_LABEL
        f = lab.get(frm) or ISSUE_STATUS_LABEL.get(frm, frm)
        t = lab.get(to) or ISSUE_STATUS_LABEL.get(to, to)
        head = f"{ent}{task}".strip()
        return (f"{head}: " if head else "status: ") + f"{f} → {t}"
    if act == "assign":
        return f"{ent}{task}assigned to {who(a.get('to')) or 'nobody'}"
    if act == "note":
        return f"note on {ent}{task}: \u201c{a.get('text', '')}\u201d".replace("  ", " ")
    txt = f": {a['text']}" if a.get("text") else ""
    return f"{ACTION_TEXT.get(act, act)} {ent}{task}".strip() + txt