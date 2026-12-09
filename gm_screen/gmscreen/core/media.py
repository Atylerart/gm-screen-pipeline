"""Movie helpers for shot thumbnails and shot info: PyAV (FFmpeg) when it is installed, else nothing.

GM's Screen's installer ships PyAV. Running from source without it, shots simply show a placeholder.
Everything here is slow on a network drive, so the app calls it from a worker thread.
"""
try:
    import av  # noqa: F401
    HAVE_AV = True
except Exception:  # noqa: BLE001  (ImportError, or a DLL that does not load)
    av = None
    HAVE_AV = False

MAX_DECODE_FRAMES = 400


def available():
    return HAVE_AV


def _rate(stream):
    for r in (getattr(stream, "average_rate", None), getattr(stream, "guessed_rate", None),
              getattr(stream, "base_rate", None)):
        try:
            if r and float(r) > 0:
                return float(r)
        except (TypeError, ZeroDivisionError):
            continue
    return None


def movie_info(path):
    """{'fps', 'frames', 'width', 'height', 'seconds'} or None."""
    if not HAVE_AV:
        return None
    try:
        with av.open(path) as c:
            if not c.streams.video:
                return None
            s = c.streams.video[0]
            fps = _rate(s)
            seconds = None
            if s.duration and s.time_base:
                seconds = float(s.duration * s.time_base)
            elif c.duration:
                seconds = c.duration / 1_000_000
            frames = int(s.frames or 0)
            if not frames and seconds and fps:
                frames = int(round(seconds * fps))
            cc = s.codec_context
            return {"fps": round(fps, 3) if fps else None, "frames": frames or None,
                    "width": cc.width or None, "height": cc.height or None,
                    "seconds": round(seconds, 3) if seconds else None}
    except Exception:  # noqa: BLE001  (corrupt / partial / unsupported file)
        return None


def movie_frame(path, max_size=480, where=0.5):
    """A frame from `where` (0..1) of the movie, scaled to fit max_size: (width, height, rgb_bytes, stride)
    or None."""
    if not HAVE_AV:
        return None
    try:
        with av.open(path) as c:
            if not c.streams.video:
                return None
            s = c.streams.video[0]
            s.thread_type = "AUTO"
            target = None
            if c.duration and c.duration > 0:
                target = c.duration * where / 1_000_000          # seconds
                try:
                    c.seek(int(c.duration * where), backward=True, any_frame=False)
                except Exception:  # noqa: BLE001  (not seekable: decode from the start)
                    c.seek(0)
            frame = None
            for i, f in enumerate(c.decode(s)):
                frame = f
                t = f.time if f.time is not None else None
                if target is None or t is None or t >= target - 0.001 or i >= MAX_DECODE_FRAMES:
                    break
            if frame is None:
                return None
            w, h = frame.width, frame.height
            scale = min(1.0, max_size / max(w, h))
            tw, th = max(2, int(w * scale) // 2 * 2), max(2, int(h * scale) // 2 * 2)
            rgb = frame.reformat(width=tw, height=th, format="rgb24")
            plane = rgb.planes[0]
            return tw, th, bytes(plane), plane.line_size
    except Exception:  # noqa: BLE001
        return None
