"""
step.py

OnboardingStep -- the base class every onboarding screen subclasses.

A step is just a QWidget with a title, an optional subtitle, a body
area subclasses fill in, and a small contract the flow uses to drive
navigation:

  title / subtitle       -- shown in the step header (set in __init__).
  build_body(layout)     -- subclasses add their widgets here.
  on_enter()             -- called each time the step becomes visible
                            (re-check state, start animations, etc.).
  can_advance()          -- return False to disable Next (e.g. a step
                            that's still waiting on Anki). Default True.
  is_skipped()           -- return True to auto-skip this step (e.g. the
                            monitor step with a single monitor). Default
                            False.
  next_label             -- text for the advance button ("Continue",
                            "Finish", ...). Default "Continue".
  commit()               -- called right before advancing; persist this
                            step's choices into cfg here. Default no-op.

The flow owns the Back/Next buttons and progress dots -- steps don't
draw their own navigation.
"""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget

try:
    from ui.design_tokens import COLORS, SPACING, TYPE
except ImportError:  # pragma: no cover - import shim for direct runs
    import os
    import sys

    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
    from ui.design_tokens import COLORS, SPACING, TYPE


class OnboardingStep(QWidget):
    def __init__(self, title: str, subtitle: str = "", cfg: dict | None = None,
                 font: str = "", parent: QWidget | None = None):
        super().__init__(parent)
        self.cfg = cfg if cfg is not None else {}
        self._font = font or TYPE.family
        self.next_label = "Continue"
        self._advance_cb = None   # set by the flow; call to advance

        lay = QVBoxLayout(self)
        lay.setContentsMargins(SPACING.space_6, SPACING.space_5,
                               SPACING.space_6, SPACING.space_4)
        lay.setSpacing(SPACING.space_2)

        self._title = QLabel(title, objectName="stepTitle")
        self._title.setWordWrap(True)
        self._title.setAlignment(Qt.AlignCenter)
        self._subtitle = QLabel(subtitle, objectName="stepSubtitle")
        self._subtitle.setWordWrap(True)
        self._subtitle.setAlignment(Qt.AlignCenter)
        if title:
            lay.addWidget(self._title)
            self._subtitle.setVisible(bool(subtitle))
            lay.addWidget(self._subtitle)
            lay.addSpacing(SPACING.space_3)
        else:
            # Fully custom / centered step (no default header).
            self._title.setVisible(False)
            self._subtitle.setVisible(False)

        body = QVBoxLayout()
        body.setSpacing(SPACING.space_3)
        self.build_body(body)
        lay.addLayout(body, stretch=1)

    # -- overridable contract -------------------------------------------------

    def build_body(self, layout: QVBoxLayout):
        """Subclasses add their widgets to `layout`."""

    def on_enter(self):
        """Called when this step becomes the current one."""

    def on_leave(self):
        """Called when the flow navigates AWAY from this step -- tear down
        anything global (event filters, timers) here."""

    def focus_widget(self):
        """Return the widget that should receive keyboard focus for this
        step (e.g. a step with its own arrow-key substates). None = let
        the flow keep focus for its own state navigation."""
        return None

    def can_advance(self) -> bool:
        return True

    def is_skipped(self) -> bool:
        return False

    def commit(self):
        """Persist this step's choices into self.cfg before advancing."""

    # -- helpers for subclasses ----------------------------------------------

    def set_title(self, text: str):
        self._title.setText(text)

    def set_subtitle(self, text: str):
        self._subtitle.setText(text)
        self._subtitle.setVisible(bool(text))

    def request_advance(self):
        """Steps can call this to move forward on their own (e.g. after a
        successful async check)."""
        if self._advance_cb is not None:
            self._advance_cb()
