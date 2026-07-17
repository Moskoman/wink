"""
settings_window.py

Phase 2: the PySide6 Settings screen (replaces window.py's Tkinter
SettingsDialog), per the mockup: left nav sections, content pane on the
right, Cancel/Save in the footer. Edits a COPY of the config dict and
only hands the result back through on_saved when Save is clicked --
wink.py's handle_settings_saved then persists it and re-registers
hotkeys, exactly as it did with the old dialog.

Sections map 1:1 onto config.py's DEFAULT_CONFIG:
  General   -- close_to_tray, minimize_to_tray, always_on_top
  Hotkeys   -- hotkey_everything / _video / _audio / _screenshot
  Anki      -- anki_connect_url, the four field names, lookback_days
  Recording -- max_record_seconds

Hotkey capture: click a combo button, press the new combination, done
(Esc cancels). Uses Qt key events -- names are normalized to what the
`keyboard` library expects ("x", "f5", "space", ...).
"""

import os
import random
import sys
import time

try:
    from ui.design_tokens import COLORS, RADII, SHADOWS, SPACING, TYPE
except ImportError:
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from ui.design_tokens import COLORS, RADII, SHADOWS, SPACING, TYPE

from ui import theme
from ui.animations import GlowLayer

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QGuiApplication, QKeySequence, QPainter
from PySide6.QtWidgets import (
    QApplication,
    QSlider,
    QCheckBox,
    QFrame,
    QGraphicsDropShadowEffect,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

SHADOW_MARGIN = SHADOWS.floating.blur_radius + SHADOWS.floating.y_offset

_MODIFIER_KEYS = {Qt.Key_Control, Qt.Key_Shift, Qt.Key_Alt, Qt.Key_Meta,
                  Qt.Key_AltGr, Qt.Key_CapsLock}


def combo_label(hk: dict) -> str:
    parts = [m.capitalize() for m in ("ctrl", "shift", "alt") if hk.get(m)]
    key = str(hk.get("key", "?"))
    parts.append(key.upper() if len(key) == 1 else key.capitalize())
    return "+".join(parts)


class HotkeyButton(QPushButton):
    """Click to arm, press the new combination to set it, Esc to cancel
    -- the PySide6 successor to the Tkinter ShortcutCapture widget."""

    def __init__(self, hotkey: dict, parent=None):
        super().__init__(combo_label(hotkey), parent)
        self._hk = dict(hotkey)
        self._armed = False
        self.setObjectName("hotkeyBtn")
        self.setCursor(Qt.PointingHandCursor)
        self.clicked.connect(self._arm)

    def hotkey(self) -> dict:
        return dict(self._hk)

    def _arm(self):
        if self._armed:
            return
        self._armed = True
        self.setText("Press keys...")
        self.grabKeyboard()

    def _disarm(self):
        self._armed = False
        self.releaseKeyboard()
        self.setText(combo_label(self._hk))

    def keyPressEvent(self, event):
        if not self._armed:
            return super().keyPressEvent(event)
        key = event.key()
        if key in _MODIFIER_KEYS:
            return  # wait for the real key
        if key == Qt.Key_Escape:
            self._disarm()
            return
        name = self._key_name(key)
        if not name:
            return
        mods = event.modifiers()
        self._hk = {
            "ctrl": bool(mods & Qt.ControlModifier),
            "shift": bool(mods & Qt.ShiftModifier),
            "alt": bool(mods & Qt.AltModifier),
            "key": name,
        }
        self._disarm()

    @staticmethod
    def _key_name(key: int) -> str | None:
        """Qt key -> the name the `keyboard` library understands."""
        special = {Qt.Key_Space: "space", Qt.Key_Return: "enter",
                   Qt.Key_Enter: "enter", Qt.Key_Tab: "tab",
                   Qt.Key_Backspace: "backspace", Qt.Key_Delete: "delete",
                   Qt.Key_Home: "home", Qt.Key_End: "end",
                   Qt.Key_PageUp: "page up", Qt.Key_PageDown: "page down",
                   Qt.Key_Up: "up", Qt.Key_Down: "down",
                   Qt.Key_Left: "left", Qt.Key_Right: "right"}
        if key in special:
            return special[key]
        text = QKeySequence(key).toString()
        if not text:
            return None
        return text.lower()


class _MonitorCard(QWidget):
    """Full-screen dark scrim over one monitor with an organically
    glowing card centered on top. Clicking the card picks that monitor;
    Esc cancels. When show_controls is set (the primary monitor only),
    a slider panel below the card live-tunes the glow and writes the
    values back into cfg."""

    # Slider ranges: (config_key, glow_param, label, lo, hi)
    GLOW_SLIDERS = (
        ("glow_size", "glow_size", "Size", 0.3, 1.8),
        ("glow_range", "glow_range", "Range", 1.0, 2.5),
        ("glow_speed", "glow_speed", "Speed", 0.2, 3.0),
        ("glow_size_variation", "size_variation", "Size variation", 0.0, 1.0),
        ("glow_shape_variation", "shape_variation", "Shape variation", 0.0, 1.0),
        ("glow_opacity", "opacity", "Opacity", 0.1, 1.0),
        ("glow_acceleration", "acceleration", "Acceleration", 1.0, 4.0),
    )
    GLOW_MARGIN = 220  # px of blob/blur room reserved around the card

    def __init__(self, index: int, screen, on_pick, cfg=None, show_controls=False,
                 seed=None, t0=None, on_param=None):
        super().__init__()
        self.setWindowFlags(Qt.Window | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setFocusPolicy(Qt.StrongFocus)
        self._on_pick = on_pick
        self._index = index
        self._cfg = cfg if cfg is not None else {}
        self._on_param = on_param  # broadcast a slider change to every glow

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        card = QFrame(objectName="monitorCard")
        card.setMinimumWidth(255)
        card.setCursor(Qt.PointingHandCursor)
        card.mousePressEvent = (
            lambda e: self._on_pick(self._index) if e.button() == Qt.LeftButton else None
        )
        c = QVBoxLayout(card)
        c.setContentsMargins(SPACING.space_5, SPACING.space_4, SPACING.space_5, SPACING.space_4)
        c.setSpacing(SPACING.space_2)
        title = QLabel("Capture this monitor.", objectName="monitorTitle")
        title.setAlignment(Qt.AlignCenter)
        sub = QLabel("Esc to cancel", objectName="monitorHint")
        sub.setAlignment(Qt.AlignCenter)
        c.addWidget(title)
        c.addWidget(sub)

        self._card = card

        # Organic morphing blob glow BEHIND the card, sized a margin
        # larger so the blob + blur have room. Positioned in showEvent
        # once the card's real geometry is known.
        self._glow = GlowLayer(
            self, color="#ffffff", seed=seed, t0=t0,
            glow_size=float(self._cfg.get("glow_size", 1.0)),
            glow_range=float(self._cfg.get("glow_range", 1.6)),
            glow_speed=float(self._cfg.get("glow_speed", 1.0)),
            size_variation=float(self._cfg.get("glow_size_variation", 0.4)),
            shape_variation=float(self._cfg.get("glow_shape_variation", 0.5)),
            opacity=float(self._cfg.get("glow_opacity", 0.85)),
            acceleration=float(self._cfg.get("glow_acceleration", 2.0)),
        )

        outer.addStretch(1)
        outer.addWidget(card, alignment=Qt.AlignHCenter)
        if show_controls:
            outer.addSpacing(SPACING.space_5)
            outer.addWidget(self._build_glow_panel(), alignment=Qt.AlignHCenter)
        outer.addStretch(1)

        self.setStyleSheet(f"""
            QFrame#monitorCard {{
                background: #0e0e0e;
                border: 1px solid {COLORS.border};
                border-radius: {RADII.lg}px;
            }}
            QFrame#monitorCard:hover {{ border-color: {COLORS.border_strong}; }}
            QFrame#glowPanel {{
                background: rgba(20, 20, 20, 200);
                border: 1px solid {COLORS.border};
                border-radius: {RADII.md}px;
            }}
            QLabel {{ font-family: "{TYPE.family}"; color: {COLORS.text_primary}; }}
            QLabel#monitorTitle {{ font-size: 15pt; font-weight: {TYPE.weight_semibold}; }}
            QLabel#monitorHint {{
                font-size: {TYPE.size_caption}pt; color: {COLORS.text_tertiary};
            }}
            QLabel#glowLabel {{ font-size: {TYPE.size_caption}pt; color: {COLORS.text_secondary}; }}
            QLabel#glowVal {{ font-size: {TYPE.size_caption}pt; color: {COLORS.text_tertiary}; }}
            QSlider::groove:horizontal {{
                height: 3px; background: {COLORS.border_strong}; border-radius: 2px;
            }}
            QSlider::handle:horizontal {{
                width: 12px; height: 12px; margin: -5px 0; border-radius: 6px;
                background: {COLORS.accent};
            }}
            QSlider::sub-page:horizontal {{ background: {COLORS.text_secondary}; border-radius: 2px; }}
        """)
        self.setGeometry(screen.geometry())

    def _build_glow_panel(self) -> QFrame:
        panel = QFrame(objectName="glowPanel")
        panel.setFixedWidth(320)
        # Clicking the panel must NOT pick the monitor.
        panel.mousePressEvent = lambda e: e.accept()
        grid = QVBoxLayout(panel)
        grid.setContentsMargins(SPACING.space_4, SPACING.space_3, SPACING.space_4, SPACING.space_3)
        grid.setSpacing(SPACING.space_2)
        grid.addWidget(QLabel("GLOW", objectName="glowLabel"))
        self._val_labels = {}
        for cfg_key, param, label, lo, hi in self.GLOW_SLIDERS:
            row = QHBoxLayout()
            row.setSpacing(SPACING.space_2)
            name = QLabel(label, objectName="glowLabel")
            name.setFixedWidth(96)
            row.addWidget(name)
            sld = QSlider(Qt.Horizontal)
            sld.setRange(0, 100)
            cur = float(self._cfg.get(cfg_key, lo))
            sld.setValue(int(round((cur - lo) / (hi - lo) * 100)))
            val = QLabel(f"{cur:.2f}", objectName="glowVal")
            val.setFixedWidth(34)
            self._val_labels[cfg_key] = (val, lo, hi)
            sld.valueChanged.connect(
                lambda v, k=cfg_key, pr=param, a=lo, b=hi: self._on_glow_slider(k, pr, a, b, v)
            )
            row.addWidget(sld, stretch=1)
            row.addWidget(val)
            grid.addLayout(row)
        return panel

    def _on_glow_slider(self, cfg_key, param, lo, hi, v):
        value = lo + (hi - lo) * v / 100.0
        self._glow.set_param(param, value)
        self._cfg[cfg_key] = round(value, 3)  # written back for Save to persist
        lbl, _, _ = self._val_labels[cfg_key]
        lbl.setText(f"{value:.2f}")
        if self._on_param is not None:
            self._on_param(param, value)  # keep every monitor's glow in sync

    def _position_glow(self):
        # Glow layer covers the WHOLE window (unlimited blur/blob room),
        # then hugs the card's rounded-rectangle shape via set_source so
        # the glow respects the card outline, not a circle.
        self._glow.setGeometry(self.rect())
        g = self._card.geometry()
        cen = g.center()
        self._glow.set_source(g.width(), g.height(), cen.x(), cen.y())
        self._glow.lower()          # behind the card
        self._card.raise_()

    def paintEvent(self, event):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(0, 0, 0, 220))  # ~85% black scrim

    def showEvent(self, event):
        super().showEvent(event)
        self._position_glow()
        self.raise_()
        self.activateWindow()
        self.setFocus()
        self.grabKeyboard()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._position_glow()

    def close(self):
        self.releaseKeyboard()
        super().close()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            self._on_pick(None)
        else:
            super().keyPressEvent(event)


class MonitorPicker:
    """Shows one _MonitorCard centered on every attached monitor; the
    user clicks the one they want captured (the exact flow requested:
    a square on the center of every monitor). Esc cancels. on_done is
    always called exactly once with the chosen index, or None if
    cancelled -- so the caller can restore whatever it hid."""

    def __init__(self, on_done, cfg=None):
        self._on_done = on_done
        # One seed + one time origin shared by every card, so all
        # monitors run the identical glow animation, perfectly in sync.
        seed = random.randrange(1 << 30)
        t0 = time.monotonic()
        self._cards = [
            _MonitorCard(i, screen, self._pick, cfg=cfg, show_controls=(i == 0),
                         seed=seed, t0=t0, on_param=self._broadcast_param)
            for i, screen in enumerate(QGuiApplication.screens())
        ]
        for card in self._cards:
            card.show()

    def _broadcast_param(self, param, value):
        for card in self._cards:
            card._glow.set_param(param, value)

    def _pick(self, index):
        for card in self._cards:
            card.close()
        self._cards = []
        self._on_done(index)


class SettingsWindow(QWidget):
    SECTIONS = ("General", "Hotkeys", "Anki", "Recording")

    def __init__(self, cfg: dict, on_saved=None, parent=None):
        super().__init__(parent)
        self._cfg = dict(cfg)
        self._on_saved = on_saved
        self._font = theme.load_fonts()

        self.setWindowFlags(Qt.FramelessWindowHint | Qt.Dialog)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setWindowModality(Qt.ApplicationModal)
        self.setWindowTitle("Wink Settings")
        self.resize(560, 440)

        outer = QVBoxLayout(self)
        m = int(SHADOW_MARGIN)
        outer.setContentsMargins(m, m, m, m)
        frame = QFrame(objectName="shell")
        outer.addWidget(frame)
        shadow = QGraphicsDropShadowEffect(self)
        shadow.setBlurRadius(SHADOWS.floating.blur_radius)
        shadow.setOffset(SHADOWS.floating.x_offset, SHADOWS.floating.y_offset)
        shadow.setColor(QColor(SHADOWS.floating.color))
        frame.setGraphicsEffect(shadow)

        body = QVBoxLayout(frame)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)
        body.addWidget(self._build_title_bar())

        middle = QHBoxLayout()
        middle.setContentsMargins(0, 0, 0, 0)
        middle.setSpacing(0)
        middle.addWidget(self._build_nav())
        self._pages = QStackedWidget()
        self._pages.addWidget(self._page_general())
        self._pages.addWidget(self._page_hotkeys())
        self._pages.addWidget(self._page_anki())
        self._pages.addWidget(self._page_recording())
        middle.addWidget(self._pages, stretch=1)
        body.addLayout(middle, stretch=1)

        body.addWidget(self._build_footer())
        self.setStyleSheet(self._qss())
        self._nav_buttons[0].setChecked(True)

    def show_centered(self, over: QWidget | None = None):
        # Never open behind the main window -- if the main window is
        # set always-on-top, match it, then raise + focus.
        if over is not None and bool(over.windowFlags() & Qt.WindowStaysOnTopHint):
            self.setWindowFlag(Qt.WindowStaysOnTopHint, True)
        self.show()
        self.raise_()
        self.activateWindow()
        base = over.frameGeometry() if over and over.isVisible() \
            else QApplication.primaryScreen().availableGeometry()
        geo = self.frameGeometry()
        geo.moveCenter(base.center())
        self.move(geo.topLeft())

    # -- chrome ---------------------------------------------------------------

    def _build_title_bar(self) -> QWidget:
        bar = QFrame(objectName="titlebar")
        bar.setFixedHeight(40)
        lay = QHBoxLayout(bar)
        lay.setContentsMargins(SPACING.space_4, 0, SPACING.space_2, 0)
        lay.addWidget(QLabel("Wink Settings", objectName="titleText"))
        lay.addStretch(1)
        b_close = QPushButton("✕", objectName="winBtnClose")
        b_close.setFixedSize(32, 28)
        b_close.clicked.connect(self.close)
        lay.addWidget(b_close)
        bar.mousePressEvent = lambda e: (
            self.windowHandle().startSystemMove() if e.button() == Qt.LeftButton else None
        )
        return bar

    def _build_nav(self) -> QWidget:
        nav = QFrame(objectName="nav")
        nav.setFixedWidth(140)
        lay = QVBoxLayout(nav)
        lay.setContentsMargins(SPACING.space_2, SPACING.space_3, SPACING.space_2, SPACING.space_3)
        lay.setSpacing(SPACING.space_1)
        self._nav_buttons = []
        for i, name in enumerate(self.SECTIONS):
            b = QPushButton(name, objectName="navBtn")
            b.setCheckable(True)
            b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(lambda _=False, idx=i: self._select(idx))
            lay.addWidget(b)
            self._nav_buttons.append(b)
        lay.addStretch(1)
        return nav

    def _select(self, idx: int):
        for i, b in enumerate(self._nav_buttons):
            b.setChecked(i == idx)
        self._pages.setCurrentIndex(idx)

    def _build_footer(self) -> QWidget:
        bar = QFrame(objectName="footer")
        bar.setFixedHeight(52)
        lay = QHBoxLayout(bar)
        lay.setContentsMargins(SPACING.space_4, 0, SPACING.space_4, 0)
        lay.addStretch(1)
        b_cancel = QPushButton("Cancel", objectName="ghostBtn")
        b_cancel.clicked.connect(self.close)
        b_save = QPushButton("Save", objectName="accentBtn")
        b_save.clicked.connect(self._save)
        for b in (b_cancel, b_save):
            b.setCursor(Qt.PointingHandCursor)
            b.setFixedWidth(96)
            lay.addWidget(b)
        return bar

    # -- pages ----------------------------------------------------------------

    def _page(self, title: str, hint: str = "") -> tuple[QWidget, QVBoxLayout]:
        page = QFrame(objectName="page")
        lay = QVBoxLayout(page)
        lay.setContentsMargins(SPACING.space_5, SPACING.space_4, SPACING.space_5, SPACING.space_4)
        lay.setSpacing(SPACING.space_3)
        lay.addWidget(QLabel(title, objectName="pageTitle"))
        if hint:
            h = QLabel(hint, objectName="pageHint")
            h.setWordWrap(True)
            lay.addWidget(h)
        lay.addSpacing(SPACING.space_5)  # breathing room below the title
        return page, lay

    def _page_general(self) -> QWidget:
        page, lay = self._page("General")
        self._chk_close = QCheckBox("Close button hides Wink to the tray")
        self._chk_close.setChecked(bool(self._cfg.get("close_to_tray", True)))
        self._chk_min = QCheckBox("Minimize hides Wink to the tray")
        self._chk_min.setChecked(bool(self._cfg.get("minimize_to_tray", True)))
        self._chk_top = QCheckBox("Keep the window always on top")
        self._chk_top.setChecked(bool(self._cfg.get("always_on_top", False)))
        for c in (self._chk_close, self._chk_min, self._chk_top):
            lay.addWidget(c)
        lay.addStretch(1)
        return page

    def _page_hotkeys(self) -> QWidget:
        page, lay = self._page(
            "Hotkeys", "Click a shortcut, then press the key combination you want. Esc cancels."
        )
        self._hotkey_btns = {}
        for label, key in (("Everything", "hotkey_everything"),
                           ("Video", "hotkey_video"),
                           ("Audio", "hotkey_audio"),
                           ("Screenshot", "hotkey_screenshot")):
            row = QHBoxLayout()
            row.addWidget(QLabel(label, objectName="fieldLabel"))
            row.addStretch(1)
            btn = HotkeyButton(self._cfg.get(key, {}))
            btn.setFixedWidth(160)
            self._hotkey_btns[key] = btn
            row.addWidget(btn)
            lay.addLayout(row)
        lay.addStretch(1)
        return page

    def _page_anki(self) -> QWidget:
        page, lay = self._page("Anki")
        self._anki_edits = {}
        for label, key in (("AnkiConnect URL", "anki_connect_url"),
                           ("Video field", "anki_field"),
                           ("Poster field", "anki_poster_field"),
                           ("Picture field", "anki_picture_field"),
                           ("Audio field", "anki_audio_field")):
            row = QHBoxLayout()
            row.addWidget(QLabel(label, objectName="fieldLabel"))
            row.addStretch(1)
            edit = QLineEdit(str(self._cfg.get(key, "")))
            edit.setFixedWidth(220)
            self._anki_edits[key] = edit
            row.addWidget(edit)
            lay.addLayout(row)
        row = QHBoxLayout()
        row.addWidget(QLabel("Lookback days", objectName="fieldLabel"))
        row.addStretch(1)
        self._spin_lookback = QSpinBox()
        self._spin_lookback.setRange(1, 30)
        self._spin_lookback.setValue(int(self._cfg.get("lookback_days", 2)))
        self._spin_lookback.setFixedWidth(80)
        row.addWidget(self._spin_lookback)
        lay.addLayout(row)
        lay.addStretch(1)
        return page

    def _page_recording(self) -> QWidget:
        page, lay = self._page("Recording")
        row = QHBoxLayout()
        row.addWidget(QLabel("Max recording seconds", objectName="fieldLabel"))
        row.addStretch(1)
        self._spin_max = QSpinBox()
        self._spin_max.setRange(5, 600)
        self._spin_max.setValue(int(self._cfg.get("max_record_seconds", 60)))
        self._spin_max.setFixedWidth(80)
        row.addWidget(self._spin_max)
        lay.addLayout(row)

        row = QHBoxLayout()
        row.addWidget(QLabel("Capture monitor", objectName="fieldLabel"))
        row.addStretch(1)
        self._capture_monitor = int(self._cfg.get("capture_monitor", 0))
        self._btn_monitor = QPushButton(self._monitor_label(), objectName="hotkeyBtn")
        self._btn_monitor.setFixedWidth(160)
        self._btn_monitor.setCursor(Qt.PointingHandCursor)
        self._btn_monitor.clicked.connect(self._choose_monitor)
        row.addWidget(self._btn_monitor)
        lay.addLayout(row)
        lay.addStretch(1)
        return page

    def _monitor_label(self) -> str:
        screens = QGuiApplication.screens()
        if len(screens) == 1:
            return "Monitor 1 (only one)"
        return f"Monitor {self._capture_monitor + 1} of {len(screens)}"

    def _choose_monitor(self):
        # Hide the (application-modal) settings window while the picker
        # is up: the modal would otherwise block input AND animation
        # events to the picker's own top-level windows, and compete with
        # them for z-order. Hidden, it can't do either.
        self.hide()
        self._picker = MonitorPicker(self._on_monitor_done, cfg=self._cfg)

    def _on_monitor_done(self, index):
        if index is not None:
            self._capture_monitor = index
            self._btn_monitor.setText(self._monitor_label())
        self.show()
        self.raise_()
        self.activateWindow()

    # -- save -----------------------------------------------------------------

    def _save(self):
        new_cfg = dict(self._cfg)
        new_cfg["close_to_tray"] = self._chk_close.isChecked()
        new_cfg["minimize_to_tray"] = self._chk_min.isChecked()
        new_cfg["always_on_top"] = self._chk_top.isChecked()
        for key, btn in self._hotkey_btns.items():
            new_cfg[key] = btn.hotkey()
        for key, edit in self._anki_edits.items():
            new_cfg[key] = edit.text().strip()
        new_cfg["lookback_days"] = self._spin_lookback.value()
        new_cfg["max_record_seconds"] = self._spin_max.value()
        new_cfg["capture_monitor"] = self._capture_monitor
        # Glow params were tuned live in the picker and written into
        # self._cfg; carry them through.
        for _k in ("glow_size", "glow_range", "glow_speed", "glow_size_variation",
                   "glow_shape_variation", "glow_opacity", "glow_acceleration"):
            if _k in self._cfg:
                new_cfg[_k] = self._cfg[_k]
        if self._on_saved is not None:
            self._on_saved(new_cfg)
        self.close()

    # -- QSS ------------------------------------------------------------------

    def _qss(self) -> str:
        C, T, R, S, F = COLORS, TYPE, RADII, SPACING, self._font
        return f"""
            QFrame#shell {{
                background: {C.bg_app}; border: 1px solid {C.border};
                border-radius: {R.lg}px;
            }}
            QFrame#titlebar {{
                background: {C.bg_titlebar}; border: none;
                border-top-left-radius: {R.lg}px; border-top-right-radius: {R.lg}px;
                border-bottom: 1px solid {C.border};
            }}
            QFrame#nav {{
                background: {C.bg_titlebar}; border: none;
                border-right: 1px solid {C.border};
            }}
            QFrame#page {{ background: transparent; border: none; }}
            QFrame#footer {{
                background: {C.bg_titlebar}; border: none;
                border-top: 1px solid {C.border};
                border-bottom-left-radius: {R.lg}px; border-bottom-right-radius: {R.lg}px;
            }}
            QLabel {{ font-family: "{F}"; color: {C.text_primary}; }}
            QLabel#titleText {{
                font-size: {T.size_body}pt; font-weight: {T.weight_semibold};
                color: {C.text_secondary};
            }}
            QLabel#pageTitle {{ font-size: {T.size_title}pt; font-weight: {T.weight_semibold}; }}
            QLabel#pageHint {{ font-size: {T.size_caption}pt; color: {C.text_secondary}; }}
            QLabel#fieldLabel {{ font-size: {T.size_caption}pt; }}
            QPushButton#navBtn {{
                background: transparent; border: none; border-radius: {R.sm}px;
                color: {C.text_secondary}; text-align: left;
                font-family: "{F}"; font-size: {T.size_body}pt;
                font-weight: {T.weight_medium};
                padding: {S.space_2}px {S.space_3}px;
            }}
            QPushButton#navBtn:hover {{ color: {C.text_primary}; }}
            QPushButton#navBtn:checked {{
                background: {C.bg_surface_raised}; color: {C.text_primary};
            }}
            QPushButton#hotkeyBtn {{
                background: {C.bg_input}; color: {C.text_primary};
                border: 1px solid {C.border}; border-radius: {R.sm}px;
                font-family: "{F}"; font-size: {T.size_body}pt;
                padding: {S.space_2}px {S.space_3}px;
            }}
            QPushButton#hotkeyBtn:hover {{ border-color: {C.border_strong}; }}
            QLineEdit, QSpinBox {{
                background: {C.bg_input}; color: {C.text_primary};
                border: 1px solid {C.border}; border-radius: {R.sm}px;
                font-family: "{F}"; font-size: {T.size_body}pt;
                padding: {S.space_1}px {S.space_2}px;
                selection-background-color: {C.border_strong};
            }}
            QLineEdit:focus, QSpinBox:focus {{ border-color: {C.border_strong}; }}
            QCheckBox {{
                font-family: "{F}"; font-size: {T.size_caption}pt;
                color: {C.text_primary}; spacing: {S.space_2}px;
            }}
            QCheckBox::indicator {{
                width: 14px; height: 14px; border-radius: 4px;
                border: 1px solid {C.border_strong}; background: {C.bg_input};
            }}
            QCheckBox::indicator:checked {{
                background: {C.accent}; border-color: {C.accent};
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
            }}
            QPushButton#winBtnClose {{
                background: transparent; border: none; border-radius: {R.sm}px;
                color: {C.text_secondary};
                font-family: "{F}"; font-size: {T.size_body}pt;
            }}
            QPushButton#winBtnClose:hover {{ background: {C.status_error}; color: {C.text_primary}; }}
        """
