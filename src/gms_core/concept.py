"""Concept task: layered paintings (.psd) beside the item's Blender files, opened in the artist's painting app, and
Publish, which writes each chosen painting's flattened image into the item's Ref folder (nothing goes to Unreal).

Paintings are <Name>_Concept.psd, <Name>_Concept_02.psd, ... (any .psd / .psb whose name starts with <Name>_Concept
counts, so <Name>_Concept_Front.psd does too). Publish reads the composite image the painting app saves inside the
file (Photoshop: Maximize PSD Compatibility, on by default) and writes Ref/<painting name>.png.

Plain Python on purpose (no imaging library): GM's Screen, the MCP server and the tests use it as is."""
import os
import re
import struct
import zlib

from . import model, project
from .util import now_iso, rel

PAINT_EXTS = (".psd", ".psb")
NEW_SIZE = (3840, 2160)           # new paintings: 16:9 UHD, white


# ---------------------------------------------------------------------------
# Files
# ---------------------------------------------------------------------------
def prefix(entity_dir):
    """<Name>_Concept: the start of every concept file name (the layout's concept_file name)."""
    return os.path.splitext(os.path.basename(model.concept_file(entity_dir)))[0]


def paintings(entity_dir):
    """Every concept painting of the item (full paths), in name order."""
    start = prefix(entity_dir).lower()
    try:
        names = os.listdir(entity_dir)
    except OSError:
        return []
    out = [os.path.join(entity_dir, n) for n in names
           if n.lower().startswith(start) and os.path.splitext(n)[1].lower() in PAINT_EXTS
           and os.path.isfile(os.path.join(entity_dir, n))]
    return sorted(out, key=lambda p: os.path.basename(p).lower())


def next_painting(entity_dir):
    """Path for a new painting: <Name>_Concept.psd, else the first free <Name>_Concept_NN.psd."""
    base = os.path.join(entity_dir, prefix(entity_dir))
    taken = {os.path.basename(p).lower() for p in paintings(entity_dir)}
    if os.path.basename(base + ".psd").lower() not in taken:
        return base + ".psd"
    n = 2
    while os.path.basename(f"{base}_{n:02d}.psd").lower() in taken:
        n += 1
    return f"{base}_{n:02d}.psd"


def image_path(entity_dir, painting):
    """Ref/<painting name>.png: where Publish writes the painting's flattened image."""
    return os.path.join(model.ref_dir(entity_dir), os.path.splitext(os.path.basename(painting))[0] + ".png")


# ---------------------------------------------------------------------------
# Writing a blank painting
# ---------------------------------------------------------------------------
def _packbits_fill(value, width):
    """One PackBits-compressed row of width bytes, all value."""
    out = bytearray()
    left = width
    while left:
        n = min(128, left)
        if n == 1:
            out += bytes((0, value))
        else:
            out += bytes(((257 - n) & 0xFF, value))
        left -= n
    return bytes(out)


def write_blank_psd(path, size=NEW_SIZE):
    """A white RGB 8-bit .psd with no layers (it opens as one Background layer). Never overwrites a file."""
    w, h = size
    if os.path.exists(path):
        raise FileExistsError(path)
    row = _packbits_fill(255, w)
    rows = 3 * h
    with open(path, "xb") as f:
        f.write(b"8BPS" + struct.pack(">H6xHIIHH", 1, 3, h, w, 8, 3))
        f.write(struct.pack(">I", 0))             # colour mode data
        f.write(struct.pack(">I", 0))             # image resources
        f.write(struct.pack(">I", 0))             # layer and mask information
        f.write(struct.pack(">H", 1))             # image data: RLE
        f.write(struct.pack(">H", len(row)) * rows)
        f.write(row * rows)
    return path


# ---------------------------------------------------------------------------
# Reading the composite image
# ---------------------------------------------------------------------------
class PaintingError(Exception):
    pass


