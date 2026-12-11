"""VFX mode: the Shots page (shot -> effect -> task tracker) and its detail panel."""
import os
from datetime import datetime

from PySide6.QtCore import QDate, QEvent, QRect, QSize, Qt, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPainterPath
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QDateEdit, QDoubleSpinBox, QFileDialog, QFormLayout, QFrame, QScrollArea,
                               QGridLayout, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMenu, QMessageBox,
                               QPlainTextEdit, QPushButton, QSpinBox, QStyle, QStyledItemDelegate, QTabWidget,
                               QToolButton, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

from ..core import pipeline_core as pc
from ..core.shots import TASK_THUMB_FILE
from ..core.util import open_path
from .detail import NotesWidget, describe_activity, fmt_time
from .widgets import ChoiceCombo, Pill, button, label, paint_pill, pill_width, status_choices, status_key_button, status_tip, user_choices

ObjRole = Qt.UserRole + 1
SortRole = Qt.UserRole + 2
StatusRole = Qt.UserRole + 3

TASK_COL0 = 2
COLS = ["Shot / Effect", "Status"] + [t[3] for t in pc.SHOT_TASKS] + ["Frames", "Due", "Assignees", "Updated"]
COL_FRAMES, COL_DUE, COL_USERS, COL_UPDATED = (TASK_COL0 + len(pc.SHOT_TASKS) + i for i in range(4))
DUE_CHOICES = [("overdue", "Overdue"), ("week", "Due in 7 days"), ("set", "Has a due date"), ("none", "No due date")]


def frames_text(shot):
    first, last, fps, _o = shot.frame_range()
    bits = []
    if first is not None and last is not None:
        bits.append(f"{first}-{last}")
    if fps:
        bits.append(f"{fps:g} fps")
    return "  ".join(bits)


def due_text(shot):
    days = shot.days_left()
    if days is None:
        return ""
    if shot.status() in ("delivered", "omitted"):
        return shot.due[:10]
    if days < 0:
        return f"{shot.due[:10]}  ({-days} d late)"
    if days == 0:
        return f"{shot.due[:10]}  (today)"
    return f"{shot.due[:10]}  ({days} d)"


class SortItem(QTreeWidgetItem):
    def __lt__(self, other):
        tree = self.treeWidget()
        col = tree.sortColumn() if tree else 0
        a, b = self.data(col, SortRole), other.data(col, SortRole)
        if a is None or b is None:
            return self.text(col).lower() < other.text(col).lower()
        try:
            return a < b
        except TypeError:
            return str(a) < str(b)


