"""
flow.py

OnboardingFlow -- runs the sequence of steps inside the shared app shell.

The bottom chrome (divider, Back/Continue buttons, progress dots) is
gone for now -- we'll design real navigation later. During this testing
phase you move between states with the ARROW KEYS:

    Right / Down  -> next state       Left / Up -> previous state

Steps can also drive themselves forward via OnboardingStep.request_advance
(e.g. the Welcome step at the end of its intro sequence). The last step
advancing calls on_complete() -> the seamless hand-off to the main app.

Steps reporting is_skipped() True are stepped over in both directions.
"""

from PySide6.QtCore import QPropertyAnimation, Qt
from PySide6.QtWidgets import (
    QGraphicsOpacityEffect,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

try:
    from ui.design_tokens import COLORS, MOTION, TYPE
except ImportError:  # pragma: no cover
    import os
    import sys

    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
    from ui.design_tokens import COLORS, MOTION, TYPE


class OnboardingFlow(QWidget):
    def __init__(self, steps, on_complete, cfg=None, font="", parent=None):
        super().__init__(parent)
        self._cfg = cfg if cfg is not None else {}
        self._font = font or TYPE.family
        self._on_complete = on_complete
        self._steps = list(steps)
        self._index = 0
        self.setFocusPolicy(Qt.StrongFocus)

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        self._stack = QStackedWidget()
        for st in self._steps:
            st._advance_cb = self.advance
            self._stack.addWidget(st)
        root.addWidget(self._stack, stretch=1)

        self.setStyleSheet(self._qss())
        self._started = False   # first step runs on first show (see showEvent)

    # -- navigation -----------------------------------------------------------

    def _first_visible(self, start: int, direction: int) -> int:
        i = start
        while 0 <= i < len(self._steps):
            if not self._steps[i].is_skipped():
                return i
            i += direction
        return max(0, min(len(self._steps) - 1, start))

    def advance(self):
        """Move to the next visible step, or hand off if this was the last.
        (Gating via can_advance is intentionally not enforced yet -- the
        real navigation lands later; for now steps/arrow keys drive it.)"""
        step = self._steps[self._index]
        step.commit()
        if self._index >= len(self._steps) - 1 or \
                all(s.is_skipped() for s in self._steps[self._index + 1:]):
            self._on_complete()
            return
        self._show_index(self._first_visible(self._index + 1, +1), animate=True)

    def go_back(self):
        prev = self._first_visible(self._index - 1, -1)
        if prev < self._index:
            self._show_index(prev, animate=True)

    def _show_index(self, i: int, animate: bool):
        if 0 <= self._index < len(self._steps) and self._index != i:
            self._steps[self._index].on_leave()
        self._index = i
        step = self._steps[i]
        step.on_enter()
        if animate:
            self._crossfade_to(step)
        else:
            self._stack.setCurrentWidget(step)
        fw = step.focus_widget()
        if fw is not None:
            fw.setFocus()
        else:
            self.setFocus()

    # arrow-key testing nav
    def keyPressEvent(self, event):
        k = event.key()
        if k in (Qt.Key_Right, Qt.Key_Down):
            self.advance()
        elif k in (Qt.Key_Left, Qt.Key_Up):
            self.go_back()
        else:
            super().keyPressEvent(event)

    def showEvent(self, event):
        super().showEvent(event)
        if not self._started:
            # Now we're parented + visible, so step.on_enter() can reach
            # the window (the intro overlay needs self.window()).
            self._started = True
            self._show_index(self._first_visible(0, +1), animate=False)
        else:
            self.setFocus()

    def refresh_nav(self):
        # No-op for now (kept so steps that call it don't break); real
        # nav gating returns with the redesigned chrome.
        pass

    def _crossfade_to(self, target: QWidget):
        eff = QGraphicsOpacityEffect(self._stack)
        self._stack.setGraphicsEffect(eff)
        out = QPropertyAnimation(eff, b"opacity", self)
        out.setDuration(MOTION.duration_fast)
        out.setStartValue(1.0)
        out.setEndValue(0.0)

        def _switch():
            self._stack.setCurrentWidget(target)
            inn = QPropertyAnimation(eff, b"opacity", self)
            inn.setDuration(MOTION.duration_base)
            inn.setStartValue(0.0)
            inn.setEndValue(1.0)
            inn.finished.connect(lambda: self._stack.setGraphicsEffect(None))
            inn.start()
            self._inn = inn

        out.finished.connect(_switch)
        out.start()
        self._out = out

    def _qss(self) -> str:
        C, T, F = COLORS, TYPE, self._font
        return f"""
            QWidget {{ font-family: "{F}"; color: {C.text_primary}; }}
            QLabel#stepTitle {{ font-size: {T.size_title}pt; font-weight: {T.weight_semibold}; }}
            QLabel#stepSubtitle {{ font-size: {T.size_body}pt; color: {C.text_secondary}; }}
        """
