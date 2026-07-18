"""
intro.py

The Welcome (state 1) intro, built as NINE SUBSTATES you step through
with the arrow keys (Right/Down = next, Left/Up = previous). Static poses
first; the animation between them comes later.

  1. The main-tab PULSE (a white dot with soft radiating rings -- the
     exact same style as the status dot on the main tab). Ball size
     matched to the mockup.
  2. Ball contracts (small solid dot, no rings).
  3. Ball becomes the arrows, partway out.
  4. Arrows form the logo.
  5. Logo + ";)".
  6. Logo + "Wink".
  7. Logo + "Wink" + "click to continue".
  8. Arrows converging back over the name (subtitle fading).
  9. Empty (arrows gone) -> advancing past here hands off to the next
     state.

All sizes are FRACTIONS of the widget so the layout matches the mockups
at any window size.
"""

import math

from PySide6.QtCore import QRectF, Qt, QTimer, QVariantAnimation
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen, QRadialGradient
from PySide6.QtWidgets import QWidget

try:
    from ui.design_tokens import COLORS, RADII, TYPE
except ImportError:  # pragma: no cover
    import os
    import sys
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
    from ui.design_tokens import COLORS, RADII, TYPE

WHITE = "#fafafa"

# layout fractions (of widget width, except F_CY of height) -- from the mockups
F_CY = 0.479
F_CORE = 0.0223      # pulse dot / ball core radius
F_ARM = 0.046        # bracket arm length
F_THICK = 0.28       # bracket thickness (thinner arrows)
F_GAP_X = 0.114      # bracket half-gap X at full spread (wide)
F_GAP_Y = 0.066      # bracket half-gap Y at full spread (short -- hugs the word)
F_TITLE = 0.062      # ";)" / "Wink" font px (bigger, per mockup)
F_SUB = 0.030        # subtitle font px
F_SUB_DY = 0.114     # subtitle offset below centre

# main-tab pulse parameters (mirrors PulseDot on the main window)
PULSE_MAX_SCALE = 2.4
PULSE_RINGS = 2
PULSE_OPACITY = 0.55
PULSE_MS = 6400      # 25% speed (4x slower)

N_SUBSTATES = 9


