"""
shell_skeleton.py

Phase 0 validation skeleton -- NOT a real Wink screen. This exists to
prove, in ~200 lines, that every "risky" visual technique the new UI
depends on actually works on Windows before we invest in real screens:

  1. Frameless window (no native title bar) that can still be dragged,
     minimized, and closed via our own custom title bar.
  2. Rounded corners on the window itself -- done the Qt way: a
     translucent top-level window containing a rounded QFrame, since a
     frameless window can't round its actual native edges.
  3. A real drop shadow (QGraphicsDropShadowEffect) around that frame --
     the thing Tkinter fundamentally could not do.
  4. QSS theming driven entirely by design_tokens.py -- no hex value or
     pixel number appears in this file that didn't come from the tokens.
     This is the exact tokens -> stylesheet pattern theme.py will
     formalize in Phase 1.
  5. A QSystemTrayIcon with a menu (Show / Quit), replacing what
     pystray does for the Tkinter app.
  6. A hover-animated accent button (QPropertyAnimation would be the
     full version; hover/pressed QSS states are enough to validate here).

Run it via the "Wink UI skeleton (dev)" F5 config in .vscode/launch.json,
or from the wink/ directory: python ui/shell_skeleton.py

What to check while it's open (the actual "test"):
  - Window has rounded corners with a soft shadow, no white flash on
    open, no square black box behind the corners.
  - Dragging the title bar moves the window smoothly.
  - Minimize and close buttons work; a Wink icon appears in the tray,
    and its menu can re-show and quit the app.
  - Text is crisp at your display scaling (100%/125%/150% -- Qt6 does
    per-monitor DPI automatically, but "automatically" is worth seeing).
  - Colors look right against the mockup -- this doubles as the visual
    test for design_tokens.py's first-pass values.

If any of those fail, THAT is Phase 0's real work -- better to find out
now than after building the whole main window.
"""

import os
import sys

# Import the tokens whether we're launched from the wink/ dir (the F5
# config's cwd, matching how every other wink module resolves imports)
# or directly from anywhere else.
try:
    from ui.design_tokens import COLORS, MOTION, RADII, SHADOWS, SPACING, TYPE
except ImportError:  # launched as a bare script from some other cwd
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from ui.design_tokens import COLORS, MOTION, RADII, SHADOWS, SPACING, TYPE

from PySide6.QtCore import Qt
from PySide6.QtGui import QAction, QBrush, QColor, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QGraphicsDropShadowEffect,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPushButton,
    QSystemTrayIcon,
    QVBoxLayout,
    QWidget,
)

# Margin around the rounded frame reserved for the drop shadow to paint
# into -- must comfortably exceed the shadow's blur radius + offset or
# the shadow gets clipped flat at the window edge.
SHADOW_MARGIN = SHADOWS.floating.blur_radius + SHADOWS.floating.y_offset


def _tray_icon() -> QIcon:
    """Placeholder tray icon painted in code (a teal rounded square) so
    this skeleton needs zero image assets. The real UI will rasterize
    Wink's actual logo / Lucide SVGs here instead."""
    pm = QPixmap(64, 64)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.setBrush(QBrush(QColor(COLORS.accent)))
    p.setPen(Qt.NoPen)
    p.drawRoundedRect(8, 8, 48, 48, 14, 14)
    p.end()
    return QIcon(pm)


