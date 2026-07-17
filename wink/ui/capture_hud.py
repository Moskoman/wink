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

FIXED SIZE, on purpose: the pill is a fixed width/height and is placed
once, so it (a) never resizes to its text and (b) never drifts off the
screen edge -- the two bugs the old adjust-size-every-state version had.
The only variable-length content is the card name in "Saved to <name>",
which is ELIDED with an ellipsis to fit the fixed text slot (the full
name always lives in the main window's Recent Activity feed). Sizes are
tuned so typical names show in full and only long ones get truncated.

Driven entirely by MainWindow's state handlers -- this widget has no
knowledge of the Recorder; it's told what to show.
"""

import os
import sys

try:
    from ui.design_tokens import COLORS, MOTION, RADII, SHADOWS, SPACING, TYPE
except ImportError:
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from ui.design_tokens import COLORS, MOTION, RADII, SHADOWS, SPACING, TYPE

from ui.animations import PulseDot, TypingLabel

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor, QFont, QFontMetrics
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QGraphicsDropShadowEffect,
    QHBoxLayout,
    QLabel,
    QVBoxLayout,
    QWidget,
)

MARGIN = 24          # gap from the screen's bottom-right corner
SAVED_HOLD_MS = 1800
SHADOW_PAD = 24      # room for the drop shadow around the pill

# Fixed pill geometry. Width is tuned so 'Saved to "<name>"' fits a
# comfortable ~14-char name in full; longer names elide. Everything
# else ("Recording"/"Processing"/"Error"/"Winked") is shorter and sits
# next to the dot within the same box.
PILL_W = 258
PILL_H = 46


class CaptureHud(QWidget):
    def __init__(self, font_family: str = ""):
        super().__init__()
        self._font = font_family or TYPE.family_fallback
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        # Whole widget is a fixed size (pill + shadow room) -- never
        # resizes to content, so it can't grow off-screen.
        self.setFixedSize(PILL_W + 2 * SHADOW_PAD, PILL_H + 2 * SHADOW_PAD)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(SHADOW_PAD, SHADOW_PAD, SHADOW_PAD, SHADOW_PAD)
        pill = QFrame(objectName="pill")
        pill.setFixedSize(PILL_W, PILL_H)
        outer.addWidget(pill)
        shadow = QGraphicsDropShadowEffect(self)
        shadow.setBlurRadius(SHADOWS.card.blur_radius)
        shadow.setOffset(SHADOWS.card.x_offset, SHADOWS.card.y_offset)
        shadow.setColor(QColor(SHADOWS.card.color))
        pill.setGraphicsEffect(shadow)

        lay = QHBoxLayout(pill)
        lay.setContentsMargins(SPACING.space_4, 0, SPACING.space_4, 0)
        lay.setSpacing(SPACING.space_2)
        self._dot = PulseDot(color="#e5484d", dot_radius=5, max_scale=2.4,
                             ring_opacity=0.55, soft_edges=True,
                             period_ms=MOTION.duration_slow * 5, pulsing=True)
        lay.addWidget(self._dot)
        self._label = TypingLabel("")
        self._label.setObjectName("hudText")
        lay.addWidget(self._label, stretch=1)

        # Font metrics for eliding the card name to the label's slot.
        f = QFont(self._font)
        f.setPointSize(TYPE.size_body)
        f.setWeight(QFont.Medium)
        self._fm = QFontMetrics(f)
        # Width available to the label = pill minus its h-padding, the
        # dot, and the row spacing.
        self._text_avail = (PILL_W - 2 * SPACING.space_4
                            - self._dot.width() - SPACING.space_2)

        self._hide_timer = QTimer(self, singleShot=True, timeout=self.hide)
        self.setStyleSheet(
            "QFrame#pill {"
            f" background: {COLORS.bg_surface};"
            f" border: 1px solid {COLORS.border};"
            f" border-radius: {RADII.lg}px; }}"
            "QLabel#hudText {"
            f' font-family: "{self._font}"; font-size: {TYPE.size_body}pt;'
            f" font-weight: {TYPE.weight_medium}; color: {COLORS.text_primary}; }}"
        )
        self._place()

    # -- driven by MainWindow -------------------------------------------------

    def show_recording(self):
        self._hide_timer.stop()
        self._dot.transition_color("#e5484d")
        self._label.set_text_animated("Recording", ellipsis=True)
        self.show()

    def show_processing(self):
        self._hide_timer.stop()
        self._dot.transition_color("#4d8dff")
        self._label.set_text_animated("Processing", ellipsis=True)

    def show_saved(self, word: str):
        self._dot.transition_color("#46c17e")
        self._label.set_text_animated(self._saved_text(word))
        self.show()
        self._hide_timer.start(SAVED_HOLD_MS)

    def dismiss(self):
        self._hide_timer.stop()
        self.hide()

    # -- internals --------------------------------------------------------------

    def _saved_text(self, word: str) -> str:
        """'Saved to "<name>"' with the NAME elided to the fixed slot --
        prefix and closing quote always survive; only the name loses a
        tail to an ellipsis when it's too long."""
        prefix, suffix = "Saved to “", "”"
        name_avail = self._text_avail - self._fm.horizontalAdvance(prefix + suffix)
        elided = self._fm.elidedText(word or "your card", Qt.ElideRight, max(0, name_avail))
        return f"{prefix}{elided}{suffix}"

    def _place(self):
        # Fixed size -> no adjustSize; anchor the pill's visual corner a
        # MARGIN in from the screen's bottom-right, accounting for the
        # transparent shadow padding around the pill.
        geo = QApplication.primaryScreen().availableGeometry()
        x = geo.right() - MARGIN - self.width() + SHADOW_PAD
        y = geo.bottom() - MARGIN - self.height() + SHADOW_PAD
        self.move(x, y)
