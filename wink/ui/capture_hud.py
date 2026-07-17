"""
capture_hud.py

Phase 3: the on-screen Capture HUD -- the small always-on-top pill in
the bottom-right corner that shows capture progress while the user is
in some other app (the PySide6 replacement for the Tkinter
capture_overlay.py). Two states, per the settled design decision:

    Recording... / Processing...  ->  Saved to "<word>"

(the third "Added to Anki" card from an early mockup was explicitly
ditched). Never steals focus (WA_ShowWithoutActivating), never appears
in the taskbar (Qt.Tool), auto-hides a beat after the save confirmation.

SIZED BY % OF SCREEN, not fixed pixels: raw px look tiny on a hi-res
monitor at 100% scaling and huge on a small one, so the pill's width is
a fraction of the (logical) screen width, and its height, font, dot and
corner radius all scale from that -- consistent at any resolution. It's
still a FIXED size once computed (placed once), so it never resizes to
its text and never drifts off the screen edge. The only variable-length
content, the card name in "Saved to <name>", is ELIDED to the fixed
text slot (full name lives in the main window's Recent Activity feed).

Driven entirely by MainWindow's state handlers -- this widget has no
knowledge of the Recorder; it's told what to show.
"""

import os
import sys

try:
    from ui.design_tokens import COLORS, MOTION, SHADOWS, SPACING, TYPE
except ImportError:
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from ui.design_tokens import COLORS, MOTION, SHADOWS, SPACING, TYPE

from ui.animations import PulseDot, TypingLabel

from PySide6.QtCore import QEasingCurve, QPoint, QPropertyAnimation, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QFontMetrics
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QGraphicsDropShadowEffect,
    QHBoxLayout,
    QVBoxLayout,
    QWidget,
)

MARGIN = 24          # gap from the screen's bottom-right corner
SAVED_HOLD_MS = 1800
SHADOW_PAD = 24      # room for the drop shadow around the pill
SLIDE_MS = 360       # enter/leave slide duration

# The pill's width as a fraction of the screen's (logical) width; this
# is already the "-30%" value (was ~13.4% before). Everything else is
# derived from the resulting pill height so proportions hold at any
# resolution.
WIDTH_PCT = 0.094
ASPECT = 0.255       # pill height / pill width
MIN_W = 150          # floor so it never gets unusably small
BG_OPACITY = 0.30    # 30% opacity -- mostly see-through


