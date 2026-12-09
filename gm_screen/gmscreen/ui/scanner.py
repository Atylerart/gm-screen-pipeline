"""Reads the project on a background thread, so the window stays responsive on slow drives.

scan(project): full read (Project.build_snapshot); finished(project, snapshot) on the UI thread. On the first read
of a project, partial(project, snapshot) arrives about once a second, so a big project fills in progressively.
poll(project): cheap change check (Project.scan_signature); polled(project, signature, seconds).
A new scan request cancels a running one (its result would be out of date anyway).
"""
import threading
import time
import traceback

from PySide6.QtCore import QObject, Signal

from ..core.project import ScanCancelled


class Scanner(QObject):
    finished = Signal(object, object)          # project, Snapshot
    partial = Signal(object, object)           # project, Snapshot (first read only)
    progress = Signal(object, int, int)        # project, done, total
    polled = Signal(object, object, float)     # project, signature, seconds
    failed = Signal(object, str)               # project, message

    def __init__(self, parent=None):
        super().__init__(parent)
        self._cv = threading.Condition()
        self._scan = None          # (project, first) waiting
        self._poll = None          # project waiting
        self._running = None       # project being read
        self._thread = threading.Thread(target=self._loop, name="gms-scanner", daemon=True)
        self._thread.start()

    def busy(self):
        with self._cv:
            return self._running is not None or self._scan is not None

    def scan(self, project):
        with self._cv:
            self._scan = project
            self._poll = None
            self._cv.notify()

    def poll(self, project):
        """Ask for a change check unless a read is running or waiting. False if not queued."""
        with self._cv:
            if self._running is not None or self._scan is not None:
                return False
            self._poll = project
            self._cv.notify()
            return True

    def cancel(self):
        with self._cv:
            self._scan = None
            self._poll = None
            self._running = None

    def _cancelled(self, project):
        with self._cv:
            return self._running is not project or self._scan is not None

    def _loop(self):
        while True:
            with self._cv:
                while self._scan is None and self._poll is None:
                    self._cv.wait()
                if self._scan is not None:
                    job, project = "scan", self._scan
                    self._scan = None
                else:
                    job, project = "poll", self._poll
                self._poll = None
                self._running = project
            try:
                if job == "scan":
                    first = not project.loaded
                    snap = project.build_snapshot(
                        progress=lambda d, t, p=project: self.progress.emit(p, d, t),
                        partial=(lambda s, p=project: self.partial.emit(p, s)) if first else None,
                        cancelled=lambda p=project: self._cancelled(p))
                    self.finished.emit(project, snap)
                else:
                    t0 = time.monotonic()
                    sig = project.scan_signature(cancelled=lambda p=project: self._cancelled(p))
                    self.polled.emit(project, sig, time.monotonic() - t0)
            except ScanCancelled:
                pass
            except Exception as e:  # noqa: BLE001  (keep the thread alive; the window shows the message)
                self.failed.emit(project, f"{type(e).__name__}: {e}\n{traceback.format_exc()}")
            finally:
                with self._cv:
                    if self._running is project:
                        self._running = None
