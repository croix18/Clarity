"""Draw the Clarity app icon and write clarity/assets/clarity.ico (PNG-in-ICO) and clarity.png."""
import io
import os
import struct
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QBuffer, QIODevice, QPointF, QRectF, Qt  # noqa: E402
from PySide6.QtGui import QColor, QGuiApplication, QImage, QPainter, QPainterPath  # noqa: E402

NAVY, TURQ, CREAM = QColor("#14213D"), QColor("#3CC3B6"), QColor("#FBF7EE")


def draw(size: int) -> QImage:
    img = QImage(size, size, QImage.Format_ARGB32)
    img.fill(Qt.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing)
    s = size / 256
    p.setPen(Qt.NoPen)
    p.setBrush(NAVY)
    p.drawRoundedRect(QRectF(8 * s, 8 * s, 240 * s, 240 * s), 56 * s, 56 * s)
    tri = QPainterPath()
    tri.moveTo(96 * s, 72 * s)
    tri.lineTo(96 * s, 184 * s)
    tri.lineTo(188 * s, 128 * s)
    tri.closeSubpath()
    p.setBrush(TURQ)
    p.drawPath(tri)
    if size >= 32:  # a small sparkle, dropped at tiny sizes where it would be a smudge
        cx, cy, r, w = 186 * s, 70 * s, 26 * s, 6 * s
        star = QPainterPath()
        star.moveTo(cx, cy - r)
        star.quadTo(QPointF(cx + w, cy - w), QPointF(cx + r, cy))
        star.quadTo(QPointF(cx + w, cy + w), QPointF(cx, cy + r))
        star.quadTo(QPointF(cx - w, cy + w), QPointF(cx - r, cy))
        star.quadTo(QPointF(cx - w, cy - w), QPointF(cx, cy - r))
        p.setBrush(CREAM)
        p.drawPath(star)
    p.end()
    return img


def png_bytes(img: QImage) -> bytes:
    buf = QBuffer()
    buf.open(QIODevice.WriteOnly)
    img.save(buf, "PNG")
    return bytes(buf.data())


def main(out_dir: str):
    QGuiApplication.instance() or QGuiApplication([])
    sizes = [16, 24, 32, 48, 64, 128, 256]
    pngs = [png_bytes(draw(n)) for n in sizes]
    head = struct.pack("<HHH", 0, 1, len(sizes))
    offset = 6 + 16 * len(sizes)
    entries, data = b"", b""
    for n, b in zip(sizes, pngs):
        entries += struct.pack("<BBBBHHII", n % 256, n % 256, 0, 0, 1, 32, len(b), offset + len(data))
        data += b
    with open(os.path.join(out_dir, "clarity.ico"), "wb") as f:
        f.write(head + entries + data)
    with open(os.path.join(out_dir, "clarity.png"), "wb") as f:
        f.write(pngs[-1])


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(__file__), "..", "clarity", "assets"))
