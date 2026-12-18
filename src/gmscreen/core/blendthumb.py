"""Read the thumbnail Blender embeds in a .blend (the TEST block), without Blender.

Handles uncompressed, gzip (old) and zstd (Blender 3.0+, default on in 5.x) files, and both the
legacy header ("BLENDER-v405") and the 5.x large header ("BLENDER17-01v0503").
Returns (width, height, rgba_bytes_top_down) or None. Blender only writes a thumbnail when the
file is saved from the UI (not from background mode).
"""
import gzip
import struct

ZSTD_MAGIC = b"\x28\xb5\x2f\xfd"
MAX_SCAN = 64 * 1024 * 1024  # stop after 64 MB of decompressed data


def _open(path):
    f = open(path, "rb")
    magic = f.read(4)
    f.seek(0)
    if magic == ZSTD_MAGIC:
        try:
            import zstandard
        except ImportError:
            f.close()
            return None
        return zstandard.ZstdDecompressor().stream_reader(f, read_across_frames=True, closefd=True)
    if magic[:2] == b"\x1f\x8b":
        return gzip.GzipFile(fileobj=f)
    return f


def _read_exact(r, n):
    buf = b""
    while len(buf) < n:
        chunk = r.read(n - len(buf))
        if not chunk:
            break
        buf += chunk
    return buf


def read_thumbnail(path):
    try:
        r = _open(path)
    except OSError:
        return None
    if r is None:
        return None
    try:
        head = _read_exact(r, 12)
        if not head.startswith(b"BLENDER"):
            return None
        if head[7:9] == b"17":  # 5.x: "BLENDER17-01v0503" (17 bytes), 64-bit block headers
            _read_exact(r, 5)
            endian = "<" if head[9:10] == b"-" or True else ">"
            # BHead: code(4) sdna(4) old(8) len(8) nr(8)
            bh_fmt, bh_size, len_index = endian + "4siQqq", 32, 3
        else:  # legacy: "BLENDER" + ptr ('_' 4 / '-' 8) + endian ('v' little / 'V' big) + "405"
            ptr = 8 if head[7:8] == b"-" else 4
            endian = "<" if head[8:9] == b"v" else ">"
            if ptr == 8:
                bh_fmt, bh_size = endian + "4siQii", 24
            else:
                bh_fmt, bh_size = endian + "4siIii", 20
            len_index = 1
        scanned = 0
        while scanned < MAX_SCAN:
            bh = _read_exact(r, bh_size)
            if len(bh) < bh_size:
                return None
            fields = struct.unpack(bh_fmt, bh)
            code, length = fields[0], fields[len_index]
            if code == b"TEST":
                data = _read_exact(r, length)
                w, h = struct.unpack(endian + "ii", data[:8])
                px = data[8:8 + w * h * 4]
                if w <= 0 or h <= 0 or len(px) < w * h * 4:
                    return None
                if not any(px[3::4]):   # empty preview (file saved from background mode)
                    return None
                rows = [px[y * w * 4:(y + 1) * w * 4] for y in range(h)]
                return w, h, b"".join(reversed(rows))  # stored bottom-up
            if code in (b"ENDB", b"DNA1", b"GLOB"):
                # Blender writes REND blocks, then TEST (the preview), then GLOB. Stopping at GLOB
                # keeps a file without a preview from being read to the end (a full download on
                # cloud drives such as Google Drive).
                return None
            # skip block data
            remaining = length
            while remaining > 0:
                chunk = r.read(min(remaining, 1 << 20))
                if not chunk:
                    return None
                remaining -= len(chunk)
            scanned += length + bh_size
        return None
    except (OSError, struct.error, ValueError):
        return None
    finally:
        try:
            r.close()
        except Exception:
            pass
