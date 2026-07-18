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
        # The intro isn't a normal page -- it's shown as a full-frame
        # OVERLAY over the whole card (title bar included). The step's own
        # page stays empty.
        self._intro = IntroSequence(on_advance=self.request_advance,
                                    on_back=lambda: None, font=self._font)

    def focus_widget(self):
        return self._intro

    def _win(self):
        return self.window()

    def on_enter(self):
        win = self._win()
        if win is not None and hasattr(win, "show_frame_overlay"):
            win.show_frame_overlay(self._intro)
        self._intro.reset()

    def on_leave(self):
        win = self._win()
        if win is not None and hasattr(win, "hide_frame_overlay"):
            win.hide_frame_overlay()
