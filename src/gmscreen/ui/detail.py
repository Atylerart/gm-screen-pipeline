"""Right-hand detail panel for an asset or environment: tasks (status, assignee, Open, Publish), notes, info,
activity."""
import os

from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QGuiApplication, QImage
from PySide6.QtWidgets import (QComboBox, QFileDialog, QFormLayout, QFrame, QHBoxLayout, QLabel, QLineEdit, QMenu,
                               QMessageBox, QPlainTextEdit, QPushButton, QScrollArea, QTabWidget, QTreeWidget,
                               QTreeWidgetItem, QVBoxLayout, QWidget)

from gms_core import model as pc
from gms_core import apps, concept, images, publish, skeletal, ue_paths
from gms_core.util import open_path
from ..core.store import ISSUE_STATUS_LABEL
from .widgets import ChoiceCombo, FlowLayout, Pill, button, label, status_choices, status_tip, user_choices


PRIORITY_COLOR = {"urgent": "#ef4444", "high": "#f97316", "medium": "#eab308", "low": "#3b82f6"}


def fmt_time(iso):
    return (iso or "")[:16].replace("T", " ")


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
    """actions: the main window's Actions object (open_task, publish_task, set_status, ...)."""

    def __init__(self, actions, thumbs, parent=None):
        super().__init__(parent)
        self.actions = actions
        self.thumbs = thumbs
        self.project = None
        self.entity = None
        self._shown_key = None
        thumbs.changed.connect(self._thumbs_changed)
        self.setMinimumWidth(320)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 0, 0, 0)

        head = QHBoxLayout()
        self.thumb = QLabel()
        self.thumb.setFixedSize(128, 128)
        self.thumb.setAlignment(Qt.AlignCenter)
        self.thumb.setStyleSheet("background:#24242a; border-radius:10px;")
        self.thumb.setContextMenuPolicy(Qt.CustomContextMenu)
        self.thumb.customContextMenuRequested.connect(self._thumb_menu)
        self.thumb.setToolTip("Right-click to set or clear the thumbnail.")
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
        self.b_folder = button("Open Folder", lambda: open_path(self.entity.dir),
                               tip="Open this item's folder in Explorer / Finder.")
        self.b_scene = button("Create MDL File", lambda: self.actions.build_scene(self.entity),
                              tip="Build the first work file in Blender (in the background, no window) so you can "
                                  "start right away.")
        for b in (self.b_folder, self.b_scene):
            btns.addWidget(b)
        btns.addStretch(1)
        lay.addLayout(btns)

        self.tabs = QTabWidget()
        self.tasks_w = QWidget()
        self.tasks_lay = QVBoxLayout(self.tasks_w)
        self.tasks_lay.setContentsMargins(0, 6, 0, 0)
        self.tasks_lay.setSpacing(6)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setWidget(self.tasks_w)
        self.tabs.addTab(scroll, "Tasks")
        self.tabs.setTabToolTip(0, "Each task: status, who works on it, Open (the work file) and Publish.")
        self.notes = NotesWidget()
        self.tabs.addTab(self.notes, "Notes")
        self.tabs.setTabToolTip(1, "Notes the team wrote on this item. Everyone sees them.")
        iw = QWidget()
        form = QFormLayout(iw)
        self.desc = QPlainTextEdit()
        self.desc.setFixedHeight(90)
        self.tags = QLineEdit(placeholderText="comma separated")
        self.tags.setToolTip("Words to find this item by in the search box, separated by commas.")
        self.priority = ChoiceCombo([(p, pc.PRIORITY_LABEL[p], PRIORITY_COLOR[p]) for p in reversed(pc.PRIORITIES)],
                                    allow_any="No priority")
        self.priority.setToolTip("How urgent this item is. Sort or filter the table by it.")
        self.milestone = QComboBox()
        self.milestone.setEditable(True)
        self.milestone.setToolTip("The milestone this item is due for (e.g. Alpha, Vertical Slice). Type a new one "
                                  "or pick one the project already uses.")
        self.files = label("", "Muted", wrap=True)
        self.files.setTextInteractionFlags(Qt.TextSelectableByMouse)
        form.addRow("Description", self.desc)
        form.addRow("Tags", self.tags)
        form.addRow("Priority", self.priority)
        form.addRow("Milestone", self.milestone)
        form.addRow("", button("Save", self._save_info, tip="Save the description, tags, priority and milestone."))
        form.addRow("Files", self.files)
        self.tabs.addTab(iw, "Info")
        self.activity = QTreeWidget()
        self.activity.setHeaderLabels(["Time", "Who", "What"])
        self.activity.setRootIsDecorated(False)
        self.activity.setColumnWidth(0, 130)
        self.tabs.addTab(self.activity, "Activity")
        self.tabs.setTabToolTip(3, "Everything that happened to this item, newest first.")
        lay.addWidget(self.tabs, 1)
        self.empty = label("Select something on the left to see its tasks, notes and files.", "Muted", wrap=True)
        self.empty.setAlignment(Qt.AlignCenter)
        lay.addWidget(self.empty, 1)
        self._content = [self.thumb, self.title, self.status, self.meta, self.b_folder, self.b_scene, self.tabs]
        self._set_empty(True)

    def _set_empty(self, empty):
        """Nothing selected: show only a short hint (no greyed-out leftovers of the last selection)."""
        for w in self._content:
            w.setVisible(not empty)
        self.empty.setVisible(empty)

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
                [(k, e.work_file(k), e.file_info(e.work_file(k))) for k, _t in e.tasks()],
                e.thumbnail_sources(), repr(e.texture_sets()), e.images(),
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
        self.status.setToolTip(status_tip(st) + "<br><i>Overall status, worked out from the tasks.</i>")
        if e.type == "asset":
            about = [f"{len(e.images())} image{'s' if len(e.images()) != 1 else ''}"] if e.task("IMAGES") else \
                [e.mesh_type, e.data.get("engine_name", ""), f"{e.data.get('texture_size', '')} px"]
            bits = [pc.category(e.category)[1], *about,
                    f"Only in {e.environment}" if e.environment else "Shared asset"]
            missing = e.has_model() and not e.work_file("MDL")
            self.b_scene.setText("Create Blender File")
        else:
            n = sum(1 for a in project.assets.values() if a.data.get("environment") == e.name)
            bits = ["Environment", f"{n} environment asset{'s' if n != 1 else ''}"]
            missing = not any(e.work_file(t) for t in pc.ENV_TASK_IDS)
            self.b_scene.setText("Create Blender File")
        self.b_scene.setVisible(bool(missing))
        self.meta.setText("  ·  ".join(b for b in bits if b) + f"\n{e.key}\nCreated {fmt_time(e.data.get('created'))}"
                          f" by {project.user_name(e.data.get('created_by', ''))}")
        self.thumb.setPixmap(self.thumbs.get(e).scaled(128, 128, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        self._fill_tasks()
        self.notes.load(project, e.key, [k for k, _ in e.tasks()])
        self.desc.setPlainText(e.description)
        self.tags.setText(", ".join(e.tags))
        self.priority.set_value(e.priority)
        self.milestone.clear()
        self.milestone.addItems([""] + project.milestones())
        self.milestone.setCurrentText(e.milestone)
        self._fill_files()
        self._fill_activity()

    # ------------------------------------------------------------------ tasks
    def _fill_tasks(self):
        while self.tasks_lay.count():
            w = self.tasks_lay.takeAt(0).widget()
            if w:
                w.setParent(None)
                w.deleteLater()
        self.tasks_lay.addWidget(self._step_bar())
        for k, t in self.entity.tasks():
            self.tasks_lay.addWidget(self._task_row(k, t))
        self.tasks_lay.addStretch(1)

    def _step_bar(self):
        """Current step (the first task not approved or omitted) with Previous step / Next step."""
        e = self.entity
        order = pc.steps(e.dir, e.data)
        cur = next((k for k in order if (e.task(k) or {}).get("status") not in ("approved", "omitted")),
                   order[-1] if order else "")
        w = QWidget()
        r = FlowLayout(w)
        prev, nxt = pc.next_step(e.dir, cur, -1, e.data), pc.next_step(e.dir, cur, 1, e.data)
        bp = button("◀ " + (e.task_label(prev) if prev else "Previous step"),
                    lambda: self.actions.open_task(self.entity, prev),
                    tip="Open the step before the current one in its app (omitted tasks are skipped).")
        bp.setEnabled(bool(prev))
        cur_l = label(f"Current step: <b>{e.task_label(cur)}</b>" if cur else "", wrap=False)
        cur_l.setToolTip("The first task that isn't approved yet.")
        bc = button("Open", lambda: self.actions.open_task(self.entity, cur), tip="Open the current step in its app.")
        bc.setEnabled(bool(cur))
        bn = button((e.task_label(nxt) if nxt else "Next step") + " ▶",
                    lambda: self.actions.open_task(self.entity, nxt),
                    tip="Open the step after the current one in its app (its file is made first if needed).")
        bn.setEnabled(bool(nxt))
        r.addWidget(bp)
        r.addWidget(cur_l)
        r.addWidget(bc)
        r.addWidget(bn)
        return w

    def _task_row(self, k, t):
        e = self.entity
        app = e.task_app(k)
        in_ue = app == "unreal"
        if in_ue:
            target = ue_paths.ue_dir_for(self.project.root, e.dir)
            short = "in Unreal: " + target
        elif k == "CONCEPT":
            target = pc.ref_dir(e.dir)
            n = len(concept.paintings(e.dir))
            short = f"{n} painting{'s' if n != 1 else ''}" + (
                "  ·  " + os.path.basename(pc.concept_file(e.dir)) if e.work_file(k) else "")
        elif app == "files":
            target = pc.files_dir(e.dir, k)
            n = len(e.images())
            short = os.path.basename(target) + f" folder: {n} image{'s' if n != 1 else ''}"
        else:
            target = e.work_file(k)
            short = os.path.basename(target) if target else "no work file yet"
            if e.type == "environment" and k in pc.ENV_TASK_IDS:
                short += "  ·  sublevel " + ue_paths.env_sublevel(self.project.root, e.dir, k).rsplit("/", 1)[-1]
        name = label(f"<b>{e.task_code(k)}</b>&nbsp; {e.task_label(k)}"
                     f"&nbsp;&nbsp;<span style='color:#71717a'>{short}</span>", wrap=True)
        name.setToolTip(target or "No work file yet: Open creates it.")
        st = ChoiceCombo(status_choices())
        st.setToolTip("Task status. Not Started, Ready, In Progress, Review, Approved (or Retake: changes asked "
                      "for). The item's status is worked out from its tasks.")
        st.set_value(t.get("status", "not_started"))
        st.picked.connect(lambda v, k=k: self.actions.set_status([self.entity], k, v))
        us = ChoiceCombo(user_choices(self.project))
        us.setToolTip("Who works on this task.")
        us.set_value(t.get("assignee", ""))
        us.picked.connect(lambda v, k=k: self.actions.set_assignee([self.entity], k, v))
        open_btn = QPushButton("Open")
        open_btn.setObjectName("Primary")
        open_btn.setToolTip({"unreal": "Show the asset's folder in Unreal (starts Unreal if it is closed).",
                             "files": "Open the Images folder: put the finished images here (png, tga, jpg, bmp or tif)."}.get(
            app, "Open the work file in its app (it is made first if there is none yet)."))
        if k == "CONCEPT":
            mine = apps.concept_app(self.actions.settings.data)
            open_btn.setText(f"Open in {apps.app_label(mine)}")
            open_btn.setToolTip(
                f"Open your concept art in {apps.app_label(mine)} (your choice in Settings > Applications > Concept "
                "opens in). " + ("Opens <Name>_Concept.blend, a 3D base to paint over (made first if missing)."
                                 if mine == "blender" else "Several paintings: you pick one. None yet: a blank "
                                 "painting is made first.") + " More has the other apps.")
        if k == "IMAGES":
            open_btn.setText("Open folder")
        open_btn.clicked.connect(lambda _=False, k=k: self.actions.open_task(self.entity, k))
        ctl = QHBoxLayout()
        ctl.setSpacing(6)
        ctl.addWidget(st, 1)
        ctl.addWidget(us, 1)
        btns = QHBoxLayout()            # own row, so nothing is cut off in a narrow panel
        btns.setSpacing(6)
        btns.addWidget(open_btn)
        if e.type == "environment" and k in pc.ENV_TASK_IDS:
            open_btn.setText("Open in Blender")
            ue_btn = QPushButton("Open in Unreal")
            ue_btn.setToolTip("Open the environment's level in Unreal with every step; this step's sublevel is the "
                              "current one (new actors go into it).")
            ue_btn.clicked.connect(lambda _=False, k=k: self.actions.open_task(self.entity, k, "unreal"))
            btns.addWidget(ue_btn)
        publishes = (e.type == "asset" and k in pc.UE_TASKS) or k == "CONCEPT"
        if publishes:
            pub = QPushButton("Publish")
            pub.setToolTip(publish_tip(k, e.type))
            pub.setEnabled(bool(target) or k == "TEX")
            if k == "CONCEPT":
                pub.setEnabled(bool(concept.paintings(e.dir)))
            if k == "IMAGES":
                pub.setEnabled(bool(e.images()))
            pub.clicked.connect(lambda _=False, k=k: self.actions.publish_task(self.entity, k))
            btns.addWidget(pub)
        more = QPushButton("More")
        more.setToolTip("Other ways to open this task, its folder and its Export folder.")
        more.setMenu(self._task_menu(more, k, in_ue, target))
        btns.addWidget(more)
        btns.addStretch(1)
        box = QFrame()
        box.setObjectName("TaskRow")
        bl = QVBoxLayout(box)
        bl.setContentsMargins(10, 6, 8, 6)
        bl.setSpacing(4)
        bl.addWidget(name)
        bl.addLayout(ctl)
        bl.addLayout(btns)
        if publishes:
            stt = e.publish_status(k)
            pl = label(publish_line(stt), wrap=True)
            pl.setStyleSheet("font-size:9pt;")
            pl.setToolTip(f"<b>{publish.STATE_LABEL.get(stt, stt)}</b><br>{e.publish_tip(k)}<br><br>" + (
                          "Publish writes the chosen paintings' flattened images into the Ref folder (nothing goes to "
                          "Unreal).<br>" if k == "CONCEPT" else
                          "Publish exports this task's work into the asset's Export folder and imports it into your "
                          "Unreal. Check the Export folder in to share it.<br>") + "<br>".join(
                              f"<span style='color:{publish.STATE_COLOR[x]}'>●</span> {publish.STATE_LABEL[x]}"
                              for x in publish.STATES))
            bl.addWidget(pl)
        return box

    def _task_menu(self, parent, k, in_ue, target):
        e = self.entity
        menu = QMenu(parent)
        menu.setToolTipsVisible(True)
        prev, nxt = pc.next_step(e.dir, k, -1, e.data), pc.next_step(e.dir, k, 1, e.data)
        if prev:
            menu.addAction(f"Previous step: {e.task_label(prev)}", lambda: self.actions.open_task(self.entity, prev))
        if nxt:
            menu.addAction(f"Next step: {e.task_label(nxt)}", lambda: self.actions.open_task(self.entity, nxt))
        if prev or nxt:
            menu.addSeparator()
        if in_ue:
            menu.addAction("Show in Unreal", lambda: self.actions.open_task(self.entity, k))
            menu.addAction("Copy Unreal folder path", lambda: QGuiApplication.clipboard().setText(target))
            return menu
        if e.type == "environment" and k in pc.ENV_TASK_IDS:
            sub = ue_paths.env_sublevel(self.project.root, e.dir, k)
            menu.addAction("Open in Blender", lambda: self.actions.open_task(self.entity, k))
            a = menu.addAction("Open in Unreal (this step's sublevel)",
                               lambda: self.actions.open_task(self.entity, k, "unreal"))
            a.setToolTip("Opens the environment's level with every step; this step's sublevel is the current one.")
            menu.addAction("Use an existing level…", lambda: self.actions.choose_env_level(self.entity))
            menu.addAction("Copy sublevel path", lambda: QGuiApplication.clipboard().setText(sub))
            menu.addAction("Open folder", lambda: self._open_dir(self.entity.dir))
            return menu
        if k == "CONCEPT":
            mine = apps.concept_app(self.actions.settings.data)
            for a in apps.CONCEPT_APPS:
                act = menu.addAction(f"Open in {apps.app_label(a)}" + ("  (your default)" if a == mine else ""),
                                     lambda a=a: self.actions.open_task(self.entity, k, a))
                act.setToolTip("Opens <Name>_Concept.blend, a 3D base to paint over (made first if missing)."
                               if a == "blender" else f"Opens a painting in {apps.app_label(a)} (you pick one when "
                               "there are several; a blank one is made when there are none).")
            menu.addSeparator()
            for a in apps.PAINT_APPS:
                act = menu.addAction(f"New painting in {apps.app_label(a)}",
                                     lambda a=a: self.actions.open_painting(self.entity, a, new=True))
                act.setToolTip(f"Make a blank painting ({os.path.basename(concept.next_painting(e.dir))}) and open "
                               f"it in {apps.app_label(a)}.")
            menu.addSeparator()
            menu.addAction("Open Ref folder", lambda: self._open_dir(target))
            menu.addAction("Open folder", lambda: self._open_dir(self.entity.dir))
            return menu
        if e.task_app(k) == "files":
            menu.addAction("Open Images folder", lambda: self._open_dir(target))
        else:
            menu.addAction("Open in Blender", lambda: self.actions.open_task(self.entity, k))
        if k == "TEX":          # Painter is part of Texturing (Open in Painter in the Texturing file)
            menu.addAction("Open the Painter project", lambda: self.actions.open_task(self.entity, k, "painter"))
            menu.addAction("Open in Designer", lambda: self.actions.open_task(self.entity, k, "designer"))
            menu.addAction("Open my exported textures", lambda: self._open_dir(pc.tex_export_dir(self.entity.dir)))
        if k != "IMAGES":
            menu.addAction("Open folder",
                           lambda: self._open_dir(os.path.dirname(target) if target else self.entity.dir))
        if e.type == "asset" and k in pc.UE_TASKS:
            menu.addSeparator()
            exp_dir = pc.export_dir(e.dir)
            a = menu.addAction("Open Export folder", lambda: open_path(exp_dir))
            a.setEnabled(os.path.isdir(exp_dir))
            a = menu.addAction("Import into Unreal again",
                               lambda: self.actions.update_unreal_from_publish(self.entity, k))
            a.setToolTip("Import the files already in the Export folder into Unreal again, without exporting (the "
                         "open editor, else in the background).")
            a.setEnabled(e.publish_status(k) not in ("", "none"))
        if e.type == "asset" and k == "MDL" and not skeletal.problem(e.dir, e.data):
            menu.addSeparator()
            a = menu.addAction("Change to Skeletal Mesh…", lambda: self.actions.change_to_skeletal(self.entity))
            a.setToolTip("Makes this static mesh a skeletal mesh so it can be rigged and animated: adds the Rigging "
                         "and Animation tasks and renames SM_ to SK_. Its SM_ mesh in Unreal is not changed. You are "
                         "asked to confirm first.")
        return menu

    @staticmethod
    def _open_dir(d):
        os.makedirs(d, exist_ok=True)
        open_path(d)

    # ------------------------------------------------------------------ info / activity
    def _fill_files(self):
        e = self.entity
        lines = []
        for k, _t in e.tasks():
            if e.task_app(k) not in ("unreal", "files") and e.work_file(k):
                lines.append(f"{e.task_label(k)}: {os.path.basename(e.work_file(k))}")
        sets = e.texture_sets() if e.type == "asset" else {}
        if sets:
            lines.append("My texture exports: " + ", ".join(f"{k} ({'/'.join(sorted(v))})" for k, v in sets.items()))
        if e.task("IMAGES"):
            lines += [f"{os.path.basename(p)}: {images.texture_name(e.name, p)}" for p in e.images()]
            lines.append("Unreal: " + ue_paths.asset_ue_dir(self.project.root, e.dir))
        elif e.type == "asset":
            lines.append("Unreal: " + ue_paths.asset_ue_mesh(self.project.root, e.dir, e.data))
        self.files.setText("\n".join(lines) or "No files yet")

    def _fill_activity(self):
        self.activity.clear()
        for a in self.project.activity(100, self.entity.key):
            self.activity.addTopLevelItem(QTreeWidgetItem([fmt_time(a.get("time")),
                                                           self.project.user_name(a.get("user")),
                                                           describe_activity(a, short=True)]))

    def _save_info(self):
        tags = [t.strip() for t in self.tags.text().split(",") if t.strip()]
        self.actions.set_fields(self.entity, description=self.desc.toPlainText().strip(), tags=tags,
                                priority=self.priority.value() or None,
                                milestone=self.milestone.currentText().strip() or None)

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


def publish_tip(task, kind):
    if task == "CONCEPT":
        return ("Publish concept paintings: pick which, and each one's flattened image is written into the Ref folder "
                "as <painting name>.png. Nothing goes to Unreal.")
    if task == "IMAGES":
        return ("Publish the images: each one in the Images folder is imported into your Unreal as a texture. An image "
                "published before updates the same texture, so everything that uses it keeps working. Check the Export "
                "folder in to share it.")
    what = {"MDL": "the mesh (the Low collection, or the Blockout as a placeholder while Low is empty)",
            "RIG": "the skeletal mesh", "ANIM": "the animations",
            "TEX": "the mesh with the Texturing file's materials and every texture they use (before the "
                   "Texturing file exists: your exported Painter textures)"}.get(task, "it")
    return (f"Publish {what}: checks it, exports it into the asset's Export folder and imports it into your Unreal. "
            "Check the Export folder in to share it. If a check fails nothing changes and the reason is shown.")


ACTION_TEXT = {"status": "changed status", "assign": "assigned", "note": "wrote a note on", "create": "created",
               "edit": "edited", "open": "opened", "delete": "deleted", "publish": "published"}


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


def publish_line(state, tip=""):
    """One line of HTML: a coloured dot and what the publish state means, plus when / who (from tip)."""
    if not state:
        return ""
    col = publish.STATE_COLOR.get(state, "#a1a1aa")
    text = (tip or publish.STATE_LABEL.get(state, state)).replace("<", "&lt;")
    return f"<span style='color:{col}'>●</span> <span style='color:#a1a1aa'>{text}</span>"


def describe_activity(a, short=False, project=None):
    """One plain sentence (without who/when): "Crate Modeling: In Progress → Review"."""
    key = a.get("entity", "")
    if key.startswith("issue:"):
        key = "issue " + key[6:]
    ent = "" if short else (key if key.startswith("issue ") else key.split("/")[-1]) + " "
    tid = a.get("task") or ""
    tl = pc.TASK_LABELS.get(tid) or (pc.env_task(tid)[1] if tid in pc.ENV_TASK_IDS else tid)
    task = f"{tl} " if tid else ""
    act = a.get("action")
    who = (lambda uid: project.user_name(uid) or uid) if project else (lambda uid: uid)
    if act == "status":
        frm, to = a.get("from", ""), a.get("to", "")
        lab = pc.STATUS_LABEL
        f = lab.get(frm) or ISSUE_STATUS_LABEL.get(frm, frm)
        t = lab.get(to) or ISSUE_STATUS_LABEL.get(to, to)
        head = f"{ent}{task}".strip()
        return (f"{head}: " if head else "status: ") + f"{f} → {t}"
    if act == "assign":
        return f"{ent}{task}assigned to {who(a.get('to')) or 'nobody'}"
    if act == "publish":
        part = (a.get("to") or "").lower()
        return f"published {ent}{part or task}".strip() + (f": {a['text']}" if a.get("text") else "")
    if act == "note":
        return f"note on {ent}{task}".strip() + f": \u201c{a.get('text', '')}\u201d"
    txt = f": {a['text']}" if a.get("text") else ""
    return f"{ACTION_TEXT.get(act, act)} {ent}{task}".strip() + txt