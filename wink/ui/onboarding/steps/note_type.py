"""Note Type step -- create the Wink note type (recommended) or adopt an
existing model. Base version: one-click create Wink note type + deck +
sample, via anki_setup."""

import anki_setup

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QLabel, QPushButton, QVBoxLayout

from ui.onboarding.step import OnboardingStep


class NoteTypeStep(OnboardingStep):
    def __init__(self, cfg=None, font="", parent=None):
        self._done = False
        super().__init__(
            "Set up your note type",
            "Wink can create a ready-made note type, deck and a sample card "
            "so you have something to capture into right away.",
            cfg=cfg, font=font, parent=parent)

    def build_body(self, layout: QVBoxLayout):
        self._status = QLabel("", objectName="stepSubtitle")
        self._status.setWordWrap(True)
        self._btn = QPushButton("Create Wink note type", objectName="obGhost")
        self._btn.setCursor(Qt.PointingHandCursor)
        self._btn.clicked.connect(self._create)
        layout.addWidget(self._btn, alignment=Qt.AlignLeft)
        layout.addWidget(self._status)
        layout.addStretch(1)

    def _url(self):
        return self.cfg.get("anki_connect_url", "http://127.0.0.1:8765")

    def _create(self):
        self._btn.setEnabled(False)
        self._status.setText("Setting things up in Anki…")
        QTimer.singleShot(50, self._run)

    def _run(self):
        try:
            summary = anki_setup.ensure_wink_setup(self._url())
            self.cfg["anki_note_model"] = summary["model"]
            self._status.setText(
                f"Done — note type “{summary['model']}”, deck “{summary['deck']}” "
                "and a sample card are ready.")
            self._done = True
        except Exception as e:
            self._status.setText(f"Couldn't set that up: {e}")
            self._btn.setEnabled(True)
        self._refresh_nav()

    def can_advance(self) -> bool:
        return self._done

    def _refresh_nav(self):
        w = self.parent()
        while w is not None and not hasattr(w, "refresh_nav"):
            w = w.parent()
        if w is not None:
            w.refresh_nav()
