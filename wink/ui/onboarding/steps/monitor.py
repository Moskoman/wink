"""Monitor step -- only shown when there's more than one screen. Lets the
user pick which monitor Wink captures, reusing the Settings picker."""

from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QLabel, QPushButton, QVBoxLayout

from ui.onboarding.step import OnboardingStep
from ui.settings_window import MonitorPicker


class MonitorStep(OnboardingStep):
    def __init__(self, cfg=None, font="", parent=None):
        super().__init__(
            "Choose your capture monitor",
            "You have more than one display. Pick the one Wink should record.",
            cfg=cfg, font=font, parent=parent)

    def build_body(self, layout: QVBoxLayout):
        self._label = QLabel(self._monitor_label(), objectName="stepSubtitle")
        layout.addWidget(self._label)
        btn = QPushButton("Choose monitor…", objectName="obGhost")
        btn.setCursor(Qt.PointingHandCursor)
        btn.clicked.connect(self._pick)
        layout.addWidget(btn, alignment=Qt.AlignLeft)
        layout.addStretch(1)

    def _monitor_label(self) -> str:
        idx = int(self.cfg.get("capture_monitor", 0))
        n = len(QGuiApplication.screens())
        return f"Currently: Monitor {idx + 1} of {n}"

    def _pick(self):
        self._picker = MonitorPicker(self._on_picked, cfg=self.cfg)

    def _on_picked(self, index):
        if index is not None:
            self.cfg["capture_monitor"] = index
            self._label.setText(self._monitor_label())

    def is_skipped(self) -> bool:
        return len(QGuiApplication.screens()) <= 1

    def commit(self):
        self.cfg["capture_monitor"] = int(self.cfg.get("capture_monitor", 0))
