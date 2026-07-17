"""
main_window.py

Phase 1 of the UI overhaul: the real main window, PySide6 edition --
the replacement for window.py's Tkinter WinkWindow, built to the v2
mockup (Main - Ready / Recording / Saved Confirmation).

BACKEND CONTRACT -- deliberately identical to window.py's WinkWindow,
so wink.py can swap `WinkWindow(version, cfg)` for
`MainWindow(version, cfg)` with its Recorder/tray/hotkey wiring
unchanged:

    push_state(state)                    state in idle|recording|processing
    push_error(message)
    push_capture_state(type, state)      video|audio|screenshot progress
    push_pending_changed()
    request_show() / request_quit()
    refresh_last_card(cfg, note_id=None) background AnkiConnect fetch
    set_last_card(info)                  info: note_id/word/deck/model/
                                         modified/poster_bytes, or None
    on_settings_saved                    attribute set by wink.py
    mainloop()                           blocks until quit

Where window.py used a queue.Queue polled by the Tk loop, this uses Qt
signals: emitting a signal from a worker thread automatically queues
the slot onto the GUI thread (Qt.QueuedConnection), which is the same
pattern with the plumbing handled by Qt itself.

State flow (mirrors the Recorder's own state machine plus the Saved
confirmation the mockup adds):

    idle       -> Ready page ("Ready when you are", target card,
                  recent activity)
    recording  -> Recording page (live timer, waveform, release hint)
    processing -> Recording page frozen, status "Processing..."
    idle after processing -> Saved page (big checkmark, "Video saved!
                  Added to <word>") for 3s, then back to Ready. An idle
                  that DIDN'T follow processing (e.g. a cancelled or
                  failed capture) skips the celebration and goes
                  straight to Ready.
    push_error -> status row turns error-colored with the message for
                  7s (window.py's ERROR_DISPLAY_SECONDS), page stays.

Pending re-insertion queue placement: still TBD (deliberate Phase 1
decision, not yet made) -- push_pending_changed() currently just logs
the count; the badge/entry point gets designed once the rest of this
window has settled visually.

Run standalone with fake data (no Anki, no Recorder) via the
"Wink UI main window (dev)" F5 config or `python ui/main_window.py`:
a DEV DRIVER strip appears at the bottom with buttons that simulate
backend pushes (record -> save / error) so every state is reachable.
"""

import logging
import os
import sys
import time

try:
    from ui.design_tokens import COLORS, LOGO_SVG, MOTION, RADII, SHADOWS, SPACING, TYPE
except ImportError:
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from ui.design_tokens import COLORS, LOGO_SVG, MOTION, RADII, SHADOWS, SPACING, TYPE

from ui import icons, theme
from ui.animations import PulseDot, TypingLabel, WaveformBars

from PySide6.QtCore import QObject, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QColor, QIcon, QPainter, QPainterPath, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QGraphicsDropShadowEffect,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPushButton,
    QStackedWidget,
    QSystemTrayIcon,
    QVBoxLayout,
    QWidget,
)

logger = logging.getLogger("wink")

ASSETS_DIR = os.path.dirname(os.path.abspath(__file__))
SHADOW_MARGIN = SHADOWS.floating.blur_radius + SHADOWS.floating.y_offset

STATUS_TEXT = {
    "idle": "Ready when you are",
    "recording": "Recording video...",
    "processing": "Processing...",
}
SUBTITLE_TEXT = {
    "idle": "Listening for shortcuts",
    "recording": "",  # the release hint lives on the recording page itself
    "processing": "Almost there",
}
# Demo/placeholder state colors -- same caveat as shell_skeleton.py:
# promoted into design_tokens once the palette pass approves them.
STATE_COLOR = {
    "idle": COLORS.status_ready,
    "recording": "#e5484d",
    "processing": "#4d8dff",
}
SUCCESS_COLOR = "#46c17e"
ERROR_COLOR = "#e5c04d"  # yellow per the state-machine spec; red #641111 still in tokens
ERROR_DISPLAY_MS = 7000  # matches window.py's ERROR_DISPLAY_SECONDS
SAVED_PAGE_MS = 3000
CAPTURE_NOUN = {"video": "Video", "audio": "Audio", "screenshot": "Screenshot",
                "everything": "Capture"}


