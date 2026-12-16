import logging
import threading
import traceback
import weakref

from PySide6.QtCore import QObject, QPoint, QRect, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPixmap
from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QFrame, QHBoxLayout, QLabel, QLayout,
                               QPlainTextEdit, QPushButton, QSizePolicy, QVBoxLayout)

from gms_core import model as pc
from . import theme


# ---------------------------------------------------------------------------
# Pills
# ---------------------------------------------------------------------------
def paint_pill(p: QPainter, rect: QRect, text, color, filled=True):
    p.save()
    p.setRenderHint(QPainter.Antialiasing)
    c = QColor(color)
    if filled:
        p.setBrush(c)
        p.setPen(Qt.NoPen)
    else:
        p.setBrush(Qt.NoBrush)
        p.setPen(c)
    p.drawRoundedRect(rect, rect.height() / 2, rect.height() / 2)
    f = p.font()
    f.setPointSizeF(max(7.0, f.pointSizeF() - 1.5))
    f.setBold(True)
    p.setFont(f)
    p.setPen(QColor("#0b0b0c") if filled and c.lightness() > 110 else QColor("#f4f4f5"))
    p.drawText(rect, Qt.AlignCenter, text)
    p.restore()


def pill_width(p: QPainter, text):
    f = QFont(p.font())
    f.setPointSizeF(max(7.0, f.pointSizeF() - 1.5))
    f.setBold(True)
    from PySide6.QtGui import QFontMetrics
    return QFontMetrics(f).horizontalAdvance(text) + 16


class Pill(QLabel):
    def __init__(self, text="", color="#6b7280", parent=None):
        super().__init__(parent)
        self.set(text, color)

    def set(self, text, color):
        c = QColor(color)
        fg = "#0b0b0c" if c.lightness() > 110 else "#f4f4f5"
        self.setText(text)
        self.setStyleSheet(f"background:{color}; color:{fg}; border-radius:9px; padding:2px 10px;"
                           f"font-weight:600; font-size:8.5pt;")
        self.setFixedHeight(20)


def status_tip(status, task=""):
    """Tooltip for a status pill: code, name and what it means."""
    code = pc.STATUS_CODE.get(status, status).upper()
    head = f"{task}: " if task else ""
    return (f"<b>{head}{pc.STATUS_LABEL.get(status, status)}</b> ({code})<br>"
            f"{pc.STATUS_HELP.get(status, '')}")


def status_legend_html():
    rows = "".join(
        f"<tr><td><span style='background:{s[3]};color:#0b0b0c;font-weight:600'>&nbsp;{s[2].upper()}&nbsp;</span></td>"
        f"<td><b>{s[1]}</b></td><td>{pc.STATUS_HELP.get(s[0], '')}</td></tr>"
        for s in pc.STATUSES)
    return ("<b>Status key</b><br>Short codes are used where space is tight. "
            "Hover any status to see what it means.<table cellspacing='6'>" + rows + "</table>")


def status_key_button(parent=None):
    """A small "Status key" button: hover or click to see every status code and its meaning."""
    from PySide6.QtWidgets import QMessageBox, QToolButton
    b = QToolButton(parent)
    b.setText("Status key")
    b.setCursor(Qt.PointingHandCursor)

    def refresh():
        b.setToolTip(status_legend_html())

    def show():
        refresh()
        box = QMessageBox(b.window())
        box.setWindowTitle("Status key")
        box.setTextFormat(Qt.RichText)
        box.setText(status_legend_html())
        box.exec()
    refresh()
    b.clicked.connect(show)
    b.refresh = refresh
    return b


def status_pill(status):
    pl = Pill(pc.STATUS_LABEL.get(status, status), pc.STATUS_COLOR.get(status, "#6b7280"))
    pl.setToolTip(status_tip(status))
    return pl


# ---------------------------------------------------------------------------
# Combos
# ---------------------------------------------------------------------------
def _dot(color, size=10):
    pm = QPixmap(size, size)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.setBrush(QColor(color))
    p.setPen(Qt.NoPen)
    p.drawEllipse(0, 0, size, size)
    p.end()
    return pm


