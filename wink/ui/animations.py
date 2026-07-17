"""
animations.py

Wink's internal animation library -- reusable motion building blocks
for the PySide6 UI. Every duration/easing here should come from
design_tokens.MOTION rather than a literal, same rule as colors.

Starts with PulseDot (requested for the status indicator, expected to
be reused a lot: recording state, tray attention, the pending badge...).
Grows as Phase 1+ needs more -- fades, slides, the checkmark pop --
rather than each screen hand-rolling its own QPropertyAnimation setup.
"""

import math

from PySide6.QtCore import QPointF, QVariantAnimation, Qt
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QWidget

try:
    from ui.design_tokens import COLORS
except ImportError:  # imported as a bare module from some other cwd
    import os
    import sys

    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from ui.design_tokens import COLORS


class PulseDot(QWidget):
    """A status dot with soft rings that radiate outward and fade --
    the classic 'live' pulse (see the reference images: a solid core
    with concentric rings expanding away from it).

    Painted entirely in code (no image assets, no pixmap scaling
    artifacts): each frame draws the core dot plus `ring_count` rings,
    each ring at its own phase of the loop. A ring's radius grows from
    the dot's edge out to `max_scale` times the dot radius while its
    opacity fades from `ring_opacity` to zero -- rings are staggered
    evenly through the cycle so a new one is always emerging as the
    previous dies, which is what makes it read as a continuous pulse
    rather than a blink.

    Driven by one looping QVariantAnimation (0.0 -> 1.0 over
    `period_ms`, infinite) -- Qt's animation clock, not a hand-rolled
    QTimer, so it stays in step with every other animation and pauses
    correctly when the widget is hidden (stop()/start() are also there
    for explicit control, e.g. a static dot in Ready state that only
    pulses while Recording).

    Usage:
        dot = PulseDot(color=COLORS.status_recording)   # pulses immediately
        dot = PulseDot(pulsing=False)                    # static dot, then:
        dot.start()                                      # ...when recording begins
    """

    def __init__(
        self,
        color: str = COLORS.status_ready,
        dot_radius: int = 5,
        ring_count: int = 2,
        period_ms: int = 1600,
        max_scale: float = 3.0,
        ring_opacity: float = 0.30,
        pulsing: bool = True,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self._color = QColor(color)
        self._dot_radius = float(dot_radius)
        self._ring_count = max(1, ring_count)
        self._max_scale = max_scale
        self._ring_opacity = ring_opacity
        self._phase = 0.0

        # Fixed square just big enough for the fully-expanded ring, so
        # layouts reserve stable space and the pulse never clips.
        side = int(2 * dot_radius * max_scale) + 2
        self.setFixedSize(side, side)

        self._anim = QVariantAnimation(self)
        self._anim.setStartValue(0.0)
        self._anim.setEndValue(1.0)
        self._anim.setDuration(period_ms)
        self._anim.setLoopCount(-1)  # forever
        self._anim.valueChanged.connect(self._on_tick)
        if pulsing:
            self._anim.start()

    # -- control ------------------------------------------------------------

    def start(self):
        if self._anim.state() != QVariantAnimation.Running:
            self._anim.start()

    def stop(self):
        """Freeze back to a plain static dot (rings disappear)."""
        self._anim.stop()
        self._phase = 0.0
        self.update()

    def set_color(self, color: str):
        self._color = QColor(color)
        self.update()

    # -- internals ----------------------------------------------------------

    def _on_tick(self, value):
        self._phase = float(value)
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        center = QPointF(self.width() / 2.0, self.height() / 2.0)

        if self._anim.state() == QVariantAnimation.Running:
            for i in range(self._ring_count):
                #

                # Stagger rings evenly through the cycle; ease-out on the
                # expansion so rings leave the dot briskly and drift at the
                # end of their life -- matches the reference examples better
                # than a linear march.
                phase = (self._phase + i / self._ring_count) % 1.0
                eased = 1.0 - (1.0 - phase) ** 2
                radius = self._dot_radius * (1.0 + eased * (self._max_scale - 1.0))
                ring = QColor(self._color)
                ring.setAlphaF(self._ring_opacity * (1.0 - phase))
                p.setBrush(ring)
                p.drawEllipse(center, radius, radius)

        p.setBrush(self._color)
        p.drawEllipse(center, self._dot_radius, self._dot_radius)
