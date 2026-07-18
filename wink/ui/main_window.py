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

    idle       -> "Ready whenever you are  (;" header, card + activity
    recording  -> ONLY the header title changes: red dot + "Recording"
                  with an animated ellipsis; everything else stays put
    processing -> "Processing" with animated ellipsis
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
from ui.animations import PulseDot, TypingLabel
from ui.capture_hud import CaptureHud

from PySide6.QtCore import QEvent, QObject, QPropertyAnimation, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QColor, QIcon, QPainter, QPainterPath, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QGraphicsDropShadowEffect,
    QGraphicsOpacityEffect,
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
    "idle": "Ready whenever you are  (;",
    "recording": "Recording video...",
    "processing": "Processing...",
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
SAVED_PAGE_MS = 1500  # per beat: 'Winked successfully' beat, then ';)' beat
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
    def __init__(self, version: str = "", cfg: dict | None = None, demo: bool = False,
                 log_path: str | None = None):
        super().__init__()
        self.cfg = cfg or {}
        self.version = version
        self.log_path = log_path
        self.last_note_id = None
        self.on_settings_saved = None      # set by wink.py, same as window.py
        self._state = "idle"
        self._last_capture_type = "video"
        self._session_kinds: set[str] = set()  # capture kinds seen this recording
        self._saved_word = ""
        self._activity: list[dict] = []

        self._font = theme.load_fonts()

        self._bridge = _Bridge()
        self._bridge.state.connect(self._on_state)
        self._bridge.error.connect(self._on_error)
        self._bridge.capture_state.connect(self._on_capture_state)
        self._bridge.pending_changed.connect(self._on_pending_changed)
        self._bridge.show_requested.connect(self._show_now)
        self._bridge.quit_requested.connect(QApplication.instance().quit)
        self._bridge.last_card.connect(self.set_last_card)

        self._saved_timer = QTimer(self, singleShot=True, timeout=self._show_wink_face)
        self._wink_timer = QTimer(self, singleShot=True, timeout=self._leave_saved_page)
        self._error_timer = QTimer(self, singleShot=True, timeout=self._clear_error)
        self._age_timer = QTimer(self, interval=10000, timeout=self._refresh_times)
        self._age_timer.start()

        self._build_window()
        self._hud = CaptureHud(self._font)
        self._apply_window_prefs()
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
        # The title bar is OUTSIDE the root stack -- it never moves, which
        # is what makes the onboarding -> main hand-off read as the same
        # window. Everything below it swaps via the root stack.
        self._titlebar = self._build_title_bar()
        body.addWidget(self._titlebar)

        self._root = QStackedWidget()
        self._root.addWidget(self._build_main_page())   # index 0: the app
        body.addWidget(self._root, stretch=1)

        self._onboarding = None  # set when show_onboarding() is called
        self._build_tray()
        self.setStyleSheet(self._qss())

    def _build_main_page(self) -> QWidget:
        """The normal app content (status header + Ready/Saved stack +
        footer). One page of the root stack, so onboarding can be another
        page hosted in the exact same window shell."""
        page = QFrame(objectName="mainPage")
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addWidget(self._build_status_header())
        lay.addWidget(self._divider())
        # Middle zone: Ready shows card+activity (and stays put while
        # recording -- only the header strip changes); Saved swaps in
        # the confirmation card.
        self._stack = QStackedWidget()
        self._stack.addWidget(self._build_ready_page())  # 0
        self._stack.addWidget(self._build_saved_page())  # 1
        lay.addWidget(self._stack, stretch=1)
        lay.addWidget(self._build_footer())
        return page

    # -- onboarding ---------------------------------------------------------

    def start_onboarding(self, on_finished=None):
        """Build the onboarding flow into the shared shell and show it.
        on_finished(cfg) is called after the seamless hand-off completes
        (wink.py persists the config + onboarding_complete there)."""
        from ui.onboarding.flow import OnboardingFlow
        from ui.onboarding.steps import (
            AnkiStep, DoneStep, FieldsStep, MonitorStep, NoteTypeStep,
            ShortcutsStep, WelcomeStep,
        )
        self._onboarding_done_cb = on_finished
        steps = [
            WelcomeStep(cfg=self.cfg, font=self._font),
            AnkiStep(cfg=self.cfg, font=self._font),
            MonitorStep(cfg=self.cfg, font=self._font),
            NoteTypeStep(cfg=self.cfg, font=self._font),
            FieldsStep(cfg=self.cfg, font=self._font),
            ShortcutsStep(cfg=self.cfg, font=self._font),
            DoneStep(cfg=self.cfg, font=self._font),
        ]
        flow = OnboardingFlow(steps, on_complete=self._on_onboarding_complete,
                              cfg=self.cfg, font=self._font)
        self.show_onboarding(flow)

    def set_titlebar_visible(self, visible: bool):
        if hasattr(self, "_titlebar"):
            self._titlebar.setVisible(visible)

    def show_frame_overlay(self, widget: QWidget):
        """Cover the ENTIRE shell frame (title bar included) with `widget`
        -- the onboarding intro uses this so the whole card is a solid
        takeover, with no layout reflow (an overlay, not hiding chrome)."""
        widget.setParent(self._frame)
        widget.setGeometry(self._frame.rect())
        widget.raise_()
        widget.show()
        self._frame_overlay = widget

    def hide_frame_overlay(self):
        ov = getattr(self, "_frame_overlay", None)
        if ov is not None:
            ov.hide()
            ov.setParent(None)
            self._frame_overlay = None

    def resizeEvent(self, event):
        super().resizeEvent(event)
        ov = getattr(self, "_frame_overlay", None)
        if ov is not None and hasattr(self, "_frame"):
            ov.setGeometry(self._frame.rect())

    def _on_onboarding_complete(self):
        self.cfg["onboarding_complete"] = True
        self.finish_onboarding()
        self.refresh_last_card(self.cfg)
        if getattr(self, "_onboarding_done_cb", None):
            self._onboarding_done_cb(self.cfg)

    # -- root-stack navigation: onboarding <-> main -------------------------

    def show_onboarding(self, widget: QWidget):
        """Put an onboarding flow widget into the shared shell and switch
        to it (used on first run, before the main app is shown)."""
        self._onboarding = widget
        self._root.addWidget(widget)          # index 1
        self._root.setCurrentWidget(widget)

    def finish_onboarding(self):
        """Seamless hand-off: crossfade from the onboarding flow to the
        main app, then drop the onboarding page. The title bar (and the
        window frame) never move."""
        self._crossfade_to(self._root.widget(0))
        if self._onboarding is not None:
            ob = self._onboarding
            self._onboarding = None
            QTimer.singleShot(MOTION.duration_base * 2 + 60,
                              lambda: (self._root.removeWidget(ob), ob.deleteLater()))

    def _crossfade_to(self, target: QWidget):
        """Fade the root stack out, switch to `target`, fade back in --
        both pages share the same background so it reads as a dissolve."""
        eff = QGraphicsOpacityEffect(self._root)
        self._root.setGraphicsEffect(eff)
        fade_out = QPropertyAnimation(eff, b"opacity", self)
        fade_out.setDuration(MOTION.duration_base)
        fade_out.setStartValue(1.0)
        fade_out.setEndValue(0.0)

        def _switch():
            self._root.setCurrentWidget(target)
            fade_in = QPropertyAnimation(eff, b"opacity", self)
            fade_in.setDuration(MOTION.duration_base)
            fade_in.setStartValue(0.0)
            fade_in.setEndValue(1.0)
            fade_in.finished.connect(lambda: self._root.setGraphicsEffect(None))
            fade_in.start()
            self._fade_in = fade_in  # keep a ref

        fade_out.finished.connect(_switch)
        fade_out.start()
        self._fade_out = fade_out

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
                             ring_opacity=0.55, soft_edges=True,
                             period_ms=MOTION.duration_slow * 5, pulsing=True)
        lay.addWidget(self._dot)
        col = QVBoxLayout()
        col.setSpacing(2)
        self._status_label = TypingLabel(STATUS_TEXT["idle"])
        self._status_label.setObjectName("statusTitle")
        col.addWidget(self._status_label)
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
        head.addWidget(QLabel("Last Edited Card", objectName="sectionTitle"))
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
        ver = QLabel(f"v{self.version}" if self.version else "",
                     objectName="versionLabel")
        lay.addWidget(ver)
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
        if self.log_path:
            act_log = QAction("Open log", menu)
            act_log.triggered.connect(self._open_log)
            menu.addAction(act_log)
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
            self._wink_timer.stop()
            self._session_kinds.clear()
            self._dot.transition_color(STATE_COLOR["recording"])
            self._status_label.set_text_animated("Recording", ellipsis=True)
            self._hud.show_recording()
            self._stack.setCurrentIndex(0)
        elif state == "processing":
            self._dot.transition_color(STATE_COLOR["processing"])
            self._status_label.set_text_animated("Processing", ellipsis=True)
            self._hud.show_processing()
        elif state == "idle":
            if prev == "processing":
                self._enter_saved()
            else:
                self._enter_idle()

    def _enter_idle(self, initial: bool = False):
        self._dot.transition_color(COLORS.status_ready)
        if initial:
            self._status_label.set_text_instant(STATUS_TEXT["idle"])
        else:
            self._status_label.set_text_animated(STATUS_TEXT["idle"])
        self._status_label.setToolTip("")
        self._hud.dismiss()
        self._stack.setCurrentIndex(0)

    def _enter_saved(self):
        noun = CAPTURE_NOUN.get(self._last_capture_type, "Capture")
        self._dot.transition_color(SUCCESS_COLOR)
        self._status_label.set_text_animated("Winked successfully")
        self._saved_title.setText(f"{noun} saved!")
        word = self._saved_word or "your card"
        self._saved_sub.setText(f'Added to “{word}”')
        self._hud.show_saved(word)
        note_id = self.last_note_id
        kinds = set(self._session_kinds) or {self._last_capture_type}
        if "video" in kinds:
            # A video capture writes ALL the fields by design -- the
            # clip, the extracted audio, and the poster/picture stills
            # (see the anki-field-write stage in the log) -- so every
            # icon goes green, not just the kind of the last
            # capture_state event (which is audio, the extraction step,
            # and was exactly the only-the-speaker-turned-green bug).
            kinds = {"video", "audio", "screenshot"}
        self._record_kinds(word, kinds, ok=True, note_id=note_id)
        self._stack.setCurrentIndex(1)
        self._saved_timer.start(SAVED_PAGE_MS)  # then ;) then back to Ready

    def _show_wink_face(self):
        # Second beat of the success sequence: erase, wink, hold, then
        # the ready text types back in.
        if self._state == "idle":
            self._status_label.set_text_animated(";)")
            self._wink_timer.start(SAVED_PAGE_MS)

    def _leave_saved_page(self):
        if self._state == "idle":
            self._enter_idle()

    def _on_error(self, message: str):
        logger.info("UI error banner: %s", message)
        self._dot.transition_color(ERROR_COLOR)
        self._status_label.set_text_animated("Error")
        self._status_label.setToolTip(message or "")
        self._hud.dismiss()
        self._error_timer.start(ERROR_DISPLAY_MS)

    def _clear_error(self):
        if self._state == "idle":
            self._enter_idle()

    def _on_capture_state(self, capture_type: str, state: str):
        # Drives the Capture HUD in Phase 3; here we only remember the
        # type so Recording/Saved copy can name it.
        if capture_type in CAPTURE_NOUN:
            self._last_capture_type = capture_type
            if capture_type == "everything":
                self._session_kinds.update(("video", "audio", "screenshot"))
            else:
                self._session_kinds.add(capture_type)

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
        self._open_note_in_anki(self.last_note_id)

    def _open_note_in_anki(self, note_id):
        if note_id is None:
            return
        import threading

        def worker():
            try:
                import anki_client
                anki_client.open_note_in_anki(self.cfg, note_id)
            except Exception as e:
                logger.warning("Could not open note %s in Anki: %s", note_id, e)

        threading.Thread(target=worker, daemon=True).start()

    # One row per card: check + word + one icon per capture kind
    # (screenshot/audio/video, mockup order). Icon color = item status:
    # green ok, yellow failed-but-retryable, gray not-captured-by-design.
    # Left-click opens the card in Anki; a row with any failed item also
    # supports right-click to retry the insert.
    ACTIVITY_KINDS = ("screenshot", "audio", "video")
    ACTIVITY_ICON = {"screenshot": "camera", "audio": "speaker", "video": "play"}

    def _record_capture(self, word: str, ctype: str, ok: bool = True, note_id=None):
        kinds = list(self.ACTIVITY_KINDS) if ctype == "everything" else [ctype]
        self._record_kinds(word, kinds, ok, note_id)

    def _record_kinds(self, word: str, kinds, ok: bool = True, note_id=None):
        word = word or "your card"
        group = next((g for g in self._activity if g["word"] == word), None)
        if group is None:
            group = {"word": word, "ts": time.time(), "note_id": note_id,
                     "items": {k: "absent" for k in self.ACTIVITY_KINDS}}
        else:
            self._activity.remove(group)
        if note_id is not None:
            group["note_id"] = note_id
        for k in kinds:
            if k in group["items"]:
                group["items"][k] = "ok" if ok else "failed"
        group["ts"] = time.time()
        self._activity.insert(0, group)
        del self._activity[4:]
        self._rebuild_activity()

    def _rebuild_activity(self):
        while self._activity_box.count():
            item = self._activity_box.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        for group in self._activity:
            self._activity_box.addWidget(self._make_activity_row(group))

    def _make_activity_row(self, group: dict) -> QFrame:
        item_color = {"ok": SUCCESS_COLOR, "failed": ERROR_COLOR,
                      "absent": COLORS.text_tertiary}
        row = QFrame(objectName="activityRow")
        row.setMinimumHeight(34)  # ~20% taller than the natural height
        h = QHBoxLayout(row)
        h.setContentsMargins(SPACING.space_2, SPACING.space_2, SPACING.space_2, SPACING.space_2)
        h.setSpacing(SPACING.space_2)
        any_failed = "failed" in group["items"].values()
        head = QLabel()
        head.setPixmap(icons.pixmap("check_circle", 17,
                                    ERROR_COLOR if any_failed else SUCCESS_COLOR))
        h.addWidget(head)
        h.addWidget(QLabel(group["word"], objectName="activityText"))
        h.addSpacing(SPACING.space_1)
        for kind in self.ACTIVITY_KINDS:
            status = group["items"][kind]
            k_ic = QLabel()
            k_ic.setPixmap(icons.pixmap(self.ACTIVITY_ICON[kind], 16, item_color[status]))
            k_ic.setToolTip(f"{kind}: {status}")
            h.addWidget(k_ic)
        h.addStretch(1)
        h.addWidget(QLabel(_rel_time(group["ts"]), objectName="activityTime"))
        row.setCursor(Qt.PointingHandCursor)
        row.setToolTip(
            "Click to open in Anki  ·  right-click to retry failed items"
            if any_failed else "Click to open in Anki"
        )
        row.mousePressEvent = lambda e, g=group: self._activity_row_clicked(e, g)
        return row

    def _activity_row_clicked(self, event, group: dict):
        if event.button() == Qt.RightButton and "failed" in group["items"].values():
            self._retry_group(group["word"])
        elif event.button() == Qt.LeftButton:
            self._open_note_in_anki(group.get("note_id"))

    def _retry_group(self, word: str):
        """Retry failed inserts for this card. Real wiring goes through
        pending_attachments' retry path once the wink.py integration
        lands; for now the demo flips failed -> ok so the interaction
        itself is testable."""
        logger.info("Retry requested for card %r.", word)
        group = next((g for g in self._activity if g["word"] == word), None)
        if group:
            for k, v in group["items"].items():
                if v == "failed":
                    group["items"][k] = "ok"
            self._rebuild_activity()

    def _refresh_times(self):
        self._rebuild_activity()
        mod = self._modified.text()
        # (Card 'Updated ...' text comes from Anki as absolute time; only
        # activity rows need re-rendering.)
        _ = mod

    # ---------------------------------------------------------- chrome misc --

    def _open_settings(self):
        from ui.settings_window import SettingsWindow
        # Deliberately top-level (no parent): parenting this to the main
        # window made Windows treat it as a DPI-unaware child dialog and
        # bitmap-stretch it -- oversized, fuzzy text. show_centered()
        # handles the stay-above-main guarantees instead.
        self._settings = SettingsWindow(self.cfg, on_saved=self._handle_settings_saved)
        self._settings.show_centered(self)

    def _handle_settings_saved(self, new_cfg: dict):
        self.cfg = new_cfg
        self._apply_window_prefs()
        if self.on_settings_saved is not None:
            self.on_settings_saved(new_cfg)

    def _apply_window_prefs(self):
        """Config-driven window behavior -- currently always_on_top."""
        on_top = bool(self.cfg.get("always_on_top", False))
        if bool(self.windowFlags() & Qt.WindowStaysOnTopHint) != on_top:
            visible = self.isVisible()
            self.setWindowFlag(Qt.WindowStaysOnTopHint, on_top)
            if visible:
                self.show()

    def _open_log(self):
        try:
            os.startfile(self.log_path)  # Windows
        except AttributeError:
            import webbrowser
            webbrowser.open(f"file://{self.log_path}")
        except Exception as e:
            logger.warning("Could not open the log file: %s", e)

    def _open_help(self):
        import webbrowser
        webbrowser.open("https://github.com/")  # TODO: point at Wink's README anchor

    def _show_now(self):
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def _hide_to_tray(self):
        if self.cfg.get("close_to_tray", True):
            self.hide()
        else:
            self.request_quit()

    def changeEvent(self, event):
        if (event.type() == QEvent.WindowStateChange and self.isMinimized()
                and self.cfg.get("minimize_to_tray", True)):
            QTimer.singleShot(0, self.hide)  # after the state change settles
        super().changeEvent(event)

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
            QLabel#sectionTitle {{
                font-size: {T.size_caption}pt; font-weight: {T.weight_medium};
                color: {C.text_secondary};
            }}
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
            QFrame#activityRow:hover {{ border-color: {C.border_strong}; }}
            QLabel#activityTime {{ font-size: {T.size_caption}pt; color: {C.text_tertiary}; }}
            QLabel#versionLabel {{
                font-size: {T.size_caption}pt; color: {C.text_tertiary};
                padding-right: {S.space_2}px;
            }}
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
            self._record_capture("食べる", "audio", ok=False)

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
        self._record_capture("食べる", "screenshot")
        self._record_capture("食べる", "audio")


def main():
    logging.basicConfig(level=logging.INFO)
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    win = MainWindow(version="0.0-dev", cfg={}, demo=True)
    win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
