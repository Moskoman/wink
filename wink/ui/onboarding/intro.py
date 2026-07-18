"""
intro.py

The Welcome (state 1) intro. NINE poses (keyframes) that the sequence
tweens between:

  1. The main-tab PULSE (white dot + soft radiating rings).
  2. Ball contracts (small solid dot, still pulsing).
  3. Ball dissolves into the arrows, partway out.
  4. Arrows spread to form the logo.
  5. Logo + ";)"      (typed in)
  6. ";)" -> "Wink"   (erased, retyped)
  7. Logo + "Wink" + "click to continue" (subtitle typed in) -- HOLDS here.
  8. Arrows converge back over the name, subtitle fades. (on click)
  9. Arrows vanish, name erased -> hand off to the next state.

PLAYBACK: on reset the sequence auto-plays 1 -> 7 and waits. A click
(anywhere) at 7 plays 7 -> 9 and advances. Arrow keys still work as a
manual scrub for tuning: Right/Down = next pose, Left/Up = previous
(each a single tweened transition), so any frame can be inspected.

Timing/easing live in SEG_MS / HOLD_MS / the easing constants below --
all placeholder defaults, meant to be tuned. All sizes are FRACTIONS of
the widget so the layout matches the mockups at any window size.
"""

from PySide6.QtCore import QEasingCurve, QRectF, Qt, QTimer, QVariantAnimation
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
F_ARM = 0.0368       # bracket arm length (-20%)
F_THICK = 0.28       # bracket thickness (thinner arrows)
F_GAP_X = 0.122      # bracket half-gap X (outer-corner position)
F_GAP_Y = 0.082      # bracket half-gap Y (outer-corner position)
F_TITLE = 0.0496     # ";)" / "Wink" font px (-20%)
F_SUB = 0.024        # subtitle font px (-20%)
F_SUB_DY = 0.114     # subtitle offset below centre
FUSE_KNEE = 0.5      # below this spread, arm length shrinks so the
                     # closing arrows fuse into a small circle, not a cross

# main-tab pulse parameters (mirrors PulseDot on the main window)
PULSE_MAX_SCALE = 2.4
PULSE_RINGS = 2
PULSE_OPACITY = 0.55
PULSE_MS = 6400      # 25% speed (4x slower)

N_SUBSTATES = 9

# Per-pose numeric state. (ball_op, ball_scale, pulse, brk_op, brk_spread,
# title, sub, sub_op). Text tweens (type / erase) are derived from the
# title/sub change between consecutive poses.
KEY = {
    1: dict(ball_op=1.0, ball_scale=1.0, pulse=True,  brk_op=0.0, spread=1.00, title="",     sub="",                  sub_op=1.0, mask=0),
    2: dict(ball_op=1.0, ball_scale=0.5, pulse=True,  brk_op=0.0, spread=0.00, title="",     sub="",                  sub_op=1.0, mask=0),
    3: dict(ball_op=0.0, ball_scale=0.5, pulse=False, brk_op=1.0, spread=0.40, title="",     sub="",                  sub_op=1.0, mask=0),
    4: dict(ball_op=0.0, ball_scale=0.5, pulse=False, brk_op=1.0, spread=1.00, title="",     sub="",                  sub_op=1.0, mask=0),
    5: dict(ball_op=0.0, ball_scale=0.5, pulse=False, brk_op=1.0, spread=1.00, title=";)",   sub="",                  sub_op=1.0, mask=0),
    6: dict(ball_op=0.0, ball_scale=0.5, pulse=False, brk_op=1.0, spread=1.00, title="Wink", sub="",                  sub_op=1.0, mask=0),
    7: dict(ball_op=0.0, ball_scale=0.5, pulse=False, brk_op=1.0, spread=1.00, title="Wink", sub="click to continue", sub_op=1.0, mask=0),
    # exit: arrows converge corners -> centre; a clip mask hides any text
    # outside the shrinking arrow-square, so "Wink" is eaten inward.
    8: dict(ball_op=0.0, ball_scale=0.5, pulse=False, brk_op=1.0, spread=0.00, title="Wink", sub="click to continue", sub_op=1.0, mask=1),
    9: dict(ball_op=0.0, ball_scale=0.5, pulse=False, brk_op=0.0, spread=0.00, title="Wink", sub="click to continue", sub_op=1.0, mask=1),
}

