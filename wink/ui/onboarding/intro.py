"""
intro.py

The Welcome (state 1) cinematic intro, painted in code. All sizes are
FRACTIONS of the widget so the layout matches the mockups at any window
size (measured from the reference frames). Beats:

  1. A glowing ball pulses in the centre (~2s).
  2. The ball contracts.
  3. The ball becomes the two arrows, which move outward diagonally...
  4. ...and settle into the Wink logo positions.
  5. ";)" is TYPED in between the brackets (standard typed animation).
  6. ";)" is erased and "Wink" typed; the logo pulses once.
  7. Rest: logo + "Wink" + "click to continue" (typed) -- waits for click.
  8. On click: the subtitle is erased and the arrows converge back over
     the name (the brackets paint on top, masking it).
  9. The arrows shrink to nothing -> on_complete().

All text uses the house typed animation (caret + char-by-char), matching
the main tab -- via _TypedText, a paint-order-friendly re-implementation
of TypingLabel (so the converging arrows can paint over the name).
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

# --- layout, as fractions of the widget (measured from the mockups) ---
F_CY = 0.47          # logo/ball centre, fraction of height
F_BALL = 0.021       # ball core radius, fraction of width
F_ARM = 0.042        # bracket arm length, fraction of width
F_THICK = 0.40       # bracket thickness, fraction of arm
F_GAP = 0.097        # half-gap of the brackets at full spread, fraction of width
F_TITLE = 0.075      # ";)" / "Wink" font px, fraction of width
F_SUB = 0.032        # subtitle font px, fraction of width
F_SUB_DY = 0.11      # subtitle offset below centre, fraction of height


class _TypedText:
    """The house typed animation, driven for a painted (not widget) text
    slot so paint order stays under our control."""
    CARET = "▏"

    def __init__(self, owner: QWidget):
        self.owner = owner
        self.shown = ""
        self.target = ""
        self.mode = "idle"     # idle | erasing | typing
        self.on_done = None
        self.type_ms = 34
        self.erase_ms = 16
        self.timer = QTimer(owner)
        self.timer.timeout.connect(self._tick)

    def set(self, target, on_done=None):
        self.target = target
        self.on_done = on_done
        if self.shown:
            self.mode = "erasing"
            self.timer.start(self.erase_ms)
        elif target:
            self.mode = "typing"
            self.timer.start(self.type_ms)
        else:
            self.mode = "idle"

    def clear(self):
        self.timer.stop()
        self.shown = self.target = ""
        self.mode = "idle"

    def _tick(self):
        if self.mode == "erasing":
            if self.shown:
                self.shown = self.shown[:-1]
            else:
                if self.target:
                    self.mode = "typing"
                    self.timer.setInterval(self.type_ms)
                else:
                    self.timer.stop()
                    self.mode = "idle"
                    self._done()
        elif self.mode == "typing":
            if len(self.shown) < len(self.target):
                self.shown = self.target[:len(self.shown) + 1]
            else:
                self.timer.stop()
                self.mode = "idle"
                self._done()
        self.owner.update()

    def _done(self):
        cb, self.on_done = self.on_done, None
        if cb:
            cb()

    def display(self):
        return self.shown + (self.CARET if self.mode != "idle" else "")


class IntroSequence(QWidget):
    def __init__(self, on_complete, font="", parent=None):
        super().__init__(parent)
        self._on_complete = on_complete
        self._font = font or TYPE.family
        self._gen = 0
        self._anims = []
        self._awaiting_click = False

        self.ball_scale = 1.0     # multiplies F_BALL
        self.ball_op = 0.0
        self.brk_scale = 0.0
        self.brk_spread = 0.0
        self.brk_op = 0.0
        self.title_op = 1.0       # fades only on the masked exit
        self._t_title = _TypedText(self)
        self._t_sub = _TypedText(self)

    # -- lifecycle ------------------------------------------------------------

    def start(self):
        self._gen += 1
        for a in self._anims:
            a.stop()
        self._anims = []
        self._awaiting_click = False
        self.ball_scale, self.ball_op = 1.0, 1.0
        self.brk_scale = self.brk_spread = self.brk_op = 0.0
        self.title_op = 1.0
        self._t_title.clear()
        self._t_sub.clear()
        self.update()
        self._phase1(self._gen)

    def stop(self):
        self._gen += 1
        for a in self._anims:
            a.stop()
        self._anims = []
        self._t_title.timer.stop()
        self._t_sub.timer.stop()
        self._awaiting_click = False

    # -- helpers --------------------------------------------------------------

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

    def _phase1(self, gen):
        pulse = self._tween(gen, 900,
                            lambda v: setattr(self, "ball_scale", 1.0 + 0.22 * math.sin(2 * math.pi * v)),
                            loop=True)
        self._hold(gen, 2000, lambda: (pulse.stop(), self._phase2(gen)))

    def _phase2(self, gen):
        self._tween(gen, 320, lambda v: setattr(self, "ball_scale", 1.0 + (0.35 - 1.0) * v),
                    done=lambda: self._phase3(gen))

    def _phase3(self, gen):
        def step(v):
            self.ball_op = max(0.0, 1.0 - v * 1.8)
            self.brk_op = min(1.0, v * 1.8)
            self.brk_scale = v
            self.brk_spread = v
        self._tween(gen, 520, step, done=lambda: self._phase5(gen))

    def _phase5(self, gen):
        self._t_title.set(";)", on_done=lambda: self._hold(gen, 550, lambda: self._phase6(gen)))

    def _phase6(self, gen):
        self._t_title.set("Wink", on_done=lambda: self._pulse_logo(gen))

    def _pulse_logo(self, gen):
        self._tween(gen, 480,
                    lambda v: setattr(self, "brk_scale", 1.0 + 0.12 * math.sin(math.pi * v)),
                    done=lambda: self._phase7(gen))

    def _phase7(self, gen):
        self.brk_scale = 1.0
        self._t_sub.set("click to continue")
        self._awaiting_click = True

    def mousePressEvent(self, event):
        if self._awaiting_click and event.button() == Qt.LeftButton:
            self._awaiting_click = False
            self._phase8(self._gen)
        else:
            super().mousePressEvent(event)

    def _phase8(self, gen):
        self._t_sub.set("")  # erase subtitle (typed)
        self._tween(gen, 440, lambda v: setattr(self, "brk_spread", 1.0 - v),
                    done=lambda: self._phase9(gen))

    def _phase9(self, gen):
        def step(v):
            self.brk_scale = max(0.0, 1.0 - v)
            self.brk_op = max(0.0, 1.0 - v)
            self.title_op = max(0.0, 1.0 - v)
        self._tween(gen, 320, step, done=self._finish)

    def _finish(self):
        if self._on_complete:
            self._on_complete()

    # -- painting -------------------------------------------------------------

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.fillRect(self.rect(), QColor(COLORS.bg_app))
        w, h = self.width(), self.height()
        cx, cy = w / 2.0, h * F_CY

        # ball + glow
        if self.ball_op > 0.01:
            r = F_BALL * w * self.ball_scale
            grad = QRadialGradient(cx, cy, r * 2.6)
            core = QColor(WHITE); core.setAlphaF(self.ball_op)
            edge = QColor(WHITE); edge.setAlphaF(0.0)
            grad.setColorAt(0.0, core); grad.setColorAt(0.4, core); grad.setColorAt(1.0, edge)
            p.setPen(Qt.NoPen); p.setBrush(grad)
            p.drawEllipse(QRectF(cx - r * 2.6, cy - r * 2.6, r * 5.2, r * 5.2))
            solid = QColor(WHITE); solid.setAlphaF(self.ball_op)
            p.setBrush(solid)
            p.drawEllipse(QRectF(cx - r, cy - r, r * 2, r * 2))

        # centre text FIRST (so the brackets can paint over it when masking)
        self._draw_text(p, self._t_title, cx, cy, F_TITLE, COLORS.text_primary,
                        QFont.DemiBold, self.title_op, dy=0)
        # subtitle
        self._draw_text(p, self._t_sub, cx, cy + h * F_SUB_DY, F_SUB,
                        COLORS.text_tertiary, QFont.Normal, 1.0, dy=0)

        # brackets on top
        if self.brk_op > 0.01 and self.brk_scale > 0.001:
            self._draw_brackets(p, cx, cy)

    def _draw_text(self, p, slot, cx, cy, f_size, color, weight, op, dy):
        text = slot.display()
        if not text or op <= 0.01:
            return
        w = self.width()
        f = QFont(self._font); f.setPixelSize(max(11, round(f_size * w)))
        f.setWeight(weight)
        p.setFont(f)
        col = QColor(color); col.setAlphaF(op)
        p.setPen(col)
        fh = f.pixelSize() * 1.6
        p.drawText(QRectF(0, cy - fh / 2 + dy, w, fh), Qt.AlignCenter, text)

    def _draw_brackets(self, p, cx, cy):
        w = self.width()
        arm = F_ARM * w * self.brk_scale
        thick = arm * F_THICK
        r = thick / 2.0
        gap = F_GAP * w * self.brk_spread
        col = QColor(WHITE); col.setAlphaF(self.brk_op)
        p.setPen(Qt.NoPen); p.setBrush(col)
        # top-left bracket (outer corner up-left)
        tlx, tly = cx - gap, cy - gap
        p.drawRoundedRect(QRectF(tlx, tly, arm, thick), r, r)
        p.drawRoundedRect(QRectF(tlx, tly, thick, arm), r, r)
        # bottom-right bracket (outer corner down-right)
        brx, bry = cx + gap, cy + gap
        p.drawRoundedRect(QRectF(brx - arm, bry - thick, arm, thick), r, r)
        p.drawRoundedRect(QRectF(brx - thick, bry - arm, thick, arm), r, r)