def _hotkey_text(hk: dict) -> str:
    """config.py hotkey dict -> 'Ctrl+Shift+X'."""
    parts = [m.capitalize() for m in ("ctrl", "shift", "alt") if hk.get(m)]
    parts.append(str(hk.get("key", "?")).upper())
    return "+".join(parts)


def _svg_pixmap(svg_path: str, size: int) -> QPixmap:
    dpr = QApplication.primaryScreen().devicePixelRatio()
    pm = QPixmap(int(size * dpr), int(size * dpr))
    pm.fill(Qt.transparent)
    renderer = QSvgRenderer(svg_path)
    p = QPainter(pm)
    if renderer.isValid():
        renderer.render(p, QRectF(0, 0, pm.width(), pm.height()))
    p.end()
    pm.setDevicePixelRatio(dpr)
    return pm


def _rounded(pm: QPixmap, radius: int) -> QPixmap:
    """Clip a pixmap to rounded corners (thumbnails)."""
    out = QPixmap(pm.size())
    out.setDevicePixelRatio(pm.devicePixelRatio())
    out.fill(Qt.transparent)
    p = QPainter(out)
    p.setRenderHint(QPainter.Antialiasing)
    path = QPainterPath()
    r = QRectF(0, 0, pm.width() / pm.devicePixelRatio(), pm.height() / pm.devicePixelRatio())
    path.addRoundedRect(r, radius, radius)
    p.setClipPath(path)
    p.drawPixmap(0, 0, pm)
    p.end()
    return out


def _rel_time(ts: float) -> str:
    d = max(0, int(time.time() - ts))
    if d < 5:
        return "Just now"
    if d < 60:
        return f"{d}s ago"
    if d < 3600:
        return f"{d // 60}m ago"
    return f"{d // 3600}h ago"


class _Bridge(QObject):
    """Thread-safe entry points -> GUI-thread signals."""
    state = Signal(str)
    error = Signal(str)
    capture_state = Signal(str, str)
    pending_changed = Signal()
    show_requested = Signal()
    quit_requested = Signal()
    last_card = Signal(object)


