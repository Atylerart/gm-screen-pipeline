"""Asset / environment browser: filter bar, grid and table views, bulk actions."""
from PySide6.QtCore import (QAbstractTableModel, QEvent, QModelIndex, QRect, QSize, QSortFilterProxyModel, Qt,
                            Signal)
from PySide6.QtGui import QColor, QPainter, QPainterPath
from PySide6.QtWidgets import (QAbstractItemView, QButtonGroup, QHBoxLayout, QHeaderView, QLineEdit,
                               QListView, QMenu, QStackedWidget, QStyle, QStyledItemDelegate,
                               QTableView, QToolButton, QToolTip, QVBoxLayout, QWidget)

from gms_core import model as pc
from gms_core import publish, skeletal
from . import theme
from .widgets import (ChoiceCombo, FlowLayout, paint_pill, pill_width, status_choices, status_key_button, status_tip,
                      user_choices)

ASSET_TASK_COLS = {pc.TASK_CODES[t]: t for t in pc.ASSET_TASKS}     # column (short code) -> task id
ASSET_COLS = ["Name", "Status", "Unreal", "Category", "Environment"] + list(ASSET_TASK_COLS) + \
    ["Priority", "Milestone", "Assignees", "Updated"]
PUB_SHORT = {"none": "Not published", "placeholder": "Placeholder", "current": "Up to date", "changed": "Unpublished changes"}
PUB_COLOR = {PUB_SHORT[k]: publish.STATE_COLOR[k] for k in PUB_SHORT}
PUB_TIP = ("<b>Unreal</b>: what the asset's Export folder (what Unreal imports) holds.<br>" + "<br>".join(
    f"<span style='color:{publish.STATE_COLOR[k]}'>●</span> {PUB_SHORT[k]}: {publish.STATE_LABEL[k]}"
    for k in publish.STATES))
ENV_TASK_COLS = {pc.env_task(t)[2]: t for t in pc.ENV_ALL_TASKS}                # column (short code) -> task id
ENV_COLS = ["Name", "Status"] + list(ENV_TASK_COLS) + ["Priority", "Milestone", "Assignees", "Own assets",
                                                                   "Updated"]
TASK_COLS = set(ASSET_TASK_COLS) | set(ENV_TASK_COLS)
COLS = {"asset": ASSET_COLS, "env": ENV_COLS}
LABEL_TO_STATUS = {v: k for k, v in pc.STATUS_LABEL.items()}
EntityRole = Qt.UserRole + 1
SortRole = Qt.UserRole + 2


