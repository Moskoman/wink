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
  BreathingGlow -- an organic, never-looping white glow around any
                  widget: radius/opacity/offset/timing all re-randomized
                  every breath so it feels alive, not mechanical.
  GlowLayer     -- an organic morphing BLOB glow: a soft-blurred shape
                  whose outline wobbles (real shape variation, not just
                  size), with six live-tunable parameters (range, speed,
                  size/shape variation, opacity, acceleration).
"""

import math
import random
import time

from PySide6.QtCore import QObject, QPointF, QRectF, QTimer, QVariantAnimation, Qt
from PySide6.QtGui import QBrush, QColor, QPainter, QPainterPath, QRadialGradient
from PySide6.QtWidgets import QGraphicsBlurEffect, QGraphicsDropShadowEffect, QLabel, QWidget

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


class BreathingGlow(QObject):
    """A soft glow around any widget that breathes ORGANICALLY -- never
    the same shape, brightness, or timing twice.

    Wraps a QGraphicsDropShadowEffect (offset 0 = a glow, not a drop
    shadow) on the target widget, and drives it one breath at a time:
    each breath eases from the current state to a freshly RANDOMIZED
    target (blur radius, color alpha, and a small x/y offset drift that
    subtly reshapes the halo), over a RANDOMIZED duration. When a breath
    finishes, the next one picks new random targets -- so it wanders
    instead of looping, the way real breathing never repeats exactly.

    Breaths loosely alternate "out" (bigger, brighter) and "in" (smaller,
    dimmer), but every magnitude and duration is jittered, so even the
    alternation doesn't read as a metronome. This is the house glow;
    reuse it anywhere a live element needs to feel awake (see the
    monitor picker card).

    strength scales the whole thing up/down (radius and alpha) without
    touching the organic behavior -- 1.0 is the default, higher = louder.
    """

    def __init__(
        self,
        widget: QWidget,
        color: str = "#ffffff",
        strength: float = 1.0,
        parent: QObject | None = None,
    ):
        super().__init__(parent or widget)
        self._rand = random.Random()
        self._base = QColor(color)

        self._min_r = 30 * strength
        self._max_r = 110 * strength
        self._min_a = int(min(255, 150 * strength))
        self._max_a = int(min(255, 255 * strength))

        self._effect = QGraphicsDropShadowEffect(widget)
        self._effect.setOffset(0, 0)
        widget.setGraphicsEffect(self._effect)

        # current live state (start mid-range) + the breath animation
        mid_r = (self._min_r + self._max_r) / 2
        mid_a = (self._min_a + self._max_a) / 2
        self._cur = {"r": mid_r, "a": mid_a, "ox": 0.0, "oy": 0.0}
        self._start = dict(self._cur)
        self._target = dict(self._cur)
        self._expand = False

        self._anim = QVariantAnimation(self)
        self._anim.setStartValue(0.0)
        self._anim.setEndValue(1.0)
        self._anim.valueChanged.connect(self._on_tick)
        self._anim.finished.connect(self._next_breath)
        self._apply(self._cur)
        self._next_breath(first=True)

    def _rand_target(self, expand: bool) -> dict:
        lo_r, hi_r = self._min_r, self._max_r
        lo_a, hi_a = self._min_a, self._max_a
        mid_r, mid_a = (lo_r + hi_r) / 2, (lo_a + hi_a) / 2
        if expand:  # breathe out -- upper half of each range, jittered
            r = self._rand.uniform(mid_r, hi_r)
            a = self._rand.uniform(mid_a, hi_a)
        else:       # breathe in -- lower half
            r = self._rand.uniform(lo_r, mid_r)
            a = self._rand.uniform(lo_a, mid_a)
        # small offset drift subtly reshapes the halo each breath
        return {"r": r, "a": a,
                "ox": self._rand.uniform(-5, 5),
                "oy": self._rand.uniform(-5, 5)}

    def _next_breath(self, first: bool = False):
        self._expand = True if first else not self._expand
        self._start = dict(self._cur)
        self._target = self._rand_target(self._expand)
        self._anim.stop()
        self._anim.setDuration(int(self._rand.uniform(1300, 2800)))  # varied timing
        self._anim.start()

    def _on_tick(self, value):
        t = float(value)
        # ease-in-out by hand (smoothstep) so each breath settles softly
        e = t * t * (3 - 2 * t)
        self._cur = {
            k: self._start[k] + (self._target[k] - self._start[k]) * e
            for k in self._cur
        }
        self._apply(self._cur)

    def _apply(self, st: dict):
        self._effect.setBlurRadius(st["r"])
        self._effect.setOffset(st["ox"], st["oy"])
        c = QColor(self._base)
        c.setAlpha(int(max(0, min(255, st["a"]))))
        self._effect.setColor(c)


def _blob_path(points) -> QPainterPath:
    """A smooth CLOSED curve through `points` via Catmull-Rom -> cubic
    Bezier, so the blob outline is round and organic rather than a
    polygon. points: list of (x, y), at least 3."""
    path = QPainterPath()
    n = len(points)
    if n < 3:
        return path
    path.moveTo(*points[0])
    for i in range(n):
        p0 = points[(i - 1) % n]
        p1 = points[i]
        p2 = points[(i + 1) % n]
        p3 = points[(i + 2) % n]
        # Catmull-Rom -> Bezier control points (tension 1/6).
        c1 = (p1[0] + (p2[0] - p0[0]) / 6.0, p1[1] + (p2[1] - p0[1]) / 6.0)
        c2 = (p2[0] - (p3[0] - p1[0]) / 6.0, p2[1] - (p3[1] - p1[1]) / 6.0)
        path.cubicTo(c1[0], c1[1], c2[0], c2[1], p2[0], p2[1])
    path.closeSubpath()
    return path


class GlowLayer(QWidget):
    """An organic, morphing BLOB glow behind a widget -- the upgrade the
    plain drop-shadow couldn't give: the glow's SHAPE changes over time,
    not just its size. A soft white blob is painted from control points
    arranged in a ring, each point's radius wobbling on its own pair of
    sine waves (independent frequencies + random phases), so the
    silhouette wanders like the reference blobs. A QGraphicsBlurEffect
    softens it into a glow. Everything is a continuous function of time
    built from incommensurate sines, so it never exactly repeats.

    Live-tunable parameters (all settable any time via set_param):
      glow_size         0.3-1.8  overall base size of the blob (a flat
                                 multiplier -- how big it is before it
                                 even starts breathing)
      glow_range        1.0-2.5  how much bigger the blob gets at its
                                 fullest vs its smallest (the breath depth)
      glow_speed        0.2-3.0  overall rate of breathing + morphing
      size_variation    0.0-1.0  how much the breath PEAK drifts breath
                                 to breath (irregular size)
      shape_variation   0.0-1.0  amplitude of the per-point wobble -- how
                                 much the outline morphs. At 0 the glow is
                                 a clean rounded rectangle matching the
                                 source (see set_source); higher = more
                                 organic wobble, but it still reads as the
                                 source shape, breathing
      opacity           0.0-1.0  peak alpha of the white fill
      acceleration      1.0-4.0  easing sharpness of the breath (1 = linear
                                 glide, higher = quick surge then hold)

    Pass the same `seed` and `t0` to several GlowLayers to run the exact
    same animation on all of them (e.g. one glow per monitor, in sync).

    Place it behind the target widget (same parent, lowered) and keep
    its geometry a margin larger than the target -- see the monitor
    picker for the wiring.
    """

    PARAMS = ("glow_size", "glow_range", "glow_speed", "size_variation",
              "shape_variation", "opacity", "acceleration")

    def __init__(
        self,
        parent: QWidget | None = None,
        color: str = "#ffffff",
        points: int = 16,
        blur: float = 32.0,
        glow_size: float = 1.0,
        glow_range: float = 1.6,
        glow_speed: float = 1.0,
        size_variation: float = 0.4,
        shape_variation: float = 0.5,
        opacity: float = 0.85,
        acceleration: float = 2.0,
        seed: int | None = None,
        t0: float | None = None,
    ):
        super().__init__(parent)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WA_NoSystemBackground)
        self._color = QColor(color)
        self._n = max(8, points)
        # Source shape the glow hugs: half-extents + center, in this
        # widget's coords. Set via set_source() -- until then it falls
        # back to a square derived from the widget size.
        self._src_hw = None
        self._src_hh = None
        self._cx = None
        self._cy = None
        self._squareness = 4.0  # superellipse exponent: ~4 = rounded rectangle

        self.glow_size = glow_size          # overall base-size multiplier
        self.glow_range = glow_range
        self.glow_speed = glow_speed
        self.size_variation = size_variation
        self.shape_variation = shape_variation
        self.opacity = opacity
        self.acceleration = acceleration

        # Per-point wobble: two sine waves each, with random incommensurate
        # frequencies and phases -> organic, non-repeating morph. A shared
        # `seed` makes multiple GlowLayers pick the SAME wobble, so they
        # animate identically (see the monitor picker syncing every
        # monitor's glow).
        rnd = random.Random(seed)
        self._f1 = [rnd.uniform(0.5, 1.3) for _ in range(self._n)]
        self._f2 = [rnd.uniform(1.7, 2.9) for _ in range(self._n)]
        self._p1 = [rnd.uniform(0, 2 * math.pi) for _ in range(self._n)]
        self._p2 = [rnd.uniform(0, 2 * math.pi) for _ in range(self._n)]
        self._breath_phase = rnd.uniform(0, 2 * math.pi)

        blur_fx = QGraphicsBlurEffect(self)
        blur_fx.setBlurRadius(blur)
        # PerformanceHint = the cheap, lower-quality Gaussian -- the glow
        # is soft anyway, so the quality drop is invisible but the cost
        # drops a lot (this runs every frame).
        blur_fx.setBlurHints(QGraphicsBlurEffect.PerformanceHint)
        self.setGraphicsEffect(blur_fx)

        # Shared `t0` gives every synced layer the same time origin; each
        # paint is a pure function of wall-clock time, so they stay in
        # lockstep regardless of when their individual timers tick.
        self._t0 = t0 if t0 is not None else time.monotonic()
        self._timer = QTimer(self)
        self._timer.timeout.connect(self.update)
        self._timer.start(33)  # ~30fps

    def set_param(self, name: str, value: float):
        if name in self.PARAMS:
            setattr(self, name, float(value))

    def set_source(self, width: float, height: float, cx: float, cy: float):
        """Tell the glow the size and center of the widget it wraps (in
        this layer's own coordinates), so its base outline is a rounded
        RECTANGLE of that aspect -- the glow respects the source shape
        instead of always being roundish."""
        self._src_hw = width / 2.0
        self._src_hh = height / 2.0
        self._cx = cx
        self._cy = cy

    def _ease(self, b: float) -> float:
        """Symmetric easing controlled by acceleration: 1 = linear,
        higher = the breath surges toward its extremes then eases."""
        a = self.acceleration
        if a <= 1.0:
            return b
        ba, ia = b ** a, (1.0 - b) ** a
        return ba / (ba + ia) if (ba + ia) else b

    def paintEvent(self, event):
        t = (time.monotonic() - self._t0) * self.glow_speed

        # Breath 0..1 from two incommensurate sines -> irregular, never
        # a clean loop. size_variation slowly modulates the peak depth.
        raw = 0.6 * math.sin(t * 1.0 + self._breath_phase) + 0.4 * math.sin(t * 0.53 + 1.7)
        b = max(0.0, min(1.0, 0.5 * (1.0 + raw)))
        peak = 1.0 - self.size_variation * 0.5 * (0.5 * (1.0 + math.sin(t * 0.21)))
        scale = 1.0 + (self.glow_range - 1.0) * self._ease(b) * peak

        # Base outline is a rounded RECTANGLE matching the source widget
        # (falls back to a square if set_source wasn't called). PAD makes
        # the glow sit a little beyond the source edges.
        PAD = 30.0
        if self._src_hw is not None:
            cx, cy = self._cx, self._cy
            base_hw, base_hh = self._src_hw + PAD, self._src_hh + PAD
        else:
            cx, cy = self.width() / 2.0, self.height() / 2.0
            base_hw = base_hh = min(self.width(), self.height()) / 4.0
        hw = base_hw * self.glow_size * scale
        hh = base_hh * self.glow_size * scale
        k = 2.0 / self._squareness

        pts = []
        for i in range(self._n):
            ang = 2.0 * math.pi * i / self._n
            ct, st = math.cos(ang), math.sin(ang)
            # Superellipse unit point -> rounded-rectangle silhouette.
            ux = math.copysign(abs(ct) ** k, ct)
            uy = math.copysign(abs(st) ** k, st)
            wob = (0.6 * math.sin(self._f1[i] * t + self._p1[i])
                   + 0.4 * math.sin(self._f2[i] * t + self._p2[i]))
            f = 1.0 + self.shape_variation * 0.4 * wob   # morph in/out along normal
            pts.append((cx + ux * hw * f, cy + uy * hh * f))

        col = QColor(self._color)
        col.setAlphaF(max(0.0, min(1.0, self.opacity * (0.8 + 0.2 * b))))
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        p.setBrush(col)
        p.drawPath(_blob_path(pts))