class MainWindow(QWidget):
    def __init__(self, version: str = "", cfg: dict | None = None, demo: bool = False):
        super().__init__()
        self.cfg = cfg or {}
        self.version = version
        self.last_note_id = None
        self.on_settings_saved = None      # set by wink.py, same as window.py
        self._state = "idle"
        self._last_capture_type = "video"
        self._saved_word = ""
        self._activity: list[tuple[str, float]] = []
        self._rec_started = 0.0

        self._font = theme.load_fonts()

        self._bridge = _Bridge()
        self._bridge.state.connect(self._on_state)
        self._bridge.error.connect(self._on_error)
        self._bridge.capture_state.connect(self._on_capture_state)
        self._bridge.pending_changed.connect(self._on_pending_changed)
        self._bridge.show_requested.connect(self._show_now)
        self._bridge.quit_requested.connect(QApplication.instance().quit)
        self._bridge.last_card.connect(self.set_last_card)

        self._saved_timer = QTimer(self, singleShot=True, timeout=self._leave_saved_page)
        self._error_timer = QTimer(self, singleShot=True, timeout=self._clear_error)
        self._rec_timer = QTimer(self, interval=100, timeout=self._tick_recording)
        self._age_timer = QTimer(self, interval=10000, timeout=self._refresh_times)
        self._age_timer.start()

        self._build_window()
        self._enter_idle(initial=True)

        if demo:
            self._build_demo_driver()

    # ------------------------------------------------------------------ UI --

    def _build_window(self):
        self.setWindowFlags(Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setWindowTitle("Wink")
        self.resize(400, 560)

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
        body.addWidget(self._build_status_header())
        body.addWidget(self._divider())

        # Middle zone: Ready shows target+activity; Recording shows the
        # timer page; Saved shows the confirmation card (activity stays
        # visible below it, like the mockup).
        self._stack = QStackedWidget()
        self._stack.addWidget(self._build_ready_page())     # 0
        self._stack.addWidget(self._build_recording_page())  # 1
        self._stack.addWidget(self._build_saved_page())      # 2
        body.addWidget(self._stack, stretch=1)

        body.addWidget(self._build_footer())
        self._build_tray()
        self.setStyleSheet(self._qss())

    def _divider(self) -> QFrame:
        line = QFrame(objectName="divider")
        line.setFixedHeight(1)
        return line

    def _build_title_bar(self) -> QWidget:
        bar = QFrame(objectName="titlebar")
        bar.setFixedHeight(40)
        lay = QHBoxLayout(bar)
        lay.setContentsMargins(SPACING.space_4, 0, SPACING.space_2, 0)
        lay.setSpacing(SPACING.space_2)
        logo = QLabel()
        logo.setPixmap(_svg_pixmap(os.path.join(ASSETS_DIR, "assets", "logo_mark.svg"), 16))
        lay.addWidget(logo)
        lay.addWidget(QLabel("Wink", objectName="titleText"))
        lay.addStretch(1)
        b_min = QPushButton("–", objectName="winBtn")
        b_min.clicked.connect(self.showMinimized)
        b_close = QPushButton("✕", objectName="winBtnClose")
        b_close.clicked.connect(self._hide_to_tray)
        for b in (b_min, b_close):
            b.setFixedSize(32, 28)
            lay.addWidget(b)
        bar.mousePressEvent = lambda e: (
            self.windowHandle().startSystemMove() if e.button() == Qt.LeftButton else None
        )
        return bar

    def _build_status_header(self) -> QWidget:
        box = QFrame(objectName="statusHeader")
        lay = QHBoxLayout(box)
        lay.setContentsMargins(SPACING.space_5, SPACING.space_4, SPACING.space_5, SPACING.space_4)
        lay.setSpacing(SPACING.space_3)
        self._dot = PulseDot(color=COLORS.status_ready, dot_radius=8, max_scale=2.4,
                             ring_opacity=0.28, soft_edges=True,
                             period_ms=MOTION.duration_slow * 5, pulsing=False)
        lay.addWidget(self._dot)
        col = QVBoxLayout()
        col.setSpacing(2)
        self._status_label = TypingLabel(STATUS_TEXT["idle"])
        self._status_label.setObjectName("statusTitle")
        self._subtitle = QLabel(SUBTITLE_TEXT["idle"], objectName="statusSubtitle")
        col.addWidget(self._status_label)
        col.addWidget(self._subtitle)
        lay.addLayout(col)
        lay.addStretch(1)
        return box

    # -- Ready page -----------------------------------------------------------

    def _build_ready_page(self) -> QWidget:
        page = QFrame(objectName="page")
        lay = QVBoxLayout(page)
        lay.setContentsMargins(SPACING.space_5, SPACING.space_4, SPACING.space_5, SPACING.space_4)
        lay.setSpacing(SPACING.space_3)

        # Section header: Current Target
        head = QHBoxLayout()
        head.setSpacing(SPACING.space_2)
        t_ic = QLabel()
        t_ic.setPixmap(icons.pixmap("target", 15, COLORS.text_secondary))
        head.addWidget(t_ic)
        head.addWidget(QLabel("Current Target", objectName="sectionTitle"))
        head.addStretch(1)
        b_open = QPushButton(objectName="iconBtn")
        b_open.setIcon(icons.icon("external_link", 15, COLORS.text_secondary))
        b_open.setToolTip("Open in Anki")
        b_open.clicked.connect(self._open_last_card_in_anki)
        b_ref = QPushButton(objectName="iconBtn")
        b_ref.setIcon(icons.icon("refresh", 15, COLORS.text_secondary))
        b_ref.setToolTip("Refresh")
        b_ref.clicked.connect(lambda: self.refresh_last_card(self.cfg))
        for b in (b_open, b_ref):
            b.setFixedSize(26, 26)
            b.setCursor(Qt.PointingHandCursor)
            head.addWidget(b)
        lay.addLayout(head)

        # Target card
        card = QFrame(objectName="card")
        c = QHBoxLayout(card)
        c.setContentsMargins(SPACING.space_3, SPACING.space_3, SPACING.space_3, SPACING.space_3)
        c.setSpacing(SPACING.space_3)
        self._thumb = QLabel(objectName="thumb")
        self._thumb.setFixedSize(96, 54)
        self._thumb.setAlignment(Qt.AlignCenter)
        c.addWidget(self._thumb)
        info = QVBoxLayout()
        info.setSpacing(2)
        self._word = QLabel("--", objectName="cardTitle")
        self._deck = QLabel("--", objectName="cardMeta")
        self._modified = QLabel("--", objectName="cardMetaDim")
        info.addWidget(self._word)
        info.addWidget(self._deck)
        info.addWidget(self._modified)
        info.addStretch(1)
        c.addLayout(info, stretch=1)
        lay.addWidget(card)
        self._set_poster_placeholder()

        # Recent activity
        act_head = QHBoxLayout()
        act_head.setSpacing(SPACING.space_2)
        a_ic = QLabel()
        a_ic.setPixmap(icons.pixmap("clock", 15, COLORS.text_secondary))
        act_head.addWidget(a_ic)
        act_head.addWidget(QLabel("Recent Activity", objectName="sectionTitle"))
        act_head.addStretch(1)
        lay.addLayout(act_head)
        self._activity_box = QVBoxLayout()
        self._activity_box.setSpacing(SPACING.space_2)
        lay.addLayout(self._activity_box)
        lay.addStretch(1)
        return page

    # -- Recording page ---------------------------------------------------------

    def _build_recording_page(self) -> QWidget:
        page = QFrame(objectName="page")
        lay = QVBoxLayout(page)
        lay.setContentsMargins(SPACING.space_5, SPACING.space_5, SPACING.space_5, SPACING.space_5)
        lay.setSpacing(SPACING.space_4)
        self._timer_label = QLabel("00:00.0", objectName="timerLabel")
        lay.addWidget(self._timer_label)
        self._wave = WaveformBars()
        lay.addWidget(self._wave)
        self._release_hint = QLabel("", objectName="releaseHint")
        lay.addWidget(self._release_hint)
        lay.addStretch(1)
        return page

    # -- Saved page ---------------------------------------------------------------

    def _build_saved_page(self) -> QWidget:
        page = QFrame(objectName="page")
        lay = QVBoxLayout(page)
        lay.setContentsMargins(SPACING.space_5, SPACING.space_4, SPACING.space_5, SPACING.space_4)
        lay.setSpacing(SPACING.space_3)
        card = QFrame(objectName="card")
        c = QVBoxLayout(card)
        c.setContentsMargins(SPACING.space_4, SPACING.space_5, SPACING.space_4, SPACING.space_5)
        c.setSpacing(SPACING.space_2)
        self._saved_icon = QLabel()
        self._saved_icon.setPixmap(icons.pixmap("check_circle", 56, SUCCESS_COLOR))
        self._saved_icon.setAlignment(Qt.AlignCenter)
        self._saved_title = QLabel("Saved!", objectName="savedTitle")
        self._saved_title.setAlignment(Qt.AlignCenter)
        self._saved_sub = QLabel("", objectName="savedSub")
        self._saved_sub.setAlignment(Qt.AlignCenter)
        c.addWidget(self._saved_icon)
        c.addWidget(self._saved_title)
        c.addWidget(self._saved_sub)
        lay.addWidget(card)
        lay.addStretch(1)
        return page

    # -- Footer --------------------------------------------------------------------

    def _build_footer(self) -> QWidget:
        bar = QFrame(objectName="footer")
        lay = QHBoxLayout(bar)
        lay.setContentsMargins(SPACING.space_2, 0, SPACING.space_2, 0)
        lay.setSpacing(0)
        for label, icon_name, handler in (
            ("Settings", "settings", self._open_settings),
            ("Refresh", "refresh", lambda: self.refresh_last_card(self.cfg)),
            ("Help", "help", self._open_help),
        ):
            b = QPushButton(f"  {label}", objectName="footerBtn")
            b.setIcon(icons.icon(icon_name, 15, COLORS.text_secondary))
            b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(handler)
            lay.addWidget(b, stretch=1)
        bar.setFixedHeight(46)
        return bar

    def _build_tray(self):
        icon_pm = _svg_pixmap(os.path.join(ASSETS_DIR, LOGO_SVG), 64)
        self._tray = QSystemTrayIcon(QIcon(icon_pm), self)
        menu = QMenu()
        act_show = QAction("Show Wink", menu)
        act_show.triggered.connect(self._show_now)
        act_quit = QAction("Quit", menu)
        act_quit.triggered.connect(QApplication.instance().quit)
        menu.addAction(act_show)
        menu.addSeparator()
        menu.addAction(act_quit)
        self._tray.setContextMenu(menu)
        self._tray.setToolTip(f"Wink {self.version}".strip())
        self._tray.activated.connect(
            lambda reason: self._show_now() if reason == QSystemTrayIcon.Trigger else None
        )
        self._tray.show()

    # ------------------------------------------------------- state handling --

    def _on_state(self, state: str):
        prev, self._state = self._state, state
        if state == "recording":
            self._saved_timer.stop()
            self._dot.start()
            self._dot.transition_color(STATE_COLOR["recording"])
            noun = CAPTURE_NOUN.get(self._last_capture_type, "Video")
            self._status_label.set_text_animated(f"Recording {noun.lower()}...")
            self._subtitle.setText("")
            hk = self.cfg.get(f"hotkey_{self._last_capture_type}") if hasattr(self.cfg, "get") else None
            self._release_hint.setText(
                f"Release {_hotkey_text(hk)} to save" if hk else "Release the shortcut to save"
            )
            self._rec_started = time.monotonic()
            self._timer_label.setText("00:00.0")
            self._rec_timer.start()
            self._wave.reset()
            self._wave.start()
            self._stack.setCurrentIndex(1)
        elif state == "processing":
            self._dot.start()
            self._dot.transition_color(STATE_COLOR["processing"])
            self._status_label.set_text_animated("Processing...")
            self._subtitle.setText("Almost there")
            self._rec_timer.stop()
            self._wave.stop()
        elif state == "idle":
            if prev == "processing":
                self._enter_saved()
            else:
                self._enter_idle()

    def _enter_idle(self, initial: bool = False):
        self._dot.stop()
        self._dot.transition_color(COLORS.status_ready)
        if initial:
            self._status_label.set_text_instant(STATUS_TEXT["idle"])
        else:
            self._status_label.set_text_animated(STATUS_TEXT["idle"])
        self._subtitle.setText(SUBTITLE_TEXT["idle"])
        self._rec_timer.stop()
        self._wave.reset()
        self._stack.setCurrentIndex(0)

    def _enter_saved(self):
        noun = CAPTURE_NOUN.get(self._last_capture_type, "Capture")
        self._dot.stop()
        self._dot.transition_color(SUCCESS_COLOR)
        self._status_label.set_text_animated("Winked successfully")
        self._subtitle.setText("")
        self._saved_title.setText(f"{noun} saved!")
        word = self._saved_word or "your card"
        self._saved_sub.setText(f'Added to “{word}”')
        self._add_activity(f'{noun} added to “{word}”')
        self._stack.setCurrentIndex(2)
        self._saved_timer.start(SAVED_PAGE_MS)

    def _leave_saved_page(self):
        if self._state == "idle":
            self._enter_idle()

    def _tick_recording(self):
        el = time.monotonic() - self._rec_started
        self._timer_label.setText(f"{int(el // 60):02d}:{int(el % 60):02d}.{int(el * 10) % 10}")

    def _on_error(self, message: str):
        logger.info("UI error banner: %s", message)
        self._dot.stop()
        self._dot.transition_color(ERROR_COLOR)
        self._status_label.set_text_animated("Error")
        self._subtitle.setText((message or "")[:80])
        self._error_timer.start(ERROR_DISPLAY_MS)

    def _clear_error(self):
        if self._state == "idle":
            self._enter_idle()

    def _on_capture_state(self, capture_type: str, state: str):
        # Drives the Capture HUD in Phase 3; here we only remember the
        # type so Recording/Saved copy can name it.
        if capture_type in CAPTURE_NOUN:
            self._last_capture_type = capture_type

    def _on_pending_changed(self):
        # Placement of the pending-queue entry point is a deliberate
        # open Phase 1 decision -- for now, just log.
        try:
            import pending_attachments
            logger.info("Pending queue changed: %s item(s).", pending_attachments.count_pending())
        except Exception:
            pass

    # ------------------------------------------------- last card / activity --

    def set_last_card(self, info):
        if info is None:
            self.last_note_id = None
            self._saved_word = ""
            self._word.setText("No note found")
            self._deck.setText("Is Anki running with AnkiConnect?")
            self._modified.setText("--")
            self._set_poster_placeholder()
            return
        self.last_note_id = info["note_id"]
        self._saved_word = info.get("word") or ""
        self._word.setText(info.get("word") or "(untitled)")
        self._deck.setText(info.get("deck", "--"))
        self._modified.setText(f"Updated {info.get('modified', '--')}")
        if info.get("poster_bytes"):
            pm = QPixmap()
            if pm.loadFromData(info["poster_bytes"]):
                pm = pm.scaled(self._thumb.width(), self._thumb.height(),
                               Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
                self._thumb.setPixmap(_rounded(pm, RADII.sm))
                return
        self._set_poster_placeholder()

    def _set_poster_placeholder(self):
        self._thumb.setPixmap(_svg_pixmap(os.path.join(ASSETS_DIR, LOGO_SVG), 40))

    def refresh_last_card(self, cfg, note_id=None):
        """Same contract as window.py: background AnkiConnect fetch,
        result lands via the bridge on the GUI thread."""
        import threading

        def worker():
            try:
                import anki_client
                info = anki_client.get_last_card_summary(cfg, note_id=note_id)
            except Exception as e:
                logger.warning("Could not refresh last-card info: %s", e)
                info = None
            self._bridge.last_card.emit(info)

        threading.Thread(target=worker, daemon=True).start()

    def _open_last_card_in_anki(self):
        if self.last_note_id is None:
            return
        import threading
        note_id = self.last_note_id

        def worker():
            try:
                import anki_client
                anki_client.open_note_in_anki(self.cfg, note_id)
            except Exception as e:
                logger.warning("Could not open note %s in Anki: %s", note_id, e)

        threading.Thread(target=worker, daemon=True).start()

    def _add_activity(self, text: str):
        self._activity.insert(0, (text, time.time()))
        del self._activity[4:]
        self._rebuild_activity()

    def _rebuild_activity(self):
        while self._activity_box.count():
            item = self._activity_box.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        for text, ts in self._activity:
            row = QFrame(objectName="activityRow")
            h = QHBoxLayout(row)
            h.setContentsMargins(SPACING.space_2, SPACING.space_1, SPACING.space_2, SPACING.space_1)
            h.setSpacing(SPACING.space_2)
            ic = QLabel()
            ic.setPixmap(icons.pixmap("check_circle", 14, SUCCESS_COLOR))
            h.addWidget(ic)
            h.addWidget(QLabel(text, objectName="activityText"), stretch=1)
            h.addWidget(QLabel(_rel_time(ts), objectName="activityTime"))
            self._activity_box.addWidget(row)

    def _refresh_times(self):
        self._rebuild_activity()
        mod = self._modified.text()
        # (Card 'Updated ...' text comes from Anki as absolute time; only
        # activity rows need re-rendering.)
        _ = mod

    # ---------------------------------------------------------- chrome misc --

    def _open_settings(self):
        logger.info("Settings: new PySide6 settings screen lands in Phase 2.")

    def _open_help(self):
        import webbrowser
        webbrowser.open("https://github.com/")  # TODO: point at Wink's README anchor

    def _show_now(self):
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def _hide_to_tray(self):
        self.hide()

    # ------------------------------------------- thread-safe API (any thread) --

    def push_state(self, state):
        self._bridge.state.emit(state)

    def push_error(self, message):
        self._bridge.error.emit(str(message))

    def push_capture_state(self, capture_type, state):
        self._bridge.capture_state.emit(str(capture_type), str(state))

    def push_pending_changed(self):
        self._bridge.pending_changed.emit()

    def request_show(self):
        self._bridge.show_requested.emit()

    def request_quit(self):
        self._bridge.quit_requested.emit()

    def mainloop(self):
        """Blocks until quit -- name kept from Tkinter so wink.py's
        `window.mainloop()` line works unchanged."""
        self.show()
        QApplication.instance().exec()

    # -------------------------------------------------------------------- QSS --

    def _qss(self) -> str:
        C, T, R, S, F = COLORS, TYPE, RADII, SPACING, self._font
        return f"""
            QFrame#shell {{
                background: {C.bg_app};
                border: 1px solid {C.border};
                border-radius: {R.lg}px;
            }}
            QFrame#titlebar {{
                background: {C.bg_titlebar}; border: none;
                border-top-left-radius: {R.lg}px; border-top-right-radius: {R.lg}px;
                border-bottom: 1px solid {C.border};
            }}
            QFrame#divider {{ background: {C.border}; border: none; }}
            QFrame#page, QFrame#statusHeader {{ background: transparent; border: none; }}
            QLabel {{ font-family: "{F}"; color: {C.text_primary}; }}
            QLabel#titleText {{
                font-size: {T.size_body}pt; font-weight: {T.weight_semibold};
                color: {C.text_secondary};
            }}
            QLabel#statusTitle {{ font-size: {T.size_title}pt; font-weight: {T.weight_semibold}; }}
            QLabel#statusSubtitle {{ font-size: {T.size_caption}pt; color: {C.text_tertiary}; }}
            QLabel#sectionTitle {{
                font-size: {T.size_caption}pt; font-weight: {T.weight_medium};
                color: {C.text_secondary};
            }}
            QLabel#timerLabel {{
                font-size: {T.size_display}pt; font-weight: {T.weight_bold};
            }}
            QLabel#releaseHint {{ font-size: {T.size_body}pt; color: {C.text_secondary}; }}
            QLabel#savedTitle {{ font-size: {T.size_title}pt; font-weight: {T.weight_semibold}; }}
            QLabel#savedSub {{ font-size: {T.size_body}pt; color: {C.text_secondary}; }}
            QFrame#card {{
                background: {C.bg_surface}; border: 1px solid {C.border};
                border-radius: {R.md}px;
            }}
            QLabel#thumb {{
                background: {C.bg_input}; border: 1px solid {C.border};
                border-radius: {R.sm}px;
            }}
            QLabel#cardTitle {{ font-size: {T.size_body}pt; font-weight: {T.weight_medium}; }}
            QLabel#cardMeta {{ font-size: {T.size_caption}pt; color: {C.text_secondary}; }}
            QLabel#cardMetaDim {{ font-size: {T.size_caption}pt; color: {C.text_tertiary}; }}
            QFrame#activityRow {{
                background: {C.bg_surface}; border: 1px solid {C.border};
                border-radius: {R.sm}px;
            }}
            QLabel#activityText {{ font-size: {T.size_caption}pt; }}
            QLabel#activityTime {{ font-size: {T.size_caption}pt; color: {C.text_tertiary}; }}
            QFrame#footer {{
                background: {C.bg_titlebar}; border: none;
                border-top: 1px solid {C.border};
                border-bottom-left-radius: {R.lg}px; border-bottom-right-radius: {R.lg}px;
            }}
            QPushButton#footerBtn {{
                background: transparent; border: none;
                color: {C.text_secondary};
                font-family: "{F}"; font-size: {T.size_caption}pt;
                font-weight: {T.weight_medium};
                padding: {S.space_2}px;
            }}
            QPushButton#footerBtn:hover {{ color: {C.text_primary}; }}
            QPushButton#iconBtn {{
                background: transparent; border: none; border-radius: {R.sm}px;
            }}
            QPushButton#iconBtn:hover {{ background: {C.bg_surface_raised}; }}
            QPushButton#winBtn, QPushButton#winBtnClose {{
                background: transparent; border: none; border-radius: {R.sm}px;
                color: {C.text_secondary};
                font-family: "{F}"; font-size: {T.size_body}pt;
            }}
            QPushButton#winBtn:hover {{ background: {C.bg_surface_raised}; }}
            QPushButton#winBtnClose:hover {{ background: {C.status_error}; color: {C.text_primary}; }}
            QPushButton#demoBtn {{
                background: {C.bg_input}; color: {C.text_secondary};
                border: 1px solid {C.border}; border-radius: {R.sm}px;
                font-family: "{F}"; font-size: {T.size_caption}pt;
                padding: {S.space_1}px {S.space_2}px;
            }}
            QPushButton#demoBtn:hover {{ color: {C.text_primary}; border-color: {C.border_strong}; }}
        """

    # ------------------------------------------------------------ demo driver --

    def _build_demo_driver(self):
        """Standalone-run helper: simulates backend pushes so every
        state is reachable without Anki or the Recorder."""
        bar = QFrame(objectName="footer")
        lay = QHBoxLayout(bar)
        lay.setContentsMargins(SPACING.space_2, SPACING.space_1, SPACING.space_2, SPACING.space_1)
        lay.setSpacing(SPACING.space_1)

        def sim_record():
            self.push_capture_state("video", "capturing")
            self.push_state("recording")

        def sim_save():
            self.push_state("processing")
            QTimer.singleShot(900, lambda: self.push_state("idle"))

        def sim_error():
            self.push_error("ffmpeg exited with code 1 -- see wink.log")

        for label, fn in (("▶ rec", sim_record), ("■ save", sim_save), ("✗ error", sim_error)):
            b = QPushButton(label, objectName="demoBtn")
            b.clicked.connect(fn)
            lay.addWidget(b)
        self._frame.layout().addWidget(bar)

        self.set_last_card({
            "note_id": 1234567890,
            "word": "食べる",
            "deck": "Alpha deck",
            "model": "Core 2k",
            "modified": "5 seconds ago",
            "poster_bytes": None,
        })
        self._add_activity('Screenshot added to “食べる”')
        self._add_activity('Audio added to “食べる”')


def main():
    logging.basicConfig(level=logging.INFO)
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    win = MainWindow(version="dev", cfg={}, demo=True)
    win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
