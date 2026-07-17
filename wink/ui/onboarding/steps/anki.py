"""
Anki step -- the heavy one. Detects the Anki situation and guides the
user to a working AnkiConnect, then only lets them Continue once it's
reachable. Substates: checking / not_installed / no_ankiconnect / ready.
"""

import anki_setup

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QApplication, QHBoxLayout, QLabel, QPushButton, QVBoxLayout

from ui.animations import PulseDot
from ui.onboarding.step import OnboardingStep

try:
    from ui.design_tokens import COLORS, SPACING
except ImportError:  # pragma: no cover
    import os
    import sys
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))))
    from ui.design_tokens import COLORS, SPACING

_COLOR = {"checking": "#4d8dff", "ready": "#46c17e",
          "no_ankiconnect": "#e5c04d", "not_installed": "#e5484d"}
_TEXT = {
    "checking": ("Looking for Anki…", ""),
    "ready": ("Anki is connected", "AnkiConnect is responding. You're good to go."),
    "no_ankiconnect": (
        "Almost there",
        "Anki is installed but Wink can't reach it. Open Anki, then install "
        "the AnkiConnect add-on: Tools → Add-ons → Get Add-ons, paste the "
        "code below, and restart Anki."),
    "not_installed": (
        "Anki isn't installed yet",
        "Wink needs Anki (the free flashcard app). Install it from apps.ankiweb.net, "
        "then install the AnkiConnect add-on and come back."),
}


class AnkiStep(OnboardingStep):
    def __init__(self, cfg=None, font="", parent=None):
        self._state = "checking"
        super().__init__("Connect Anki", "", cfg=cfg, font=font, parent=parent)

    def build_body(self, layout: QVBoxLayout):
        row = QHBoxLayout()
        row.setSpacing(SPACING.space_3)
        self._dot = PulseDot(color=_COLOR["checking"], dot_radius=7, max_scale=2.4,
                             ring_opacity=0.55, soft_edges=True, pulsing=True)
        row.addWidget(self._dot)
        self._status = QLabel("Looking for Anki…", objectName="stepSubtitle")
        self._status.setWordWrap(True)
        row.addWidget(self._status, stretch=1)
        layout.addLayout(row)

        # AnkiConnect code + copy button (shown only when relevant).
        self._code_row = QHBoxLayout()
        self._code_row.setSpacing(SPACING.space_2)
        self._code = QLabel(anki_setup.ANKICONNECT_ADDON_CODE, objectName="codeChip")
        self._copy = QPushButton("Copy code", objectName="obGhost")
        self._copy.setCursor(Qt.PointingHandCursor)
        self._copy.clicked.connect(self._copy_code)
        self._code_row.addWidget(self._code)
        self._code_row.addWidget(self._copy)
        self._code_row.addStretch(1)
        self._code_holder = QLabel()  # spacer anchor; actual row added below
        layout.addLayout(self._code_row)

        self._recheck = QPushButton("Check again", objectName="obGhost")
        self._recheck.setCursor(Qt.PointingHandCursor)
        self._recheck.clicked.connect(self._check)
        layout.addWidget(self._recheck, alignment=Qt.AlignLeft)
        layout.addStretch(1)

        self.setStyleSheet(
            f"QLabel#codeChip {{ background: {COLORS.bg_input}; color: {COLORS.text_primary};"
            f" border: 1px solid {COLORS.border}; border-radius: 6px; padding: 4px 10px;"
            f" font-family: 'Cascadia Mono', Consolas, monospace; }}"
        )

    def on_enter(self):
        self._check()

    def _check(self):
        self._apply_state("checking")
        # Defer the (blocking) ping a tick so the "checking" UI paints first.
        QTimer.singleShot(50, self._run_detect)

    def _run_detect(self):
        url = self.cfg.get("anki_connect_url", "http://127.0.0.1:8765")
        info = anki_setup.detect(url)
        self._apply_state(info["state"])

    def _apply_state(self, state: str):
        self._state = state
        self._dot.transition_color(_COLOR.get(state, "#4d8dff"))
        title, body = _TEXT[state]
        self._status.setText(f"<b>{title}</b><br>{body}" if body else title)
        show_code = state in ("no_ankiconnect", "not_installed")
        self._code.setVisible(show_code)
        self._copy.setVisible(show_code)
        self._recheck.setVisible(state != "ready")
        self.request_refresh_nav()

    def _copy_code(self):
        QApplication.clipboard().setText(anki_setup.ANKICONNECT_ADDON_CODE)
        self._copy.setText("Copied!")
        QTimer.singleShot(1500, lambda: self._copy.setText("Copy code"))

    def can_advance(self) -> bool:
        return self._state == "ready"

    def request_refresh_nav(self):
        # Walk up to the flow to re-enable/disable Continue.
        w = self.parent()
        while w is not None and not hasattr(w, "refresh_nav"):
            w = w.parent()
        if w is not None:
            w.refresh_nav()
