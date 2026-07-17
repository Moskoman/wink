"""Done step -- celebratory beat; advancing triggers the seamless
crossfade into the main app."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel, QVBoxLayout

from ui import icons
from ui.onboarding.step import OnboardingStep

try:
    from ui.design_tokens import SPACING
except ImportError:  # pragma: no cover
    import os
    import sys
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))))
    from ui.design_tokens import SPACING

_GREEN = "#46c17e"


class DoneStep(OnboardingStep):
    def __init__(self, cfg=None, font="", parent=None):
        super().__init__("You're all set", "", cfg=cfg, font=font, parent=parent)
        self.next_label = "Start winking"

    def build_body(self, layout: QVBoxLayout):
        layout.addStretch(1)
        check = QLabel()
        check.setAlignment(Qt.AlignCenter)
        check.setPixmap(icons.pixmap("check_circle", 72, _GREEN))
        layout.addWidget(check)
        blurb = QLabel(
            "Wink is ready. Hold your shortcut anywhere to capture, and it'll "
            "attach to your last-edited Anki card. Happy studying!")
        blurb.setWordWrap(True)
        blurb.setAlignment(Qt.AlignCenter)
        blurb.setObjectName("stepSubtitle")
        layout.addSpacing(SPACING.space_4)
        layout.addWidget(blurb)
        layout.addStretch(2)
