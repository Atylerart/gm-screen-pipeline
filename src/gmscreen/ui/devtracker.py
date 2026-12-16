"""Dev tracker for code work: issues with list and board (kanban) views. Jira / Linear conventions."""
from PySide6.QtCore import QMimeData, Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QAbstractItemView, QButtonGroup, QComboBox, QDialog, QDialogButtonBox,
                               QFormLayout, QHBoxLayout, QHeaderView, QLineEdit, QListWidget,
                               QListWidgetItem, QMessageBox, QPlainTextEdit, QSplitter, QStackedWidget,
                               QTableWidget, QTableWidgetItem, QToolButton, QVBoxLayout, QWidget)

from ..core.store import (ISSUE_COLORS, ISSUE_PRIORITIES, ISSUE_PRIORITY_LABEL, ISSUE_STATUS_LABEL,
                              ISSUE_STATUSES, ISSUE_TYPE_LABEL, ISSUE_TYPES)
from .detail import NotesWidget
from .widgets import ChoiceCombo, FlowLayout, label, user_choices

PRIORITY_ORDER = [p[0] for p in ISSUE_PRIORITIES]


class IssueDialog(QDialog):
    def __init__(self, project, issue=None, parent=None):
        super().__init__(parent)
        self.project = project
        self.issue = dict(issue) if issue else None
        self.setWindowTitle(f"{issue['key']}  {issue.get('title', '')}" if issue else "New Issue")
        self.resize(860, 620)
        root = QHBoxLayout(self)
        split = QSplitter()
        left = QWidget()
        lay = QVBoxLayout(left)
        form = QFormLayout()
        i = issue or {}
        self.title = QLineEdit(i.get("title", ""))
        self.title.setPlaceholderText("Short summary")
        self.type = ChoiceCombo(ISSUE_TYPES)
        self.type.set_value(i.get("type", "task"))
        self.status = ChoiceCombo(ISSUE_STATUSES)
        self.status.set_value(i.get("status", "backlog"))
        self.priority = ChoiceCombo(ISSUE_PRIORITIES)
        self.priority.set_value(i.get("priority", "none"))
        self.assignee = ChoiceCombo(user_choices(project))
        self.assignee.set_value(i.get("assignee", ""))
        self.milestone = QComboBox(editable=True)
        self.milestone.addItems([""] + project.milestones())
        self.milestone.setCurrentText(i.get("milestone", ""))
        self.labels = QLineEdit(", ".join(i.get("labels", [])))
        self.labels.setPlaceholderText("comma separated, e.g. gameplay, ui, tools")
        self.assets = QLineEdit(", ".join(i.get("assets", [])))
        self.assets.setPlaceholderText("linked asset names, comma separated")
        from PySide6.QtWidgets import QCompleter
        comp = QCompleter(sorted({a.name for a in project.assets.values()}))
        comp.setCaseSensitivity(Qt.CaseInsensitive)
        self.assets.setCompleter(comp)
        self.desc = QPlainTextEdit(i.get("description", ""))
        self.desc.setPlaceholderText("Description (Markdown). Steps to reproduce, acceptance criteria…")
        form.addRow("Title", self.title)
        form.addRow("Type", self.type)
        form.addRow("Status", self.status)
        form.addRow("Priority", self.priority)
        form.addRow("Assignee", self.assignee)
        form.addRow("Milestone", self.milestone)
        form.addRow("Labels", self.labels)
        form.addRow("Assets", self.assets)
        lay.addLayout(form)
        lay.addWidget(self.desc, 1)
        bb = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        if issue:
            d = bb.addButton("Delete", QDialogButtonBox.DestructiveRole)
            d.clicked.connect(self._delete)
        bb.accepted.connect(self._save)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        split.addWidget(left)
        if issue:
            right = QWidget()
            rl = QVBoxLayout(right)
            rl.addWidget(label("Comments", "H2"))
            notes = NotesWidget()
            notes.task_combo.hide()
            notes.load(project, "issue:" + issue["key"])
            rl.addWidget(notes)
            split.addWidget(right)
            split.setSizes([520, 340])
        root.addWidget(split)
        self.deleted = False

    def _save(self):
        if not self.title.text().strip():
            QMessageBox.warning(self, "Issue", "Title is required.")
            return
        fields = {"title": self.title.text().strip(), "type": self.type.value(), "status": self.status.value(),
                  "priority": self.priority.value(), "assignee": self.assignee.value(),
                  "milestone": self.milestone.currentText().strip(),
                  "labels": [x.strip() for x in self.labels.text().split(",") if x.strip()],
                  "assets": [x.strip() for x in self.assets.text().split(",") if x.strip()],
                  "description": self.desc.toPlainText()}
        if self.issue:
            changed = [k for k, v in fields.items() if self.issue.get(k) != v]
            self.issue.update(fields)
            self.project.save_issue(self.issue, ", ".join(changed))
        else:
            self.issue = self.project.new_issue(**fields)
        self.accept()

    def _delete(self):
        if QMessageBox.question(self, "Delete issue", f"Delete {self.issue['key']}?") == QMessageBox.Yes:
            self.project.delete_issue(self.issue["key"])
            self.deleted = True
            self.accept()


