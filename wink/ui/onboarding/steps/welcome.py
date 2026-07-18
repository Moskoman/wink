"""
Welcome step (state 1) -- the cinematic intro.

Covers the title bar and plays IntroSequence (glowing ball -> arrows ->
logo -> ";)" -> "Wink" -> click -> converge -> shrink), then restores
the title bar and advances to the Anki step. Re-entering the step
restarts the sequence from the beginning.
"""

from PySide6.QtWidgets import QVBoxLayout

from ui.onboarding.intro import IntroSequence
from ui.onboarding.step import OnboardingStep


class WelcomeStep(OnboardingStep):
    def __init__(self, cfg=None, font="", parent=None):
        super().__init__("", "", cfg=cfg, font=font, parent=parent)  # no header

    def build_body(self, layout: QVBoxLayout):
        # Full-bleed: zero the base step margins so the intro owns the
        # entire card and its fractional layout matches the mockups.
        self.layout().setContentsMargins(0, 0, 0, 0)
        layout.setContentsMargins(0, 0, 0, 0)
        self._intro = IntroSequence(on_complete=self._done, font=self._font)
        layout.addWidget(self._intro)

    def _win(self):
        return self.window()

    def on_enter(self):
        # Cover the title bar so the intro owns the whole card, and (re)start.
        win = self._win()
        if win is not None and hasattr(win, "set_titlebar_visible"):
            win.set_titlebar_visible(False)
        self._intro.start()

    def on_leave(self):
        # Restore the title bar whenever we leave (arrow-forward, etc.).
        self._intro.stop()
        win = self._win()
        if win is not None and hasattr(win, "set_titlebar_visible"):
            win.set_titlebar_visible(True)

    def _done(self):
        # Intro finished (beat 9): bring the title bar back, then advance.
        win = self._win()
        if win is not None and hasattr(win, "set_titlebar_visible"):
            win.set_titlebar_visible(True)
        self.request_advance()