class IntroSequence(QWidget):
    def __init__(self, on_advance=None, on_back=None, font="", parent=None):
        super().__init__(parent)
        self._on_advance = on_advance
        self._on_back = on_back
        self._font = font or TYPE.family
        self.setFocusPolicy(Qt.StrongFocus)

        self._sub = 1
        self._pulse_t = 0.0
        self._pulse_anim = QVariantAnimation(self)
        self._pulse_anim.setStartValue(0.0)
        self._pulse_anim.setEndValue(1.0)
        self._pulse_anim.setDuration(PULSE_MS)
        self._pulse_anim.setLoopCount(-1)
        self._pulse_anim.valueChanged.connect(self._on_pulse)

        # static pose params
        self.ball_op = 0.0
        self.ball_scale = 1.0
        self.pulse_on = False
        self.brk_op = 0.0
        self.brk_scale = 1.0
        self.brk_spread = 1.0
        self.title = ""
        self.title_op = 1.0
        self.sub = ""
        self.sub_op = 1.0

    # -- substate control -----------------------------------------------------

    def reset(self):
        self.set_substate(1)

    def set_substate(self, n):
        self._sub = max(1, min(N_SUBSTATES, n))
        self._apply(self._sub)
        self.update()

    def _apply(self, n):
        # defaults
        self.ball_op = 0.0
        self.ball_scale = 1.0
        self.brk_op = 0.0
        self.brk_scale = 1.0
        self.brk_spread = 1.0
        self.title = ""
        self.title_op = 1.0
        self.sub = ""
        self.sub_op = 1.0
        self.pulse_on = False
        self._pulse_anim.stop()

        if n == 1:                       # the main-tab pulse
            self.ball_op = 1.0
            self.pulse_on = True
            self._pulse_anim.start()
        elif n == 2:                     # ball contracts, still pulsing
            self.ball_op = 1.0
            self.ball_scale = 0.5
            self.pulse_on = True
            self._pulse_anim.start()
        elif n == 3:                     # ball -> arrows, partway out
            self.brk_op = 1.0
            self.brk_spread = 0.4
        elif n == 4:                     # arrows form the logo
            self.brk_op = 1.0
        elif n == 5:                     # + ";)"
            self.brk_op = 1.0
            self.title = ";)"
        elif n == 6:                     # + "Wink"
            self.brk_op = 1.0
            self.title = "Wink"
        elif n == 7:                     # + "click to continue"
            self.brk_op = 1.0
            self.title = "Wink"
            self.sub = "click to continue"
        elif n == 8:                     # arrows converge over the name
            self.brk_op = 1.0
            self.brk_spread = 0.25
            self.title = "Wink"
            self.sub = "click to continue"
            self.sub_op = 0.3
        elif n == 9:                     # empty
            pass

    def _on_pulse(self, v):
        self._pulse_t = float(v)
        self.update()

    # -- navigation -----------------------------------------------------------

    def keyPressEvent(self, event):
        k = event.key()
        if k in (Qt.Key_Right, Qt.Key_Down):
            self._go(1); event.accept()
        elif k in (Qt.Key_Left, Qt.Key_Up):
            self._go(-1); event.accept()
        else:
            super().keyPressEvent(event)

    def mousePressEvent(self, event):
        if self._sub == 7 and event.button() == Qt.LeftButton:
            self._go(1)
        else:
            super().mousePressEvent(event)

    def _go(self, d):
        n = self._sub + d
        if n < 1:
            if self._on_back:
                self._on_back()
            return
        if n > N_SUBSTATES:
            if self._on_advance:
                self._on_advance()
            return
        self.set_substate(n)

    # -- painting -------------------------------------------------------------

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        # Rounded solid card (the overlay covers the whole frame incl. the
        # title bar; draw the shell's rounded corners + border so it reads
        # as one solid card, not a square patch).
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        path = QPainterPath(); path.addRoundedRect(rect, RADII.lg, RADII.lg)
        p.fillPath(path, QColor(COLORS.bg_app))
        pen = QPen(QColor(COLORS.border)); pen.setWidth(1)
        p.setPen(pen); p.setBrush(Qt.NoBrush); p.drawPath(path)
        p.setPen(Qt.NoPen)
        p.setClipPath(path)
        w, h = self.width(), self.height()
        cx, cy = w / 2.0, h * F_CY
        core = F_CORE * w

        # ball + (substate 1) main-tab pulse rings
        if self.ball_op > 0.01:
            if self.pulse_on:
                base = core * self.ball_scale
                for i in range(PULSE_RINGS):
                    phase = (self._pulse_t + i / PULSE_RINGS) % 1.0
                    eased = 1.0 - (1.0 - phase) ** 2
                    rr = base * (1.0 + eased * (PULSE_MAX_SCALE - 1.0))
                    a = PULSE_OPACITY * (1.0 - phase)
                    grad = QRadialGradient(cx, cy, rr)
                    c0 = QColor(WHITE); c0.setAlphaF(a)
                    c1 = QColor(WHITE); c1.setAlphaF(0.0)
                    grad.setColorAt(0.0, c0); grad.setColorAt(0.55, c0); grad.setColorAt(1.0, c1)
                    p.setBrush(grad)
                    p.drawEllipse(QRectF(cx - rr, cy - rr, rr * 2, rr * 2))
            r = core * self.ball_scale
            solid = QColor(WHITE); solid.setAlphaF(self.ball_op)
            p.setBrush(solid)
            p.drawEllipse(QRectF(cx - r, cy - r, r * 2, r * 2))

        # title / subtitle (painted before brackets so arrows can mask them)
        self._draw_text(p, self.title, self.title_op, cx, cy, F_TITLE,
                        COLORS.text_primary, QFont.Light)
        self._draw_text(p, self.sub, self.sub_op, cx, cy + h * F_SUB_DY, F_SUB,
                        COLORS.text_tertiary, QFont.Light)

        if self.brk_op > 0.01 and self.brk_scale > 0.001:
            self._draw_brackets(p, cx, cy)

    def _draw_text(self, p, text, op, cx, cy, f_size, color, weight):
        if not text or op <= 0.01:
            return
        w = self.width()
        f = QFont(self._font)
        f.setPixelSize(max(11, round(f_size * w)))
        f.setWeight(weight)
        p.setFont(f)
        col = QColor(color); col.setAlphaF(op)
        p.setPen(col)
        fh = f.pixelSize() * 1.6
        p.drawText(QRectF(0, cy - fh / 2, w, fh), Qt.AlignCenter, text)
        p.setPen(Qt.NoPen)

    def _draw_brackets(self, p, cx, cy):
        w = self.width()
        arm = F_ARM * w * self.brk_scale
        thick = arm * F_THICK
        r = thick / 2.0
        gap_x = F_GAP_X * w * self.brk_spread
        gap_y = F_GAP_Y * w * self.brk_spread
        col = QColor(WHITE); col.setAlphaF(self.brk_op)
        p.setBrush(col)
        tlx, tly = cx - gap_x, cy - gap_y
        p.drawRoundedRect(QRectF(tlx, tly, arm, thick), r, r)
        p.drawRoundedRect(QRectF(tlx, tly, thick, arm), r, r)
        brx, bry = cx + gap_x, cy + gap_y
        p.drawRoundedRect(QRectF(brx - arm, bry - thick, arm, thick), r, r)
        p.drawRoundedRect(QRectF(brx - thick, bry - arm, thick, arm), r, r)
