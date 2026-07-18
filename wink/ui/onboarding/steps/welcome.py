"""
Welcome step (state 1). Hosts IntroSequence -- the 9 substates you step
through with the arrow keys. Covers the title bar for the intro and
restores it when leaving; advancing past the last substate hands off to
the Anki step.
"""

from PySide6.QtWidgets import QVBoxLayout

from ui.onboarding.intro import IntroSequence
from ui.onboarding.step import OnboardingStep


class WelcomeStep(OnboardingStep):
    def __init__(self, cfg=None, font="", parent=None):
        super().__init__("", "", cfg=cfg, font=font, parent=parent)

    def build_body(self, layout: QVBoxLayout):
        self.layout().setContentsMargins(0, 0, 0, 0)  # full-bleed
        layout.setContentsMargins(0, 0, 0, 0)
        self._intro = IntroSequence(on_advance=self._advance_out,
                                    on_back=self._back_out, font=self._font)
        layout.addWidget(self._intro)

    def focus_widget(self):
        return self._intro

    def _win(self):
        return self.window()

    def _set_titlebar(self, visible):
        win = self._win()
        if win is not None and hasattr(win, "set_titlebar_visible"):
            win.set_titlebar_visible(visible)

    def on_enter(self):
        self._set_titlebar(False)
        self._intro.reset()

    def on_leave(self):
        self._set_titlebar(True)

    def _advance_out(self):
        self._set_titlebar(True)
        self.request_advance()

    def _back_out(self):
        pass  # Welcome is the first state -- nothing before it
