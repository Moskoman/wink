"""Fields step -- confirm which Anki fields Wink writes to. Base version:
dropdowns populated from the chosen model's field names, defaulting to
the config values."""

import anki_setup

from PySide6.QtWidgets import QComboBox, QHBoxLayout, QLabel, QVBoxLayout

from ui.onboarding.step import OnboardingStep

_FIELD_KEYS = [
    ("Video field", "anki_field"),
    ("Poster field", "anki_poster_field"),
    ("Picture field", "anki_picture_field"),
    ("Audio field", "anki_audio_field"),
]


class FieldsStep(OnboardingStep):
    def __init__(self, cfg=None, font="", parent=None):
        self._combos = {}
        super().__init__(
            "Map your fields",
            "Tell Wink which fields on your note type each capture goes into.",
            cfg=cfg, font=font, parent=parent)

    def build_body(self, layout: QVBoxLayout):
        for label, key in _FIELD_KEYS:
            row = QHBoxLayout()
            row.addWidget(QLabel(label, objectName="fieldLabel"))
            row.addStretch(1)
            combo = QComboBox()
            combo.setEditable(True)
            combo.setFixedWidth(200)
            self._combos[key] = combo
            row.addWidget(combo)
            layout.addLayout(row)
        layout.addStretch(1)

    def on_enter(self):
        # Populate options from the model's real fields, if reachable.
        options = []
        try:
            model = self.cfg.get("anki_note_model", anki_setup.WINK_MODEL_NAME)
            options = anki_setup.model_field_names(
                self.cfg.get("anki_connect_url", "http://127.0.0.1:8765"), model)
        except Exception:
            options = list(anki_setup.WINK_FIELDS)
        for key, combo in self._combos.items():
            combo.clear()
            combo.addItems(options)
            combo.setCurrentText(str(self.cfg.get(key, "")))

    def commit(self):
        for key, combo in self._combos.items():
            self.cfg[key] = combo.currentText().strip()
