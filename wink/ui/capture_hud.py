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
from PySide6.QtGui import QColor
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


class CaptureHud(QWidget):
    def __init__(self, font_family: str = ""):
        super().__init__()
        self._font = font_family or TYPE.family_fallback
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(SHADOW_PAD, SHADOW_PAD, SHADOW_PAD, SHADOW_PAD)
        pill = QFrame(objectName="pill")
        outer.addWidget(pill)
        shadow = QGraphicsDropShadowEffect(self)
        shadow.setBlurRadius(SHADOWS.card.blur_radius)
        shadow.setOffset(SHADOWS.card.x_offset, SHADOWS.card.y_offset)
        shadow.setColor(QColor(SHADOWS.card.color))
        pill.setGraphicsEffect(shadow)

        lay = QHBoxLayout(pill)
        lay.setContentsMargins(SPACING.space_4, SPACING.space_2, SPACING.space_4, SPACING.space_2)
        lay.setSpacing(SPACING.space_2)
        self._dot = PulseDot(color="#e5484d", dot_radius=5, max_scale=2.4,
                             ring_opacity=0.55, soft_edges=True,
                             period_ms=MOTION.duration_slow * 5, pulsing=True)
        lay.addWidget(self._dot)
        self._label = TypingLabel("")
        self._label.setObjectName("hudText")
        lay.addWidget(self._label)

        self._hide_timer = QTimer(self, singleShot=True, timeout=self.hide)
        self.setStyleSheet(f"""
            QFrame#pill {{
                background: {COLORS.bg_surface};
                border: 1px solid {COLORS.border};
                border-radius: {RADII.lg}px;
            }}
            QLabel#hudText {{
                font-family: "{self._font}"; font-size: {TYPE.size_body}pt;
                font-weight: {TYPE.weight_medium}; color: {COLORS.text_primary};
            }}
        """)

    # -- driven by MainWindow -------------------------------------------------

    def show_recording(self):
        self._hide_timer.stop()
        self._dot.transition_color("#e5484d")
        self._label.set_text_animated("Recording", ellipsis=True)
        self._place()
        self.show()

    def show_processing(self):
        self._hide_timer.stop()
        self._dot.transition_color("#4d8dff")
        self._label.set_text_animated("Processing", ellipsis=True)

    def show_saved(self, word: str):
        self._dot.transition_color("#46c17e")
        self._label.set_text_animated(f'Saved to “{word}”')
        self._place()
        self.show()
        self._hide_timer.start(SAVED_HOLD_MS)

    def dismiss(self):
        self._hide_timer.stop()
        self.hide()

    # -- internals --------------------------------------------------------------

    def _place(self):
        self.adjustSize()
        geo = QApplication.primaryScreen().availableGeometry()
        self.move(geo.right() - self.width() - MARGIN + SHADOW_PAD,
                  geo.bottom() - self.height() - MARGIN + SHADOW_PAD)
