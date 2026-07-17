"""
shell_skeleton.py

Phase 0 validation skeleton -- NOT a real Wink screen. This exists to
prove, in a few hundred lines, that every "risky" visual technique the
new UI depends on actually works on Windows before we invest in real
screens:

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
     pystray does for the Tkinter app -- now using the real logo.svg.
  6. Bundled-font loading: theme.load_fonts() registers Inter from
     wink/ui/assets/fonts/ (falls back to Segoe UI if the TTFs aren't
     there yet -- see theme.py's docstring for which files to drop in).
  7. The brand mark (logo_mark.svg) rendered in the title bar corner
     via QtSvg -- crisp at any DPI, tinted per the asset itself.
  8. A real looping animation: animations.PulseDot radiating rings
     around the status dot, driven by Qt's animation framework.

Run it via the "Wink UI skeleton (dev)" F5 config in .vscode/launch.json,
or from the wink/ directory: python ui/shell_skeleton.py

What to check while it's open (the actual "test"):
  - Window has rounded corners with a soft shadow, no white flash on
    open, no square black box behind the corners.
  - Corner brackets logo shows top-left in the title bar; the tray icon
    is the tiled logo.
  - The status dot pulses -- rings radiating smoothly outward, no
    flicker, no clipping at the ring's widest.
  - If Inter TTFs are in assets/fonts/, text renders in Inter (the
    window title says which family loaded, so there's no guessing).
  - Dragging the title bar moves the window smoothly; minimize/close
    work; tray menu can re-show and quit.
  - Text is crisp at your display scaling (100%/125%/150%).

If any of those fail, THAT is Phase 0's real work -- better to find out
now than after building the whole main window.
"""

import os
import sys

# Import the tokens whether we're launched from the wink/ dir (the F5
# config's cwd, matching how every other wink module resolves imports)
# or directly from anywhere else.
try:
    from ui.design_tokens import COLORS, LOGO_SVG, MOTION, RADII, SHADOWS, SPACING, TYPE
except ImportError:  # launched as a bare script from some other cwd
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from ui.design_tokens import COLORS, LOGO_SVG, MOTION, RADII, SHADOWS, SPACING, TYPE

from ui import theme
from ui.animations import PulseDot

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QAction, QColor, QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer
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

ASSETS_DIR = os.path.dirname(os.path.abspath(__file__))

# Margin around the rounded frame reserved for the drop shadow to paint
# into -- must comfortably exceed the shadow's blur radius + offset or
# the shadow gets clipped flat at the window edge.
SHADOW_MARGIN = SHADOWS.floating.blur_radius + SHADOWS.floating.y_offset


def _svg_pixmap(svg_path: str, size: int) -> QPixmap:
    """Rasterize an SVG at exactly `size` px (device-pixel-ratio aware),
    so logos stay crisp at any DPI instead of scaling a fixed bitmap."""
    dpr = QApplication.primaryScreen().devicePixelRatio()
    pm = QPixmap(int(size * dpr), int(size * dpr))
    pm.fill(Qt.transparent)
    renderer = QSvgRenderer(svg_path)
    p = QPainter(pm)
    renderer.render(p, QRectF(0, 0, pm.width(), pm.height()))
    p.end()
    pm.setDevicePixelRatio(dpr)
    return pm


class ShellSkeleton(QWidget):
    def __init__(self, font_family: str):
        super().__init__()
        self._font = font_family
        # Frameless + translucent: the top-level window itself is an
        # invisible rectangle; everything visible lives on self._frame,
        # whose border-radius gives us the rounded window shape.
        self.setWindowFlags(Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setWindowTitle("Wink (UI skeleton)")
        self.resize(420, 340)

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
        lay.setSpacing(SPACING.space_2)

        # Brand mark in the corner -- the brackets-only variant, since
        # the tiled version's black square would just paint a box on an
        # already-dark bar.
        logo = QLabel()
        logo.setPixmap(_svg_pixmap(os.path.join(ASSETS_DIR, "assets", "logo_mark.svg"), 16))
        lay.addWidget(logo)

        # Window title doubles as the font-loading check: it names the
        # family actually in use, so "did Inter load?" needs no guessing.
        title = QLabel(f"Wink · {self._font}", objectName="titleText")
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

        # Status row -- the pulse animation test. PulseDot's rings
        # radiate from a live dot exactly like the reference images.
        status_row = QHBoxLayout()
        status_row.setSpacing(SPACING.space_2)
        self._dot = PulseDot(
            color=COLORS.status_ready,
            period_ms=MOTION.duration_slow * 5,  # ~1.6s cycle, from the motion scale
        )
        status_row.addWidget(self._dot)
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
        # The tiled logo (black rounded square + brackets) -- reads as a
        # proper app icon against any tray background, light or dark.
        icon = QIcon(_svg_pixmap(os.path.join(ASSETS_DIR, LOGO_SVG), 64))
        self._tray = QSystemTrayIcon(icon, self)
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
        C, T, R, S, F = COLORS, TYPE, RADII, SPACING, self._font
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
            QLabel {{ font-family: "{F}"; color: {C.text_primary}; }}
            QLabel#titleText {{
                font-size: {T.size_body}pt; font-weight: {T.weight_semibold};
                color: {C.text_secondary};
            }}
            QLabel#titleLabel {{
                font-size: {T.size_title}pt; font-weight: {T.weight_semibold};
            }}
            QLabel#sectionLabel {{
                font-size: {T.size_section}pt; font-weight: {T.weight_medium};
                color: {C.text_tertiary}; letter-spacing: {T.letter_spacing_section}pt;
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
                color: {C.text_secondary};
                font-family: "{F}"; font-size: {T.size_body}pt;
            }}
            QPushButton#winBtn:hover {{ background: {C.bg_surface_raised}; }}
            QPushButton#winBtnClose:hover {{
                background: {C.status_error}; color: {C.text_primary};
            }}
            QPushButton#accentBtn {{
                background: {C.accent}; color: {C.accent_text_on};
                border: none; border-radius: {R.sm}px;
                padding: {S.space_2}px {S.space_4}px;
                font-family: "{F}"; font-size: {T.size_body}pt;
                font-weight: {T.weight_semibold};
            }}
            QPushButton#accentBtn:hover {{ background: {C.accent_hover}; }}
            QPushButton#accentBtn:pressed {{ background: {C.accent_pressed}; }}
        """


def main():
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)  # closing to tray is the model, like today
    family = theme.load_fonts()  # after QApplication, before any stylesheet
    win = ShellSkeleton(family)
    win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