class BoardColumn(QListWidget):
    moved = Signal(str, str)   # key, new status

    def __init__(self, status, parent=None):
        super().__init__(parent)
        self.status = status
        self.setDragEnabled(True)
        self.setAcceptDrops(True)
        self.setDropIndicatorShown(True)
        self.setDragDropMode(QAbstractItemView.DragDrop)
        self.setDefaultDropAction(Qt.MoveAction)
        self.setObjectName("Board")
        self.setWordWrap(True)

    def mimeTypes(self):
        return ["text/plain"]

    def mimeData(self, items):
        m = QMimeData()
        m.setText(items[0].data(Qt.UserRole) if items else "")
        return m

    def dragEnterEvent(self, e):
        e.acceptProposedAction() if e.mimeData().hasText() else e.ignore()

    def dragMoveEvent(self, e):
        e.acceptProposedAction() if e.mimeData().hasText() else e.ignore()

    def dropEvent(self, e):
        key = e.mimeData().text()
        e.setDropAction(Qt.CopyAction)   # the board is rebuilt; don't let Qt remove the source item
        e.accept()
        if key:
            self.moved.emit(key, self.status)


class DevTracker(QWidget):
    changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.project = None
        self.issues = []
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        bar = FlowLayout()
        self.search = QLineEdit(placeholderText="Search issues…")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self.refresh_views)
        self.f_type = ChoiceCombo(ISSUE_TYPES, allow_any="All types")
        self.f_status = ChoiceCombo(ISSUE_STATUSES, allow_any="Open (not done/canceled)")
        self.f_prio = ChoiceCombo(ISSUE_PRIORITIES, allow_any="Any priority")
        self.f_user = ChoiceCombo([], allow_any="Anyone")
        self.f_ms = ChoiceCombo([], allow_any="All milestones")
        for w in (self.f_type, self.f_status, self.f_prio, self.f_user, self.f_ms):
            w.picked.connect(self.refresh_views)
        bar.addWidget(self.search, 2)
        for w in (self.f_type, self.f_status, self.f_prio, self.f_user, self.f_ms):
            bar.addWidget(w)
        self.b_list = QToolButton(text="List", checkable=True, checked=True)
        self.b_board = QToolButton(text="Board", checkable=True)
        g = QButtonGroup(self)
        g.addButton(self.b_list)
        g.addButton(self.b_board)
        self.b_list.toggled.connect(lambda on: self.stack.setCurrentIndex(0 if on else 1))
        new = QToolButton(text="+ New Issue")
        new.clicked.connect(self.new_issue)
        bar.addWidget(self.b_list)
        bar.addWidget(self.b_board)
        bar.addWidget(new)
        lay.addLayout(bar)

        self.stack = QStackedWidget()
        self.table = QTableWidget(0, 8)
        self.table.setHorizontalHeaderLabels(["Key", "Title", "Type", "Status", "Priority", "Assignee",
                                              "Milestone", "Labels"])
        self.table.verticalHeader().hide()
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSortingEnabled(True)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.table.cellDoubleClicked.connect(lambda r, c: self.edit_issue(self.table.item(r, 0).text()))
        self.stack.addWidget(self.table)
        board = QWidget()
        bl = QHBoxLayout(board)
        bl.setContentsMargins(0, 0, 0, 0)
        self.columns = {}
        for sid, lbl, color in ISSUE_STATUSES:
            col = QWidget()
            cl = QVBoxLayout(col)
            cl.setContentsMargins(0, 0, 0, 0)
            head = label(f"<span style='color:{color}'>●</span> <b>{lbl}</b>")
            cl.addWidget(head)
            lw = BoardColumn(sid)
            lw.moved.connect(self._moved)
            lw.itemDoubleClicked.connect(lambda it: self.edit_issue(it.data(Qt.UserRole)))
            cl.addWidget(lw)
            self.columns[sid] = (lw, head, lbl, color)
            bl.addWidget(col)
        self.stack.addWidget(board)
        lay.addWidget(self.stack)

    def set_project(self, project):
        self.project = project
        self.f_user.set_choices([(u, n, c) for u, n, c in user_choices(project, None)], allow_any="Anyone")
        self.reload()

    def reload(self):
        if not self.project:
            return
        self.issues = self.project.issues()
        self.f_ms.set_choices([(m, m) for m in self.project.milestones()], allow_any="All milestones")
        self.refresh_views()

    def _filtered(self, board=False):
        out = []
        q = self.search.text().lower().split()
        for i in self.issues:
            hay = " ".join([i["key"], i.get("title", ""), i.get("description", ""), " ".join(i.get("labels", [])),
                            " ".join(i.get("assets", []))]).lower()
            if q and not all(w in hay for w in q):
                continue
            if self.f_type.value() and i.get("type") != self.f_type.value():
                continue
            st = self.f_status.value()
            if st and i.get("status") != st:
                continue
            if not st and not board and i.get("status") in ("done", "canceled"):
                continue
            if self.f_prio.value() and i.get("priority") != self.f_prio.value():
                continue
            if self.f_user.value() and i.get("assignee") != self.f_user.value():
                continue
            if self.f_ms.value() and i.get("milestone") != self.f_ms.value():
                continue
            out.append(i)
        return out

    def refresh_views(self, *_):
        rows = self._filtered()
        self.table.setSortingEnabled(False)
        self.table.setRowCount(len(rows))
        for r, i in enumerate(rows):
            vals = [i["key"], i.get("title", ""), ISSUE_TYPE_LABEL.get(i.get("type"), i.get("type")),
                    ISSUE_STATUS_LABEL.get(i.get("status"), i.get("status")),
                    ISSUE_PRIORITY_LABEL.get(i.get("priority"), i.get("priority")),
                    self.project.user_name(i.get("assignee", "")), i.get("milestone", ""),
                    ", ".join(i.get("labels", []))]
            for c, v in enumerate(vals):
                it = QTableWidgetItem(v)
                if c == 4:
                    it.setData(Qt.UserRole, PRIORITY_ORDER.index(i.get("priority", "none")))
                if c in (2, 3, 4):
                    it.setForeground(QColor(ISSUE_COLORS.get(i.get(["", "", "type", "status", "priority"][c]), "#e4e4e7")))
                self.table.setItem(r, c, it)
        self.table.setSortingEnabled(True)
        board_rows = self._filtered(board=True)
        for sid, (lw, head, lbl, color) in self.columns.items():
            lw.clear()
            items = sorted([i for i in board_rows if i.get("status") == sid],
                           key=lambda i: (PRIORITY_ORDER.index(i.get("priority", "none")), i["key"]))
            head.setText(f"<span style='color:{color}'>●</span> <b>{lbl}</b>  <span style='color:#a1a1aa'>{len(items)}</span>")
            for i in items:
                who = self.project.users.get(i.get("assignee", ""), {}).get("initials", "")
                txt = (f"{i['key']}  ·  {ISSUE_TYPE_LABEL.get(i.get('type'), '')}\n{i.get('title', '')}\n"
                       f"{ISSUE_PRIORITY_LABEL.get(i.get('priority'), '')}{'  ·  ' + who if who else ''}"
                       f"{'  ·  ' + i['milestone'] if i.get('milestone') else ''}")
                it = QListWidgetItem(txt)
                it.setData(Qt.UserRole, i["key"])
                it.setForeground(QColor("#e4e4e7"))
                it.setToolTip(i.get("description", "")[:500])
                lw.addItem(it)

    def _moved(self, key, status):
        for i in self.issues:
            if i["key"] == key and i.get("status") != status:
                i["status"] = status
                self.project.save_issue(i)
                break
        self.reload()
        self.changed.emit()

    def new_issue(self):
        d = IssueDialog(self.project, parent=self)
        if d.exec():
            self.reload()
            self.changed.emit()

    def edit_issue(self, key):
        issue = next((i for i in self.issues if i["key"] == key), None)
        if issue and IssueDialog(self.project, issue, self).exec():
            self.reload()
            self.changed.emit()
