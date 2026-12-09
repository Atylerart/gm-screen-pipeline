"""Background work for thumbnails and shot info, so the window never waits on a slow drive.

Thumbnails: images, .blend previews and a frame of a movie are read on worker threads and saved small on this PC
(%LOCALAPPDATA%/GMScreen/cache/thumbs), keyed by path, date and size. A file is read once; a file that has no
preview is remembered too. Requests are served newest first, so the rows on screen come first.
Shot info (frames / fps / size from the track files and the ref movie) is read on one more thread and cached per
project.
"""
import hashlib
import os
import queue
import threading
from collections import OrderedDict

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QImage

from ..core import media
from ..core.blendthumb import read_thumbnail
from ..core.shots import track_info
from ..core.util import cache_dir, read_json, write_json

THUMB_SIZE = 480          # stored on disk
DISPLAY_SIZE = 256        # handed to the window (largest thumbnail shown)
THUMB_THREADS = 3
MAX_QUEUE = 400


def _hash(text):
    return hashlib.sha1(text.encode("utf-8", "replace")).hexdigest()[:20]


def thumb_file(path, stamp):
    """Cached png for a source file (same names as 1.2.0 used for movie frames, so they stay valid)."""
    return os.path.join(cache_dir("thumbs"), _hash(f"{os.path.normcase(path)}|{int(stamp[0])}|{stamp[1]}") + ".png")


def make_thumb(kind, path):
    """QImage (at most THUMB_SIZE) read from the source, or None. Raises OSError when the file cannot be read
    (offline drive, file being written): then nothing is remembered and it is tried again later."""
    if kind == "movie":
        if not os.path.isfile(path):
            raise OSError(path)
        r = media.movie_frame(path, THUMB_SIZE)
        if not r:
            return None
        w, h, data, stride = r
        return QImage(data, w, h, stride, QImage.Format_RGB888).copy()
    if kind == "blend":
        if not os.path.isfile(path):
            raise OSError(path)
        t = read_thumbnail(path)
        if not t:
            return None
        w, h, px = t
        img = QImage(px, w, h, w * 4, QImage.Format_RGBA8888).copy()
    else:
        with open(path, "rb") as f:
            data = f.read()
        img = QImage.fromData(data)
        if img.isNull():
            return None
    if max(img.width(), img.height()) > THUMB_SIZE:
        img = img.scaled(THUMB_SIZE, THUMB_SIZE, Qt.KeepAspectRatio, Qt.SmoothTransformation)
    return img


class MediaWorker(QObject):
    thumb_ready = Signal(object, object)   # source (kind, path, stamp), QImage or None
    info_ready = Signal(str)               # shot folder

    def __init__(self, parent=None):
        super().__init__(parent)
        self._lock = threading.Lock()
        self._cv = threading.Condition(self._lock)
        self._thumbs = OrderedDict()        # waiting thumbnail requests (newest last)
        self._busy = set()                  # requests being read
        self._threads = []
        self._iq = queue.Queue()
        self._ipending = set()
        self._ithread = None
        self._info = {}
        self._info_path = None

    # ------------------------------------------------------------------ thumbnails
    def request_thumb(self, src):
        """Read src = (kind, path, (mtime, size)) in the background; thumb_ready(src, image) follows."""
        if src[0] == "movie" and not media.available():
            self.thumb_ready.emit(src, None)
            return
        with self._cv:
            if src in self._busy:
                return
            if src in self._thumbs:
                self._thumbs.move_to_end(src)          # on screen again: serve it sooner
                return
            self._thumbs[src] = True
            while len(self._thumbs) > MAX_QUEUE:       # scrolled far: drop the oldest wishes
                self._thumbs.popitem(last=False)
            if len(self._threads) < THUMB_THREADS:
                t = threading.Thread(target=self._thumb_loop, name=f"gms-thumb{len(self._threads)}", daemon=True)
                self._threads.append(t)
                t.start()
            self._cv.notify()

    def forget_queue(self):
        """Project changed: drop waiting requests."""
        with self._cv:
            self._thumbs.clear()

    def _thumb_loop(self):
        while True:
            with self._cv:
                while not self._thumbs:
                    self._cv.wait()
                src, _ = self._thumbs.popitem(last=True)
                self._busy.add(src)
            img = None
            try:
                img = self._load(src)
                if img is not None and max(img.width(), img.height()) > DISPLAY_SIZE:
                    img = img.scaled(DISPLAY_SIZE, DISPLAY_SIZE, Qt.KeepAspectRatio, Qt.SmoothTransformation)
            except Exception:  # noqa: BLE001  (a bad file must not stop the worker)
                img = None
            finally:
                with self._cv:
                    self._busy.discard(src)
            self.thumb_ready.emit(src, img)

    @staticmethod
    def _load(src):
        kind, path, stamp = src
        png = thumb_file(path, stamp)
        none = png[:-4] + ".none"
        if os.path.isfile(png):
            img = QImage(png)
            if not img.isNull():
                return img
        if os.path.isfile(none):
            return None
        try:
            img = make_thumb(kind, path)
        except OSError:
            return None                      # not readable now: try again next time
        if img is None:
            try:
                open(none, "w").close()      # no preview in this file version: don't read it again
            except OSError:
                pass
            return None
        tmp = png + ".tmp.png"
        if img.save(tmp, "PNG"):
            try:
                os.replace(tmp, png)
            except OSError:
                pass
        return img

    # ------------------------------------------------------------------ shot info
    def set_project(self, root):
        self.forget_queue()
        self._info_path = os.path.join(cache_dir("info"), _hash(os.path.normcase(root)) + ".json")
        with self._lock:
            self._info = read_json(self._info_path, {}) or {}

    def shot_info(self, shot):
        """Cached info for the shot (dict), or {} and the info is read in the background (info_ready). Uses only
        what the scan already read (no disk access here)."""
        sig = shot.media_signature()
        with self._lock:
            hit = self._info.get(shot.dir)
        if hit and hit.get("sig") == sig:
            return hit.get("info", {})
        if sig:
            self._put_info(shot.dir, (sig, dict(shot.refs()), dict(shot.track_dirs())))
        return {}

    def _put_info(self, shot_dir, payload):
        with self._lock:
            if shot_dir in self._ipending:
                return
            self._ipending.add(shot_dir)
        self._iq.put((shot_dir, payload))
        if self._ithread is None:
            self._ithread = threading.Thread(target=self._info_loop, name="gms-info", daemon=True)
            self._ithread.start()

    def _info_loop(self):
        while True:
            shot_dir, payload = self._iq.get()
            try:
                self._make_info(shot_dir, *payload)
            except Exception:  # noqa: BLE001
                pass
            finally:
                with self._lock:
                    self._ipending.discard(shot_dir)
            self.info_ready.emit(shot_dir)

    def _make_info(self, shot_dir, sig, refs, tracks):
        info = {}
        for plate in sorted(tracks):
            ti = track_info(tracks[plate])
            if ti:
                info.update(ti)
                info["plate"] = plate
                break
        ref = refs.get(info.get("plate")) or (refs[sorted(refs)[0]] if refs else None)
        if ref:
            mi = media.movie_info(ref) or {}
            if mi.get("fps") and not info.get("fps"):
                info["fps"] = mi["fps"]
            for k in ("frames", "width", "height"):
                if mi.get(k):
                    info[k] = mi[k]
            info["ref"] = os.path.basename(ref)
        with self._lock:
            self._info[shot_dir] = {"sig": sig, "info": info}
            data = dict(self._info)
        if self._info_path:
            try:
                write_json(self._info_path, data)
            except OSError:
                pass