def _unpackbits(data, pos, length, width):
    """Decode one PackBits row (length bytes at pos) into width bytes."""
    out = bytearray()
    end = pos + length
    while pos < end and len(out) < width:
        n = data[pos]
        pos += 1
        if n < 128:
            out += data[pos:pos + n + 1]
            pos += n + 1
        elif n > 128:
            out += data[pos:pos + 1] * (257 - n)
            pos += 1
    if len(out) < width:
        out += b"\0" * (width - len(out))
    return bytes(out[:width])


def read_composite(path):
    """(width, height, 3, rows): the flattened image a .psd / .psb carries, 8 bits per channel, each row
    interleaved RGB. Raises PaintingError when the file can't give one."""
    with open(path, "rb") as f:
        data = f.read()
    if data[:4] != b"8BPS":
        raise PaintingError(f"{os.path.basename(path)} is not a Photoshop file")
    version, nch, h, w, depth, mode = struct.unpack(">H6xHIIHH", data[4:26])
    big = version == 2
    pos = 26
    (n,) = struct.unpack(">I", data[pos:pos + 4])               # colour mode data
    pos += 4 + n
    (n,) = struct.unpack(">I", data[pos:pos + 4])               # image resources
    res_end = pos + 4 + n
    merged = _has_merged_data(data, pos + 4, res_end)
    pos = res_end
    if big:                                                     # layer and mask information
        (n,) = struct.unpack(">Q", data[pos:pos + 8])
        pos += 8 + n
    else:
        (n,) = struct.unpack(">I", data[pos:pos + 4])
        pos += 4 + n
    if merged is False:
        raise PaintingError(f"{os.path.basename(path)} was saved without a flattened image. In Photoshop, turn on "
                            "Preferences > File Handling > Maximize PSD and PSB File Compatibility, save it again, "
                            "then publish")
    if mode not in (1, 3) or depth not in (8, 16):
        what = {4: "CMYK", 2: "Indexed", 9: "Lab", 7: "Multichannel", 0: "Bitmap"}.get(mode, f"mode {mode}")
        raise PaintingError(f"{os.path.basename(path)} is {what if mode not in (1, 3) else f'{depth}-bit'}. Save it "
                            "as RGB, 8 or 16 bits per channel, then publish")
    (comp,) = struct.unpack(">H", data[pos:pos + 2])
    pos += 2
    use = (3 if mode == 3 else 1)
    keep = use                    # colour only: extra channels can be saved selections, not transparency
    bpc = depth // 8
    rowbytes = w * bpc
    planes = []
    if comp == 0:
        for c in range(keep):
            start = pos + c * h * rowbytes
            planes.append([data[start + y * rowbytes:start + (y + 1) * rowbytes] for y in range(h)])
    elif comp == 1:
        cw = 4 if big else 2
        counts = struct.unpack(f">{nch * h}{'I' if big else 'H'}", data[pos:pos + nch * h * cw])
        pos += nch * h * cw
        for c in range(keep):
            rows = []
            for y in range(h):
                n = counts[c * h + y]
                rows.append(_unpackbits(data, pos, n, rowbytes))
                pos += n
            planes.append(rows)
    else:
        raise PaintingError(f"{os.path.basename(path)} uses ZIP compression for its flattened image, which GM's "
                            "Screen can't read. Save it again from Photoshop or Moko, then publish")
    if bpc == 2:                                                # 16-bit: keep the high byte
        planes = [[r[0::2] for r in rows] for rows in planes]
    if mode == 1:                                               # grey: copy into R, G and B
        planes = [planes[0], planes[0], planes[0]] + planes[1:]
    out = []
    for y in range(h):
        row = bytearray(w * 3)
        row[0::3], row[1::3], row[2::3] = planes[0][y], planes[1][y], planes[2][y]
        out.append(bytes(row))
    return w, h, 3, out


def _has_merged_data(data, pos, end):
    """The version-info resource's "has real merged data" flag: True / False, or None when there is none."""
    while pos + 12 <= end and data[pos:pos + 4] == b"8BIM":
        (rid,) = struct.unpack(">H", data[pos + 4:pos + 6])
        nlen = data[pos + 6]
        p = pos + 6 + 1 + nlen
        if (1 + nlen) % 2:
            p += 1
        (size,) = struct.unpack(">I", data[p:p + 4])
        body = p + 4
        if rid == 0x0421 and size >= 5:
            return bool(data[body + 4])
        pos = body + size + (size % 2)
    return None


