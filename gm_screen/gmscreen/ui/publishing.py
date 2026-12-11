"""Background publishing while GM's Screen is open (Game projects in a Plastic workspace).

Every minute, on a worker thread (never the UI thread):
- catch up on check-ins of yours that the Plastic trigger did not publish (publisher.catch_up),
- work through the publish queue (publisher.worker_main; one worker per computer, so it never runs twice),
- put your Unreal back to the publish for live edits you undid in Plastic (publisher.restore_reverted).
"""
import threading
import time
import traceback

from PySide6.QtCore import QObject, QTimer, Signal

from ..core import pipeline_core as pc
from ..core import plastic
from ..core import publisher

INTERVAL_MS = 60_000


class PublishService(QObject):
    changed = Signal()          # something was published: rescan the project
    results = Signal(list)      # publish outcomes since the last tick (publisher.record_result dicts)

    def __init__(self, settings, parent=None):
        super().__init__(parent)
        self.settings = settings
        self.root = ""
        self.ws = ""
        self._busy = False
        self._seen = time.time()       # only results after GM's Screen started are shown
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.tick)

    def set_project(self, project):
        self.root, self.ws = "", ""
        self.timer.stop()
        if project is None or project.mode != pc.MODE_GAME:
            return
        self.root = project.root
        threading.Thread(target=self._find_ws, args=(project.root,), daemon=True).start()

    def _find_ws(self, root):
        ws = plastic.workspace_root(root) if plastic.available() else ""
        if root != self.root:
            return
        self.ws = ws
        if ws:
            publisher.log(f"Publishing on for {root} (Plastic workspace {ws})")
            QTimer.singleShot(0, self._start)

    def _start(self):
        if self.ws:
            self.timer.start(INTERVAL_MS)
            QTimer.singleShot(3000, self.tick)

    def tick(self):
        if self._busy or not self.ws:
            return
        self._busy = True
        threading.Thread(target=self._work, args=(self.ws,), daemon=True).start()

    def run_now(self):
        self.tick()

    def _work(self, ws):
        did = 0
        try:
            publisher.catch_up(ws)
            did += publisher.worker_main(self.settings)
            did += publisher.restore_reverted(self.settings)
        except Exception:  # noqa: BLE001
            publisher.log("Background publishing failed:\n" + traceback.format_exc())
        finally:
            self._busy = False
        try:
            new = [r for r in publisher.recent_results(self._seen)
                   if not self.root or str(r.get("dir", "")).startswith(self.root)]
            if new:
                self._seen = max(r.get("time", 0) for r in new)
                self.results.emit(new)
        except Exception:  # noqa: BLE001
            pass
        if did:
            self.changed.emit()
