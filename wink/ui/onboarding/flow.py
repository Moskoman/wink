"""
flow.py

OnboardingFlow -- the container that runs the sequence of steps inside
the shared app shell. Owns:

  - an inner QStackedWidget of OnboardingStep pages,
  - the shared chrome (progress dots + Back / Continue),
  - step-to-step crossfades,
  - the final hand-off: when the last step advances, on_complete() is
    called (MainWindow.finish_onboarding, which crossfades to the app).

Steps that report is_skipped() True are stepped over automatically in
both directions, so e.g. the single-monitor case never sees the monitor
step.
"""

from PySide6.QtCore import QPropertyAnimation, Qt
from PySide6.QtWidgets import (
    QFrame,
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

try:
    from ui.design_tokens import COLORS, MOTION, RADII, SPACING, TYPE
except ImportError:  # pragma: no cover
    import os
    import sys

    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
    from ui.design_tokens import COLORS, MOTION, RADII, SPACING, TYPE


class OnboardingFlow(QWidget):
    def __init__(self, steps, on_complete, cfg=None, font="", parent=None):
        super().__init__(parent)
        self._cfg = cfg if cfg is not None else {}
        self._font = font or TYPE.family
        self._on_complete = on_complete
        self._steps = list(steps)
        self._index = 0

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        self._stack = QStackedWidget()
        for st in self._steps:
            st._advance_cb = self._advance
            self._stack.addWidget(st)
        root.addWidget(self._stack, stretch=1)

        root.addWidget(self._build_footer())
        self.setStyleSheet(self._qss())
        self._show_index(self._first_visible(0, +1), animate=False)

    # -- chrome ---------------------------------------------------------------

    def _build_footer(self) -> QFrame:
        bar = QFrame(objectName="obFooter")
        lay = QHBoxLayout(bar)
        lay.setContentsMargins(SPACING.space_6, SPACING.space_3,
                               SPACING.space_6, SPACING.space_4)
        lay.setSpacing(SPACING.space_2)

        self._back = QPushButton("Back", objectName="obGhost")
        self._back.setCursor(Qt.PointingHandCursor)
        self._back.clicked.connect(self._go_back)
        lay.addWidget(self._back)

        self._progress = QLabelDots(len(self._steps))
        lay.addStretch(1)
        lay.addWidget(self._progress)
        lay.addStretch(1)

        self._next = QPushButton("Continue", objectName="obAccent")
        self._next.setCursor(Qt.PointingHandCursor)
        self._next.clicked.connect(self._advance)
        lay.addWidget(self._next)
        bar.setFixedHeight(58)
        return bar

    # -- navigation -----------------------------------------------------------

    def _first_visible(self, start: int, direction: int) -> int:
        """First step at or after `start` (walking `direction`) that isn't
        skipped; clamps to the ends."""
        i = start
        while 0 <= i < len(self._steps):
            if not self._steps[i].is_skipped():
                return i
            i += direction
        return max(0, min(len(self._steps) - 1, start))

    def _advance(self):
        step = self._steps[self._index]
        if not step.can_advance():
            return
        step.commit()
        nxt = self._first_visible(self._index + 1, +1)
        if nxt == self._index or self._index == len(self._steps) - 1:
            self._on_complete()   # last step -> hand off to the main app
            return
        # if everything after is skipped, we're also done
        if all(s.is_skipped() for s in self._steps[self._index + 1:]):
            self._on_complete()
            return
        self._show_index(nxt, animate=True)

    def _go_back(self):
        prev = self._first_visible(self._index - 1, -1)
        if prev < self._index:
            self._show_index(prev, animate=True)

    def _show_index(self, i: int, animate: bool):
        self._index = i
        step = self._steps[i]
        self._next.setText(step.next_label)
        self._back.setVisible(any(not s.is_skipped() for s in self._steps[:i]))
        self._progress.set_active(i)
        step.on_enter()
        self._next.setEnabled(step.can_advance())
        if animate:
            self._crossfade_to(step)
        else:
            self._stack.setCurrentWidget(step)

    def refresh_nav(self):
        """A step can call this (via its flow ref) after an async check to
        re-evaluate whether Continue should be enabled."""
        self._next.setEnabled(self._steps[self._index].can_advance())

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

    # -- QSS ------------------------------------------------------------------

    def _qss(self) -> str:
        C, T, R, S, F = COLORS, TYPE, RADII, SPACING, self._font
        return f"""
            QWidget {{ font-family: "{F}"; color: {C.text_primary}; }}
            QLabel#stepTitle {{ font-size: {T.size_title}pt; font-weight: {T.weight_semibold}; }}
            QLabel#stepSubtitle {{ font-size: {T.size_body}pt; color: {C.text_secondary}; }}
            QFrame#obFooter {{
                background: {C.bg_titlebar}; border: none;
                border-top: 1px solid {C.border};
                border-bottom-left-radius: {R.lg}px; border-bottom-right-radius: {R.lg}px;
            }}
            QPushButton#obAccent {{
                background: {C.accent}; color: {C.accent_text_on};
                border: none; border-radius: {R.sm}px;
                padding: {S.space_2}px {S.space_5}px;
                font-size: {T.size_body}pt; font-weight: {T.weight_semibold};
            }}
            QPushButton#obAccent:hover {{ background: {C.accent_hover}; }}
            QPushButton#obAccent:disabled {{ background: {C.bg_surface_raised}; color: {C.text_tertiary}; }}
            QPushButton#obGhost {{
                background: transparent; color: {C.text_secondary};
                border: none; padding: {S.space_2}px {S.space_4}px;
                font-size: {T.size_body}pt; font-weight: {T.weight_medium};
            }}
            QPushButton#obGhost:hover {{ color: {C.text_primary}; }}
        """


# -- progress dots -----------------------------------------------------------

from PySide6.QtCore import QSize  # noqa: E402
from PySide6.QtGui import QColor, QPainter  # noqa: E402
from PySide6.QtWidgets import QLabel  # noqa: E402


class QLabelDots(QWidget):
    """A tiny row of dots showing progress through the steps; the active
    one is the accent colour, the rest are muted."""

    def __init__(self, count: int, parent=None):
        super().__init__(parent)
        self._count = max(1, count)
        self._active = 0
        self._r = 3
        self._gap = 10
        self.setFixedSize(self._count * self._gap, 2 * self._r + 4)

    def set_active(self, i: int):
        self._active = i
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        cy = self.height() / 2
        for i in range(self._count):
            cx = self._gap / 2 + i * self._gap
            p.setBrush(QColor(COLORS.accent if i == self._active else COLORS.border_strong))
            p.drawEllipse(int(cx - self._r), int(cy - self._r), 2 * self._r, 2 * self._r)
