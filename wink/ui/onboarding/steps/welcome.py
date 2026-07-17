"""Welcome step -- brand + one-line pitch."""

import os

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QApplication, QLabel, QVBoxLayout

from ui.onboarding.step import OnboardingStep

try:
    from ui.design_tokens import LOGO_SVG, SPACING, TYPE
except ImportError:  # pragma: no cover
    import sys
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))))
    from ui.design_tokens import LOGO_SVG, SPACING, TYPE

_ASSETS = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "assets")


def _logo_pixmap(size: int) -> QPixmap:
    dpr = QApplication.primaryScreen().devicePixelRatio()
    pm = QPixmap(int(size * dpr), int(size * dpr))
    pm.fill(Qt.transparent)
    r = QSvgRenderer(os.path.join(_ASSETS, "logo.svg"))
    p = QPainter(pm)
    if r.isValid():
        r.render(p, QRectF(0, 0, pm.width(), pm.height()))
    p.end()
    pm.setDevicePixelRatio(dpr)
    return pm


class WelcomeStep(OnboardingStep):
    def __init__(self, cfg=None, font="", parent=None):
        super().__init__("Welcome to Wink", "Focus. Capture. Remember.",
                         cfg=cfg, font=font, parent=parent)
        self.next_label = "Get started"

    def build_body(self, layout: QVBoxLayout):
        layout.addStretch(1)
        logo = QLabel()
        logo.setAlignment(Qt.AlignCenter)
        logo.setPixmap(_logo_pixmap(96))
        layout.addWidget(logo)
        blurb = QLabel(
            "Wink captures video, audio and screenshots and attaches them "
            "to your Anki cards -- with a single shortcut. Let's get you set "
            "up. It only takes a minute."
        )
        blurb.setWordWrap(True)
        blurb.setAlignment(Qt.AlignCenter)
        blurb.setObjectName("stepSubtitle")
        layout.addSpacing(SPACING.space_4)
        layout.addWidget(blurb)
        layout.addStretch(2)
