"""
animations.py

Wink's internal animation library -- reusable motion building blocks
for the PySide6 UI. Every duration/easing here should come from
design_tokens.MOTION rather than a literal, same rule as colors.

Current inventory (grows as Phase 1+ needs more, rather than each
screen hand-rolling its own animation setup):

  PulseDot     -- status dot with radiating rings (hard or soft/blurred
                  edges), animated color transitions, and multi-color
                  cycling for the "Winking (;" active-state concept.
  TypingLabel  -- QLabel that erases and types its text character by
                  character, like an input field being edited.
"""

from PySide6.QtCore import QPointF, QRectF, QTimer, QVariantAnimation, Qt
from PySide6.QtGui import QBrush, QColor, QPainter, QRadialGradient
from PySide6.QtWidgets import QLabel, QWidget

try:
    from ui.design_tokens import COLORS, MOTION
except ImportError:  # imported as a bare module from some other cwd
    import os
    import sys

    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from ui.design_tokens import COLORS, MOTION


def _lerp_color(a: QColor, b: QColor, t: float) -> QColor:
    """Straight RGB interpolation -- done by hand so we never depend on
    which QVariant interpolators happen to be registered."""
    return QColor(
        round(a.red() + (b.red() - a.red()) * t),
        round(a.green() + (b.green() - a.green()) * t),
        round(a.blue() + (b.blue() - a.blue()) * t),
        round(a.alpha() + (b.alpha() - a.alpha()) * t),
    )


