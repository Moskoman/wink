"""Shortcuts step -- set the capture hotkeys, reusing the Settings
HotkeyButton widget."""

from PySide6.QtWidgets import QHBoxLayout, QLabel, QVBoxLayout

from ui.onboarding.step import OnboardingStep
from ui.settings_window import HotkeyButton

_HOTKEYS = [
    ("Everything", "hotkey_everything"),
    ("Video", "hotkey_video"),
    ("Audio", "hotkey_audio"),
    ("Screenshot", "hotkey_screenshot"),
]


class ShortcutsStep(OnboardingStep):
    def __init__(self, cfg=None, font="", parent=None):
        self._btns = {}
        super().__init__(
            "Set your shortcuts",
            "Hold a shortcut to capture; release to save to your last-edited card. "
            "Click one to change it.",
            cfg=cfg, font=font, parent=parent)

    def build_body(self, layout: QVBoxLayout):
        for label, key in _HOTKEYS:
            row = QHBoxLayout()
            row.addWidget(QLabel(label, objectName="fieldLabel"))
            row.addStretch(1)
            btn = HotkeyButton(self.cfg.get(key, {}))
            btn.setFixedWidth(180)
            self._btns[key] = btn
            row.addWidget(btn)
            layout.addLayout(row)
        layout.addStretch(1)

    def commit(self):
        for key, btn in self._btns.items():
            self.cfg[key] = btn.hotkey()