class ChoiceCombo(QComboBox):
    """Combo of (id, label, colour) with coloured dots. value() / set_value()."""
    picked = Signal(str)

    def __init__(self, choices, parent=None, allow_any=None):
        super().__init__(parent)
        self._busy = False
        self.set_choices(choices, allow_any)
        self.currentIndexChanged.connect(self._changed)

    def set_choices(self, choices, allow_any=None):
        self._busy = True
        cur = self.value() if self.count() else None
        self.clear()
        if allow_any:
            self.addItem(allow_any, "")
        for c in choices:
            cid, label = c[0], c[1]
            color = c[2] if len(c) > 2 else None
            if color:
                self.addItem(_dot(color), label, cid)
            else:
                self.addItem(label, cid)
            if cid in pc.STATUS_HELP:
                self.setItemData(self.count() - 1, status_tip(cid), Qt.ToolTipRole)
        if cur is not None:
            self.set_value(cur)
        self._busy = False

    def value(self):
        return self.currentData() or ""

    def set_value(self, v):
        self._busy = True
        i = self.findData(v)
        self.setCurrentIndex(i if i >= 0 else 0)
        self._busy = False

    def _changed(self, _i):
        if not self._busy:
            self.picked.emit(self.value())


PERSIST_FILTERS = ("f_cat", "f_status", "f_task", "f_tstatus", "f_due")


def filter_state(page):
    """{attribute: value} of a page's remembered filter combos."""
    return {k: getattr(page, k).value() for k in PERSIST_FILTERS if isinstance(getattr(page, k, None), ChoiceCombo)}


def restore_filters(page, state):
    for k, v in (state or {}).items():
        w = getattr(page, k, None)
        if isinstance(w, ChoiceCombo) and v and w.findData(v) >= 0:
            w.set_value(v)
            w.picked.emit(v)


def status_choices():
    """Task statuses: (id, label, color)."""
    return [(s[0], s[1], s[3]) for s in pc.STATUSES]


def user_choices(project, include_none="Unassigned"):
    out = [("", include_none, None)] if include_none else []
    for uid, u in sorted(project.users.items(), key=lambda kv: kv[1].get("name", "").lower()):
        if u.get("active", True):
            out.append((uid, u.get("name", uid), u.get("color", "#6b7280")))
    return out


