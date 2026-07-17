"""
shell_skeleton.py

Phase 0 validation skeleton -- NOT a real Wink screen. This exists to
prove that every "risky" visual technique the new UI depends on
actually works on Windows before we invest in real screens: frameless
window + custom title bar, rounded corners, real drop shadow, QSS
theming driven entirely by design_tokens.py, tray icon from the real
logo, bundled-font loading (Inter), the brand mark in the title bar,
and -- the newest addition -- the full STATE MACHINE DEMO:

    Static      (white)  "Ready whenever you are"
      v  [Switch state]
    Active      model A: (red, pulsing) "Recording"
                model B: (color-cycling, pulsing) "Winking (;"
      v
    Processing  (blue, pulsing) "Processing"
      v
    Error       (yellow, static) "Error"
      v
    Success     (green, static) "Winked successfully"
      v  ...3 seconds later, automatically...
    Static again.

Every transition erases the old label character by character and types
the new one (animations.TypingLabel -- the "input field being edited"
effect), while the dot's color fades smoothly (PulseDot.These
transition_color / start_color_cycle). Rings use the soft/blurred edge
style this round.

Buttons:
  [Switch state]        -- advance through the states above
  [Switch active model] -- toggle Recording <-> Winking (; for the
                           Active state (retroactive if currently in it)

Run via the "Wink UI skeleton (dev)" F5 config, or from the wink/
directory: python ui/shell_skeleton.py

What to check while it's open:
  - Corner brackets logo now shows top-left in the title bar (the
    asset on disk was corrupt before -- that's why it was invisible).
  - The dot is bigger (~80% of the title's cap height), pulses with
    soft blurred rings, and its color FADES between states rather than
    snapping.
  - Text erases/types like an input field, with a caret while animating.
  - Winking model cycles colors smoothly, forever, while pulsing.
  - Success auto-returns to Ready after 3 seconds.
  - Still: rounded corners, soft shadow, smooth drag, tray icon+menu,
    Inter in the title bar if the TTFs are in assets/fonts/.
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
from ui.animations import PulseDot, TypingLabel

from PySide6.QtCore import QRectF, Qt, QTimer
from PySide6.QtGui import QAction, QColor, QIcon, QPainter, QPainterPath, QPen, QPixmap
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

# --- demo-only state colors -------------------------------------------------
# Candidate token additions, NOT in design_tokens.py yet -- these five
# hues are placeholders to make the state machine testable; we promote
# the keepers into the tokens once you've seen them live. Note the
# mockup emojis say error=yellow, but the earlier decision said error=
# red #641111 -- both are here (yellow for the dot per the latest spec,
# #641111 stays in tokens) awaiting your call.
DEMO_RECORDING = "#e5484d"   # red
DEMO_PROCESSING = "#4d8dff"  # blue
DEMO_ERROR = "#e5c04d"       # yellow
DEMO_SUCCESS = "#46c17e"     # green
DEMO_WINK_CYCLE = ["#e5484d", "#b44dff", "#4d8dff", "#46c17e", "#e5c04d"]


def _svg_pixmap(svg_path: str, size: int) -> QPixmap:
    """Rasterize an SVG at exactly `size` px (device-pixel-ratio aware),
    so logos stay crisp at any DPI instead of scaling a fixed bitmap.
    If the SVG fails to load, paints the corner brackets by hand as a
    fallback -- a missing asset should never mean an invisible logo."""
    dpr = QApplication.primaryScreen().devicePixelRatio()
    pm = QPixmap(int(size * dpr), int(size * dpr))
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    renderer = QSvgRenderer(svg_path)
    if renderer.isValid():
        renderer.render(p, QRectF(0, 0, pm.width(), pm.height()))
    else:
        # Hand-painted brackets: two rounded-cap L strokes.
        w = pm.width()
        pen = QPen(QColor(COLORS.accent), max(1.0, w * 0.13))
        pen.setCapStyle(Qt.RoundCap)
        pen.setJoinStyle(Qt.RoundJoin)
        p.setPen(pen)
        tl = QPainterPath()
        tl.moveTo(w * 0.16, w * 0.58)
        tl.lineTo(w * 0.16, w * 0.16)
        tl.lineTo(w * 0.58, w * 0.16)
        br = QPainterPath()
        br.moveTo(w * 0.84, w * 0.42)
        br.lineTo(w * 0.84, w * 0.84)
        br.lineTo(w * 0.42, w * 0.84)
        p.drawPath(tl)
        p.drawPath(br)
    p.end()
    pm.setDevicePixelRatio(dpr)
    return pm


class ShellSkeleton(QWidget):
    STATE_ORDER = ["ready", "active", "processing", "error", "success"]

    def __init__(self, font_family: str):
        super().__init__()
        self._font = font_family
        self._state_index = 0
        self._wink_model = False  # False = "Recording" (red), True = "Winking (;"
        self._success_timer = QTimer(self)
        self._success_timer.setSingleShot(True)
        self._success_timer.timeout.connect(self._back_to_ready)

        # Frameless + translucent: the top-level window itself is an
        # invisible rectangle; everything visible lives on self._frame,
        # whose border-radius gives us the rounded window shape.
        self.setWindowFlags(Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setWindowTitle("Wink (UI skeleton)")
        self.resize(440, 400)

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

        # Brand mark in the corner -- brackets-only variant; the tiled
        # version's black square would just paint a box on a dark bar.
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
        # so it behaves exactly like dragging a real title bar.
        bar.mousePressEvent = lambda e: (
            self.windowHandle().startSystemMove()
            if e.button() == Qt.LeftButton
            else None
        )
        return bar

    # -- content: the state machine demo -------------------------------------

    def _build_content(self) -> QWidget:
        content = QFrame(objectName="content")
        lay = QVBoxLayout(content)
        lay.setContentsMargins(
            SPACING.space_5, SPACING.space_5, SPACING.space_5, SPACING.space_5
        )
        lay.setSpacing(SPACING.space_4)

        # Status row. Dot sized to ~80% of the title's cap height
        # (20pt Inter SemiBold caps run ~19-20px -> ~16px dot -> radius 8),
        # soft/blurred ring edges per the latest direction, static until
        # a state that pulses.
        status_row = QHBoxLayout()
        status_row.setSpacing(SPACING.space_3)
        self._dot = PulseDot(
            color=COLORS.status_ready,
            dot_radius=8,
            max_scale=2.4,
            ring_opacity=0.28,
            soft_edges=True,
            period_ms=MOTION.duration_slow * 5,  # ~1.6s cycle, from the motion scale
            pulsing=False,
        )
        status_row.addWidget(self._dot)
        self._label = TypingLabel("Ready whenever you are")
        self._label.setObjectName("titleLabel")
        status_row.addWidget(self._label)
        status_row.addStretch(1)
        lay.addLayout(status_row)

        lay.addStretch(1)

        lay.addWidget(QLabel("STATE MACHINE DEMO", objectName="sectionLabel"))
        btn_row = QHBoxLayout()
        btn_row.setSpacing(SPACING.space_2)
        btn_state = QPushButton("Switch state", objectName="accentBtn")
        btn_state.setCursor(Qt.PointingHandCursor)
        btn_state.clicked.connect(self._advance_state)
        btn_model = QPushButton("Switch active model", objectName="ghostBtn")
        btn_model.setCursor(Qt.PointingHandCursor)
        btn_model.clicked.connect(self._toggle_model)
        btn_row.addWidget(btn_state)
        btn_row.addWidget(btn_model)
        lay.addLayout(btn_row)
        return content

    # -- state machine --------------------------------------------------------

    def _advance_state(self):
        self._state_index = (self._state_index + 1) % len(self.STATE_ORDER)
        self._enter_state(self.STATE_ORDER[self._state_index])

    def _toggle_model(self):
        self._wink_model = not self._wink_model
        if self.STATE_ORDER[self._state_index] == "active":
            self._enter_state("active")  # re-enter so the change shows now

    def _back_to_ready(self):
        self._state_index = 0
        self._enter_state("ready")

    def _enter_state(self, name: str):
        self._success_timer.stop()
        if name == "ready":
            self._dot.stop()
            self._dot.transition_color(COLORS.status_ready)
            self._label.set_text_animated("Ready whenever you are")
        elif name == "active":
            self._dot.start()
            if self._wink_model:
                self._dot.start_color_cycle(DEMO_WINK_CYCLE)
                self._label.set_text_animated("Winking (;")
            else:
                self._dot.transition_color(DEMO_RECORDING)
                self._label.set_text_animated("Recording")
        elif name == "processing":
            self._dot.start()
            self._dot.transition_color(DEMO_PROCESSING)
            self._label.set_text_animated("Processing")
        elif name == "error":
            self._dot.stop()
            self._dot.transition_color(DEMO_ERROR)
            self._label.set_text_animated("Error")
        elif name == "success":
            self._dot.stop()
            self._dot.transition_color(DEMO_SUCCESS)
            self._label.set_text_animated("Winked successfully")
            self._success_timer.start(3000)  # then back to Ready, automatically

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
            QPushButton#ghostBtn {{
                background: {C.bg_input}; color: {C.text_secondary};
                border: 1px solid {C.border}; border-radius: {R.sm}px;
                padding: {S.space_2}px {S.space_4}px;
                font-family: "{F}"; font-size: {T.size_body}pt;
                font-weight: {T.weight_medium};
            }}
            QPushButton#ghostBtn:hover {{
                background: {C.bg_surface_raised}; color: {C.text_primary};
                border-color: {C.border_strong};
            }}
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
