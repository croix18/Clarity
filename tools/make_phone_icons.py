"""Draw the phone app's icons (same mark as the Windows app) into phone/icons/."""
import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QRectF, Qt  # noqa: E402
from PySide6.QtGui import QColor, QGuiApplication, QImage, QPainter  # noqa: E402

sys.path.insert(0, os.path.dirname(__file__))
from make_icon import NAVY, draw  # noqa: E402


def full_bleed(size: int, inset: float) -> QImage:
    """Navy square with the mark scaled into the middle (for maskable and Apple icons)."""
    img = QImage(size, size, QImage.Format_ARGB32)
    img.fill(NAVY)
    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing)
    p.setRenderHint(QPainter.SmoothPixmapTransform)
    inner = int(size * inset)
    mark = draw(inner * 2).scaled(inner, inner, Qt.KeepAspectRatio, Qt.SmoothTransformation)
    o = (size - inner) / 2
    p.drawImage(QRectF(o, o, inner, inner), mark)
    p.end()
    return img


def main(out: str):
    QGuiApplication.instance() or QGuiApplication([])
    os.makedirs(out, exist_ok=True)
    for n in (192, 512):
        draw(n).save(os.path.join(out, f"icon-{n}.png"))
        full_bleed(n, 0.78).save(os.path.join(out, f"maskable-{n}.png"))
    full_bleed(180, 0.9).save(os.path.join(out, "apple-touch-icon.png"))
    draw(64).save(os.path.join(out, "favicon.png"))


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(__file__), "..", "phone", "icons"))