# ---------------------------------------------------------------------------
# Flow layout (tool bars that wrap instead of forcing the window wider)
# ---------------------------------------------------------------------------
class FlowLayout(QLayout):
    """Lays widgets out left to right and wraps onto the next line when the space runs out, so a row of filters
    never sets a minimum width wider than its widest widget. addWidget(w, stretch): on each line, the spare width
    goes to the widgets with a stretch (e.g. the search box)."""

    def __init__(self, parent=None, spacing=6):
        super().__init__(parent)
        self._items = []
        self._stretch = {}
        self.setContentsMargins(0, 0, 0, 0)
        self.setSpacing(spacing)

    def addWidget(self, w, stretch=0):  # noqa: N802 (Qt name)
        super().addWidget(w)
        if stretch:
            self._stretch[id(w)] = stretch

    def addItem(self, item):  # noqa: N802
        self._items.append(item)

    def count(self):
        return len(self._items)

    def itemAt(self, i):  # noqa: N802
        return self._items[i] if 0 <= i < len(self._items) else None

    def takeAt(self, i):  # noqa: N802
        return self._items.pop(i) if 0 <= i < len(self._items) else None

    def expandingDirections(self):  # noqa: N802
        return Qt.Orientations(0)

    def hasHeightForWidth(self):  # noqa: N802
        return True

    def heightForWidth(self, width):  # noqa: N802
        return self._do(QRect(0, 0, width, 0), apply=False)

    def setGeometry(self, rect):  # noqa: N802
        super().setGeometry(rect)
        self._do(rect, apply=True)

    def sizeHint(self):  # noqa: N802
        w = sum(i.sizeHint().width() for i in self._visible()) + self.spacing() * max(0, len(self._visible()) - 1)
        h = max((i.sizeHint().height() for i in self._visible()), default=0)
        return QSize(w, h)

    def minimumSize(self):  # noqa: N802
        s = QSize()
        for i in self._visible():
            s = s.expandedTo(i.minimumSize())
        m = self.contentsMargins()
        return s + QSize(m.left() + m.right(), m.top() + m.bottom())

    def _visible(self):
        return [i for i in self._items if not (i.widget() and i.widget().isHidden())]

    def _do(self, rect, apply):
        m = self.contentsMargins()
        r = rect.adjusted(m.left(), m.top(), -m.right(), -m.bottom())
        sp = self.spacing()
        lines, line, used = [], [], 0
        for it in self._visible():
            w = min(it.sizeHint().width(), r.width())
            if line and used + sp + w > r.width():
                lines.append(line)
                line, used = [], 0
            line.append((it, w))
            used += (sp if len(line) > 1 else 0) + w
        if line:
            lines.append(line)
        y = r.y()
        for ln in lines:
            h = max(it.sizeHint().height() for it, _ in ln)
            spare = r.width() - sum(w for _, w in ln) - sp * (len(ln) - 1)
            st = sum(self._stretch.get(id(it.widget()), 0) for it, _ in ln)
            x = r.x()
            for it, w in ln:
                k = self._stretch.get(id(it.widget()), 0)
                if st and k and spare > 0:
                    w += int(spare * k / st)
                if apply:
                    it.setGeometry(QRect(QPoint(x, y + (h - it.sizeHint().height()) // 2),
                                         QSize(w, it.sizeHint().height())))
                x += w + sp
            y += h + sp
        return y - sp - rect.y() + m.bottom() if lines else 0


# ---------------------------------------------------------------------------
# Thumbnails
# ---------------------------------------------------------------------------
class ThumbCache(QObject):
    """Thumbnails for assets and environments. Everything is read in the background (media.py); get()
    never touches the disk: it returns the best thumbnail loaded so far (or a placeholder) and asks for the better
    ones. changed is emitted when new thumbnails arrived: views repaint."""
    SIZE = 256
    MAX_PIXMAPS = 800
    changed = Signal()

    def __init__(self, media_worker=None):
        super().__init__()
        from collections import OrderedDict
        from PySide6.QtCore import QTimer
        self._mem = OrderedDict()                    # (kind, path, stamp) -> QPixmap | None (no thumbnail)
        self._objs = weakref.WeakKeyDictionary()     # entity -> pixmap (until a better one arrives)
        from .media import MediaWorker
        self.media = media_worker or MediaWorker(self)
        self.media.thumb_ready.connect(self._ready)
        self._emit = QTimer(self)
        self._emit.setSingleShot(True)
        self._emit.timeout.connect(self.changed.emit)

    def _ready(self, src, img):
        pm = QPixmap.fromImage(img) if img is not None and not img.isNull() else None
        self._mem[src] = pm
        while len(self._mem) > self.MAX_PIXMAPS:
            self._mem.popitem(last=False)
        self._objs.clear()
        if not self._emit.isActive():
            self._emit.start(80)            # many arrive together: one repaint

    def forget(self):
        """Objects were replaced (new scan): look them up again. Loaded thumbnails stay."""
        self._objs.clear()

    def reset(self):
        """Another project: drop everything."""
        self._objs.clear()
        self._mem.clear()
        self.media.forget_queue()

    def _pick(self, sources):
        """(pixmap or None, still waiting). Asks for the best source that is not loaded yet."""
        waiting = False
        for src in sources:
            if len(src) < 3 or src[2] is None:
                continue
            src = (src[0], src[1], tuple(src[2]))
            if src in self._mem:
                self._mem.move_to_end(src)
                pm = self._mem[src]
                if pm is not None:
                    return pm, waiting
                continue                     # this one has no thumbnail: next
            if not waiting:
                waiting = True
                self.media.request_thumb(src)   # repeated while on screen: the worker serves it sooner
        return None, waiting

    def get(self, entity):
        try:
            pm = self._objs.get(entity)
        except TypeError:
            pm = None
        if pm is not None:
            return pm
        pm, waiting = self._pick(entity.thumbnail_sources())
        pm = pm or placeholder(entity.category)
        if not waiting:
            try:
                self._objs[entity] = pm
            except TypeError:
                pass
        return pm

    def from_sources(self, sources, fallback="", placeholder_ok=True):
        pm, _waiting = self._pick(sources)
        return pm or (placeholder(fallback) if placeholder_ok else None)


_placeholders = {}


def placeholder(text):
    if text in _placeholders:
        return _placeholders[text]
    pm = QPixmap(ThumbCache.SIZE, ThumbCache.SIZE)
    pm.fill(QColor(theme.PANEL2))
    p = QPainter(pm)
    p.setPen(QColor("#52525b"))
    f = p.font()
    f.setPointSize(48)
    f.setBold(True)
    p.setFont(f)
    p.drawText(pm.rect(), Qt.AlignCenter, (text or "?")[:2].upper())
    p.end()
    _placeholders[text] = pm
    return pm


# ---------------------------------------------------------------------------
# Background jobs with a log window
# ---------------------------------------------------------------------------
class Job(QObject):
    log = Signal(str)
    finished = Signal(object)
    failed = Signal(str)

    def __init__(self, fn):
        super().__init__()
        self.fn = fn
        self.cancel = False

    def start(self):
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self):
        try:
            res = self.fn(self.log.emit, lambda: self.cancel)
            self.finished.emit(res)
        except Exception as e:  # noqa: BLE001
            logging.getLogger("gmscreen").exception("Background job failed")
            self.log.emit(traceback.format_exc())
            self.failed.emit(f"{type(e).__name__}: {e}")


