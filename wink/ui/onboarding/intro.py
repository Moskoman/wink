"""
intro.py

The Welcome (state 1) cinematic intro, painted entirely in code. Beats
(placeholder timing/easing -- to be tuned later):

  1. A glowing ball pulses in the centre (~2s).
  2. The ball contracts.
  3. The ball becomes the two arrows, which move outward diagonally...
  4. ...and settle into the Wink logo positions.
  5. ";)" appears between the brackets.
  6. ";)" becomes "Wink"; the logo pulses once.
  7. Rest: logo + "Wink" + "click to continue" -- waits for a click.
  8. On click: the subtitle fades and the arrows converge back to the
     centre, masking the name.
  9. The arrows shrink to nothing -> on_complete() (the caller restores
     the title bar and advances to the next state).

A generation counter (_gen) invalidates any in-flight beat if start()
is called again (e.g. re-entering the step), so it always restarts clean.
"""

import math

from PySide6.QtCore import QRectF, Qt, QTimer, QVariantAnimation
from PySide6.QtGui import QColor, QFont, QPainter, QRadialGradient
from PySide6.QtWidgets import QWidget

try:
    from ui.design_tokens import COLORS, TYPE
except ImportError:  # pragma: no cover
    import os
    import sys
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
    from ui.design_tokens import COLORS, TYPE

WHITE = "#fafafa"