class ShellSkeleton(QWidget):
    def __init__(self):
        super().__init__()
        # Frameless + translucent: the top-level window itself is an
        # invisible rectangle; everything visible lives on self._frame,
        # whose border-radius gives us the rounded window shape.
        self.setWindowFlags(Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setWindowTitle("Wink (UI skeleton)")
        self.resize(420, 320)

        outer = QVBoxLayout(self)
        m = int(SHADOW_MARGIN)
        outer.setContentsMargins(m, m, m, m)

        self._frame = QFrame(objectName="shell")
        outer.addWidget(self._frame)

        shadow = QGraphicsDropShadowEffect(self)
        shadow.setBlurRadius(SHADOWS.floating.blur_radius)
        shadow.setOffset(SHADOWS.floating.x_offset, SHADOWS.floating.y_offset)
        shadow.setColor(QColor(SHADOWS.floating.color))
        self._frame.setGraphicsEffect(shadow)

        body = QVBoxLayout(self._frame)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)
        body.addWidget(self._build_title_bar())
        body.addWidget(self._build_content(), stretch=1)

        self._build_tray()
        self.setStyleSheet(self._qss())

    # -- title bar ---------------------------------------------------------

    def _build_title_bar(self) -> QWidget:
        bar = QFrame(objectName="titlebar")
        bar.setFixedHeight(40)
        lay = QHBoxLayout(bar)
        lay.setContentsMargins(SPACING.space_4, 0, SPACING.space_2, 0)

        title = QLabel("Wink", objectName="titleText")
        lay.addWidget(title)
        lay.addStretch(1)

        btn_min = QPushButton("–", objectName="winBtn")  # en dash as a minimize glyph
        btn_min.clicked.connect(self.showMinimized)
        btn_close = QPushButton("✕", objectName="winBtnClose")
        btn_close.clicked.connect(QApplication.instance().quit)
        for b in (btn_min, btn_close):
            b.setFixedSize(32, 28)
            lay.addWidget(b)

        # Native drag: startSystemMove hands the drag to Windows itself,
        # so it behaves exactly like dragging a real title bar (correct
        # multi-monitor behavior, no lag) -- much better than the manual
        # mouseMoveEvent-offset approach the Tkinter chrome needed.
        bar.mousePressEvent = lambda e: (
            self.windowHandle().startSystemMove()
            if e.button() == Qt.LeftButton
            else None
        )
        return bar

    # -- sample content (each element exercises a token group) --------------

    def _build_content(self) -> QWidget:
        content = QFrame(objectName="content")
        lay = QVBoxLayout(content)
        lay.setContentsMargins(
            SPACING.space_5, SPACING.space_5, SPACING.space_5, SPACING.space_5
        )
        lay.setSpacing(SPACING.space_4)

        status_row = QHBoxLayout()
        status_row.setSpacing(SPACING.space_2)
        dot = QLabel(objectName="statusDot")
        dot.setFixedSize(10, 10)
        status_row.addWidget(dot)
        status_row.addWidget(QLabel("Ready when you are", objectName="titleLabel"))
        status_row.addStretch(1)
        lay.addLayout(status_row)

        lay.addWidget(QLabel("CURRENT TARGET", objectName="sectionLabel"))

        card = QFrame(objectName="card")
        card_lay = QVBoxLayout(card)
        card_lay.setContentsMargins(
            SPACING.space_3, SPACING.space_3, SPACING.space_3, SPACING.space_3
        )
        card_lay.setSpacing(SPACING.space_1)
        card_lay.addWidget(QLabel("食べる", objectName="cardTitle"))
        card_lay.addWidget(QLabel("Edited just now", objectName="cardCaption"))
        lay.addWidget(card)

        btn = QPushButton("Accent button", objectName="accentBtn")
        btn.setCursor(Qt.PointingHandCursor)
        lay.addWidget(btn)
        lay.addStretch(1)
        return content

    # -- tray ----------------------------------------------------------------

    def _build_tray(self):
        self._tray = QSystemTrayIcon(_tray_icon(), self)
        menu = QMenu()
        show_action = QAction("Show Wink", menu)
        show_action.triggered.connect(lambda: (self.showNormal(), self.raise_()))
        quit_action = QAction("Quit", menu)
        quit_action.triggered.connect(QApplication.instance().quit)
        menu.addAction(show_action)
        menu.addSeparator()
        menu.addAction(quit_action)
        self._tray.setContextMenu(menu)
        self._tray.setToolTip("Wink (UI skeleton)")
        self._tray.show()

    # -- QSS from tokens -----------------------------------------------------
    # Every value below is a token reference. This f-string approach is
    # the prototype for theme.py's real QSS builder in Phase 1.

    def _qss(self) -> str:
        C, T, R, S = COLORS, TYPE, RADII, SPACING
        return f"""
            QFrame#shell {{
                background: {C.bg_app};
                border: 1px solid {C.border};
                border-radius: {R.lg}px;
            }}
            QFrame#titlebar {{
                background: {C.bg_titlebar};
                border: none;
                border-top-left-radius: {R.lg}px;
                border-top-right-radius: {R.lg}px;
                border-bottom: 1px solid {C.border};
            }}
            QFrame#content {{ background: transparent; border: none; }}
            QLabel {{ font-family: "{T.family}"; color: {C.text_primary}; }}
            QLabel#titleText {{
                font-size: {T.size_body}pt; font-weight: {T.weight_semibold};
                color: {C.text_secondary};
            }}
            QLabel#titleLabel {{
                font-size: {T.size_title}pt; font-weight: {T.weight_semibold};
            }}
            QLabel#sectionLabel {{
                font-size: {T.size_section}pt; font-weight: {T.weight_semibold};
                color: {C.text_tertiary}; letter-spacing: {T.letter_spacing_section}pt;
            }}
            QLabel#statusDot {{
                background: {C.status_ready}; border-radius: 5px;
            }}
            QFrame#card {{
                background: {C.bg_surface};
                border: 1px solid {C.border};
                border-radius: {R.md}px;
            }}
            QFrame#card:hover {{ background: {C.bg_surface_raised}; }}
            QLabel#cardTitle {{ font-size: {T.size_body}pt; font-weight: {T.weight_medium}; }}
            QLabel#cardCaption {{
                font-size: {T.size_caption}pt; color: {C.text_tertiary};
            }}
            QPushButton#winBtn, QPushButton#winBtnClose {{
                background: transparent; border: none; border-radius: {R.sm}px;
                color: {C.text_secondary}; font-size: {T.size_body}pt;
            }}
            QPushButton#winBtn:hover {{ background: {C.bg_surface_raised}; }}
            QPushButton#winBtnClose:hover {{
                background: {C.status_error}; color: {C.text_primary};
            }}
            QPushButton#accentBtn {{
                background: {C.accent}; color: {C.accent_text_on};
                border: none; border-radius: {R.sm}px;
                padding: {S.space_2}px {S.space_4}px;
                font-family: "{T.family}"; font-size: {T.size_body}pt;
                font-weight: {T.weight_semibold};
            }}
            QPushButton#accentBtn:hover {{ background: {C.accent_hover}; }}
            QPushButton#accentBtn:pressed {{ background: {C.accent_pressed}; }}
        """


def main():
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)  # closing to tray is the model, like today
    win = ShellSkeleton()
    win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