class JobDialog(QDialog):
    """Runs fn(log, cancelled) on a worker thread and shows its log. auto_close(result) -> True closes the dialog
    by itself when the job ends (after on_done)."""

    def __init__(self, title, fn, parent=None, on_done=None, auto_close=None):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(720, 420)
        self.result_value = None
        self.on_done = on_done
        self.auto_close = auto_close
        self._finished = False
        lay = QVBoxLayout(self)
        self.status = QLabel("Working…")
        self.status.setObjectName("H2")
        self.text = QPlainTextEdit(readOnly=True)
        self.text.setFont(QFont("Consolas", 9))
        lay.addWidget(self.status)
        lay.addWidget(self.text)
        self.buttons = QDialogButtonBox(QDialogButtonBox.Cancel)
        self.buttons.rejected.connect(self._cancel)
        lay.addWidget(self.buttons)
        self.job = Job(fn)
        self.job.log.connect(self.text.appendPlainText)
        self.job.finished.connect(self._done)
        self.job.failed.connect(self._failed)
        self.job.start()

    def _cancel(self):
        if not self._finished:
            self.job.cancel = True
            self.status.setText("Cancelling…")
        else:
            self.accept()

    def _finish_buttons(self):
        self._finished = True
        self.buttons.clear()
        self.buttons.addButton(QDialogButtonBox.Close)

    def reject(self):
        if self._finished:
            super().reject()
        else:
            self._cancel()

    def _done(self, res):
        self.result_value = res
        ok = not (isinstance(res, dict) and res.get("ok") is False)
        if isinstance(res, dict) and res.get("error"):
            self.text.appendPlainText("ERROR: " + res["error"])
        self.status.setText("Done" if ok else "Failed")
        self._finish_buttons()
        if self.on_done:
            self.on_done(res)
        if self.auto_close and self.auto_close(res):
            QTimer.singleShot(700, self.accept)

    def _failed(self, msg):
        self.text.appendPlainText("ERROR: " + msg)
        self.status.setText("Failed")
        self._finish_buttons()
        if self.on_done:
            self.on_done({"ok": False, "error": msg})


# ---------------------------------------------------------------------------
# Small layout helpers
# ---------------------------------------------------------------------------
def card(*widgets, margins=12):
    f = QFrame()
    f.setObjectName("Card")
    lay = QVBoxLayout(f)
    lay.setContentsMargins(margins, margins, margins, margins)
    for w in widgets:
        if isinstance(w, (QHBoxLayout, QVBoxLayout)):
            lay.addLayout(w)
        else:
            lay.addWidget(w, 0 if isinstance(w, QLabel) else 1)
    return f


def label(text, obj=None, wrap=False):
    lb = QLabel(text)
    if obj:
        lb.setObjectName(obj)
    lb.setWordWrap(wrap)
    return lb


def button(text, fn=None, primary=False, tip=""):
    b = QPushButton(text)
    if primary:
        b.setObjectName("Primary")
    if fn:
        b.clicked.connect(fn)
    if tip:
        b.setToolTip(tip)
    return b


def hbox(*items, spacing=6, stretch_at=None):
    h = QHBoxLayout()
    h.setSpacing(spacing)
    for i, w in enumerate(items):
        if stretch_at == i:
            h.addStretch(1)
        if w is None:
            h.addStretch(1)
        elif isinstance(w, (QHBoxLayout, QVBoxLayout)):
            h.addLayout(w)
        else:
            h.addWidget(w)
    return h


ICON_SIZE = QSize(160, 160)
