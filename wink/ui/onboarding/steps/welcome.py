"""
Welcome step -- two substates.

  1. Landing: "Welcome to Wink ;)", the logo (arrows only), and
     "Click anywhere to continue." Everything centered.
  2. On click, fade to a blank screen, then animate (same typed style as
     the main tab's title):
        "Before we begin, there are a few things we have to set up."  (3s)
        "Let's go!"                                                    (2s)
        ";)"                                                           (~1.2s)
     then advance to the Anki step.
"""

import os

from PySide6.QtCore import QEvent, QRectF, Qt, QTimer
from PySide6.QtGui import QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (
    QApplication,
    QGraphicsOpacityEffect,
    QLabel,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)
from PySide6.QtCore import QPropertyAnimation

from ui.animations import TypingLabel
from ui.onboarding.step import OnboardingStep

try:
    from ui.design_tokens import COLORS, MOTION, SPACING, TYPE
except ImportError:  # pragma: no cover
    import sys
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))))
    from ui.design_tokens import COLORS, MOTION, SPACING, TYPE

_ASSETS = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "assets")


def _logo_pixmap(size: int) -> QPixmap:
    """The bracket mark only (no black tile), per the brand direction."""
    dpr = QApplication.primaryScreen().devicePixelRatio()
    pm = QPixmap(int(size * dpr), int(size * dpr))
    pm.fill(Qt.transparent)
    r = QSvgRenderer(os.path.join(_ASSETS, "logo_mark.svg"))
    p = QPainter(pm)
    if r.isValid():
        r.render(p, QRectF(0, 0, pm.width(), pm.height()))
    p.end()
    pm.setDevicePixelRatio(dpr)
    return pm


class WelcomeStep(OnboardingStep):
    def __init__(self, cfg=None, font="", parent=None):
        self._substate = 1
        self._gen = 0  # invalidates stale sequence callbacks on reset
        # No default header -- fully custom, centered.
        super().__init__("", "", cfg=cfg, font=font, parent=parent)

    def build_body(self, layout: QVBoxLayout):
        self._pages = QStackedWidget()
        self._pages.addWidget(self._build_landing())   # 0
        self._pages.addWidget(self._build_intro())      # 1
        layout.addWidget(self._pages)

        self.setStyleSheet(
            f"QLabel#welcomeTitle {{ font-size: 26pt; font-weight: {TYPE.weight_semibold};"
            f" color: {COLORS.text_primary}; }}"
            f" QLabel#welcomeHint {{ font-size: {TYPE.size_body}pt; color: {COLORS.text_tertiary}; }}"
            f" QLabel#introText {{ font-size: {TYPE.size_title}pt; font-weight: {TYPE.weight_semibold};"
            f" color: {COLORS.text_primary}; }}"
        )

    # -- substate 1: landing --------------------------------------------------

    def _build_landing(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setAlignment(Qt.AlignCenter)
        lay.addStretch(2)
        title = QLabel("Welcome to Wink ;)", objectName="welcomeTitle")
        title.setAlignment(Qt.AlignCenter)
        lay.addWidget(title)
        lay.addSpacing(SPACING.space_5)
        logo = QLabel()
        logo.setAlignment(Qt.AlignCenter)
        logo.setPixmap(_logo_pixmap(84))
        lay.addWidget(logo)
        lay.addStretch(2)
        hint = QLabel("Click anywhere to continue.", objectName="welcomeHint")
        hint.setAlignment(Qt.AlignCenter)
        lay.addWidget(hint)
        lay.addStretch(1)
        return page

    # -- substate 2: intro sequence -------------------------------------------

    def _build_intro(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(SPACING.space_6, 0, SPACING.space_6, 0)
        lay.setAlignment(Qt.AlignCenter)
        lay.addStretch(1)
        self._intro = TypingLabel("")
        self._intro.setObjectName("introText")
        self._intro.setAlignment(Qt.AlignCenter)
        self._intro.setWordWrap(True)
        lay.addWidget(self._intro)
        lay.addStretch(1)
        return page

    # -- interaction ----------------------------------------------------------

    def on_enter(self):
        # Every entry (including coming BACK to this step) restarts the
        # step from the beginning: landing shown, intro cleared, any
        # in-flight sequence invalidated, click-to-continue re-armed.
        self._gen += 1
        self._substate = 1
        self._intro.set_text_instant("")
        self._pages.setGraphicsEffect(None)
        self._pages.setCurrentIndex(0)
        app = QApplication.instance()
        app.removeEventFilter(self)   # avoid stacking duplicate filters
        app.installEventFilter(self)

    def on_leave(self):
        # Leaving welcome (e.g. arrow-forward off the landing) must remove
        # the app-wide click filter so it can't fire on later steps, and
        # invalidate any running intro sequence.
        QApplication.instance().removeEventFilter(self)
        self._gen += 1
        self._substate = 2  # so a stray filter call can't re-trigger

    def eventFilter(self, obj, event):
        if (self._substate == 1
                and event.type() == QEvent.MouseButtonPress
                and isinstance(obj, QWidget)):
            win = self.window()
            if win is not None and (obj is win or win.isAncestorOf(obj)):
                self._go_to_intro()
        return False  # never consume -- title-bar buttons still work

    def _go_to_intro(self):
        if self._substate != 1:
            return
        QApplication.instance().removeEventFilter(self)
        self._substate = 2
        gen = self._gen
        eff = QGraphicsOpacityEffect(self._pages)
        self._pages.setGraphicsEffect(eff)
        out = QPropertyAnimation(eff, b"opacity", self)
        out.setDuration(MOTION.duration_base)
        out.setStartValue(1.0)
        out.setEndValue(0.0)

        def _switch():
            if gen != self._gen:
                return
            self._pages.setCurrentIndex(1)
            inn = QPropertyAnimation(eff, b"opacity", self)
            inn.setDuration(MOTION.duration_base)
            inn.setStartValue(0.0)
            inn.setEndValue(1.0)
            inn.finished.connect(lambda: (self._pages.setGraphicsEffect(None),
                                          self._run_sequence(gen)))
            inn.start()
            self._inn = inn

        out.finished.connect(_switch)
        out.start()
        self._out = out

    def _hold(self, gen, ms, cb):
        QTimer.singleShot(ms, lambda: cb(gen) if gen == self._gen else None)

    def _run_sequence(self, gen):
        if gen != self._gen:
            return
        self._intro.set_text_animated(
            "Before we begin, there are a few things we have to set up.",
            on_done=lambda: self._hold(gen, 3000, self._seq_go))

    def _seq_go(self, gen):
        self._intro.set_text_animated(
            "Let's go!", on_done=lambda: self._hold(gen, 2000, self._seq_wink))

    def _seq_wink(self, gen):
        self._intro.set_text_animated(
            ";)", on_done=lambda: self._hold(gen, 1200, self._seq_done))

    def _seq_done(self, gen):
        if gen == self._gen:
            self.request_advance()