class CaptureHud(QWidget):
    def __init__(self, font_family: str = ""):
        super().__init__()
        self._font = font_family or TYPE.family_fallback
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)

        # --- size everything off the screen width ---
        screen_w = QApplication.primaryScreen().availableGeometry().width()
        pill_w = max(MIN_W, round(screen_w * WIDTH_PCT))
        pill_h = round(pill_w * ASPECT)
        self._pill_w, self._pill_h = pill_w, pill_h
        pad = SPACING.space_4
        gap = SPACING.space_2
        dot_r = max(4, round(pill_h * 0.11))
        radius = round(pill_h * 0.32)
        font_px = max(11, round(pill_h * 0.30))

        self.setFixedSize(pill_w + 2 * SHADOW_PAD, pill_h + 2 * SHADOW_PAD)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(SHADOW_PAD, SHADOW_PAD, SHADOW_PAD, SHADOW_PAD)
        pill = QFrame(objectName="pill")
        pill.setFixedSize(pill_w, pill_h)
        outer.addWidget(pill)
        shadow = QGraphicsDropShadowEffect(self)
        shadow.setBlurRadius(SHADOWS.card.blur_radius)
        shadow.setOffset(SHADOWS.card.x_offset, SHADOWS.card.y_offset)
        shadow.setColor(QColor(SHADOWS.card.color))
        pill.setGraphicsEffect(shadow)

        lay = QHBoxLayout(pill)
        lay.setContentsMargins(pad, 0, pad, 0)
        lay.setSpacing(gap)
        self._dot = PulseDot(color="#e5484d", dot_radius=dot_r, max_scale=2.4,
                             ring_opacity=0.55, soft_edges=True,
                             period_ms=MOTION.duration_slow * 5, pulsing=True)
        lay.addWidget(self._dot)
        self._label = TypingLabel("")
        self._label.setObjectName("hudText")
        lay.addWidget(self._label, stretch=1)

        # SemiBold, sized to the pill. Set on the label directly so the
        # elision metrics below use the exact same font.
        font = QFont(self._font)
        font.setPixelSize(font_px)
        font.setWeight(QFont.DemiBold)   # SemiBold
        self._label.setFont(font)
        self._fm = QFontMetrics(font)
        self._text_avail = pill_w - 2 * pad - self._dot.width() - gap

        self._hide_timer = QTimer(self, singleShot=True, timeout=self._slide_out)
        self._wink_timer = QTimer(self, singleShot=True, timeout=self._show_wink)

        # Slide the pill in from off the right edge, and back out the same
        # way (see the ASCII in the request). One reused pos animation;
        # _closing tells the finished handler whether to hide afterward.
        self._slide = QPropertyAnimation(self, b"pos", self)
        self._slide.setDuration(SLIDE_MS)
        self._slide.finished.connect(self._on_slide_done)
        self._closing = False
        self._home = QPoint()
        self._off = QPoint()
        # 30% opacity (mostly see-through); colour from the token ramp.
        c = QColor(COLORS.bg_surface)
        bg = f"rgba({c.red()}, {c.green()}, {c.blue()}, {BG_OPACITY})"
        self.setStyleSheet(
            "QFrame#pill {"
            f" background: {bg};"
            f" border: 1px solid {COLORS.border};"
            f" border-radius: {radius}px; }}"
            f" QLabel#hudText {{ color: {COLORS.text_primary}; }}"
        )
        self._compute_positions()
        self.move(self._off)

    # -- driven by MainWindow -------------------------------------------------

    def show_recording(self):
        self._hide_timer.stop()
        self._wink_timer.stop()
        self._dot.transition_color("#e5484d")
        self._label.set_text_animated("Recording", ellipsis=True)
        self._slide_in()

    def show_processing(self):
        self._hide_timer.stop()
        self._wink_timer.stop()
        self._dot.transition_color("#4d8dff")
        self._label.set_text_animated("Processing", ellipsis=True)

    def show_saved(self, word: str):
        self._hide_timer.stop()
        self._wink_timer.stop()
        self._dot.transition_color("#46c17e")
        self._label.set_text_animated(self._saved_text(word))
        self._slide_in()  # in case a screenshot-only capture skipped Recording
        self._wink_timer.start(SAVED_HOLD_MS)  # then a short ;) then slide out

    def _show_wink(self):
        # Second beat: erase the saved text and wink, like the main tab.
        self._label.set_text_animated(";)")
        self._hide_timer.start(SAVED_HOLD_MS)

    def dismiss(self):
        self._hide_timer.stop()
        self._wink_timer.stop()
        self._slide_out()

    # -- internals --------------------------------------------------------------

    def _saved_text(self, word: str) -> str:
        """'Saved to "<name>"' with the NAME elided to the fixed slot --
        prefix and closing quote always survive; only the name loses a
        tail to an ellipsis when it's too long."""
        prefix, suffix = "Saved to “", "”"
        name_avail = self._text_avail - self._fm.horizontalAdvance(prefix + suffix)
        elided = self._fm.elidedText(word or "your card", Qt.ElideRight, max(0, name_avail))
        return f"{prefix}{elided}{suffix}"

    def _compute_positions(self):
        # Home = resting spot, a MARGIN in from the bottom-right corner
        # (accounting for the shadow padding). Off = fully off the right
        # edge, its full width to the right of home -- the slide endpoint.
        geo = QApplication.primaryScreen().availableGeometry()
        home_x = geo.right() - MARGIN - self.width() + SHADOW_PAD
        home_y = geo.bottom() - MARGIN - self.height() + SHADOW_PAD
        self._home = QPoint(home_x, home_y)
        self._off = QPoint(home_x + self.width(), home_y)

    def _slide_in(self):
        self._compute_positions()
        self._closing = False
        self._slide.stop()
        if not self.isVisible():
            self.move(self._off)
            self.show()
        self._slide.setEasingCurve(QEasingCurve.OutCubic)
        self._slide.setStartValue(self.pos())
        self._slide.setEndValue(self._home)
        self._slide.start()

    def _slide_out(self):
        if not self.isVisible():
            return
        self._compute_positions()
        self._closing = True
        self._slide.stop()
        self._slide.setEasingCurve(QEasingCurve.InCubic)
        self._slide.setStartValue(self.pos())
        self._slide.setEndValue(self._off)
        self._slide.start()

    def _on_slide_done(self):
        if self._closing:
            self.hide()