# ---------------------------------------------------------------------------
# Delegates
# ---------------------------------------------------------------------------
def _draw_thumb(p, rect, pm):
    p.save()
    p.setRenderHint(QPainter.Antialiasing)
    path = QPainterPath()
    path.addRoundedRect(rect, 4, 4)
    p.setClipPath(path)
    p.fillRect(rect, QColor("#27272a"))
    if pm:
        spm = pm.scaled(rect.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation)
        p.drawPixmap(rect.x() + (rect.width() - spm.width()) // 2, rect.y() + (rect.height() - spm.height()) // 2, spm)
    p.restore()


class NameDelegate(QStyledItemDelegate):
    """Thumbnail + name + one muted line."""

    def __init__(self, thumbs, parent=None):
        super().__init__(parent)
        self.thumbs = thumbs

    def sizeHint(self, option, index):
        obj = index.data(ObjRole)
        return QSize(260, 62 if obj is not None and obj.type == "shot" else 46)

    def paint(self, p, option, index):
        obj = index.data(ObjRole)
        if obj is None:
            return super().paint(p, option, index)
        p.save()
        if option.state & QStyle.State_Selected:
            p.fillRect(option.rect, QColor("#3a3a42"))
        r = option.rect
        shot = obj.type == "shot"
        tw, th = (96, 54) if shot else (64, 36)
        tr = QRect(r.x() + 4, r.y() + (r.height() - th) // 2, tw, th)
        _draw_thumb(p, tr, self.thumbs.get(obj))
        x = tr.right() + 10
        w = max(10, r.right() - x - 4)
        f = p.font()
        f.setBold(True)
        p.setFont(f)
        p.setPen(QColor("#e4e4e7"))
        top = r.y() + (r.height() - 38) // 2
        p.drawText(QRect(x, top, w, 18), Qt.AlignLeft | Qt.AlignVCenter,
                   p.fontMetrics().elidedText(obj.code if shot else obj.name, Qt.ElideRight, w))
        f.setBold(False)
        p.setFont(f)
        p.setPen(QColor("#a1a1aa"))
        p.drawText(QRect(x, top + 20, w, 18), Qt.AlignLeft | Qt.AlignVCenter,
                   p.fontMetrics().elidedText(index.data(Qt.UserRole + 10) or "", Qt.ElideRight, w))
        p.restore()


class PillDelegate(QStyledItemDelegate):
    """Status pill. Task columns show the short code (IP, REV…), the Status column the label."""

    def __init__(self, short, parent=None):
        super().__init__(parent)
        self.short = short

    def paint(self, p, option, index):
        if option.state & QStyle.State_Selected:
            p.fillRect(option.rect, QColor("#3a3a42"))
        sid = index.data(StatusRole)
        if not sid:
            return
        txt = pc.STATUS_CODE.get(sid, sid).upper() if self.short else pc.STATUS_LABEL.get(sid, sid)
        w = min(pill_width(p, txt), option.rect.width() - 6)
        r = QRect(option.rect.x() + (option.rect.width() - w) // 2 if self.short else option.rect.x() + 4,
                  option.rect.center().y() - 9, w, 18)
        paint_pill(p, r, txt, pc.STATUS_COLOR.get(sid, "#6b7280"))


# ---------------------------------------------------------------------------
# Shots page
# ---------------------------------------------------------------------------
class ShotsPage(QWidget):
    selection_changed = Signal(object)        # Shot | Effect | None
    open_requested = Signal(object)           # Effect (double click)
    new_requested = Signal(object)            # Shot to add an effect to, or None
    bulk_status = Signal(list, str, str)      # effects, task ("" = every task), status
    bulk_assign = Signal(list, str, str)      # effects, task ("" = every task), user

    def __init__(self, thumbs, parent=None):
        super().__init__(parent)
        self.thumbs = thumbs
        self.project = None
        self._expanded = set()           # shots the user opened (all start collapsed)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        bar = QHBoxLayout()
        self.search = QLineEdit(placeholderText="Search shot, effect, description, tag…")
        self.search.setClearButtonEnabled(True)
        self.search.setMinimumWidth(200)
        self.search.textChanged.connect(self._apply_filter)
        bar.addWidget(self.search, 2)
        self.f_seq = ChoiceCombo([], allow_any="All sequences")
        self.f_status = ChoiceCombo(status_choices(pc.MODE_VFX), allow_any="Any status")
        self.f_task = ChoiceCombo([(t[0], f"{t[1]} task") for t in pc.SHOT_TASKS], allow_any="Any task")
        self.f_tstatus = ChoiceCombo(status_choices(pc.MODE_VFX), allow_any="Any task status")
        self.f_user = ChoiceCombo([], allow_any="Anyone")
        self.f_due = ChoiceCombo(DUE_CHOICES, allow_any="Any due date")
        for w in (self.f_seq, self.f_status, self.f_task, self.f_tstatus, self.f_user, self.f_due):
            w.picked.connect(self._apply_filter)
            bar.addWidget(w)
        self.search.setToolTip("Type to show only shots and effects whose code, name, description or tag "
                               "contains this text. Matching shots open up automatically.")
        self.f_seq.setToolTip("Show one sequence only (the letters before the shot number).")
        self.f_status.setToolTip("Show effects with this overall status.")
        self.f_task.setToolTip("Pick a task, then a task status, to find e.g. every effect whose FX task is in Review.")
        self.f_tstatus.setToolTip("Show effects where the chosen task (or any task) has this status.")
        self.f_user.setToolTip("Show only work assigned to this person.")
        self.f_due.setToolTip("Show shots due soon or already late.")
        bar.addWidget(status_key_button(lambda: pc.MODE_VFX, self))
        new_btn = QToolButton(text="+ New Shot / Effect")
        new_btn.setToolTip("Add a new shot from a plate, or a new effect to an existing shot. "
                           "Creates the folders and the first files for you.")
        new_btn.clicked.connect(lambda: self.new_requested.emit(None))
        bar.addWidget(new_btn)
        lay.addLayout(bar)

        self.tree = QTreeWidget()
        self.tree.setColumnCount(len(COLS))
        self.tree.setHeaderLabels(COLS)
        hdr = self.tree.headerItem()
        for i, t in enumerate(pc.SHOT_TASKS):
            hdr.setToolTip(TASK_COL0 + i, t[1])
        self.tree.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.tree.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.tree.setUniformRowHeights(False)
        self.tree.setAlternatingRowColors(True)
        self.tree.setSortingEnabled(True)
        self.tree.sortByColumn(0, Qt.AscendingOrder)
        self.tree.setIndentation(14)
        self.tree.setItemDelegateForColumn(0, NameDelegate(thumbs, self.tree))
        self.tree.setItemDelegateForColumn(1, PillDelegate(False, self.tree))
        short = PillDelegate(True, self.tree)
        for i in range(len(pc.SHOT_TASKS)):
            self.tree.setItemDelegateForColumn(TASK_COL0 + i, short)
        h = self.tree.header()
        h.setSectionResizeMode(QHeaderView.Interactive)
        h.setStretchLastSection(True)
        self.tree.setColumnWidth(0, 260)
        self.tree.setColumnWidth(1, 104)
        for i in range(len(pc.SHOT_TASKS)):
            self.tree.setColumnWidth(TASK_COL0 + i, 50)
        self.tree.setColumnWidth(COL_FRAMES, 160)
        self.tree.setColumnWidth(COL_DUE, 150)
        self.tree.setColumnWidth(COL_USERS, 120)
        self.tree.setContextMenuPolicy(Qt.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._menu)
        self.tree.itemSelectionChanged.connect(lambda: self.selection_changed.emit(self.current()))
        self.tree.itemDoubleClicked.connect(self._double)
        self.tree.itemCollapsed.connect(lambda it: self._filtering or self._expanded.discard(it.data(0, ObjRole).key))
        self.tree.itemExpanded.connect(lambda it: self._filtering or self._expanded.add(it.data(0, ObjRole).key))
        self._filtering = False
        self.tree.viewport().installEventFilter(self)
        thumbs.changed.connect(self.tree.viewport().update)
        lay.addWidget(self.tree)
        self.count = label("", "Muted")
        lay.addWidget(self.count)

    # ------------------------------------------------------------------ data
    def set_project(self, project):
        self.project = project
        cur = self.current()
        cur_key = cur.key if cur else None
        scroll = self.tree.verticalScrollBar().value()
        seqs = sorted({s.sequence for s in project.shots.values() if s.sequence})
        self.f_seq.set_choices([(q, q) for q in seqs], allow_any="All sequences")
        self.f_user.set_choices(user_choices(project, None), allow_any="Anyone")
        self.tree.setSortingEnabled(False)
        self.tree.clear()
        for shot in project.shots.values():
            top = self._item(shot)
            self.tree.addTopLevelItem(top)
            for e in shot.effects:
                top.addChild(self._item(e))
            top.setExpanded(shot.key in self._expanded)
        self.tree.setSortingEnabled(True)
        self._apply_filter()
        if cur_key:
            self.select_key(cur_key, scroll=False)
        self.tree.verticalScrollBar().setValue(scroll)

    def _item(self, obj):
        it = SortItem()
        p = self.project
        it.setData(0, ObjRole, obj)
        st = obj.status()
        if obj.type == "shot":
            n = len(obj.effects)
            sub = [f"{n} effect{'s' if n != 1 else ''}"] + ([", ".join(obj.plates())] if obj.plates() else [])
            if obj.description:
                sub.append(obj.description.splitlines()[0])
            it.setData(0, SortRole, obj.code.lower())
            for i, t in enumerate(pc.SHOT_TASKS):
                sts = [e.task(t[0]).get("status", "not_started") for e in obj.effects]
                if sts:
                    roll = pc.rollup_status(sts)
                    it.setData(TASK_COL0 + i, StatusRole, roll)
                    it.setData(TASK_COL0 + i, SortRole, pc.STATUS_IDS.index(roll))
                    it.setToolTip(TASK_COL0 + i, status_tip(roll, f"{t[1]} (all effects)")
                                  + "<br><i>Worked out from this task on every effect in the shot.</i>")
            first, last, fps, _o = obj.frame_range()
            it.setText(COL_FRAMES, frames_text(obj))
            it.setData(COL_FRAMES, SortRole, (last - first + 1) if first is not None and last is not None else -1)
            it.setText(COL_DUE, due_text(obj))
            days = obj.days_left()
            it.setData(COL_DUE, SortRole, obj.due or "9999")
            if days is not None and days < 0 and st not in ("delivered", "omitted"):
                it.setForeground(COL_DUE, QColor("#ef4444"))
            elif days is not None and days <= 7 and st not in ("delivered", "omitted"):
                it.setForeground(COL_DUE, QColor("#f59e0b"))
            it.setToolTip(0, f"<b>{obj.code}</b><br>{obj.description}<br>{obj.dir}<br>"
                             "<i>Click the arrow (or double-click) to show its effects. "
                             "Select an effect to see and open its tasks.</i>")
        else:
            assigned = [p.user_name(u) for u in obj.assignees()]
            sub = [obj.description.splitlines()[0] if obj.description else ("Not tracked yet: status from files"
                                                                              if not obj.has_json else "")]
            if obj.assets():
                sub.insert(0, f"{len(obj.assets())} asset(s)")
            it.setData(0, SortRole, obj.name.lower())
            for i, t in enumerate(pc.SHOT_TASKS):
                task = obj.task(t[0])
                s = task.get("status", "not_started")
                it.setData(TASK_COL0 + i, StatusRole, s)
                it.setData(TASK_COL0 + i, SortRole, pc.STATUS_IDS.index(s) if s in pc.STATUS_IDS else 0)
                who = p.user_name(task.get("assignee", ""))
                f = obj.latest_file(t[0])
                it.setToolTip(TASK_COL0 + i, status_tip(s, t[1]) + f"<br>Assigned to: {who or 'nobody yet'}"
                              + (f"<br>File: {os.path.basename(f)}" if f else "<br>No file yet")
                              + ("<br><i>Guessed from the files: nobody has set it in GM's Screen yet.</i>"
                                 if task.get("derived") and s != "not_started" else ""))
            it.setText(COL_USERS, ", ".join(assigned))
            it.setToolTip(0, f"<b>{obj.name}</b><br>{obj.description}<br>{obj.dir}<br>"
                             "<i>Select it to see its tasks on the right. Open tasks from there.</i>")
        it.setData(0, Qt.UserRole + 10, "  ·  ".join(x for x in sub if x))
        it.setData(1, StatusRole, st)
        it.setToolTip(1, status_tip(st) + "<br><i>Overall status, worked out from the tasks.</i>")
        it.setData(1, SortRole, pc.STATUS_IDS.index(st) if st in pc.STATUS_IDS else 0)
        if obj.type == "shot":
            it.setText(COL_USERS, ", ".join(p.user_name(u) for u in obj.assignees()))
        it.setText(COL_UPDATED, fmt_time(obj.updated))
        it.setData(COL_UPDATED, SortRole, obj.updated or "")
        return it

    # ------------------------------------------------------------------ filter
    def _effect_matches(self, e):
        if self.f_status.value() and e.status() != self.f_status.value():
            return False
        tasks = e.tasks()
        if self.f_task.value():
            tasks = [(k, t) for k, t in tasks if k == self.f_task.value()]
        if self.f_tstatus.value() and not any(t.get("status") == self.f_tstatus.value() for _, t in tasks):
            return False
        if self.f_user.value() and not any(t.get("assignee") == self.f_user.value() for _, t in tasks):
            return False
        return True

    def _shot_matches(self, s):
        if self.f_seq.value() and s.sequence != self.f_seq.value():
            return False
        due = self.f_due.value()
        days = s.days_left()
        open_ = s.status() not in ("delivered", "omitted")
        if due == "overdue" and not (days is not None and days < 0 and open_):
            return False
        if due == "week" and not (days is not None and days <= 7 and open_):
            return False
        if due == "set" and days is None:
            return False
        if due == "none" and days is not None:
            return False
        return True

    def _text_hit(self, words, *texts):
        hay = " ".join(t for t in texts if t).lower()
        return all(w in hay for w in words)

    def _apply_filter(self, *_):
        words = self.search.text().lower().split()
        effect_filters = any(w.value() for w in (self.f_status, self.f_task, self.f_tstatus, self.f_user))
        shown_shots = shown_effects = 0
        for i in range(self.tree.topLevelItemCount()):
            top = self.tree.topLevelItem(i)
            s = top.data(0, ObjRole)
            shot_ok = self._shot_matches(s)
            shot_text = self._text_hit(words, s.code, s.description, " ".join(s.tags), s.sequence)
            any_child = False
            for j in range(top.childCount()):
                ch = top.child(j)
                e = ch.data(0, ObjRole)
                ok = shot_ok and self._effect_matches(e) and (
                    shot_text or self._text_hit(words, e.name, e.description, " ".join(e.tags)))
                ch.setHidden(not ok)
                any_child = any_child or ok
                shown_effects += ok
            if effect_filters or (words and not shot_text):
                visible = any_child
            else:
                visible = shot_ok and (shot_text or any_child)
                if self.f_status.value() and not s.effects:
                    visible = visible and s.status() == self.f_status.value()
            top.setHidden(not visible)
            shown_shots += visible
            # A search or filter that matches effects opens their shot; clearing it restores what you had open.
            self._filtering = True
            top.setExpanded(bool(visible and (words or effect_filters) and any_child) or s.key in self._expanded)
            self._filtering = False
        total = self.tree.topLevelItemCount()
        self.count.setText(f"{shown_shots} of {total} shots, {shown_effects} effects shown")

    def filter_assignee(self, uid):
        self.f_user.set_value(uid)
        self._apply_filter()

    # ------------------------------------------------------------------ selection
    def selected(self):
        return [it.data(0, ObjRole) for it in self.tree.selectedItems()]

    def selected_effects(self):
        out = []
        for o in self.selected():
            if o.type == "effect":
                out.append(o)
            else:
                out += [e for e in o.effects if e not in out]
        return out

    def current(self):
        it = self.tree.currentItem()
        sel = self.tree.selectedItems()
        if it is not None and it in sel:
            return it.data(0, ObjRole)
        return sel[0].data(0, ObjRole) if sel else None

    def select_key(self, key, scroll=True):
        for i in range(self.tree.topLevelItemCount()):
            top = self.tree.topLevelItem(i)
            for it in [top] + [top.child(j) for j in range(top.childCount())]:
                if it.data(0, ObjRole).key == key:
                    if it.parent():
                        it.parent().setExpanded(True)
                    self.tree.clearSelection()
                    self.tree.setCurrentItem(it)
                    it.setSelected(True)
                    if scroll:
                        self.tree.scrollToItem(it)
                    return True
        return False

    def _double(self, it, _col):
        """Double-click opens or closes a shot's effect list. Tasks open only from the task list on the right."""
        if it.childCount():
            it.setExpanded(not it.isExpanded())

    def eventFilter(self, obj, ev):
        # A click on empty space clears the selection (and the panel on the right).
        if obj is self.tree.viewport() and ev.type() == QEvent.MouseButtonPress and \
                not self.tree.itemAt(ev.position().toPoint()):
            self.tree.clearSelection()
        return super().eventFilter(obj, ev)

    def _menu(self, pos):
        objs = self.selected()
        if not objs or not self.project:
            return
        effects = self.selected_effects()
        m = QMenu(self)
        if effects:
            sm = m.addMenu(f"Set status ({len(effects)} effect{'s' if len(effects) != 1 else ''})")
            am = m.addMenu(f"Assign ({len(effects)} effect{'s' if len(effects) != 1 else ''})")
            for tid, tlabel in [("", "All tasks")] + [(t[0], t[1]) for t in pc.SHOT_TASKS]:
                tm = sm.addMenu(tlabel)
                for sid, lbl, _c, _col in pc.VFX_STATUSES:
                    tm.addAction(lbl, lambda t=tid, s=sid: self.bulk_status.emit(effects, t, s))
                um = am.addMenu(tlabel)
                for uid, name, _c in user_choices(self.project):
                    um.addAction(name, lambda t=tid, u=uid: self.bulk_assign.emit(effects, t, u))
            m.addAction("Mark delivered", lambda: self.bulk_status.emit(effects, "", "delivered"))
            m.addSeparator()
        o = objs[0]
        shot = o if o.type == "shot" else o.shot
        m.addAction(f"New effect in {shot.code}…", lambda: self.new_requested.emit(shot))
        m.addAction("Open shot folder", lambda: open_path(shot.dir))
        if shot.has_source:
            m.addAction("Open Source folder", lambda: open_path(shot.source_dir))
        if o.type == "effect":
            m.addAction("Open effect folder", lambda: open_path(o.dir))
        m.exec(self.tree.viewport().mapToGlobal(pos))


# ---------------------------------------------------------------------------
# Detail panel
# ---------------------------------------------------------------------------
class ThumbLabel(QLabel):
    def __init__(self, w, h, parent=None):
        super().__init__(parent)
        self.setFixedSize(w, h)
        self.setAlignment(Qt.AlignCenter)
        self.setStyleSheet("background:#27272a; border-radius:6px;")

    def show_pixmap(self, pm):
        if pm is None:
            self.clear()
            return
        self.setPixmap(pm.scaled(self.width(), self.height(), Qt.KeepAspectRatio, Qt.SmoothTransformation))


class ShotDetail(QWidget):
    """Shot: effects, source files, notes, info. Effect: tasks, versions, assets (breakdown), notes, info."""

    def __init__(self, actions, thumbs, parent=None):
        super().__init__(parent)
        self.actions = actions
        self.thumbs = thumbs
        self.project = None
        self.obj = None
        self._tab_memory = {}
        self._shown_key = None
        self._task_thumbs = []       # (ThumbLabel, sources) in the Tasks tab, updated when thumbnails arrive
        self.setMinimumWidth(460)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 0, 0, 0)
        head = QHBoxLayout()
        self.thumb = ThumbLabel(224, 126)
        self.thumb.setContextMenuPolicy(Qt.CustomContextMenu)
        self.thumb.customContextMenuRequested.connect(self._thumb_menu)
        self.thumb.setToolTip("Right-click to set or clear the thumbnail")
        head.addWidget(self.thumb)
        info = QVBoxLayout()
        self.title = label("", "Title")
        self.title.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.status = Pill()
        self.meta = label("", "Muted", wrap=True)
        self.meta.setTextInteractionFlags(Qt.TextSelectableByMouse)
        info.addWidget(self.title)
        r = QHBoxLayout()
        r.addWidget(self.status)
        r.addStretch(1)
        info.addLayout(r)
        info.addWidget(self.meta)
        info.addStretch(1)
        head.addLayout(info, 1)
        lay.addLayout(head)
        self.btns = QHBoxLayout()
        lay.addLayout(self.btns)
        self.tabs = QTabWidget()
        self.tabs.currentChanged.connect(self._tab_changed)
        lay.addWidget(self.tabs, 1)
        self.empty = label("Select a shot or an effect on the left to see its tasks, files and notes.", "Muted",
                           wrap=True)
        self.empty.setAlignment(Qt.AlignCenter)
        lay.addWidget(self.empty, 1)
        thumbs.changed.connect(self._thumbs_changed)
        self._set_empty(True)

    def _set_empty(self, empty):
        """Nothing selected: only a short hint (no greyed-out leftovers of the last selection)."""
        for w in (self.thumb, self.title, self.status, self.meta, self.tabs):
            w.setVisible(not empty)
        self.empty.setVisible(empty)

    # ------------------------------------------------------------------ build
    def _clear_layout(self, lay):
        while lay.count():
            it = lay.takeAt(0)
            w = it.widget()
            if w:
                w.setParent(None)
                w.deleteLater()

    def _tab_changed(self, i):
        if self.obj is not None and i >= 0 and not getattr(self, "_building", False):
            self._tab_memory[self.obj.type] = self.tabs.tabText(i)

    def _view_key(self, project, obj):
        """Everything the panel shows for obj: when it did not change, the panel is not rebuilt (so a re-read of
        the project does not wipe text being typed)."""
        if obj is None:
            return None
        common = (obj.type, obj.key, repr(obj.data), repr(sorted(project.users.items())),
                  [(n.get("time"), n.get("text"), n.get("author")) for n in project.notes(obj.key)],
                  [repr(a) for a in project.activity(100, obj.key)])
        if obj.type == "shot":
            return common + (repr(sorted(obj.info.items())), [(e.name, repr(e.data), e.status()) for e in obj.effects],
                             obj.source_entries(), obj.thumbnail_sources(), obj.has_source)
        s = obj.shot
        assets = [(k, a.status() if a else None) for k in obj.assets() for a in [project.assets.get(k)]]
        return common + (repr(s.data), repr(sorted(s.info.items())), obj.has_delivery, assets,
                         [(t, obj.versions(t), obj.task_thumbnail_sources(t)) for t in pc.SHOT_TASK_IDS],
                         [obj.file_info(p) for t in pc.SHOT_TASK_IDS for _v, p in obj.versions(t)])

    def show_obj(self, project, obj, force=False):
        key = self._view_key(project, obj) if project is not None else None
        if not force and obj is not None and key == self._shown_key:
            self.project, self.obj = project, obj      # same content: keep the widgets
            return
        self._shown_key = key
        self.project, self.obj = project, obj
        self._set_empty(obj is None)
        self._building = True
        self._task_thumbs = []
        try:
            self._clear_layout(self.btns)
            while self.tabs.count():
                w = self.tabs.widget(0)
                self.tabs.removeTab(0)
                w.deleteLater()
            if obj is None:
                self.title.setText("")
                self.meta.setText("Select a shot or an effect")
                self.status.set("", "#27272a")
                self.thumb.clear()
                return
            if obj.type == "shot":
                self._show_shot(obj)
            else:
                self._show_effect(obj)
            want = self._tab_memory.get(obj.type)
            for i in range(self.tabs.count()):
                if self.tabs.tabText(i) == want:
                    self.tabs.setCurrentIndex(i)
        finally:
            self._building = False

    def _thumbs_changed(self):
        if self.obj is not None:
            self.thumb.show_pixmap(self.thumbs.get(self.obj))
        for th, sources in self._task_thumbs:
            try:
                th.show_pixmap(self.thumbs.from_sources(sources, placeholder_ok=False))
            except RuntimeError:       # label already deleted
                pass

    def _header(self, title, status, lines):
        self.title.setText(title)
        self.status.set(pc.STATUS_LABEL.get(status, status), pc.STATUS_COLOR.get(status, "#6b7280"))
        self.status.setToolTip(status_tip(status) + '<br><i>Overall status, worked out from the tasks.</i>')
        self.meta.setText("<br>".join(x for x in lines if x))
        self.thumb.show_pixmap(self.thumbs.get(self.obj))

    def _btn(self, text, fn, tip="", primary=False):
        b = button(text, fn, primary=primary, tip=tip)
        self.btns.addWidget(b)
        return b

    # ------------------------------------------------------------------ shot
    def _show_shot(self, s):
        p = self.project
        first, last, fps, origin = s.frame_range()
        lines = [f"Sequence {s.sequence}  ·  {len(s.effects)} effect(s)"]
        fr = []
        if first is not None and last is not None:
            fr.append(f"Frames {first}-{last} ({last - first + 1})")
        if fps:
            fr.append(f"{fps:g} fps")
        if s.info.get("width"):
            fr.append(f"{s.info['width']}×{s.info['height']}")
        if fr:
            lines.append("  ·  ".join(fr) + (f"  <span style='color:#71717a'>(from {origin})</span>" if origin else ""))
        if s.plates():
            lines.append("Plates: " + ", ".join(s.plates()))
        if s.due:
            days = s.days_left()
            color = "#ef4444" if days is not None and days < 0 and s.status() not in ("delivered", "omitted") else "#a1a1aa"
            lines.append(f"<span style='color:{color}'>Due {due_text(s)}</span>")
        if s.data.get("created"):
            lines.append(f"Created {fmt_time(s.data.get('created'))} by {p.user_name(s.data.get('created_by', ''))}")
        self._header(s.code, s.status(), lines)
        self._btn("New Effect…", lambda: self.actions.new_shot(s), primary=True)
        self._btn("Open Folder", lambda: open_path(s.dir))
        if s.has_source:
            self._btn("Open Source", lambda: open_path(s.source_dir))
        if s.ref():
            self._btn("Play Ref", lambda: open_path(s.ref()), tip=os.path.basename(s.ref()))
        self.btns.addStretch(1)

        # Effects
        eff = QTreeWidget()
        eff.setHeaderLabels(["Effect", "Status", "Assignees", "Updated"])
        eff.setRootIsDecorated(False)
        eff.setColumnWidth(0, 170)
        for e in s.effects:
            st = e.status()
            it = QTreeWidgetItem([e.name, pc.STATUS_LABEL.get(st, st), ", ".join(p.user_name(u) for u in e.assignees()),
                                  fmt_time(e.updated)])
            it.setForeground(1, QColor(pc.STATUS_COLOR.get(st, "#a1a1aa")))
            it.setData(0, Qt.UserRole, e.key)
            eff.addTopLevelItem(it)
        eff.itemDoubleClicked.connect(lambda it, _c: self.actions.goto_entity(it.data(0, Qt.UserRole)))
        self.tabs.addTab(eff, "Effects")

        # Source
        src = QTreeWidget()
        src.setHeaderLabels(["Source item", "Kind", "Modified"])
        src.setRootIsDecorated(False)
        src.setColumnWidth(0, 260)
        tracks = {os.path.normcase(v) for v in s.track_dirs().values()}
        refs = {os.path.normcase(v) for v in s.refs().values()}
        entries = s.source_entries()          # read by the scan: no disk access here
        names = [en.name for en in entries]
        for en in entries:
            n = en.name
            path = os.path.join(s.source_dir, n)
            key = os.path.normcase(path)
            if key in tracks:
                kind = "Track (newest)"
            elif pc.TRACK_DIR_RE.match(n):
                kind = "Track (older)"
            elif key in refs:
                kind = "Ref movie"
            elif en.is_dir:
                kind = "Folder"
            else:
                kind = os.path.splitext(n)[1].lstrip(".").upper() or "File"
            try:
                mod = fmt_time(datetime.fromtimestamp(en.mtime).isoformat())
            except (OSError, OverflowError, ValueError):
                mod = ""
            it = QTreeWidgetItem([n, kind, mod])
            it.setData(0, Qt.UserRole, path)
            it.setToolTip(0, path)
            src.addTopLevelItem(it)
        if not names:
            src.addTopLevelItem(QTreeWidgetItem(["(Source is empty)", "", ""]))
        src.itemDoubleClicked.connect(lambda it, _c: it.data(0, Qt.UserRole) and open_path(it.data(0, Qt.UserRole)))
        self.tabs.addTab(src, "Source")

        notes = NotesWidget()
        notes.load(p, s.key, [])
        self.tabs.addTab(notes, "Notes")
        self.tabs.addTab(self._shot_info(s), "Info")
        self.tabs.addTab(self._activity(s.key), "Activity")

    def _shot_info(self, s):
        w = QWidget()
        f = QFormLayout(w)
        desc = QPlainTextEdit(s.description)
        desc.setFixedHeight(80)
        due_on = QCheckBox("Due date")
        due = QDateEdit()
        due.setCalendarPopup(True)
        due.setDisplayFormat("yyyy-MM-dd")
        d = s.due_date()
        due_on.setChecked(bool(d))
        due.setDate(QDate(d.year, d.month, d.day) if d else QDate.currentDate().addDays(14))
        due.setEnabled(bool(d))
        due_on.toggled.connect(due.setEnabled)
        first, last, fps, _o = s.frame_range()
        override = QCheckBox("Set frame range / fps here (instead of the track)")
        override.setChecked(s.data.get("frame_in") is not None)
        f_in = QSpinBox(minimum=-100000, maximum=1000000)
        f_out = QSpinBox(minimum=-100000, maximum=1000000)
        f_fps = QDoubleSpinBox(minimum=1, maximum=240, decimals=3)
        f_in.setValue(first if first is not None else 1001)
        f_out.setValue(last if last is not None else 1100)
        f_fps.setValue(fps or 24)
        for x in (f_in, f_out, f_fps):
            x.setEnabled(override.isChecked())
            override.toggled.connect(x.setEnabled)
        tags = QLineEdit(", ".join(s.tags), placeholderText="comma separated")
        seq = QLineEdit(s.data.get("sequence", ""), placeholderText=f"{s.sequence} (from the shot code)")

        def save():
            fields = {"description": desc.toPlainText().strip(),
                      "due": due.date().toString("yyyy-MM-dd") if due_on.isChecked() else "",
                      "tags": [t.strip() for t in tags.text().split(",") if t.strip()],
                      "sequence": seq.text().strip() or None}
            if override.isChecked():
                fields.update(frame_in=f_in.value(), frame_out=f_out.value(), fps=round(f_fps.value(), 3))
            else:
                fields.update(frame_in=None, frame_out=None, fps=None)
            self.actions.set_fields(s, **fields)

        f.addRow("Description", desc)
        f.addRow(due_on, due)
        f.addRow("", override)
        rr = QHBoxLayout()
        rr.addWidget(f_in)
        rr.addWidget(QLabel("to"))
        rr.addWidget(f_out)
        rr.addWidget(QLabel("fps"))
        rr.addWidget(f_fps)
        f.addRow("Frames", rr)
        f.addRow("Sequence", seq)
        f.addRow("Tags", tags)
        f.addRow("", button("Save", save, primary=True))
        f.addRow("", label("Saved in shot.json in the shot folder (shared with the team).", "Muted"))
        return w

    # ------------------------------------------------------------------ effect
    def _show_effect(self, e):
        p = self.project
        s = e.shot
        first, last, fps, _o = s.frame_range()
        lines = [f"Shot {s.code}" + (f"  ·  frames {first}-{last}" if first is not None and last is not None else "")
                 + (f"  ·  {fps:g} fps" if fps else "")]
        who = [p.user_name(u) for u in e.assignees()]
        if who:
            lines.append("Assigned: " + ", ".join(who))
        if s.due:
            lines.append(f"Due {due_text(s)}")
        if not e.has_json:
            lines.append("<span style='color:#f59e0b'>Not tracked yet: statuses come from the files until you set one.</span>")
        elif e.data.get("created"):
            lines.append(f"Created {fmt_time(e.data.get('created'))} by {p.user_name(e.data.get('created_by', ''))}")
        self._header(f"{s.code} / {e.name}", e.status(), lines)
        self._btn("Open Folder", lambda: open_path(e.dir))
        delivery = os.path.join(e.dir, "Delivery")
        if e.has_delivery:
            self._btn("Open Delivery", lambda: open_path(delivery))
        self._btn("Mark Delivered", lambda: self.actions.mark_delivered([e]),
                  tip="Set every task (except omitted ones) to Delivered")
        self.btns.addStretch(1)

        self.tabs.addTab(self._tasks_tab(e), "Tasks")
        self.tabs.addTab(self._versions_tab(e), "Versions")
        self.tabs.addTab(self._assets_tab(e), "Assets")
        notes = NotesWidget()
        notes.load(p, e.key, [t[0] for t in pc.SHOT_TASKS])
        self.tabs.addTab(notes, "Notes")
        self.tabs.addTab(self._effect_info(e), "Info")
        self.tabs.addTab(self._activity(e.key), "Activity")

    def _tasks_tab(self, e):
        w = QWidget()
        outer = QVBoxLayout(w)
        outer.setContentsMargins(0, 6, 0, 0)
        g = QVBoxLayout()
        g.setSpacing(6)
        for row, t in enumerate(pc.SHOT_TASKS):
            tid, tlabel, _rel, _code, app = t
            task = e.task(tid)
            th = ThumbLabel(80, 45)
            sources = e.task_thumbnail_sources(tid)
            th.show_pixmap(self.thumbs.from_sources(sources, placeholder_ok=False))
            self._task_thumbs.append((th, sources))
            th.setContextMenuPolicy(Qt.CustomContextMenu)
            th.customContextMenuRequested.connect(lambda pos, tid=tid, th=th: self._task_thumb_menu(e, tid, th, pos))
            th.setToolTip("Task thumbnail: newest render in Output, else the work file preview.\nRight-click to set one.")
            latest = e.latest_file(tid)
            m = pc.SHOT_VERSION_RE.search(latest or "")
            short = (f"v{m.group(1)}" if m else os.path.basename(latest)) if latest else "no file yet"
            derived = " <span style='color:#f59e0b'>(from files)</span>" if task.get("derived") and task["status"] != "not_started" else ""
            name = label(f"<b>{tlabel}</b>{derived}&nbsp;&nbsp;<span style='color:#71717a'>{short}</span>", wrap=True)
            name.setToolTip(latest or pc.shot_task_dir(e.dir, tid))
            st = ChoiceCombo(status_choices(pc.MODE_VFX))
            st.setToolTip("Task status. Not Started → Ready → In Progress → Review → Approved → Delivered "
                          "(or Retake: changes asked for).")
            st.set_value(task.get("status", "not_started"))
            st.picked.connect(lambda v, tid=tid: self.actions.set_status([self.obj], tid, v))
            us = ChoiceCombo(user_choices(self.project))
            us.setToolTip("Who works on this task")
            us.set_value(task.get("assignee", ""))
            us.picked.connect(lambda v, tid=tid: self.actions.set_assignee([self.obj], tid, v))
            open_btn = QPushButton("Open")
            open_btn.setObjectName("Primary")
            open_btn.setToolTip(("Open the latest file" if latest else "Create the first version and open it")
                                + (" in Nuke" if app == "nuke" else " in Blender"))
            open_btn.clicked.connect(lambda _=False, tid=tid: self.actions.open_shot_task(self.obj, tid))
            menu = QMenu(self)
            menu.addAction("Open latest", lambda tid=tid: self.actions.open_shot_task(self.obj, tid))
            menu.addAction("Open task folder", lambda tid=tid: self._open_dir(pc.shot_task_dir(e.dir, tid)))
            menu.addAction("Open Output folder",
                           lambda tid=tid: self._open_dir(os.path.join(pc.shot_task_dir(e.dir, tid), pc.OUTPUT_DIR)))
            menu.addSeparator()
            menu.addAction("Check in to Plastic…", lambda tid=tid, lbl=t[1]: self.actions.check_in_task(
                e, tid, [pc.shot_task_dir(e.dir, tid), os.path.join(e.dir, pc.EFFECT_JSON)], f"{e.key} {lbl}"))
            menu.addAction("Set thumbnail from image…", lambda tid=tid, th=th: self._set_task_thumb(e, tid))
            more = QPushButton("More")
            more.setToolTip("Check in to Plastic, task folders, Output folder and thumbnail")
            more.setMenu(menu)
            # Two lines per task so nothing is cut off in a narrow panel.
            box = QFrame()
            box.setObjectName("TaskRow")
            box.setStyleSheet("#TaskRow { background: #232327; border-radius: 6px; }")
            h = QHBoxLayout(box)
            h.setContentsMargins(8, 6, 8, 6)
            h.addWidget(th, 0, Qt.AlignTop)
            col = QVBoxLayout()
            col.setSpacing(4)
            col.addWidget(name)
            ctl = QHBoxLayout()
            ctl.setSpacing(6)
            ctl.addWidget(st, 1)
            ctl.addWidget(us, 1)
            ctl.addWidget(open_btn)
            ctl.addWidget(more)
            col.addLayout(ctl)
            h.addLayout(col, 1)
            g.addWidget(box)
        outer.addLayout(g)
        outer.addStretch(1)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setWidget(w)
        return scroll

    def _open_dir(self, d):
        os.makedirs(d, exist_ok=True)
        open_path(d)

    def _versions_tab(self, e):
        tree = QTreeWidget()
        tree.setHeaderLabels(["File", "Modified", "Size"])
        tree.setColumnWidth(0, 300)
        for t in pc.SHOT_TASKS:
            vs = e.versions(t[0])
            top = QTreeWidgetItem([f"{t[1]}  ({len(vs)})", "", ""])
            tree.addTopLevelItem(top)
            for _v, path in reversed(vs):
                info = e.file_info(path)          # from the scan
                try:
                    mod = fmt_time(datetime.fromtimestamp(info[0]).isoformat()) if info else ""
                    size = f"{info[1] / 1e6:.1f} MB" if info else ""
                except (OSError, OverflowError, ValueError):
                    mod, size = "", ""
                it = QTreeWidgetItem([os.path.basename(path), mod, size])
                it.setData(0, Qt.UserRole, (path, t[0]))
                it.setToolTip(0, path)
                top.addChild(it)
            top.setExpanded(bool(vs))
        tree.itemDoubleClicked.connect(lambda it, _c: it.data(0, Qt.UserRole) and self.actions.open_file(
            it.data(0, Qt.UserRole)[0], self.obj, it.data(0, Qt.UserRole)[1]))
        return tree

    def _assets_tab(self, e):
        w = QWidget()
        v = QVBoxLayout(w)
        v.addWidget(label("Library assets used in this effect (the breakdown). Their files are in "
                          "Assets/<Type>/<Asset>.", "Muted", wrap=True))
        tree = QTreeWidget()
        tree.setHeaderLabels(["Asset", "Type", "Status"])
        tree.setRootIsDecorated(False)
        tree.setColumnWidth(0, 200)
        tree.setSelectionMode(QAbstractItemView.ExtendedSelection)
        for key in e.assets():
            a = self.project.assets.get(key)
            if a:
                st = a.status()
                it = QTreeWidgetItem([a.name, a.type_label(), pc.STATUS_LABEL.get(st, st)])
                it.setForeground(2, QColor(pc.STATUS_COLOR.get(st, "#a1a1aa")))
            else:
                it = QTreeWidgetItem([os.path.basename(key), "", "missing"])
                it.setForeground(2, QColor("#ef4444"))
            it.setData(0, Qt.UserRole, key)
            it.setToolTip(0, key)
            tree.addTopLevelItem(it)
        tree.itemDoubleClicked.connect(lambda it, _c: self.actions.goto_entity(it.data(0, Qt.UserRole)))
        v.addWidget(tree, 1)
        row = QHBoxLayout()
        row.addWidget(button("Add assets…", lambda: self.actions.cast_dialog(e)))
        row.addWidget(button("Remove", lambda: [k for k in (i.data(0, Qt.UserRole) for i in tree.selectedItems())]
                             and self.actions.uncast(e, [i.data(0, Qt.UserRole) for i in tree.selectedItems()])))
        row.addStretch(1)
        v.addLayout(row)
        return w

    def _effect_info(self, e):
        w = QWidget()
        f = QFormLayout(w)
        desc = QPlainTextEdit(e.description)
        desc.setFixedHeight(90)
        tags = QLineEdit(", ".join(e.tags), placeholderText="comma separated")
        f.addRow("Description", desc)
        f.addRow("Tags", tags)
        f.addRow("", button("Save", lambda: self.actions.set_fields(
            e, description=desc.toPlainText().strip(),
            tags=[t.strip() for t in tags.text().split(",") if t.strip()]), primary=True))
        f.addRow("", label("Saved in effect.json in the effect folder (shared with the team).", "Muted"))
        f.addRow("Folder", label(e.dir, "Muted", wrap=True))
        return w

    def _activity(self, key):
        t = QTreeWidget()
        t.setHeaderLabels(["Time", "Who", "What"])
        t.setRootIsDecorated(False)
        t.setColumnWidth(0, 130)
        for a in self.project.activity(100, key):
            t.addTopLevelItem(QTreeWidgetItem([fmt_time(a.get("time")), self.project.user_name(a.get("user")),
                                               describe_activity(a, short=True)]))
        return t

    # ------------------------------------------------------------------ thumbnails
    def _thumb_menu(self, pos):
        if self.obj is None:
            return
        m = QMenu(self)
        target = self.obj.dir
        if self.obj.type == "effect":
            m.addAction("(The effect shows its newest task thumbnail)").setEnabled(False)
        else:
            m.addAction("Set thumbnail from image…", lambda: self._save_thumb(os.path.join(target, pc.THUMBNAIL_FILE)))
            if self.obj.has_custom_thumb:
                m.addAction("Clear custom thumbnail (use the ref movie)",
                            lambda: self._remove(os.path.join(target, pc.THUMBNAIL_FILE)))
        m.exec(self.thumb.mapToGlobal(pos))

    def _task_thumb_menu(self, e, tid, th, pos):
        m = QMenu(self)
        m.addAction("Set thumbnail from image…", lambda: self._set_task_thumb(e, tid))
        sources = e.task_thumbnail_sources(tid)
        if sources and os.path.basename(sources[0][1]).lower() == TASK_THUMB_FILE:
            custom = sources[0][1]
            m.addAction("Clear custom thumbnail", lambda: self._remove(custom))
        m.exec(th.mapToGlobal(pos))

    def _set_task_thumb(self, e, tid):
        self._save_thumb(os.path.join(pc.shot_task_dir(e.dir, tid), TASK_THUMB_FILE))

    def _save_thumb(self, dst):
        path, _ = QFileDialog.getOpenFileName(self, "Thumbnail image", os.path.dirname(dst),
                                              "Images (*.png *.jpg *.jpeg *.tga *.bmp *.webp *.tif *.tiff)")
        if not path:
            return
        img = QImage(path)
        if img.isNull():
            QMessageBox.warning(self, "Thumbnail", "Could not read that image.")
            return
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        img.scaled(640, 640, Qt.KeepAspectRatio, Qt.SmoothTransformation).save(dst)
        self.actions.refresh()

    def _remove(self, path):
        try:
            os.remove(path)
        except OSError:
            pass
        self.actions.refresh()
