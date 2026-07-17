"""
icons.py

Hand-painted stand-ins for the Lucide icon set (the decided icon
library -- see design_tokens.py's ICON_SET). Each icon is drawn with
QPainter in Lucide's visual language: 24x24 grid, ~2px stroke at that
size, round caps and joins, outline style. Painted in code rather than
loaded from SVG files so that (a) there's no python-lucide dependency
yet, and (b) every icon can be tinted to any token color at any DPI
with zero asset management. When a real Lucide pipeline lands (Phase 4
polish, if ever needed), only this module changes -- callers just say
icons.pixmap("refresh", 16, COLORS.text_secondary).

Inventory: target, external_link, refresh, clock, check, check_circle,
settings, help, camera, speaker, play.
"""

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QApplication


def pixmap(name: str, size: int, color: str) -> QPixmap:
    """Render icon `name` at `size` px (DPI-aware), stroked in `color`."""
    dpr = QApplication.primaryScreen().devicePixelRatio() if QApplication.instance() else 1.0
    w = int(size * dpr)
    pm = QPixmap(w, w)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    pen = QPen(QColor(color), max(1.0, w * (2.0 / 24.0)))  # Lucide: 2px on a 24 grid
    pen.setCapStyle(Qt.RoundCap)
    pen.setJoinStyle(Qt.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.NoBrush)
    _PAINTERS[name](p, float(w), QColor(color))
    p.end()
    pm.setDevicePixelRatio(dpr)
    return pm


def icon(name: str, size: int, color: str) -> QIcon:
    return QIcon(pixmap(name, size, color))


# -- individual painters (w = pixmap width; pen already set) -----------------

def _target(p: QPainter, w: float, c: QColor):
    center = QPointF(w / 2, w / 2)
    p.drawEllipse(center, w * 0.38, w * 0.38)
    p.drawEllipse(center, w * 0.22, w * 0.22)
    p.setBrush(c)
    p.drawEllipse(center, w * 0.05, w * 0.05)


def _external_link(p: QPainter, w: float, c: QColor):
    path = QPainterPath()  # box with the top-right side open
    path.moveTo(w * 0.55, w * 0.25)
    path.lineTo(w * 0.28, w * 0.25)
    path.lineTo(w * 0.28, w * 0.75)
    path.lineTo(w * 0.78, w * 0.75)
    path.lineTo(w * 0.78, w * 0.48)
    p.drawPath(path)
    p.drawLine(QPointF(w * 0.52, w * 0.48), QPointF(w * 0.85, w * 0.15))  # arrow shaft
    p.drawLine(QPointF(w * 0.62, w * 0.15), QPointF(w * 0.85, w * 0.15))  # arrowhead
    p.drawLine(QPointF(w * 0.85, w * 0.15), QPointF(w * 0.85, w * 0.38))


def _refresh(p: QPainter, w: float, c: QColor):
    rect = QRectF(w * 0.15, w * 0.15, w * 0.7, w * 0.7)
    p.drawArc(rect, 30 * 16, 140 * 16)   # top arc
    p.drawArc(rect, 210 * 16, 140 * 16)  # bottom arc
    # arrowheads at each arc's leading end
    p.drawLine(QPointF(w * 0.80, w * 0.12), QPointF(w * 0.80, w * 0.32))
    p.drawLine(QPointF(w * 0.80, w * 0.32), QPointF(w * 0.60, w * 0.32))
    p.drawLine(QPointF(w * 0.20, w * 0.88), QPointF(w * 0.20, w * 0.68))
    p.drawLine(QPointF(w * 0.20, w * 0.68), QPointF(w * 0.40, w * 0.68))


def _clock(p: QPainter, w: float, c: QColor):
    center = QPointF(w / 2, w / 2)
    p.drawEllipse(center, w * 0.38, w * 0.38)
    p.drawLine(center, QPointF(w * 0.5, w * 0.26))   # minute hand
    p.drawLine(center, QPointF(w * 0.66, w * 0.58))  # hour hand


def _check(p: QPainter, w: float, c: QColor):
    path = QPainterPath()
    path.moveTo(w * 0.22, w * 0.54)
    path.lineTo(w * 0.42, w * 0.72)
    path.lineTo(w * 0.78, w * 0.28)
    p.drawPath(path)


def _check_circle(p: QPainter, w: float, c: QColor):
    p.drawEllipse(QPointF(w / 2, w / 2), w * 0.40, w * 0.40)
    path = QPainterPath()
    path.moveTo(w * 0.33, w * 0.52)
    path.lineTo(w * 0.46, w * 0.64)
    path.lineTo(w * 0.68, w * 0.36)
    p.drawPath(path)


def _settings(p: QPainter, w: float, c: QColor):
    # Gear: hub circle + 8 radial teeth (round caps read as a gear at
    # small sizes without Lucide's full bezier outline).
    center = QPointF(w / 2, w / 2)
    p.drawEllipse(center, w * 0.16, w * 0.16)
    from math import cos, radians, sin

    for angle in range(0, 360, 45):
        a = radians(angle)
        p.drawLine(
            QPointF(w / 2 + cos(a) * w * 0.28, w / 2 + sin(a) * w * 0.28),
            QPointF(w / 2 + cos(a) * w * 0.40, w / 2 + sin(a) * w * 0.40),
        )


def _help(p: QPainter, w: float, c: QColor):
    p.drawEllipse(QPointF(w / 2, w / 2), w * 0.40, w * 0.40)
    f = QFont()
    f.setPixelSize(int(w * 0.45))
    f.setBold(True)
    p.setFont(f)
    p.drawText(QRectF(0, 0, w, w * 0.98), Qt.AlignCenter, "?")


def _camera(p: QPainter, w: float, c: QColor):
    path = QPainterPath()
    path.addRoundedRect(QRectF(w * 0.15, w * 0.3, w * 0.7, w * 0.45), w * 0.08, w * 0.08)
    p.drawPath(path)
    p.drawLine(QPointF(w * 0.38, w * 0.3), QPointF(w * 0.44, w * 0.18))
    p.drawLine(QPointF(w * 0.44, w * 0.18), QPointF(w * 0.58, w * 0.18))
    p.drawLine(QPointF(w * 0.58, w * 0.18), QPointF(w * 0.64, w * 0.3))
    p.drawEllipse(QPointF(w * 0.5, w * 0.52), w * 0.12, w * 0.12)


def _speaker(p: QPainter, w: float, c: QColor):
    path = QPainterPath()
    path.moveTo(w * 0.2, w * 0.4)
    path.lineTo(w * 0.33, w * 0.4)
    path.lineTo(w * 0.5, w * 0.25)
    path.lineTo(w * 0.5, w * 0.75)
    path.lineTo(w * 0.33, w * 0.6)
    path.lineTo(w * 0.2, w * 0.6)
    path.closeSubpath()
    p.drawPath(path)
    p.drawArc(QRectF(w * 0.42, w * 0.32, w * 0.36, w * 0.36), -60 * 16, 120 * 16)


def _play(p: QPainter, w: float, c: QColor):
    path = QPainterPath()
    path.moveTo(w * 0.32, w * 0.24)
    path.lineTo(w * 0.32, w * 0.76)
    path.lineTo(w * 0.76, w * 0.5)
    path.closeSubpath()
    p.drawPath(path)


_PAINTERS = {
    "target": _target,
    "external_link": _external_link,
    "refresh": _refresh,
    "clock": _clock,
    "check": _check,
    "check_circle": _check_circle,
    "settings": _settings,
    "help": _help,
    "camera": _camera,
    "speaker": _speaker,
    "play": _play,
}