class EntityModel(QAbstractTableModel):
    def __init__(self, mode, thumbs, parent=None):
        super().__init__(parent)
        self.mode = mode
        self.cols = COLS[mode]
        self.task_cols = ENV_TASK_COLS if mode == "env" else ASSET_TASK_COLS
        self.thumbs = thumbs
        self.items = []
        self.project = None

    def set_items(self, project, items):
        self.beginResetModel()
        self.project = project
        self.items = sorted(items, key=lambda e: (e.category, e.name.lower()))
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.items)

    def columnCount(self, parent=QModelIndex()):
        return len(self.cols)

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if orientation == Qt.Horizontal and role == Qt.DisplayRole:
            return self.cols[section]
        if orientation == Qt.Horizontal and role == Qt.ToolTipRole and self.cols[section] in self.task_cols:
            return pc.TASK_LABELS.get(self.task_cols[self.cols[section]], "")
        return None

    def _name_tip(self, e):
        """Hover text for a card or name: what it is, then every task's status in words."""
        lines = [f"<b>{e.name}</b> ({e.type_label()})"]
        if e.description:
            lines.append(e.description)
        for k, t in e.tasks():
            s = t.get("status", "not_started")
            who = self.project.user_name(t.get("assignee", "")) if self.project else ""
            lines.append(f"{e.task_code(k)} {e.task_label(k)}: <b>{pc.STATUS_LABEL.get(s, s)}</b>"
                         + (f" ({who})" if who else ""))
        lines.append("<i>Click to see its tasks on the right. Open tasks from there.</i>")
        return "<br>".join(lines)

    def _users(self, e):
        return ", ".join(self.project.user_name(u) for u in e.assignees())

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        e = self.items[index.row()]
        col = self.cols[index.column()]
        if role == EntityRole:
            return e
        if role == Qt.DecorationRole and col == "Name":
            return self.thumbs.get(e).scaled(40, 40, Qt.KeepAspectRatio, Qt.SmoothTransformation) \
                if self.parent() and getattr(self.parent(), "table_mode", False) else self.thumbs.get(e)
        if role in (Qt.DisplayRole, SortRole, Qt.ToolTipRole):
            if col == "Name":
                if role != Qt.ToolTipRole:
                    return e.name
                return self._name_tip(e)
            if col == "Status":
                s = e.status()
                if role == Qt.ToolTipRole:
                    return status_tip(s) + "<br><i>Overall status, worked out from the tasks.</i>"
                return pc.STATUS_IDS.index(s) if role == SortRole else pc.STATUS_LABEL.get(s, s)
            if col == "Unreal":
                st = e.publish_status()
                if role == SortRole:
                    return publish.STATES.index(st) if st in publish.STATES else -1
                if role == Qt.ToolTipRole:
                    parts = [f"{e.task_label(k)}: {e.publish_tip(k)}" for k, _ in e.tasks() if e.publish_tip(k)]
                    return PUB_TIP + ("<br><br>" + "<br>".join(parts) if parts else "")
                return PUB_SHORT.get(st, "")
            if col == "Category":
                return e.type_label()
            if col == "Environment":
                return e.data.get("environment") or "Shared"
            if col in self.task_cols:
                tid = self.task_cols[col]
                t = e.task(tid)
                if not t:
                    return -1 if role == SortRole else ""
                s = t.get("status", "not_started")
                if role == SortRole:
                    return pc.STATUS_IDS.index(s) if s in pc.STATUS_IDS else 0
                if role == Qt.ToolTipRole:
                    who = self.project.user_name(t.get("assignee", "")) or "nobody yet"
                    return status_tip(s, e.task_label(tid)) + f"<br>Assigned to: {who}"
                return pc.STATUS_LABEL.get(s, s)
            if col == "Priority":
                p = e.priority
                if role == SortRole:
                    return pc.PRIORITIES.index(p) if p in pc.PRIORITIES else -1
                return pc.PRIORITY_LABEL.get(p, "")
            if col == "Milestone":
                return e.milestone
            if col == "Assignees":
                return self._users(e)
            if col == "Own assets":
                return sum(1 for a in self.project.assets.values() if a.data.get("environment") == e.name)
            if col == "Updated":
                return (e.updated or "")[:16].replace("T", " ")
        return None


class FilterProxy(QSortFilterProxyModel):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.text = ""
        self.category = ""
        self.env = ""
        self.status = ""
        self.task = ""
        self.task_status = ""
        self.assignee = ""
        self.setSortRole(SortRole)

    def set(self, **kw):
        for k, v in kw.items():
            setattr(self, k, v)
        self.invalidateFilter()

    def filterAcceptsRow(self, row, parent):
        e = self.sourceModel().items[row]
        if self.text:
            hay = " ".join([e.name, e.category, e.description, " ".join(e.tags), e.key]).lower()
            if not all(w in hay for w in self.text.lower().split()):
                return False
        if self.category and e.category != self.category:
            return False
        if self.env:
            env = e.data.get("environment", "")
            if self.env == "__library__" and env:
                return False
            if self.env != "__library__" and env != self.env:
                return False
        if self.status and e.status() != self.status:
            return False
        tasks = e.tasks()
        if self.task:
            tasks = [(k, t) for k, t in tasks if k == self.task]
            if not tasks:
                return False
        if self.task_status and not any(t.get("status") == self.task_status for _, t in tasks):
            return False
        if self.assignee and not any(t.get("assignee") == self.assignee for _, t in tasks):
            return False
        return True


