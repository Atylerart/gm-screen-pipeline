"""Thumbnails read in the background, so the window never waits on a slow drive.

Images and .blend previews are read on worker threads and saved small on this computer
(%LOCALAPPDATA%/GMScreen/cache/thumbs), keyed by path, date and size. A file is read once; a file that has no
preview is remembered too. Requests are served newest first, so the rows on screen come first.
"""
import hashlib
import os
import threading
from collections import OrderedDict

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QImage

from gms_core.util import cache_dir

from ..core.blendthumb import read_thumbnail

THUMB_SIZE = 480          # stored on disk
DISPLAY_SIZE = 256        # handed to the window (largest thumbnail shown)
THUMB_THREADS = 3
MAX_QUEUE = 400


def _hash(text):
    return hashlib.sha1(text.encode("utf-8", "replace")).hexdigest()[:20]


def thumb_file(path, stamp):
    """Cached png for a source file."""
    return os.path.join(cache_dir("thumbs"),
                        _hash(f"v2|{os.path.normcase(path)}|{int(stamp[0])}|{stamp[1]}") + ".png")


def blank(img):
    """True for a preview with nothing on it: all (nearly) one colour, or almost black. Blender writes such
    previews (e.g. a camera view of an empty or unlit scene); the next thumbnail source is used instead."""
    w, h = img.width(), img.height()
    if not w or not h:
        return True
    lo, hi, bright = 255, 0, 0
    for yi in range(16):
        for xi in range(16):
            c = img.pixelColor(min(w - 1, xi * w // 16 + w // 32), min(h - 1, yi * h // 16 + h // 32))
            if c.alpha() < 10:
                continue
            v = c.lightness()
            lo, hi = min(lo, v), max(hi, v)
            bright = max(bright, v)
    return hi < lo or hi - lo < 6 or bright < 24


def make_thumb(kind, path):
    """QImage (at most THUMB_SIZE) read from the source, or None. Raises OSError when the file cannot be read
    (offline drive, file being written): then nothing is remembered and it is tried again later."""
    if kind == "blend":
        if not os.path.isfile(path):
            raise OSError(path)
        t = read_thumbnail(path)
        if not t:
            return None
        w, h, px = t
        img = QImage(px, w, h, w * 4, QImage.Format_RGBA8888).copy()
        if blank(img):
            return None
    else:
        with open(path, "rb") as f:
            data = f.read()
        # a TGA has no signature to recognise it by, so its type is given
        img = QImage.fromData(data, "TGA") if path.lower().endswith(".tga") else QImage.fromData(data)
        if img.isNull():
            return None
    if max(img.width(), img.height()) > THUMB_SIZE:
        img = img.scaled(THUMB_SIZE, THUMB_SIZE, Qt.KeepAspectRatio, Qt.SmoothTransformation)
    return img


class MediaWorker(QObject):
    thumb_ready = Signal(object, object)   # source (kind, path, stamp), QImage or None

    def __init__(self, parent=None):
        super().__init__(parent)
        self._lock = threading.Lock()
        self._cv = threading.Condition(self._lock)
        self._thumbs = OrderedDict()        # waiting thumbnail requests (newest last)
        self._busy = set()                  # requests being read
        self._threads = []

    # ------------------------------------------------------------------ thumbnails
    def request_thumb(self, src):
        """Read src = (kind, path, (mtime, size)) in the background; thumb_ready(src, image) follows."""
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
