"""Keeping the team in step through Plastic, in the background (any project inside a Plastic workspace).

Every two minutes, on a worker thread (never the UI thread):
- check in GM's Screen's own data (statuses, assignees, notes, issues, activity), so teammates see changes
  without anyone remembering to check them in. Work files are never touched.
- count changesets teammates checked in that this workspace does not have yet (the "new from team" badge).
"""
import threading
import traceback

from PySide6.QtCore import QObject, QTimer, Signal

from ..core import plastic

INTERVAL_MS = 120_000


class TeamSync(QObject):
    incoming_changed = Signal(int)      # changesets on the server this workspace doesn't have
    tracker_failed = Signal(str)        # the automatic check-in of tracker data failed (message)
    tracker_shared = Signal(int)        # files checked in

    def __init__(self, parent=None):
        super().__init__(parent)
        self.root = ""
        self.ws = ""
        self.who = ""
        self.incoming = 0
        self._busy = False
        self._last_error = ""
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.tick)

    def set_project(self, project):
        self.root, self.ws, self.incoming = "", "", 0
        self.timer.stop()
        self.incoming_changed.emit(0)
        if project is None:
            return
        self.root = project.root
        self.who = project.user_name(project.user_id) if project.user_id else ""
        threading.Thread(target=self._find_ws, args=(project.root,), daemon=True).start()

    def _find_ws(self, root):
        ws = plastic.workspace_root(root) if plastic.available() else ""
        if root != self.root:
            return
        self.ws = ws
        if ws:
            QTimer.singleShot(0, self._start)

    def _start(self):
        if self.ws:
            self.timer.start(INTERVAL_MS)
            QTimer.singleShot(5000, self.tick)

    @property
    def active(self):
        return bool(self.ws)

    def tick(self):
        if self._busy or not self.ws:
            return
        self._busy = True
        threading.Thread(target=self._work, args=(self.root,), daemon=True).start()

    def _work(self, root):
        try:
            try:
                _cs, n = plastic.checkin_tracker(root, self.who)
                self._last_error = ""
                if n:
                    self.tracker_shared.emit(n)
            except plastic.PlasticError as e:
                msg = str(e).strip().splitlines()[-1] if str(e).strip() else "unknown error"
                if msg != self._last_error:        # say it once, not every two minutes
                    self._last_error = msg
                    self.tracker_failed.emit(msg)
            n = plastic.incoming(root)
            if root == self.root and n != self.incoming:
                self.incoming = n
                self.incoming_changed.emit(n)
        except Exception:  # noqa: BLE001
            traceback.print_exc()
        finally:
            self._busy = False