def write_png(path, w, h, channels, rows):
    def chunk(kind, body):
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body) & 0xFFFFFFFF)
    raw = b"".join(b"\0" + r for r in rows)
    png = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6 if channels == 4 else 2, 0, 0, 0))
           + chunk(b"IDAT", zlib.compress(raw, 6)) + chunk(b"IEND", b""))
    tmp = path + ".tmp"
    with open(tmp, "wb") as f:
        f.write(png)
    os.replace(tmp, path)
    return path


# ---------------------------------------------------------------------------
# Publish records and state
# ---------------------------------------------------------------------------
def _fp(path):
    from .publish import fingerprint
    return fingerprint(path)


def _same(path, fp):
    from .publish import unchanged
    return unchanged(path, fp)


def records(entity_dir, data=None):
    data = data if data is not None else model.entity_data(entity_dir)
    return (data or {}).get("concept_publish") or {}


def painting_state(entity_dir, painting, data=None):
    """none (never published) | changed (saved after its last publish) | current."""
    rec = records(entity_dir, data).get(rel(painting, entity_dir))
    if not rec:
        return "none"
    if not os.path.isfile(os.path.join(entity_dir, rec.get("image", "").replace("/", os.sep))):
        return "none"
    return "current" if _same(painting, rec.get("fingerprint")) else "changed"


def state(entity_dir, data=None):
    """The Concept task's row: "" without paintings, changed when any painting was saved after its last publish,
    none when none is published yet, else current."""
    states = [painting_state(entity_dir, p, data) for p in paintings(entity_dir)]
    if not states:
        return ""
    if "changed" in states:
        return "changed"
    return "current" if "current" in states else "none"


def to_publish(entity_dir, data=None):
    """The paintings a plain Publish sends: every one saved after its last publish or never published."""
    return [p for p in paintings(entity_dir) if painting_state(entity_dir, p, data) != "current"]


def publish(root, entity_dir, files=None, comment="", user="", log=print):
    """Write each painting's flattened image into Ref/ (files: the paintings to publish; None: the ones to_publish
    picks). One result, like publish.publish_task: ok when every chosen painting was written."""
    files = list(files) if files is not None else to_publish(entity_dir)
    if not files:
        have = paintings(entity_dir)
        return {"ok": False, "message": "no concept paintings yet" if not have else
                "every painting is already published as saved"}
    os.makedirs(model.ref_dir(entity_dir), exist_ok=True)
    done, errors = [], []
    for p in files:
        name = os.path.basename(p)
        try:
            w, h, ch, rows = read_composite(p)
            out = write_png(image_path(entity_dir, p), w, h, ch, rows)
        except (OSError, PaintingError, struct.error, IndexError, ValueError) as ex:
            errors.append(f"{name}: {ex}")
            log(f"{name}: not published ({ex})")
            continue
        rec = {"time": now_iso(), "user": user, "image": rel(out, entity_dir), "fingerprint": _fp(p),
               "comment": comment or ""}
        model.update_entity(entity_dir, lambda d, k=rel(p, entity_dir), r=rec:
                            d.setdefault("concept_publish", {}).__setitem__(k, r))
        log(f"{name} -> {rel(out, entity_dir)} ({w} x {h})")
        done.append(os.path.basename(out))
    if done:
        project.log_activity(root, "publish", entity_dir, "CONCEPT", to="Ref folder", text=comment)
    msg = (f"wrote {', '.join(done)} into the Ref folder" if done else "nothing was written")
    if errors:
        msg += "; not published: " + "; ".join(errors)
    return {"ok": not errors and bool(done), "message": msg, "errors": errors, "files": done,
            "warnings": []}


def painting_label(entity_dir, painting):
    return re.sub(r"\.(psd|psb)$", "", os.path.basename(painting), flags=re.I)
