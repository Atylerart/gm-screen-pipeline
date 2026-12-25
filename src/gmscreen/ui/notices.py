"""Non-blocking feedback: a notice bar at the top of the window and background jobs in the status bar.

NoticeBar shows short messages (done, failed, waiting) with optional buttons, without stealing focus or blocking the
app. JobTray runs long work (building Blender files, pushing to Unreal, …) on a worker thread: the status bar shows
what is running, a click shows the live log, and a notice says when it is done or why it failed."""
import time

from PySide6.QtCore import QTimer, Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (QDialog, QDialogButtonBox, QFrame, QHBoxLayout, QLabel, QMenu, QPlainTextEdit,
                               QPushButton, QToolButton, QVBoxLayout, QWidget)

from .widgets import Job

KIND_COLORS = {"info": "#3b82f6", "ok": "#22c55e", "warn": "#f59e0b", "error": "#ef4444"}
MAX_NOTICES = 4


class Notice(QFrame):
    def __init__(self, bar, text, kind, actions, key):
        super().__init__()
        self.key = key
        self.setObjectName("Notice")
        color = KIND_COLORS.get(kind, KIND_COLORS["info"])
        self.setStyleSheet(f"#Notice {{ background: #26262b; border: 1px solid #3f3f46; border-left: 4px solid {color};"
                           f" border-radius: 6px; }}")
        h = QHBoxLayout(self)
        h.setContentsMargins(12, 6, 6, 6)
        lb = QLabel(text)
        lb.setWordWrap(True)
        lb.setTextInteractionFlags(Qt.TextSelectableByMouse)
        h.addWidget(lb, 1)
        for text_, fn, tip in actions:
            b = QPushButton(text_)
            if tip:
                b.setToolTip(tip)
            b.clicked.connect(lambda _c=False, fn=fn: (fn(), bar.remove(self)))
            h.addWidget(b)
        close = QToolButton()
        close.setText("✕")
        close.setToolTip("Dismiss this message")
        close.setAutoRaise(True)
        close.clicked.connect(lambda: bar.remove(self))
        h.addWidget(close)