class PulseDot(QWidget):
    """A status dot with rings that radiate outward and fade -- the
    classic 'live' pulse (a solid core with concentric rings expanding
    away from it, per the reference images).

    Painted entirely in code (no image assets, no pixmap scaling
    artifacts). Each frame draws the core dot plus `ring_count` rings,
    staggered evenly through the cycle so a new ring is always emerging
    as the previous dies -- that stagger is what reads as a continuous
    pulse rather than a blink.

    Two edge styles:
      soft_edges=False -- rings are translucent hard-edged discs.
      soft_edges=True  -- each ring is a radial-gradient disc whose rim
                          dissolves to transparent: the blurred look.

    Color is animatable two ways:
      transition_color("#e5484d")            -- smooth fade to a color
      start_color_cycle([c1, c2, c3, ...])   -- loop through a palette
                                                forever (Winking mode)

    Driven by Qt's animation clock (QVariantAnimation), not hand-rolled
    QTimers, so everything stays in step with other animations and
    stops cleanly. start()/stop() control only the pulse rings; a
    stopped PulseDot is just a static colored dot.
    """

    def __init__(
        self,
        color: str = COLORS.status_ready,
        dot_radius: int = 5,
        ring_count: int = 2,
        period_ms: int = 1600,
        max_scale: float = 3.0,
        ring_opacity: float = 0.30,
        soft_edges: bool = False,
        pulsing: bool = True,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self._color = QColor(color)
        self._dot_radius = float(dot_radius)
        self._ring_count = max(1, ring_count)
        self._max_scale = max_scale
        self._ring_opacity = ring_opacity
        self._soft_edges = soft_edges
        self._phase = 0.0
        self._color_anim: QVariantAnimation | None = None
        self._cycle_anim: QVariantAnimation | None = None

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

    # -- pulse control -------------------------------------------------------

    def start(self):
        if self._anim.state() != QVariantAnimation.Running:
            self._anim.start()

    def stop(self):
        """Freeze back to a plain static dot (rings disappear)."""
        self._anim.stop()
        self._phase = 0.0
        self.update()

    # -- color control -------------------------------------------------------

    def set_color(self, color: str):
        """Instant color change (no animation)."""
        self._stop_color_anims()
        self._color = QColor(color)
        self.update()

    def transition_color(self, color: str, duration_ms: int | None = None):
        """Animate smoothly from the current color to `color`."""
        self._stop_color_anims()
        start = QColor(self._color)
        end = QColor(color)
        anim = QVariantAnimation(self)
        anim.setStartValue(0.0)
        anim.setEndValue(1.0)
        anim.setDuration(duration_ms if duration_ms is not None else MOTION.duration_base)
        anim.valueChanged.connect(
            lambda t: self._apply_color(_lerp_color(start, end, float(t)))
        )
        anim.start()
        self._color_anim = anim

    def start_color_cycle(self, colors: list[str], period_ms: int = 2400):
        """Loop smoothly through `colors` forever (the gradient-cycling
        dot behind the 'Winking (;' active-state concept). Interpolates
        color-to-color around the list, wrapping at the end."""
        self._stop_color_anims()
        palette = [QColor(c) for c in colors]
        n = len(palette)
        if n == 1:
            self.set_color(colors[0])
            return

        def on_tick(value):
            pos = float(value) * n
            i = int(pos) % n
            self._apply_color(_lerp_color(palette[i], palette[(i + 1) % n], pos - int(pos)))

        anim = QVariantAnimation(self)
        anim.setStartValue(0.0)
        anim.setEndValue(1.0)
        anim.setDuration(period_ms)
        anim.setLoopCount(-1)
        anim.valueChanged.connect(on_tick)
        anim.start()
        self._cycle_anim = anim

    def stop_color_cycle(self):
        if self._cycle_anim is not None:
            self._cycle_anim.stop()
            self._cycle_anim = None

    def _stop_color_anims(self):
        if self._color_anim is not None:
            self._color_anim.stop()
            self._color_anim = None
        self.stop_color_cycle()

    def _apply_color(self, color: QColor):
        self._color = color
        self.update()

    # -- painting -------------------------------------------------------------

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
                # Stagger rings evenly through the cycle; ease-out on
                # the expansion so rings leave the dot briskly and
                # drift at the end of their life.
                phase = (self._phase + i / self._ring_count) % 1.0
                eased = 1.0 - (1.0 - phase) ** 2
                radius = self._dot_radius * (1.0 + eased * (self._max_scale - 1.0))
                alpha = self._ring_opacity * (1.0 - phase)

                if self._soft_edges:
                    # Radial gradient: solid through the middle, rim
                    # dissolving to transparent -- the blurred look.
                    grad = QRadialGradient(center, radius)
                    core = QColor(self._color)
                    core.setAlphaF(alpha)
                    edge = QColor(self._color)
                    edge.setAlphaF(0.0)
                    grad.setColorAt(0.0, core)
                    grad.setColorAt(0.55, core)
                    grad.setColorAt(1.0, edge)
                    p.setBrush(QBrush(grad))
                else:
                    ring = QColor(self._color)
                    ring.setAlphaF(alpha)
                    p.setBrush(ring)
                p.drawEllipse(center, radius, radius)

        p.setBrush(self._color)
        p.drawEllipse(center, self._dot_radius, self._dot_radius)


class TypingLabel(QLabel):
    """A QLabel that changes its text the way a person edits an input
    field: erase the old text character by character, then type the new
    text character by character, with a thin caret visible while the
    'editing' is happening.

    set_text_animated("Recording") is the whole API -- fire and forget,
    with an optional on_done callback for chaining. Calling it again
    mid-animation simply retargets: whatever is on screen right now
    gets erased and the newest text wins, so rapid state changes never
    queue up a backlog of stale animations.
    """

    CARET = "▏"  # left one-eighth block -- reads as a text cursor

    def __init__(
        self,
        text: str = "",
        type_interval_ms: int = 34,
        erase_interval_ms: int = 16,
        parent: QWidget | None = None,
    ):
        super().__init__(text, parent)
        self._shown = text          # characters currently on screen
        self._target = text
        self._type_ms = type_interval_ms
        self._erase_ms = erase_interval_ms
        self._mode = "idle"         # idle | erasing | typing
        self._on_done = None
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        # Animated trailing ellipsis ("Recording", "Recording.", ...):
        # cycles 0-3 dots after typing finishes, when requested.
        self._ellipsis = False
        self._dots = 0
        self._dots_timer = QTimer(self)
        self._dots_timer.timeout.connect(self._tick_dots)

    def set_text_animated(self, text: str, on_done=None, ellipsis: bool = False):
        # Idempotent: asking for the text that is already showing (or
        # already being typed) is a no-op. Without this, anything that
        # fires repeatedly -- e.g. a held-down hotkey erroring on every
        # key-repeat -- restarts the erase/type loop each time and the
        # label degenerates into a flickering first letter.
        if text == self._target and self._ellipsis == ellipsis:
            if self._mode != "idle" or self._shown == text:
                return
        self._dots_timer.stop()
        self._dots = 0
        self._ellipsis = ellipsis
        self._target = text
        self._on_done = on_done
        if self._shown:
            self._mode = "erasing"
            self._timer.start(self._erase_ms)
        else:
            self._mode = "typing"
            self._timer.start(self._type_ms)

    def set_text_instant(self, text: str):
        """Skip the animation entirely (initial layout, tests)."""
        self._timer.stop()
        self._dots_timer.stop()
        self._mode = "idle"
        self._shown = self._target = text
        self.setText(text)

    def _tick(self):
        if self._mode == "erasing":
            if self._shown:
                self._shown = self._shown[:-1]
                self.setText(self._shown + self.CARET)
            else:
                self._mode = "typing"
                self._timer.setInterval(self._type_ms)
        elif self._mode == "typing":
            if len(self._shown) < len(self._target):
                self._shown = self._target[: len(self._shown) + 1]
                self.setText(self._shown + self.CARET)
            else:
                self._timer.stop()
                self._mode = "idle"
                self.setText(self._shown)  # drop the caret
                if self._ellipsis:
                    self._dots_timer.start(450)
                if self._on_done is not None:
                    cb, self._on_done = self._on_done, None
                    cb()

    def _tick_dots(self):
        self._dots = (self._dots + 1) % 4
        self.setText(self._shown + "." * self._dots)


class WaveformBars(QWidget):
    """The recording screen's animated level bars -- a row of vertical
    rounded bars whose heights drift smoothly toward ever-changing
    random targets while running, reading as live audio without being
    wired to a real level meter (matching the mockup, which shows a
    stylized waveform, not actual audio data). The trailing bars are
    dimmed, like the mockup's faded right edge.

    start()/stop() -- stop freezes the bars in place (Processing),
    reset() drops them back to a flat line.
    """

    def __init__(
        self,
        bar_count: int = 28,
        color: str = COLORS.text_primary,
        dim_color: str = COLORS.border_strong,
        dim_after: float = 0.75,   # fraction of bars at full brightness
        tick_ms: int = 60,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        import random

        self._rand = random.Random()
        self._count = bar_count
        self._color = QColor(color)
        self._dim_color = QColor(dim_color)
        self._dim_after = dim_after
        self._heights = [0.12] * bar_count   # current, 0..1
        self._targets = [0.12] * bar_count
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._timer.setInterval(tick_ms)
        self.setMinimumHeight(48)

    def start(self):
        self._timer.start()

    def stop(self):
        self._timer.stop()

    def reset(self):
        self._timer.stop()
        self._heights = [0.12] * self._count
        self._targets = [0.12] * self._count
        self.update()

    def _tick(self):
        for i in range(self._count):
            # Occasionally pick a new target; always ease toward it.
            if self._rand.random() < 0.3:
                self._targets[i] = 0.15 + self._rand.random() * 0.85
            self._heights[i] += (self._targets[i] - self._heights[i]) * 0.35
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        w, h = self.width(), self.height()
        slot = w / self._count
        bar_w = max(2.0, slot * 0.45)
        bright_until = int(self._count * self._dim_after)
        for i in range(self._count):
            bh = max(bar_w, h * self._heights[i])
            x = i * slot + (slot - bar_w) / 2
            y = (h - bh) / 2
            p.setBrush(self._color if i < bright_until else self._dim_color)
            p.drawRoundedRect(QRectF(x, y, bar_w, bh), bar_w / 2, bar_w / 2)