class GridDelegate(QStyledItemDelegate):
    W, H = 176, 230
    MIN_W, MAX_W = 176, 250

    def __init__(self, parent=None, rows=1):
        super().__init__(parent)
        self.W = GridDelegate.W
        self._base_h = GridDelegate.H + 20 * (rows - 1)    # a second row of task pills (environments have five tasks)
        self.H = self._base_h

    def sizeHint(self, option, index):
        return QSize(self.W, self.H)

    def fit(self, width):
        """Card size for a view this wide: the cards share the row evenly (no ragged gap on the right), between
        MIN_W and MAX_W each. Returns the card size."""
        n = max(1, width // self.MIN_W)
        while n > 1 and width // n < self.MIN_W:
            n -= 1
        while width // n > self.MAX_W:
            n += 1
        self.W = max(self.MIN_W, width // n)
        self.H = self._base_h + (self.W - GridDelegate.W)
        return QSize(self.W, self.H)

    @staticmethod
    def parts(rect):
        """(card, image, status pill, publish dot) rectangles of a card drawn in rect."""
        r = rect.adjusted(6, 6, -6, -6)
        img = QRect(r.x() + 8, r.y() + 8, r.width() - 16, r.width() - 16)
        return r, img, QRect(img.right() - 70, img.y() + 6, 64, 18), QRect(img.x() + 6, img.y() + 6, 14, 14)

    def paint(self, p: QPainter, option, index):
        e = index.data(EntityRole)
        r, img, pill_r, dot_r = self.parts(option.rect)
        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        sel = option.state & QStyle.State_Selected
        hover = option.state & QStyle.State_MouseOver
        p.setBrush(QColor("#26262c" if sel or hover else "#1b1b1f"))
        p.setPen(QColor(theme.ACCENT if sel else ("#44444d" if hover else theme.BORDER)))
        p.drawRoundedRect(r, 10, 10)
        pm = index.data(Qt.DecorationRole)
        p.save()
        clip = QPainterPath()
        clip.addRoundedRect(img, 7, 7)
        p.setClipPath(clip)
        p.fillRect(img, QColor(theme.PANEL2))
        if pm:
            spm = pm.scaled(img.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation)
            p.drawPixmap(img.x() + (img.width() - spm.width()) // 2, img.y() + (img.height() - spm.height()) // 2, spm)
        p.restore()
        st = e.status()
        paint_pill(p, pill_r, pc.STATUS_CODE.get(st, st).upper(), pc.STATUS_COLOR.get(st, "#6b7280"))
        pub = e.publish_status()
        if pub:                                   # publish dot: grey / blue / green / orange
            p.setPen(QColor("#141417"))
            p.setBrush(QColor(publish.STATE_COLOR[pub]))
            p.drawEllipse(dot_r)
        p.setPen(QColor("#e4e4e7"))
        f = p.font()
        f.setBold(True)
        p.setFont(f)
        name_r = QRect(r.x() + 8, img.bottom() + 6, r.width() - 16, 18)
        p.drawText(name_r, Qt.AlignLeft | Qt.AlignVCenter,
                   p.fontMetrics().elidedText(e.name, Qt.ElideRight, name_r.width()))
        f.setBold(False)
        p.setFont(f)
        x, y = r.x() + 8, name_r.bottom() + 4
        for k, t in e.tasks():
            s = t.get("status", "not_started")
            txt = e.task_code(k)
            w = pill_width(p, txt)
            if x + w > r.right() - 4 and x > r.x() + 8:
                x, y = r.x() + 8, y + 20
            paint_pill(p, QRect(x, y, w, 16), txt, pc.STATUS_COLOR.get(s, "#6b7280"))
            x += w + 4
        p.restore()


def publish_dot_tip(e):
    """Hover text of an asset's publish dot: what its colour means, then each task's publish state."""
    st = e.publish_status()
    head = (f"<span style='color:{publish.STATE_COLOR.get(st, '#a1a1aa')}'>●</span> "
            f"<b>{publish.STATE_LABEL.get(st, st)}</b>")
    parts = [f"{e.task_label(k)}: {e.publish_tip(k)}" for k, _ in e.tasks() if e.publish_tip(k)]
    return head + "<br>" + PUB_TIP + ("<br><br>" + "<br>".join(parts) if parts else "")


class PillDelegate(QStyledItemDelegate):
    """Paints status text as a coloured pill (table view)."""

    def paint(self, p, option, index):
        if option.state & QStyle.State_Selected:
            p.fillRect(option.rect, QColor("#3a3a42"))
        txt = index.data(Qt.DisplayRole)
        if not txt:
            return
        sid = LABEL_TO_STATUS.get(txt)
        w = min(pill_width(p, txt), option.rect.width() - 6)
        r = QRect(option.rect.x() + 4, option.rect.center().y() - 9, w, 18)
        paint_pill(p, r, txt, PUB_COLOR.get(txt) or pc.STATUS_COLOR.get(sid, "#6b7280"))


class Browser(QWidget):
    selection_changed = Signal(object)     # Entity or None
    open_requested = Signal(object)        # double click
    bulk_status = Signal(list, str, str)   # entities, task, status
    delete_requested = Signal(list)        # entities
    skeletal_requested = Signal(object)    # an asset: Change to Skeletal Mesh
    bulk_assign = Signal(list, str, str)   # entities, task, user
    new_requested = Signal()
    publish_requested = Signal()

    def __init__(self, mode, thumbs, parent=None):
        super().__init__(parent)
        self.mode = mode
        self.project = None
        self.table_mode = False
        self.model = EntityModel(mode, thumbs, self)
        self.proxy = FilterProxy(self)
        self.proxy.setSourceModel(self.model)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        bar = FlowLayout()
        self.search = QLineEdit(placeholderText="Search name, tag, description…")
        self.search.setClearButtonEnabled(True)
        self.search.setMinimumWidth(200)
        self.search.textChanged.connect(lambda t: self.proxy.set(text=t))
        bar.addWidget(self.search, 2)
        self.f_cat = ChoiceCombo([(c[0], c[1]) for c in pc.CATEGORIES], allow_any="All categories")
        self.f_cat.picked.connect(lambda v: self.proxy.set(category=v))
        self.f_env = ChoiceCombo([], allow_any="Shared + environment assets")
        self.f_env.picked.connect(lambda v: self.proxy.set(env=v))
        self.f_status = ChoiceCombo(status_choices(), allow_any="Any status")
        self.f_status.picked.connect(lambda v: self.proxy.set(status=v))
        if mode == "env":
            task_choices = [(t, f"{pc.env_task(t)[1]} task") for t in pc.ENV_ALL_TASKS]
        else:
            task_choices = [(t, f"{pc.TASK_LABELS[t]} ({t}) task") for t in pc.ASSET_TASKS]
        self.f_task = ChoiceCombo(task_choices, allow_any="Any task")
        self.f_task.picked.connect(lambda v: self.proxy.set(task=v))
        self.f_tstatus = ChoiceCombo(status_choices(), allow_any="Any task status")
        self.f_tstatus.picked.connect(lambda v: self.proxy.set(task_status=v))
        self.f_user = ChoiceCombo([], allow_any="Anyone")
        self.f_user.picked.connect(lambda v: self.proxy.set(assignee=v))
        filters = [self.f_cat, self.f_env] if mode == "asset" else []
        for w in filters + [self.f_status, self.f_task, self.f_tstatus, self.f_user]:
            bar.addWidget(w)
        what = "environments" if mode == "env" else "assets"
        self.search.setToolTip(f"Type to show only {what} whose name, tag or description contains this text.")
        self.f_cat.setToolTip("Show one category only.")
        self.f_env.setToolTip("Shared assets can be used anywhere. Environment assets belong to one environment "
                              "(they live in its folder). Pick an environment to see only its own assets.")
        self.f_status.setToolTip(f"Show {what} with this overall status.")
        self.f_task.setToolTip(f"Pick a task, then a task status, to find e.g. every {what[:-1]} whose "
                               "texturing is in Review.")
        self.f_tstatus.setToolTip("Show items where the chosen task (or any task) has this status.")
        self.f_user.setToolTip("Show only work assigned to this person.")
        bar.addWidget(status_key_button(self))
        self.btn_grid = QToolButton(text="Grid", checkable=True, checked=True)
        self.btn_grid.setToolTip("Show thumbnails.")
        self.btn_list = QToolButton(text="List", checkable=True)
        self.btn_list.setToolTip("Show a table you can sort by any column (click a column title).")
        g = QButtonGroup(self)
        g.addButton(self.btn_grid)
        g.addButton(self.btn_list)
        self.btn_grid.toggled.connect(lambda on: self._set_view(not on))
        bar.addWidget(self.btn_grid)
        bar.addWidget(self.btn_list)
        if mode == "asset":
            self.btn_publish = QToolButton(text="Choose files to publish")
            self.btn_publish.setToolTip("List every file saved after its last publish (orange dot). Tick the ones "
                                        "to publish and press OK, or Publish all.")
            self.btn_publish.clicked.connect(self.publish_requested.emit)
            bar.addWidget(self.btn_publish)
        new_btn = QToolButton(text="+ New")
        new_btn.setToolTip(f"Create a new {what[:-1]}: makes the folders and the first work file, then opens it.")
        new_btn.clicked.connect(self.new_requested.emit)
        bar.addWidget(new_btn)
        lay.addLayout(bar)

        self.stack = QStackedWidget()
        self.grid = QListView()
        self.grid.setViewMode(QListView.IconMode)
        self.grid.setResizeMode(QListView.Adjust)
        self.grid.setMovement(QListView.Static)
        self.grid.setUniformItemSizes(True)
        self.grid.setSpacing(0)
        self.grid.setMouseTracking(True)
        self.grid_delegate = GridDelegate(self.grid, rows=2 if mode == "env" else 1)
        self.grid.setItemDelegate(self.grid_delegate)
        self.grid.setModel(self.proxy)
        self.table = QTableView()
        self.table.setModel(self.proxy)
        self.table.setSortingEnabled(True)
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(46)
        self.table.setIconSize(QSize(40, 40))
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
        self.table.horizontalHeader().setStretchLastSection(True)
        pill = PillDelegate(self.table)
        for i, c in enumerate(self.model.cols):
            if c in TASK_COLS or c in ("Status", "Unreal"):
                self.table.setItemDelegateForColumn(i, pill)
        self.table.setColumnWidth(0, 220)
        thumbs.changed.connect(self.grid.viewport().update)
        thumbs.changed.connect(self.table.viewport().update)
        for v in (self.grid, self.table):
            v.setSelectionMode(QAbstractItemView.ExtendedSelection)
            v.setSelectionBehavior(QAbstractItemView.SelectRows)
            v.setEditTriggers(QAbstractItemView.NoEditTriggers)
            v.setContextMenuPolicy(Qt.CustomContextMenu)
            v.customContextMenuRequested.connect(self._menu)
            v.viewport().installEventFilter(self)
            v.selectionModel().selectionChanged.connect(self._sel)
        from PySide6.QtGui import QKeySequence, QShortcut
        for v in (self.grid, self.table):
            sc = QShortcut(QKeySequence.Delete, v, context=Qt.WidgetShortcut)
            sc.activated.connect(lambda: self.selected() and self.delete_requested.emit(self.selected()))
        self.stack.addWidget(self.grid)
        self.stack.addWidget(self.table)
        lay.addWidget(self.stack)

    # ------------------------------------------------------------------
    def view(self):
        return self.table if self.table_mode else self.grid

    def _set_view(self, table):
        cur = self.current()
        self.table_mode = table
        self.stack.setCurrentIndex(1 if table else 0)
        self.model.layoutChanged.emit()
        if cur:
            self.select_key(cur.key)

    def set_project(self, project, items):
        cur = self.current()
        self.project = project
        self.model.set_items(project, items)
        self.f_user.set_choices([(u, n, c) for u, n, c in user_choices(project, None)], allow_any="Anyone")
        envs = sorted(project.envs.values(), key=lambda e: e.name.lower())
        self.f_env.set_choices([("__library__", "Shared assets only")] + [(e.name, e.name) for e in envs],
                               allow_any="Shared + environment assets")
        if cur:
            self.select_key(cur.key)

    def filter_assignee(self, uid):
        self.f_user.set_value(uid)
        self.proxy.set(assignee=uid)

    def selected(self):
        rows = self.view().selectionModel().selectedRows() if self.table_mode else \
            self.view().selectionModel().selectedIndexes()
        return [i.data(EntityRole) for i in rows]

    def current(self):
        s = self.selected()
        return s[0] if s else None

    def select_key(self, key):
        for r in range(self.proxy.rowCount()):
            idx = self.proxy.index(r, 0)
            if idx.data(EntityRole).key == key:
                v = self.view()
                v.selectionModel().clearSelection()
                v.setCurrentIndex(idx)
                if self.table_mode:
                    v.selectRow(r)
                v.scrollTo(idx)
                return True
        return False

    def eventFilter(self, obj, ev):
        if obj is self.grid.viewport() and ev.type() == QEvent.Resize:
            size = self.grid_delegate.fit(ev.size().width() - self.grid.verticalScrollBar().sizeHint().width() - 4)
            if self.grid.gridSize() != size:
                self.grid.setGridSize(size)
        if obj is self.grid.viewport() and ev.type() == QEvent.ToolTip:
            pos = ev.pos()
            idx = self.grid.indexAt(pos)
            if idx.isValid():
                e = idx.data(EntityRole)
                _r, _img, pill_r, dot_r = GridDelegate.parts(self.grid.visualRect(idx))
                tip = None
                if dot_r.adjusted(-3, -3, 3, 3).contains(pos) and e.publish_status():
                    tip = publish_dot_tip(e)
                elif pill_r.contains(pos):
                    tip = status_tip(e.status()) + "<br><i>Overall status, worked out from the tasks.</i>"
                if tip:
                    QToolTip.showText(ev.globalPos(), tip, self.grid)
                    return True
        # A click on empty space clears the selection (and the panel on the right).
        if ev.type() == QEvent.MouseButtonPress:
            for v in (self.grid, self.table):
                if obj is v.viewport() and not v.indexAt(ev.position().toPoint()).isValid():
                    v.selectionModel().clearSelection()
        return super().eventFilter(obj, ev)

    def _sel(self, *_):
        self.selection_changed.emit(self.current())

    def _menu(self, pos):
        ents = self.selected()
        if not ents or not self.project:
            return
        m = QMenu(self)
        order = pc.TASK_ORDER
        tasks = sorted({k for e in ents for k, _ in e.tasks()}, key=lambda k: order.index(k) if k in order else 99)
        named = self.mode == "env"
        sm = m.addMenu(f"Set status ({len(ents)})")
        for t in tasks:
            tm = sm.addMenu(ents[0].task_label(t) if named else t)
            for sid, lbl, _c, _col in pc.STATUSES:
                tm.addAction(lbl, lambda t=t, s=sid: self.bulk_status.emit(ents, t, s))
        am = m.addMenu(f"Assign ({len(ents)})")
        for t in tasks:
            tm = am.addMenu(ents[0].task_label(t) if named else t)
            for uid, name, _c in user_choices(self.project):
                tm.addAction(name, lambda t=t, u=uid: self.bulk_assign.emit(ents, t, u))
        m.addSeparator()
        m.addAction("Open folder", lambda: self.open_requested.emit(("folder", ents[0])))
        if self.mode != "env" and len(ents) == 1 and not skeletal.problem(ents[0].dir, ents[0].data):
            a = m.addAction("Change to Skeletal Mesh…", lambda: self.skeletal_requested.emit(ents[0]))
            a.setToolTip("Makes this static mesh a skeletal mesh so it can be rigged and animated: adds the Rigging "
                         "and Animation tasks and renames SM_ to SK_. Its SM_ mesh in Unreal is not changed. You are "
                         "asked to confirm first.")
        m.addSeparator()
        what = "environment" if self.mode == "env" else "asset"
        d = m.addAction(f"Delete from project… ({len(ents)})" if len(ents) > 1 else f"Delete {what} from project…",
                        lambda: self.delete_requested.emit(ents))
        d.setToolTip("Moves its folder to .local/Deleted in the project (nothing is erased; move it back to "
                     "restore it). You are asked to confirm first.")
        m.setToolTipsVisible(True)
        m.exec(self.view().viewport().mapToGlobal(pos))