# The poses actually visited, in order. Pose 4 (arrows fully spread, no
# text) was only illustrative -- the animation moves straight 3 -> 5.
ORDER = [1, 2, 3, 5, 6, 7, 8, 9]
# Transition durations, keyed by the LOWER of the two pose ids, in ms.
SEG_MS = {1: 500, 2: 500, 3: 800, 5: 800, 6: 700, 7: 650, 8: 350}
# Hold after arriving at a pose before the next auto step (ms). Absent = 0.
HOLD_MS = {1: 600, 2: 200, 3: 150, 5: 500, 6: 450}
AUTO_STOP = 7  # auto-play pauses here and waits for the click


def _lerp(a, b, t):
    return a + (b - a) * t


class IntroSequence(QWidget):
    def __init__(self, on_advance=None, on_back=None, font="", parent=None):
        super().__init__(parent)
        self._on_advance = on_advance
        self._on_back = on_back
        self._font = font or TYPE.family
        self.setFocusPolicy(Qt.StrongFocus)

        self._pos = 1            # last settled pose
        self._gen = 0            # invalidates stale timers/tweens on reset
        self._mode = "idle"      # idle | auto | manual | exit

        self._pulse_t = 0.0
        self._pulse_anim = QVariantAnimation(self)
        self._pulse_anim.setStartValue(0.0)
        self._pulse_anim.setEndValue(1.0)
        self._pulse_anim.setDuration(PULSE_MS)
        self._pulse_anim.setLoopCount(-1)
        self._pulse_anim.valueChanged.connect(self._on_pulse)

        self._tween = QVariantAnimation(self)
        self._tween.setStartValue(0.0)
        self._tween.setEndValue(1.0)
        self._tween.valueChanged.connect(self._on_tween)
        self._tween.finished.connect(self._on_tween_done)

        self._src = KEY[1]
        self._dst = KEY[1]
        self._t = 0.0            # eased progress of the current tween
        self._raw_t = 0.0        # linear progress (for text reveal)

    # -- lifecycle ------------------------------------------------------------

    def reset(self):
        """Restart from pose 1 and auto-play to the hold point."""
        self._gen += 1
        self._tween.stop()
        self._pos = 1
        self._src = self._dst = KEY[1]
        self._t = self._raw_t = 1.0
        self._pulse_anim.start()
        self._mode = "auto"
        gen = self._gen
        QTimer.singleShot(HOLD_MS.get(1, 0), lambda: self._auto_step(gen))
        self.update()

    # -- tweening -------------------------------------------------------------

    def _start_tween(self, target, mode):
        target = max(1, min(N_SUBSTATES, target))
        self._src = KEY[self._pos]
        self._dst = KEY[target]
        self._pending = target
        self._mode = mode
        self._tween.stop()
        dur = SEG_MS.get(min(self._pos, target), 500)
        self._tween.setDuration(max(1, dur))
        self._tween.setEasingCurve(QEasingCurve.InOutCubic)
        self._tween.start()

    def _on_tween(self, v):
        self._raw_t = float(v)
        self._t = float(v)  # QEasingCurve already applied by the animation
        self.update()

    def _on_tween_done(self):
        self._pos = self._pending
        self._t = self._raw_t = 1.0
        self._src = self._dst = KEY[self._pos]
        if self._mode == "auto":
            gen = self._gen
            QTimer.singleShot(HOLD_MS.get(self._pos, 0), lambda: self._auto_step(gen))
        elif self._mode == "exit":
            gen = self._gen
            if self._pos >= N_SUBSTATES:
                if self._on_advance:
                    self._on_advance()
            else:
                QTimer.singleShot(120, lambda: self._exit_step(gen))
        self.update()

    def _auto_step(self, gen):
        if gen != self._gen or self._mode != "auto":
            return
        if self._pos >= AUTO_STOP:
            self._mode = "idle"          # wait for the click
            return
        nxt = self._step_pose(self._pos, +1)
        if nxt is None:
            self._mode = "idle"
            return
        self._start_tween(nxt, "auto")

    def _exit_step(self, gen):
        if gen != self._gen or self._mode != "exit":
            return
        nxt = self._step_pose(self._pos, +1)
        if nxt is None:
            if self._on_advance:
                self._on_advance()
            return
        self._start_tween(nxt, "exit")

    def _on_pulse(self, v):
        self._pulse_t = float(v)
        if self._live_pulse():
            self.update()

    def _live_pulse(self):
        return self._src.get("pulse") or self._dst.get("pulse")

    # -- navigation -----------------------------------------------------------

    def keyPressEvent(self, event):
        k = event.key()
        if k in (Qt.Key_Right, Qt.Key_Down):
            self._manual(+1); event.accept()
        elif k in (Qt.Key_Left, Qt.Key_Up):
            self._manual(-1); event.accept()
        else:
            super().keyPressEvent(event)

    def _step_pose(self, pos, d):
        """The pose d steps away from `pos` along ORDER, or None past an end."""
        i = ORDER.index(pos) if pos in ORDER else 0
        j = i + d
        return ORDER[j] if 0 <= j < len(ORDER) else None

    def _manual(self, d):
        self._gen += 1                   # cancel any auto chain
        self._tween.stop()
        nxt = self._step_pose(self._pos, d)
        if nxt is None:
            if d < 0 and self._on_back:
                self._on_back()
            elif d > 0 and self._on_advance:
                self._on_advance()
            return
        self._start_tween(nxt, "manual")

    def mousePressEvent(self, event):
        if event.button() != Qt.LeftButton:
            super().mousePressEvent(event)
            return
        # A click is "continue": once the name is up (>=6), play the exit.
        if self._pos >= 6 and self._mode in ("idle", "auto"):
            self._gen += 1
            self._tween.stop()
            self._mode = "exit"
            self._exit_step(self._gen)
        else:
            super().mousePressEvent(event)

    # -- painting -------------------------------------------------------------

    def _num(self, key):
        return _lerp(self._src[key], self._dst[key], self._t)

    def _text_reveal(self, key):
        """(visible_text, caret) for a title/sub tween."""
        a, b = self._src[key], self._dst[key]
        t = self._raw_t
        if a == b:
            return a, False
        if a == "":                       # type b in
            k = round(t * len(b))
            return b[:k], 0.0 < t < 1.0
        if b == "":                       # erase a
            k = round((1.0 - t) * len(a))
            return a[:k], 0.0 < t < 1.0
        if t < 0.5:                        # erase a, then type b
            k = round((1.0 - 2.0 * t) * len(a))
            return a[:k], True
        k = round((2.0 * t - 1.0) * len(b))
        return b[:k], True

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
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

        ball_op = self._num("ball_op")
        ball_scale = self._num("ball_scale")
        brk_op = self._num("brk_op")
        spread = self._num("spread")
        sub_op = self._num("sub_op")

        # ball + main-tab pulse rings (rings fade with the ball)
        if ball_op > 0.01:
            if self._live_pulse():
                base = core * ball_scale
                for i in range(PULSE_RINGS):
                    phase = (self._pulse_t + i / PULSE_RINGS) % 1.0
                    eased = 1.0 - (1.0 - phase) ** 2
                    rr = base * (1.0 + eased * (PULSE_MAX_SCALE - 1.0))
                    a = PULSE_OPACITY * (1.0 - phase) * ball_op
                    grad = QRadialGradient(cx, cy, rr)
                    c0 = QColor(WHITE); c0.setAlphaF(a)
                    c1 = QColor(WHITE); c1.setAlphaF(0.0)
                    grad.setColorAt(0.0, c0); grad.setColorAt(0.55, c0); grad.setColorAt(1.0, c1)
                    p.setBrush(grad)
                    p.drawEllipse(QRectF(cx - rr, cy - rr, rr * 2, rr * 2))
            r = core * ball_scale
            solid = QColor(WHITE); solid.setAlphaF(ball_op)
            p.setBrush(solid)
            p.drawEllipse(QRectF(cx - r, cy - r, r * 2, r * 2))

        # title / subtitle. During the exit the arrows act as a mask: only
        # text INSIDE the square they bound (corners at cx +/- gap) renders,
        # so the name is eaten inward as they converge.
        title, tcaret = self._text_reveal("title")
        sub, scaret = self._text_reveal("sub")
        mask_on = bool(self._src.get("mask") or self._dst.get("mask"))
        if mask_on:
            gx = F_GAP_X * w * spread
            gy = F_GAP_Y * w * spread
            p.save()
            p.setClipRect(QRectF(cx - gx, cy - gy, 2 * gx, 2 * gy), Qt.IntersectClip)
        self._draw_text(p, title, 1.0, cx, cy, F_TITLE, COLORS.text_primary, QFont.Light, tcaret)
        self._draw_text(p, sub, sub_op, cx, cy + h * F_SUB_DY, F_SUB, COLORS.text_tertiary, QFont.Light, scaret)
        if mask_on:
            p.restore()

        if brk_op > 0.01:
            self._draw_brackets(p, cx, cy, brk_op, spread)

    def _draw_text(self, p, text, op, cx, cy, f_size, color, weight, caret=False):
        if op <= 0.01 or (not text and not caret):
            return
        w = self.width()
        f = QFont(self._font)
        f.setPixelSize(max(11, round(f_size * w)))
        f.setWeight(weight)
        p.setFont(f)
        col = QColor(color); col.setAlphaF(op)
        p.setPen(col)
        fh = f.pixelSize() * 1.6
        p.drawText(QRectF(0, cy - fh / 2, w, fh), Qt.AlignCenter, text + ("|" if caret else ""))
        p.setPen(Qt.NoPen)

    def _draw_brackets(self, p, cx, cy, brk_op, spread):
        w = self.width()
        arm_full = F_ARM * w
        thick = arm_full * F_THICK
        r = thick / 2.0
        # Near the centre the four L's would overlap into a messy cross;
        # shrink the arm as they close in so each bracket collapses to a
        # small circle (arm never shorter than the stroke thickness), and
        # they fuse instead of crossing.
        fuse = 1.0 - min(1.0, spread / FUSE_KNEE)
        arm = max(thick, arm_full * (1.0 - fuse))
        # As they fuse, recentre each collapsed bracket on its own corner so
        # the two meet as ONE circle at screen centre, not an offset figure-8.
        off = fuse * thick / 2.0
        gap_x = F_GAP_X * w * spread
        gap_y = F_GAP_Y * w * spread
        col = QColor(WHITE); col.setAlphaF(brk_op)
        p.setBrush(col)
        tlx, tly = cx - gap_x - off, cy - gap_y - off
        p.drawRoundedRect(QRectF(tlx, tly, arm, thick), r, r)
        p.drawRoundedRect(QRectF(tlx, tly, thick, arm), r, r)
        brx, bry = cx + gap_x + off, cy + gap_y + off
        p.drawRoundedRect(QRectF(brx - arm, bry - thick, arm, thick), r, r)
        p.drawRoundedRect(QRectF(brx - thick, bry - arm, thick, arm), r, r)
