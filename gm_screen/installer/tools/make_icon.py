"""Draw the GM's Screen icon (amber three-panel GM screen on the app's dark background).

Writes gmscreen/resources/gmscreen.png (256 px, window icon), gmscreen/resources/gmscreen.ico
(16-256 px: BMP entries up to 48 px, PNG for 256 px, the usual Windows layout) and
installer/welcome.bmp (164x314, the installer's welcome/finish page side image).
Needs PySide6. Run from anywhere:  python installer/tools/make_icon.py
"""
import os
import struct
import sys

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QGuiApplication, QImage, QPainter, QPen, QPolygonF

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
OUT = os.path.join(ROOT, "gmscreen", "resources")
SIZES = [16, 20, 24, 32, 40, 48, 64, 256]
BG, BORDER = "#18181b", "#3f3f46"
FRONT, SIDE, TOP = "#f59e0b", "#b45309", "#fbbf24"


def draw(s):
    img = QImage(s, s, QImage.Format_ARGB32)
    img.fill(Qt.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing)
    m = max(0.5, s * 0.03)
    bw = max(1.0, s / 64)
    rect = QRectF(m + bw / 2, m + bw / 2, s - 2 * m - bw, s - 2 * m - bw)
    p.setPen(QPen(QColor(BORDER), bw) if s >= 24 else Qt.NoPen)
    p.setBrush(QColor(BG))
    p.drawRoundedRect(rect, s * 0.2, s * 0.2)
    p.setPen(Qt.NoPen)
    gap = max(1.0, s * 0.03)
    top, bot = s * 0.25, s * 0.75
    cx0, cx1 = s * 0.355, s * 0.645          # front panel
    ox = s * 0.14                             # outer edge of the side panels
    d = s * 0.075                             # perspective: outer edges are shorter
    # side panels (angled away)
    for inner, outer in ((cx0 - gap, ox), (cx1 + gap, s - ox)):
        poly = QPolygonF([QPointF(inner, top), QPointF(outer, top + d), QPointF(outer, bot - d * 0.45),
                          QPointF(inner, bot)])
        p.setBrush(QColor(SIDE))
        p.drawPolygon(poly)
    # front panel
    p.setBrush(QColor(FRONT))
    p.drawRect(QRectF(cx0, top, cx1 - cx0, bot - top))
    # top highlight on the front panel
    if s >= 32:
        p.setBrush(QColor(TOP))
        p.drawRect(QRectF(cx0, top, cx1 - cx0, max(1.0, s * 0.045)))
    p.end()
    return img


def png_bytes(img):
    ba = QByteArray()
    buf = QBuffer(ba)
    buf.open(QIODevice.WriteOnly)
    img.save(buf, "PNG")
    buf.close()
    return bytes(ba.data())


def bmp_entry(img):
    s = img.width()
    img = img.convertToFormat(QImage.Format_ARGB32)
    rows = [bytes(img.constScanLine(y))[: s * 4] for y in range(s)]
    xor = b"".join(reversed(rows))                      # bottom-up BGRA
    mask_row = ((s + 31) // 32) * 4
    and_mask = b"\0" * (mask_row * s)                   # alpha channel does the work
    header = struct.pack("<IiiHHIIiiII", 40, s, s * 2, 1, 32, 0, len(xor) + len(and_mask), 0, 0, 0, 0)
    return header + xor + and_mask


def write_ico(path, images):
    entries, blobs = [], []
    offset = 6 + 16 * len(images)
    for img in images:
        s = img.width()
        data = png_bytes(img) if s >= 256 else bmp_entry(img)
        entries.append(struct.pack("<BBBBHHII", s % 256, s % 256, 0, 0, 1, 32, len(data), offset))
        blobs.append(data)
        offset += len(data)
    with open(path, "wb") as f:
        f.write(struct.pack("<HHH", 0, 1, len(images)))
        f.write(b"".join(entries))
        f.write(b"".join(blobs))


def welcome_bitmap(path):
    w, h = 164, 314
    img = QImage(w, h, QImage.Format_RGB32)
    img.fill(QColor(BG))
    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing)
    p.setRenderHint(QPainter.TextAntialiasing)
    p.fillRect(0, 0, 4, h, QColor(FRONT))              # amber accent edge
    icon = draw(112)
    p.drawImage((w - icon.width()) // 2, 56, icon)
    f = QFont("Segoe UI")
    f.setPixelSize(19)
    f.setBold(True)
    p.setFont(f)
    p.setPen(QColor("#e4e4e7"))
    p.drawText(0, 182, w, 28, Qt.AlignHCenter | Qt.AlignVCenter, "GM's Screen")
    f.setPixelSize(11)
    f.setBold(False)
    p.setFont(f)
    p.setPen(QColor("#a1a1aa"))
    p.drawText(0, 210, w, 40, Qt.AlignHCenter | Qt.AlignTop, "assets · tasks · dev tracker")
    p.end()
    img.convertToFormat(QImage.Format_RGB888).save(path, "BMP")


def main():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = QGuiApplication(sys.argv)  # noqa: F841
    os.makedirs(OUT, exist_ok=True)
    images = [draw(s) for s in SIZES]
    images[-1].save(os.path.join(OUT, "gmscreen.png"))
    write_ico(os.path.join(OUT, "gmscreen.ico"), images)
    welcome_bitmap(os.path.join(ROOT, "installer", "welcome.bmp"))
    sheet = QImage(sum(SIZES) + 10 * len(SIZES), 256, QImage.Format_ARGB32)
    sheet.fill(QColor("#e4e4e7"))
    p = QPainter(sheet)
    x = 0
    for img in images:
        p.drawImage(x, 0, img)
        x += img.width() + 10
    p.end()
    sheet.save(os.path.join(os.environ.get("TMPDIR", "/tmp"), "gmscreen_icon_sheet.png"))
    print("wrote", OUT)


if __name__ == "__main__":
    main()
