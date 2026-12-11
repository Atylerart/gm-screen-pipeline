from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import (QComboBox, QGridLayout, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QProgressBar,
                               QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

from ..core import pipeline_core as pc
from .detail import ago, describe_activity, fmt_time


def activity_item(project, a, new=False):
    """Tree row for an activity entry: When (relative, exact on hover) · Who · What; click goes to the item."""
    it = QTreeWidgetItem([ago(a.get("time")), project.user_name(a.get("user")) or a.get("user", ""),
                          describe_activity(a, project=project)])
    it.setToolTip(0, fmt_time(a.get("time")))
    it.setToolTip(2, describe_activity(a, project=project) + "\n\nClick to go to it.")
    it.setData(0, Qt.UserRole, a.get("entity", ""))
    if new:
        f = QFont()
        f.setBold(True)
        for c in range(3):
            it.setFont(c, f)
    return it
from .widgets import card, label


class StatCard(QWidget):
    def __init__(self, title, color="#e4e4e7"):
        super().__init__()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.value = QLabel("0")
        self.value.setStyleSheet(f"font-size:22pt; font-weight:700; color:{color};")
        self.title = label(title, "Muted")
        lay.addWidget(self.value)
        lay.addWidget(self.title)


class Dashboard(QWidget):
    goto_entity = Signal(str)
    goto_issue = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._mode = None
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.heading = label("", "Title")
        lay.addWidget(self.heading)
        stats = QHBoxLayout()
        self.stats = []
        for _ in range(7):
            sc = StatCard("")
            c = card(sc)
            self.stats.append((sc, c))
            stats.addWidget(c)
        lay.addLayout(stats)

        self.grid = QGridLayout()
        self.progress = QWidget()
        self.progress_lay = QGridLayout(self.progress)
        self.progress_lay.setColumnStretch(1, 1)
        self.progress_title = label("", "H2")
        self.c_progress = card(self.progress_title, self.progress)
        self.my = self._tree(["Item", "Task", "Status", "Updated"])
        self.my.itemClicked.connect(self._open)
        self.c_my = card(label("My open work", "H2"), self.my)
        self.review = self._tree(["Item", "Task", "Assignee", "Updated"])
        self.review.itemClicked.connect(self._open)
        self.c_review = card(label("Waiting for review", "H2"), self.review)
        self.due = self._tree(["Shot", "Due", "Status"])
        self.due.header().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        self.due.header().setSectionResizeMode(2, QHeaderView.ResizeToContents)
        self.due.itemClicked.connect(self._open)
        self.c_due = card(label("Due soon and overdue", "H2"), self.due)
        self.act = self._tree(["When", "Who", "What"])
        self.act.header().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self.act.header().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        self.act.header().setSectionResizeMode(2, QHeaderView.Stretch)
        self.act.itemClicked.connect(self._open)
        self.act_title = label("Recent activity", "H2")
        self.c_act = card(self.act_title, self.act)
        self.last_seen = ""          # set by the main window: when you last had this project open
        lay.addLayout(self.grid, 1)

    def _layout(self, vfx):
        if self._mode == vfx:
            return
        self._mode = vfx
        for c in (self.c_progress, self.c_my, self.c_review, self.c_due, self.c_act):
            self.grid.removeWidget(c)
        for r in range(3):
            self.grid.setRowStretch(r, 0)
        if vfx:
            self.grid.addWidget(self.c_progress, 0, 0)
            self.grid.addWidget(self.c_my, 0, 1)
            self.grid.addWidget(self.c_due, 1, 0)
            self.grid.addWidget(self.c_review, 1, 1)
            self.grid.addWidget(self.c_act, 2, 0, 1, 2)
            rows = 3
        else:
            self.grid.addWidget(self.c_progress, 0, 0)
            self.grid.addWidget(self.c_my, 0, 1)
            self.grid.addWidget(self.c_review, 1, 0)
            self.grid.addWidget(self.c_act, 1, 1)
            rows = 2
        self.c_due.setVisible(vfx)
        for r in range(rows):
            self.grid.setRowStretch(r, 1)

    @staticmethod
    def _tree(headers):
        t = QTreeWidget()
        t.setHeaderLabels(headers)
        t.setRootIsDecorated(False)
        t.header().setSectionResizeMode(0, QHeaderView.Stretch)
        t.header().setStretchLastSection(False)
        return t

    def _open(self, item, _c):
        key = item.data(0, Qt.UserRole)
        if key and key.startswith("issue:"):
            self.goto_issue.emit(key[6:])
        elif key:
            self.goto_entity.emit(key)

    def _set_stats(self, values):
        for i, (sc, c) in enumerate(self.stats):
            if i < len(values):
                title, value, color = values[i]
                sc.title.setText(title)
                sc.value.setText(str(value))
                sc.value.setStyleSheet(f"font-size:22pt; font-weight:700; color:{color};")
                c.show()
            else:
                c.hide()

    def _progress(self, groups):
        while self.progress_lay.count():
            w = self.progress_lay.takeAt(0).widget()
            if w:
                w.setParent(None)
                w.deleteLater()
        for row, (name, (a, n)) in enumerate(sorted(groups.items())):
            bar = QProgressBar()
            bar.setMaximum(max(n, 1))
            bar.setValue(a)
            bar.setTextVisible(False)
            bar.setFixedHeight(8)
            self.progress_lay.addWidget(label(name), row, 0)
            self.progress_lay.addWidget(bar, row, 1)
            self.progress_lay.addWidget(label(f"{a}/{n}", "Muted"), row, 2)
        self.progress_lay.setRowStretch(self.progress_lay.rowCount(), 1)

    def refresh(self, project):
        self.heading.setText(f"{project.name}" + ("  ·  VFX" if project.vfx else ""))
        self._layout(project.vfx)
        if project.vfx:
            self._refresh_vfx(project)
        else:
            self._refresh_game(project)
        self.act.clear()
        acts = project.activity(60)
        me = project.user_id
        new = [a for a in acts if self.last_seen and a.get("time", "") > self.last_seen and a.get("user") != me]
        if new:
            self.act_title.setText(f"Since you were last here ({len(new)} change{'s' if len(new) != 1 else ''} "
                                   "by the team, in bold)")
        else:
            self.act_title.setText("Recent activity")
        self.act_title.setToolTip("What the team did. Click a row to go to that item.")
        for a in acts:
            self.act.addTopLevelItem(activity_item(project, a, a in new))

    def _fill_my_review(self, project, tasks, label_of):
        """tasks: [(name, key, task_label, task dict)]."""
        me = project.user_id
        self.my.clear()
        for name, key, tl, t in sorted(tasks, key=lambda x: x[3].get("updated", ""), reverse=True):
            if t.get("assignee") == me and t.get("status") not in ("approved", "delivered", "omitted"):
                it = QTreeWidgetItem([name, tl, pc.STATUS_LABEL.get(t.get("status"), ""), fmt_time(t.get("updated"))])
                it.setData(0, Qt.UserRole, key)
                self.my.addTopLevelItem(it)
        self.review.clear()
        for name, key, tl, t in tasks:
            if t.get("status") == "review":
                it = QTreeWidgetItem([name, tl, project.user_name(t.get("assignee", "")), fmt_time(t.get("updated"))])
                it.setData(0, Qt.UserRole, key)
                self.review.addTopLevelItem(it)

    def _refresh_game(self, project):
        ents = list(project.assets.values()) + list(project.envs.values())
        tasks = [(e, k, t) for e in ents for k, t in e.tasks() if t.get("status") != "omitted"]
        issues = project.cached_issues()
        appr = sum(1 for _, _, t in tasks if t.get("status") == "approved")
        self._set_stats([
            ("Assets", len(project.assets), "#e4e4e7"),
            ("Environments", len(project.envs), "#e4e4e7"),
            ("Tasks approved", f"{appr}/{len(tasks)}", pc.STATUS_COLOR["approved"]),
            ("Waiting for review", sum(1 for _, _, t in tasks if t.get("status") == "review"), pc.STATUS_COLOR["review"]),
            ("Retakes", sum(1 for _, _, t in tasks if t.get("status") == "retake"), pc.STATUS_COLOR["retake"]),
            ("Open issues", sum(1 for i in issues if i.get("status") not in ("done", "canceled")), "#8b5cf6"),
        ])
        self.progress_title.setText("Progress by category (approved tasks)")
        by_cat = {}
        for e, k, t in tasks:
            c = by_cat.setdefault(pc.category(e.category)[1] if e.type == "asset" else "Environments", [0, 0])
            c[1] += 1
            c[0] += t.get("status") == "approved"
        self._progress(by_cat)
        self._fill_my_review(project, [(e.name, e.key, e.task_label(k) if e.type == "environment" else k, t)
                                       for e, k, t in tasks], None)
        me = project.user_id
        for i in issues:
            if i.get("assignee") == me and i.get("status") not in ("done", "canceled"):
                it = QTreeWidgetItem([f"{i['key']} {i.get('title', '')}", "Dev", i.get("status", ""), fmt_time(i.get("updated"))])
                it.setData(0, Qt.UserRole, "issue:" + i["key"])
                self.my.addTopLevelItem(it)

    def _refresh_vfx(self, project):
        effects = list(project.effects.values())
        etasks = [(e, k, t) for e in effects for k, t in e.tasks() if t.get("status") != "omitted"]
        atasks = [(a, k, t) for a in project.assets.values() for k, t in a.tasks() if t.get("status") != "omitted"]
        all_t = [t for _, _, t in etasks + atasks]
        done = sum(1 for t in all_t if t.get("status") in ("approved", "delivered"))
        delivered = sum(1 for e in effects if e.status() == "delivered")
        overdue = [s for s in project.shots.values() if s.days_left() is not None and s.days_left() < 0
                   and s.status() not in ("delivered", "omitted")]
        self._set_stats([
            ("Shots", len(project.shots), "#e4e4e7"),
            ("Effects", len(effects), "#e4e4e7"),
            ("Assets", len(project.assets), "#e4e4e7"),
            ("Tasks approved", f"{done}/{len(all_t)}", pc.STATUS_COLOR["approved"]),
            ("Waiting for review", sum(1 for t in all_t if t.get("status") == "review"), pc.STATUS_COLOR["review"]),
            ("Effects delivered", f"{delivered}/{len(effects)}", pc.STATUS_COLOR["delivered"]),
            ("Overdue shots", len(overdue), pc.STATUS_COLOR["retake"] if overdue else "#e4e4e7"),
        ])
        self.progress_title.setText("Progress by sequence (approved or delivered tasks)")
        by_seq = {}
        for e, k, t in etasks:
            c = by_seq.setdefault(e.shot.sequence or "?", [0, 0])
            c[1] += 1
            c[0] += t.get("status") in ("approved", "delivered")
        if atasks:
            c = by_seq.setdefault("Assets", [0, 0])
            for _a, _k, t in atasks:
                c[1] += 1
                c[0] += t.get("status") in ("approved", "delivered")
        self._progress(by_seq)
        tl = {t[0]: t[1] for t in pc.SHOT_TASKS}
        rows = [(e.key, e.key, tl.get(k, k), t) for e, k, t in etasks] + \
               [(a.name, a.key, a.task_label(k), t) for a, k, t in atasks]
        self._fill_my_review(project, rows, None)
        self.due.clear()
        soon = [s for s in project.shots.values() if s.days_left() is not None and s.days_left() <= 7
                and s.status() not in ("delivered", "omitted")]
        for s in sorted(soon, key=lambda s: s.due):
            days = s.days_left()
            when = f"{s.due[:10]}  ({-days} d late)" if days < 0 else (f"{s.due[:10]}  (today)" if days == 0
                                                                     else f"{s.due[:10]}  ({days} d)")
            st = s.status()
            it = QTreeWidgetItem([s.code, when, pc.STATUS_LABEL.get(st, st)])
            if days < 0:
                it.setForeground(1, QColor("#ef4444"))
            it.setData(0, Qt.UserRole, s.key)
            self.due.addTopLevelItem(it)


class ActivityPage(QWidget):
    goto_entity = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.project = None
        self._rows = []
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(label("Activity", "Title"))
        bar = QHBoxLayout()
        self.search = QLineEdit(placeholderText="Search (item, task, note text…)")
        self.search.setClearButtonEnabled(True)
        self.search.setToolTip("Show only entries containing this text")
        self.search.textChanged.connect(self._fill)
        self.who = QComboBox()
        self.who.setToolTip("Show only what one person did")
        self.who.currentIndexChanged.connect(self._fill)
        self.kind = QComboBox()
        for text, key in (("Everything", ""), ("Status changes", "status"), ("Notes", "note"),
                          ("Assignments", "assign"), ("Created / deleted", "create,delete"),
                          ("Opened files", "open")):
            self.kind.addItem(text, key)
        self.kind.setToolTip("Show only one kind of change")
        self.kind.currentIndexChanged.connect(self._fill)
        bar.addWidget(self.search, 2)
        bar.addWidget(self.who)
        bar.addWidget(self.kind)
        lay.addLayout(bar)
        self.tree = Dashboard._tree(["When", "Who", "What"])
        self.tree.header().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self.tree.header().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        self.tree.header().setSectionResizeMode(2, QHeaderView.Stretch)
        self.tree.setToolTip("Click a row to go to that item")
        self.tree.itemClicked.connect(lambda it, _c: it.data(0, Qt.UserRole) and
                                      self.goto_entity.emit(it.data(0, Qt.UserRole)))
        lay.addWidget(self.tree)

    def refresh(self, project):
        self.project = project
        self._rows = project.activity(1000)
        cur = self.who.currentData()
        self.who.blockSignals(True)
        self.who.clear()
        self.who.addItem("Anyone", "")
        for uid in sorted({a.get("user", "") for a in self._rows if a.get("user")},
                          key=lambda u: (project.user_name(u) or u).lower()):
            self.who.addItem(project.user_name(uid) or uid, uid)
        i = self.who.findData(cur)
        self.who.setCurrentIndex(max(i, 0))
        self.who.blockSignals(False)
        self._fill()

    def _fill(self, *_):
        if self.project is None:
            return
        text = self.search.text().strip().lower()
        who = self.who.currentData() or ""
        kinds = [k for k in (self.kind.currentData() or "").split(",") if k]
        self.tree.clear()
        for a in self._rows:
            if who and a.get("user") != who:
                continue
            if kinds and a.get("action") not in kinds:
                continue
            if text and text not in (describe_activity(a, project=self.project) + " " + a.get("entity", "")).lower():
                continue
            self.tree.addTopLevelItem(activity_item(self.project, a))