class IntroSequence(QWidget):
    def __init__(self, on_complete, font="", parent=None):
        super().__init__(parent)
        self._on_complete = on_complete
        self._font = font or TYPE.family
        self._gen = 0
        self._anims = []
        self._awaiting_click = False

        # animated state
        self.ball_r = 22.0
        self.ball_op = 0.0
        self.brk_scale = 0.0      # 0 = gone, 1 = full logo size
        self.brk_spread = 0.0     # 0 = overlapped at centre, 1 = logo apart
        self.brk_op = 0.0
        self.text = ""            # ";)" or "Wink"
        self.text_op = 0.0
        self.sub_op = 0.0

    # -- lifecycle ------------------------------------------------------------

    def start(self):
        self._gen += 1
        for a in self._anims:
            a.stop()
        self._anims = []
        self._awaiting_click = False
        self.ball_r, self.ball_op = 22.0, 1.0
        self.brk_scale = self.brk_spread = self.brk_op = 0.0
        self.text, self.text_op, self.sub_op = "", 0.0, 0.0
        self.update()
        self._phase1(self._gen)

    def stop(self):
        self._gen += 1
        for a in self._anims:
            a.stop()
        self._anims = []
        self._awaiting_click = False

    # -- tween helper ---------------------------------------------------------

    def _tween(self, gen, dur, step, done=None, loop=False):
        a = QVariantAnimation(self)
        a.setStartValue(0.0)
        a.setEndValue(1.0)
        a.setDuration(dur)
        if loop:
            a.setLoopCount(-1)
        a.valueChanged.connect(
            lambda v: (step(float(v)), self.update()) if gen == self._gen else None)
        if done is not None:
            a.finished.connect(lambda: done() if gen == self._gen else None)
        a.start()
        self._anims.append(a)
        return a

    def _hold(self, gen, ms, cb):
        QTimer.singleShot(ms, lambda: cb() if gen == self._gen else None)

    # -- beats ----------------------------------------------------------------

    def _phase1(self, gen):  # pulse, hold ~2s
        def step(v):
            self.ball_r = 22.0 + 5.0 * math.sin(2 * math.pi * v)
        pulse = self._tween(gen, 900, step, loop=True)
        self._hold(gen, 2000, lambda: (pulse.stop(), self._phase2(gen)))

    def _phase2(self, gen):  # contract
        self._tween(gen, 320, lambda v: setattr(self, "ball_r", 22.0 + (8.0 - 22.0) * v),
                    done=lambda: self._phase3(gen))

    def _phase3(self, gen):  # ball -> arrows, spread to logo
        def step(v):
            self.ball_op = max(0.0, 1.0 - v * 1.6)
            self.brk_op = min(1.0, v * 1.6)
            self.brk_scale = v
            self.brk_spread = v
        self._tween(gen, 520, step, done=lambda: self._phase5(gen))

    def _phase5(self, gen):  # ";)" between the brackets
        self.text = ";)"
        self._tween(gen, 260, lambda v: setattr(self, "text_op", v),
                    done=lambda: self._hold(gen, 550, lambda: self._phase6(gen)))

    def _phase6(self, gen):  # ";)" -> "Wink", pulse the logo
        def swap():
            self.text = "Wink"
            self._tween(gen, 220, lambda v: setattr(self, "text_op", v),
                        done=lambda: self._pulse_logo(gen))
        self._tween(gen, 160, lambda v: setattr(self, "text_op", 1.0 - v), done=swap)

    def _pulse_logo(self, gen):
        self._tween(gen, 480,
                    lambda v: setattr(self, "brk_scale", 1.0 + 0.12 * math.sin(math.pi * v)),
                    done=lambda: self._phase7(gen))

    def _phase7(self, gen):  # rest -- wait for a click
        self.brk_scale = 1.0
        self._tween(gen, 260, lambda v: setattr(self, "sub_op", v))
        self._awaiting_click = True

    def mousePressEvent(self, event):
        if self._awaiting_click and event.button() == Qt.LeftButton:
            self._awaiting_click = False
            self._phase8(self._gen)
        else:
            super().mousePressEvent(event)

    def _phase8(self, gen):  # subtitle fades, arrows converge over the name
        def step(v):
            self.sub_op = max(0.0, 1.0 - v * 1.5)
            self.brk_spread = 1.0 - v
        self._tween(gen, 420, step, done=lambda: self._phase9(gen))

    def _phase9(self, gen):  # arrows shrink to nothing, then finish
        def step(v):
            self.brk_scale = max(0.0, 1.0 - v)
            self.brk_op = max(0.0, 1.0 - v)
            self.text_op = max(0.0, 1.0 - v)
        self._tween(gen, 320, step, done=self._finish)

    def _finish(self):
        if self._on_complete:
            self._on_complete()

    # -- painting -------------------------------------------------------------

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        # solid dark card fill (covers where the title bar was)
        p.fillRect(self.rect(), QColor(COLORS.bg_app))
        w, h = self.width(), self.height()
        cx, cy = w / 2.0, h * 0.46

        # ball + soft glow
        if self.ball_op > 0.01:
            grad = QRadialGradient(cx, cy, self.ball_r * 2.6)
            core = QColor(WHITE); core.setAlphaF(self.ball_op)
            edge = QColor(WHITE); edge.setAlphaF(0.0)
            grad.setColorAt(0.0, core)
            grad.setColorAt(0.4, core)
            grad.setColorAt(1.0, edge)
            p.setBrush(grad); p.setPen(Qt.NoPen)
            p.drawEllipse(QRectF(cx - self.ball_r * 2.6, cy - self.ball_r * 2.6,
                                 self.ball_r * 5.2, self.ball_r * 5.2))
            solid = QColor(WHITE); solid.setAlphaF(self.ball_op)
            p.setBrush(solid)
            p.drawEllipse(QRectF(cx - self.ball_r, cy - self.ball_r,
                                 self.ball_r * 2, self.ball_r * 2))

        # brackets (the logo arrows)
        if self.brk_op > 0.01 and self.brk_scale > 0.001:
            self._draw_brackets(p, cx, cy)

        # centre text (";)" / "Wink")
        if self.text and self.text_op > 0.01:
            col = QColor(COLORS.text_primary); col.setAlphaF(self.text_op)
            p.setPen(col)
            f = QFont(self._font); f.setPixelSize(26); f.setWeight(QFont.DemiBold)
            p.setFont(f)
            p.drawText(QRectF(0, cy - 24, w, 48), Qt.AlignCenter, self.text)

        # subtitle
        if self.sub_op > 0.01:
            col = QColor(COLORS.text_tertiary); col.setAlphaF(self.sub_op)
            p.setPen(col)
            f = QFont(self._font); f.setPixelSize(14)
            p.setFont(f)
            p.drawText(QRectF(0, cy + 44, w, 24), Qt.AlignCenter, "click to continue")

    def _draw_brackets(self, p, cx, cy):
        arm = 30.0 * self.brk_scale
        thick = arm * 0.42
        r = thick / 2.0
        gap = arm * 0.85 * self.brk_spread
        col = QColor(WHITE); col.setAlphaF(self.brk_op)
        p.setPen(Qt.NoPen); p.setBrush(col)

        # top-left bracket, outer corner up-left of centre
        tlx, tly = cx - gap, cy - gap
        p.drawRoundedRect(QRectF(tlx, tly, arm, thick), r, r)   # horizontal arm
        p.drawRoundedRect(QRectF(tlx, tly, thick, arm), r, r)   # vertical arm
        # bottom-right bracket, outer corner down-right of centre
        brx, bry = cx + gap, cy + gap
        p.drawRoundedRect(QRectF(brx - arm, bry - thick, arm, thick), r, r)
        p.drawRoundedRect(QRectF(brx - thick, bry - arm, thick, arm), r, r)