class NoticeBar(QWidget):
    """A stack of dismissible messages. show() with the same key replaces the earlier message with that key."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.lay = QVBoxLayout(self)
        self.lay.setContentsMargins(0, 0, 0, 8)
        self.lay.setSpacing(4)
        self.items = []
        self.history = []          # (time, kind, text) for the "Messages" menu
        self.hide()

    def show_notice(self, text, kind="info", actions=(), timeout_s=None, key=None):
        """actions: [(button text, fn, tooltip)]. timeout_s: hide by itself (None: ok/info 8 s, warn/error stay)."""
        self.history.append((time.time(), kind, text))
        del self.history[:-50]
        if key is not None:
            for n in list(self.items):
                if n.key == key:
                    self.remove(n)
        n = Notice(self, text, kind, [a if len(a) == 3 else (a[0], a[1], "") for a in actions], key)
        self.items.append(n)
        self.lay.addWidget(n)
        while len(self.items) > MAX_NOTICES:
            self.remove(self.items[0])
        if timeout_s is None:
            timeout_s = 8 if kind in ("ok", "info") and not actions else 0
        if timeout_s:
            QTimer.singleShot(int(timeout_s * 1000), lambda n=n: self.remove(n))
        self.show()
        return n

    def remove(self, n):
        if n in self.items:
            self.items.remove(n)
            n.setParent(None)
            n.deleteLater()
        if not self.items:
            self.hide()

    def remove_key(self, key):
        for n in list(self.items):
            if n.key == key:
                self.remove(n)

    def clear(self):
        for n in list(self.items):
            self.remove(n)


class LogDialog(QDialog):
    def __init__(self, entry, parent=None):
        super().__init__(parent)
        self.entry = entry
        self.setWindowTitle(entry.title)
        self.resize(760, 440)
        lay = QVBoxLayout(self)
        self.status = QLabel()
        self.status.setObjectName("H2")
        lay.addWidget(self.status)
        self.text = QPlainTextEdit(readOnly=True)
        self.text.setFont(QFont("Consolas", 9))
        self.text.setPlainText("\n".join(entry.lines))
        lay.addWidget(self.text)
        bb = QDialogButtonBox()
        self.cancel_btn = bb.addButton("Cancel job", QDialogButtonBox.ActionRole)
        self.cancel_btn.setToolTip("Ask the job to stop. Files it already wrote stay.")
        self.cancel_btn.clicked.connect(entry.request_cancel)
        bb.addButton(QDialogButtonBox.Close).clicked.connect(self.accept)
        lay.addWidget(bb)
        entry.job.log.connect(self.text.appendPlainText)
        self._update()
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._update)
        self._timer.start(500)

    def _update(self):
        self.status.setText(self.entry.state_text())
        self.cancel_btn.setVisible(self.entry.state == "running")


class JobEntry:
    def __init__(self, tray, title, fn, on_done, success_text):
        self.tray = tray
        self.title = title
        self.on_done = on_done
        self.success_text = success_text
        self.lines = []
        self.state = "running"
        self.error = ""
        self.started = time.time()
        self.job = Job(fn)
        self.job.log.connect(self.lines.append)
        self.job.finished.connect(self._finished)
        self.job.failed.connect(lambda msg: self._finished({"ok": False, "error": msg}))

    def request_cancel(self):
        self.job.cancel = True
        self.lines.append("Cancelling…")

    def state_text(self):
        secs = int(time.time() - self.started)
        return {"running": f"Working… ({secs} s)", "ok": "Done", "failed": f"Failed: {self.error}"}[self.state]

    def _finished(self, res):
        failed = isinstance(res, dict) and (res.get("ok") is False or res.get("error"))
        self.state = "failed" if failed else "ok"
        if failed:
            self.error = (res.get("error") or "see the log").strip().splitlines()[-1][:200]
            self.lines.append("ERROR: " + (res.get("error") or ""))
        self.tray._job_done(self, res)


class JobTray(QToolButton):
    """Status bar button: what runs in the background. Click: the log of each recent job."""

    def __init__(self, notices, parent=None):
        super().__init__(parent)
        self.notices = notices
        self.entries = []
        self.setAutoRaise(True)
        self.setPopupMode(QToolButton.InstantPopup)
        self.setToolTip("Background jobs. Click to see what each one did (its log), or to cancel one.")
        self.menu_ = QMenu(self)
        self.menu_.aboutToShow.connect(self._fill_menu)
        self.setMenu(self.menu_)
        self._refresh()

    def run(self, title, fn, on_done=None, success_text=None, quiet=False):
        """fn(log, cancelled) runs on a worker thread. on_done(result) runs on the UI thread after it ends.
        success_text: the notice when it worked (None: "<title>: done"); quiet=True: no success notice."""
        e = JobEntry(self, title, fn, on_done, None if quiet else (success_text or f"{title}: done"))
        self.entries.append(e)
        del self.entries[:-20]
        e.job.start()
        self._refresh()
        return e

    def running(self):
        return [e for e in self.entries if e.state == "running"]

    def show_log(self, entry):
        LogDialog(entry, self.window()).exec()

    def _job_done(self, e, res):
        self._refresh()
        if e.on_done:
            try:
                e.on_done(res)
            except Exception as ex:  # noqa: BLE001 - a callback error must not hide the job result
                e.lines.append(f"ERROR in follow-up: {ex}")
                e.state, e.error = "failed", str(ex)
        if e.state == "failed":
            self.notices.show_notice(f"{e.title} failed: {e.error}", "error",
                                     [("Show log", lambda e=e: self.show_log(e), "What the job did, step by step")])
        elif e.success_text:
            self.notices.show_notice(e.success_text, "ok")

    def _refresh(self):
        n = len(self.running())
        if n:
            self.setText(f"⟳  {self.running()[-1].title}" + (f"  (+{n - 1} more)" if n > 1 else ""))
        else:
            self.setText("No background jobs" if not self.entries else "Background jobs: idle")
        if n and not getattr(self, "_ticking", False):
            self._ticking = True
            QTimer.singleShot(1000, self._tick)

    def _tick(self):
        self._ticking = False
        self._refresh()

    def _fill_menu(self):
        self.menu_.clear()
        if not self.entries:
            self.menu_.addAction("Nothing has run yet").setEnabled(False)
            return
        icons = {"running": "⟳", "ok": "✓", "failed": "✕"}
        for e in reversed(self.entries):
            self.menu_.addAction(f"{icons[e.state]}  {e.title}  ·  {time.strftime('%H:%M', time.localtime(e.started))}",
                                 lambda e=e: self.show_log(e))
