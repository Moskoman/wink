"""
window.py

Wink's main window: live status, the "last card" panel (with thumbnail),
and the settings screen (OBS connection, Anki fields, all three hotkeys,
"Detect from OBS") -- no more hand-editing config.json for day-to-day
changes. Dark themed throughout, with a fully custom title bar (no native
OS window frame) to match.

Minimizing or closing the window hides it to the tray instead of exiting;
the tray icon (always present -- see tray.py) is how you bring it back or
actually quit.

Threading note: Tk is not thread-safe. Recorder state changes, "last
card" lookups, and tray menu actions happen on background threads, so
they can't touch widgets directly -- they go through push_state() /
refresh_last_card() / request_show() / request_quit(), which just drop a
message on a queue.Queue that the Tk main loop polls.
"""

import io
import json
import logging
import os
import pathlib
import queue
import sys
import threading
import tkinter as tk
from tkinter import ttk

import anki_client
import obs_bundle
from capture_overlay import CaptureOverlay

logger = logging.getLogger("wink")

# -- dark theme palette ------------------------------------------------------

BG = "#1e1e1e"          # window background
BG_TITLEBAR = "#161616"  # custom title bar -- a touch darker than the body
BG_PANEL = "#252525"    # slightly-raised panel/section background
BG_INPUT = "#2d2d2d"    # entry/input field background
FG = "#e0e0e0"          # primary text
FG_MUTED = "#9a9a9a"    # secondary/help text
BORDER = "#3c3c3c"
ACCENT = "#009688"      # teal -- matches the "idle" tray/status color

STATUS_TEXT = {
    "disconnected": "Not connected to OBS",
    "idle": "Idle -- ready to record",
    "recording": "Recording...",
    "processing": "Processing clip...",
}

STATUS_COLOR = {
    "disconnected": "#969696",
    "idle": ACCENT,
    "recording": "#d32f2f",
    "processing": "#f5a623",
}

ERROR_COLOR = "#e57373"
ERROR_DISPLAY_SECONDS = 7000  # how long a capture-failed message stays on screen

POSTER_MAX_SIZE = (220, 130)


def apply_dark_theme(root):
    """Configures a ttk.Style so every ttk widget in the app (main window
    and the settings dialog) shares the same dark palette. 'clam' is used
    as the base theme because, unlike the Windows-native themes, it
    actually honors custom colors for things like Entry/Checkbutton."""
    root.configure(bg=BG)
    style = ttk.Style(root)
    style.theme_use("clam")

    style.configure(".", background=BG, foreground=FG, fieldbackground=BG_INPUT, bordercolor=BORDER)
    style.configure("TFrame", background=BG)
    style.configure("Panel.TFrame", background=BG_PANEL)
    style.configure("TLabel", background=BG, foreground=FG)
    style.configure("Muted.TLabel", background=BG, foreground=FG_MUTED)
    style.configure("Panel.TLabel", background=BG_PANEL, foreground=FG)
    style.configure("PanelMuted.TLabel", background=BG_PANEL, foreground=FG_MUTED)
    style.configure("SectionHeader.TLabel", background=BG, foreground=FG_MUTED, font=("Segoe UI", 9, "bold"))
    style.configure("Word.TLabel", background=BG_PANEL, foreground=FG, font=("Segoe UI", 11, "bold"))
    style.configure("TButton", background=BG_INPUT, foreground=FG, bordercolor=BORDER, focuscolor=BG)
    style.map("TButton", background=[("active", ACCENT)], foreground=[("active", "#ffffff")])
    style.configure("TEntry", fieldbackground=BG_INPUT, foreground=FG, bordercolor=BORDER, insertcolor=FG)
    style.configure("TCheckbutton", background=BG, foreground=FG)
    style.map("TCheckbutton", background=[("active", BG)])
    # Radiobutton needed its own entry -- without one it falls back to
    # 'clam's stock light-gray/white indicator and focus ring, which reads
    # as a jarring white highlight box against the rest of the dark theme
    # (seen on the OBS connection mode toggle). focuscolor=BG is the same
    # trick already used on TButton above to hide clam's dotted focus
    # rectangle by making it match the background instead of standing out.
    style.configure("TRadiobutton", background=BG, foreground=FG, focuscolor=BG)
    style.map(
        "TRadiobutton",
        background=[("active", BG)],
        foreground=[("active", FG)],
        indicatorcolor=[("selected", ACCENT), ("!selected", BG_INPUT)],
    )
    style.configure("TSeparator", background=BORDER)
    style.configure("TLabelframe", background=BG, foreground=FG, bordercolor=BORDER)
    style.configure("TLabelframe.Label", background=BG, foreground=FG)


TITLEBAR_ICON_SIZE = 18
_titlebar_icon_cache = "unset"  # sentinel distinct from None, so a failed load is only logged/retried once


def _load_titlebar_icon():
    """Cached small PhotoImage of Wink's logo for build_titlebar()'s icon
    slot. Built once and reused across every titlebar in the app (main
    window + Settings dialog) -- they're all Toplevels of the same Tk
    interpreter, so one PhotoImage is safe to share. Returns None (and
    the titlebar just skips the icon) if the logo asset isn't available."""
    global _titlebar_icon_cache
    if _titlebar_icon_cache != "unset":
        return _titlebar_icon_cache
    try:
        from PIL import Image, ImageTk
        from tray import build_app_icon_image
        try:
            resample = Image.Resampling.LANCZOS
        except AttributeError:  # Pillow < 9.1
            resample = Image.LANCZOS
        logo = build_app_icon_image().resize((TITLEBAR_ICON_SIZE, TITLEBAR_ICON_SIZE), resample)
        _titlebar_icon_cache = ImageTk.PhotoImage(logo)
    except Exception as e:
        logger.warning("Could not load titlebar icon: %s", e)
        _titlebar_icon_cache = None
    return _titlebar_icon_cache


def build_titlebar(win, title_text, on_close, on_minimize=None):
    """Draws a custom title bar strip (Wink's logo + text + buttons) at
    the top of `win` (a Tk root or Toplevel that's already had
    overrideredirect(True) applied) and wires dragging. Returns the bar
    frame in case the caller wants it, but callers should pack their own
    content into the window *after* calling this, since it packs itself
    to the top first."""
    bar = tk.Frame(win, bg=BG_TITLEBAR, height=32)
    bar.pack(fill="x", side="top")
    bar.pack_propagate(False)

    drag_widgets = [bar]

    icon_photo = _load_titlebar_icon()
    if icon_photo is not None:
        icon_lbl = tk.Label(bar, image=icon_photo, bg=BG_TITLEBAR)
        icon_lbl.image = icon_photo  # keep a reference -- Tk drops PhotoImages with no live ref
        icon_lbl.pack(side="left", padx=(10, 4))
        drag_widgets.append(icon_lbl)
        title_pad = (0, 0)
    else:
        title_pad = (10, 0)

    title_lbl = tk.Label(bar, text=title_text, bg=BG_TITLEBAR, fg=FG, font=("Segoe UI", 9))
    title_lbl.pack(side="left", padx=title_pad)
    drag_widgets.append(title_lbl)

    btn_frame = tk.Frame(bar, bg=BG_TITLEBAR)
    btn_frame.pack(side="right")

    def make_btn(symbol, command, hover_bg):
        lbl = tk.Label(btn_frame, text=symbol, bg=BG_TITLEBAR, fg=FG_MUTED, font=("Segoe UI", 10), width=4, cursor="hand2")
        lbl.pack(side="left")
        lbl.bind("<Button-1>", lambda _e: command())
        lbl.bind("<Enter>", lambda _e: lbl.config(bg=hover_bg, fg="#ffffff"))
        lbl.bind("<Leave>", lambda _e: lbl.config(bg=BG_TITLEBAR, fg=FG_MUTED))
        return lbl

    if on_minimize:
        make_btn("–", on_minimize, "#3c3c3c")  # en dash: minimize glyph
    make_btn("✕", on_close, "#c0392b")  # X, red on hover: close

    drag = {"x": 0, "y": 0}

    def start_drag(event):
        drag["x"] = event.x
        drag["y"] = event.y

    def do_drag(event):
        x = win.winfo_x() + (event.x - drag["x"])
        y = win.winfo_y() + (event.y - drag["y"])
        win.geometry(f"+{x}+{y}")

    for widget in drag_widgets:
        widget.bind("<ButtonPress-1>", start_drag)
        widget.bind("<B1-Motion>", do_drag)

    return bar


def _fix_taskbar_visibility(root):
    """overrideredirect windows don't show up in the taskbar or respond to
    Alt-Tab on Windows by default. This is the standard workaround: strip
    WS_EX_TOOLWINDOW and add WS_EX_APPWINDOW on the underlying HWND, then
    briefly withdraw/deiconify to force the taskbar to pick it up.

    Two things make this fragile in practice, both handled here:

    1. Timing -- the native HWND may not exist yet (or may not be fully
       realized) if this runs synchronously during __init__, before the
       window has ever been drawn. We force realization with
       update_idletasks() first and require winfo_exists()/winfo_id() to
       be sane before touching anything.
    2. GetParent(root.winfo_id()) can return 0 -- with overrideredirect(True),
       Tk sometimes skips creating the usual decorative wrapper HWND, so
       there's no "parent" to find. When that happens we fall back to
       operating on root.winfo_id() directly. Win32 calls on a null/invalid
       handle fail silently (return 0, no exception), so without this
       fallback the whole fix can silently no-op -- which is exactly what
       was happening before this fix.

    Best-effort -- worth having, not worth crashing the app over, but now
    logs at each step so a real failure shows up in wink.log instead of
    disappearing quietly."""
    if sys.platform != "win32":
        return
    try:
        import ctypes

        root.update_idletasks()

        GWL_EXSTYLE = -20
        WS_EX_APPWINDOW = 0x00040000
        WS_EX_TOOLWINDOW = 0x00000080

        user32 = ctypes.windll.user32
        raw_id = root.winfo_id()
        hwnd = user32.GetParent(raw_id)
        if not hwnd:
            logger.info("Taskbar fix: GetParent returned 0 -- using the window's own HWND instead.")
            hwnd = raw_id
        if not hwnd:
            logger.warning("Taskbar fix: no usable HWND yet (window not realized) -- skipping.")
            return

        ctypes.set_last_error(0)
        style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        new_style = (style & ~WS_EX_TOOLWINDOW) | WS_EX_APPWINDOW
        result = user32.SetWindowLongW(hwnd, GWL_EXSTYLE, new_style)
        err = ctypes.get_last_error()
        if result == 0 and err != 0:
            logger.warning("Taskbar fix: SetWindowLongW failed (hwnd=%s, error=%s).", hwnd, err)
            return

        logger.info("Taskbar fix applied (hwnd=%s, style 0x%x -> 0x%x).", hwnd, style, new_style)
        root.withdraw()
        root.after(50, root.deiconify)
    except Exception as e:
        logger.warning("Could not adjust taskbar visibility for the custom title bar: %s", e)


def _force_foreground(win):
    """Forces real OS-level foreground/focus onto `win` on Windows.

    Tk's focus_force() wasn't enough in practice: Windows has a hard
    restriction on which process is allowed to steal foreground focus
    (SetForegroundWindow can silently no-op for a caller that doesn't meet
    its conditions), and overrideredirect popups are especially prone to
    this since they skip the normal window-activation sequence entirely.
    The result was a dialog that *looked* focused (drawn on top, a click
    might even show a text cursor) but never actually received keystrokes
    -- the OS was still routing them to whatever window really had
    foreground status.

    Calling SetForegroundWindow/BringWindowToTop/SetActiveWindow directly
    goes around Tk's abstraction the same way _fix_taskbar_visibility()
    already does for the taskbar entry. Best-effort -- logs and continues
    on failure rather than blocking the dialog from opening at all."""
    if sys.platform != "win32":
        return
    try:
        import ctypes

        win.update_idletasks()
        user32 = ctypes.windll.user32
        raw_id = win.winfo_id()
        hwnd = user32.GetParent(raw_id) or raw_id
        user32.BringWindowToTop(hwnd)
        user32.SetForegroundWindow(hwnd)
        user32.SetActiveWindow(hwnd)
        logger.info("Forced foreground focus onto hwnd=%s.", hwnd)
    except Exception as e:
        logger.warning("Could not force foreground focus: %s", e)


def _detect_obs_settings():
    """Reads OBS's own WebSocket server config (port + password) straight
    from its plugin config file, if it exists. Returns (port, password,
    checked_path, error) -- port/password may be None even on success (a
    key simply wasn't in the file yet), checked_path is always the path we
    looked at (useful for the "not found" message), and error holds a
    short description if something went wrong reading/parsing the file.

    This is the standard obs-websocket v5 (bundled with OBS 28+) location,
    verified directly against obs-websocket's own source (src/Config.cpp:
    module config path + PARAM_PORT="server_port"/PARAM_PASSWORD=
    "server_password" keys). The one case this can't handle: **portable**
    OBS installs, which keep all of their config (including plugin_config)
    next to the OBS install folder instead of under %APPDATA% -- there's
    no reliable way to locate that from here without knowing where OBS was
    extracted, so portable-mode users need to type the port/password in
    manually (see OBS's own Tools > WebSocket Server Settings dialog)."""
    appdata = os.environ.get("APPDATA")
    if not appdata:
        return None, None, None, "%APPDATA% is not set in this process's environment"
    path = pathlib.Path(appdata) / "obs-studio" / "plugin_config" / "obs-websocket" / "config.json"
    if not path.exists():
        logger.info("Detect from OBS: no file at %s", path)
        return None, None, str(path), None
    try:
        data = json.loads(path.read_text())
        logger.info("Detect from OBS: read %s (keys: %s)", path, sorted(data.keys()))
        return data.get("server_port"), data.get("server_password"), str(path), None
    except Exception as e:
        logger.warning("Could not read OBS's WebSocket config at %s: %s", path, e)
        return None, None, str(path), str(e)


def _detect_existing_obs_installation():
    """Lighter-weight than _detect_obs_settings(): just "does OBS appear
    to be installed on this machine at all" (its top-level config folder
    exists), regardless of whether WebSocket has ever specifically been
    configured. _detect_obs_settings() answers a narrower question (has
    WebSocket been set up) that isn't quite the same thing -- someone
    could have OBS installed and have simply never opened its WebSocket
    settings dialog, which would make _detect_obs_settings() report
    "not found" even though a real install is sitting right there.

    Used purely as an informational hint next to the own-install/Bundle
    toggle in Settings -- not wired into an automatic default choice
    (that's the still-deferred first-run wizard); this just lets someone
    who already has OBS installed see that Wink noticed, rather than
    silently guessing on their behalf."""
    appdata = os.environ.get("APPDATA")
    if not appdata:
        return False
    return (pathlib.Path(appdata) / "obs-studio").exists()


class WinkWindow:
    def __init__(self, version, cfg):
        self.version = version
        self.cfg = cfg
        self.on_settings_saved = lambda new_cfg: None  # wired by wink.py after Recorder exists
        self._queue = queue.Queue()
        self._poster_photo = None  # keep a reference -- Tk drops PhotoImages with no live ref
        self.last_note_id = None  # set by set_last_card() -- backs the "open in Anki" shortcut
        self._last_state = "disconnected"  # what to restore the status line to once an error message clears

        self.root = tk.Tk()
        self.root.overrideredirect(True)
        self.root.geometry("440x430+200+200")
        apply_dark_theme(self.root)
        self.root.protocol("WM_DELETE_WINDOW", self._on_close_button)
        self.root.bind("<Unmap>", self._on_unmap)
        self._set_taskbar_icon()
        self._apply_always_on_top()

        build_titlebar(self.root, f"Wink v{version}", on_close=self._on_close_button, on_minimize=self._on_minimize_button)

        self.body = tk.Frame(self.root, bg=BG)
        self.body.pack(fill="both", expand=True)

        self._build_layout()

        # Lives for the app's whole lifetime, independent of whether the
        # main window itself is shown, minimized, or sent to the tray --
        # capturing something while Wink is hidden away and you're
        # watching something fullscreen is the main use case this is for.
        # Parented to self.root purely so it gets torn down automatically
        # when the app quits (root.destroy() destroys its children too).
        self.capture_overlay = CaptureOverlay(self.root)

        # Deferred rather than called inline here -- the native HWND needs
        # the window to actually be drawn/realized first (see
        # _fix_taskbar_visibility's docstring), which a same-tick call
        # can't guarantee even with update_idletasks().
        self.root.after(150, lambda: _fix_taskbar_visibility(self.root))

        self.root.after(100, self._poll_queue)

    def _set_taskbar_icon(self):
        """Sets the window's icon for the taskbar entry and Alt-Tab
        switcher. Unset previously -- Tk fell back to its own default
        icon there even though the tray icon and packaged .exe already
        used Wink's real logo. Uses iconphoto() (a PhotoImage) rather
        than iconbitmap() so this works identically in dev mode (running
        straight from wink/assets/logo.png) and from the frozen exe,
        without needing a prebuilt .ico on disk -- build.py's .ico is
        only for the exe's own file icon (see build_icon() there), a
        separate concern from what this window reports to Windows at
        runtime. Best-effort: a missing icon isn't worth failing over."""
        try:
            from PIL import ImageTk
            from tray import build_app_icon_image
            self._taskbar_icon_photo = ImageTk.PhotoImage(build_app_icon_image())  # keep a reference -- Tk drops PhotoImages with no live ref
            self.root.iconphoto(True, self._taskbar_icon_photo)
        except Exception as e:
            logger.warning("Could not set the taskbar/Alt-Tab icon: %s", e)

    def _apply_always_on_top(self):
        """Keeps the main window above other windows when enabled in
        Settings (default off). Tk's -topmost attribute works the same
        way on Windows/macOS/X11 -- no platform-specific code needed here,
        unlike the taskbar/foreground-focus fixes elsewhere in this file,
        which are Windows-only workarounds for overrideredirect's own
        side effects. Called once at startup and again after Settings is
        saved, since this can be toggled at runtime."""
        self.root.attributes("-topmost", bool(self.cfg.get("always_on_top", False)))

    def _build_layout(self):
        status_row = ttk.Frame(self.body)
        status_row.pack(anchor="w", fill="x", padx=16, pady=(14, 0))
        self.status_dot = tk.Canvas(status_row, width=12, height=12, highlightthickness=0, bg=BG)
        self.status_dot.pack(side="left")
        self._dot = self.status_dot.create_oval(2, 2, 10, 10, fill="#969696", outline="")
        self.status_var = tk.StringVar(value="Starting...")
        ttk.Label(status_row, textvariable=self.status_var).pack(side="left", padx=(8, 0))

        ttk.Label(
            self.body,
            text="Video/Audio: hold to record. Screenshot: press once.",
            style="Muted.TLabel", wraplength=400, justify="left",
        ).pack(anchor="w", padx=16, pady=(6, 0))

        ttk.Separator(self.body).pack(fill="x", padx=16, pady=14)

        self._build_last_card_panel()

        ttk.Separator(self.body).pack(fill="x", padx=16, pady=14)

        settings_row = ttk.Frame(self.body)
        settings_row.pack(anchor="w", fill="x", padx=16)
        ttk.Button(settings_row, text="Settings...", command=self._open_settings).pack(side="left")

        ttk.Label(
            self.body,
            text="Closing or minimizing this window sends Wink to the tray -- it keeps\n"
                 "running. Use the tray icon's menu to reopen this window or quit.",
            style="Muted.TLabel", justify="left",
        ).pack(anchor="w", padx=16, pady=(16, 8), side="bottom")

    def _build_last_card_panel(self):
        ttk.Label(self.body, text="LAST CARD MODIFIED", style="SectionHeader.TLabel").pack(anchor="w", padx=16)

        panel = ttk.Frame(self.body, style="Panel.TFrame")
        panel.pack(fill="x", padx=16, pady=(6, 0))

        self.poster_label = tk.Label(panel, bg=BG_PANEL, bd=0)
        self.poster_label.pack(pady=(12, 8))
        self._set_poster_placeholder()

        info_row = ttk.Frame(panel, style="Panel.TFrame")
        info_row.pack(fill="x", padx=12, pady=(0, 12))

        text_col = ttk.Frame(info_row, style="Panel.TFrame")
        text_col.pack(side="left", fill="x", expand=True)

        self.word_var = tk.StringVar(value="--")
        ttk.Label(text_col, textvariable=self.word_var, style="Word.TLabel", wraplength=280, justify="left").pack(anchor="w")

        meta_row = ttk.Frame(text_col, style="Panel.TFrame")
        meta_row.pack(anchor="w", pady=(2, 0))
        self.deck_var = tk.StringVar(value="Deck: --")
        self.type_var = tk.StringVar(value="Type: --")
        self.id_var = tk.StringVar(value="ID: --")
        ttk.Label(meta_row, textvariable=self.deck_var, style="PanelMuted.TLabel").pack(side="left")
        ttk.Label(meta_row, text="  ·  ", style="PanelMuted.TLabel").pack(side="left")
        ttk.Label(meta_row, textvariable=self.type_var, style="PanelMuted.TLabel").pack(side="left")
        ttk.Label(meta_row, text="  ·  ", style="PanelMuted.TLabel").pack(side="left")
        ttk.Label(meta_row, textvariable=self.id_var, style="PanelMuted.TLabel").pack(side="left")

        self.modified_var = tk.StringVar(value="Modified: --")
        ttk.Label(text_col, textvariable=self.modified_var, style="PanelMuted.TLabel").pack(anchor="w", pady=(2, 0))

        refresh_lbl = tk.Label(info_row, text="⟳", bg=BG_PANEL, fg=FG_MUTED, font=("Segoe UI", 14), cursor="hand2")
        refresh_lbl.pack(side="right", anchor="e")
        refresh_lbl.bind("<Button-1>", lambda _e: self.refresh_last_card(self.cfg))
        refresh_lbl.bind("<Enter>", lambda _e: refresh_lbl.config(fg=ACCENT))
        refresh_lbl.bind("<Leave>", lambda _e: refresh_lbl.config(fg=FG_MUTED))

        open_lbl = tk.Label(info_row, text="↗", bg=BG_PANEL, fg=FG_MUTED, font=("Segoe UI", 14), cursor="hand2")
        open_lbl.pack(side="right", anchor="e", padx=(0, 6))
        open_lbl.bind("<Button-1>", lambda _e: self._open_last_card_in_anki())
        open_lbl.bind("<Enter>", lambda _e: open_lbl.config(fg=ACCENT))
        open_lbl.bind("<Leave>", lambda _e: open_lbl.config(fg=FG_MUTED))

    def _set_poster_placeholder(self):
        self._poster_photo = None
        self.poster_label.config(image="", text="(no poster yet)", fg=FG_MUTED, font=("Segoe UI", 9), width=28, height=6)

    def _set_poster_image(self, image_bytes):
        try:
            from PIL import Image, ImageTk
            with Image.open(io.BytesIO(image_bytes)) as img:
                img = img.convert("RGB")
                img.thumbnail(POSTER_MAX_SIZE)
                photo = ImageTk.PhotoImage(img)
            self._poster_photo = photo  # keep a reference
            self.poster_label.config(image=photo, text="", width=img.width, height=img.height)
        except Exception as e:
            logger.warning("Could not render poster thumbnail: %s", e)
            self._set_poster_placeholder()

    def _open_settings(self):
        SettingsDialog(self.root, self.cfg, self._on_settings_dialog_saved)

    def _on_settings_dialog_saved(self, new_cfg):
        self.cfg = new_cfg
        self._apply_always_on_top()
        self.on_settings_saved(new_cfg)

    def set_status(self, state):
        self._last_state = state
        text = STATUS_TEXT.get(state, state)
        color = STATUS_COLOR.get(state, "#969696")
        self.status_var.set(text)
        self.status_dot.itemconfig(self._dot, fill=color)

    def _show_error(self, message):
        """Puts a failure message on the status line (red dot) for a few
        seconds, then restores whatever normal status was showing before
        it. This exists because send_capture_to_anki/send_screenshot_as_poster
        failures -- most commonly a misconfigured anki_audio_field/
        anki_poster_field that doesn't match the note type's actual field
        names -- used to only ever show up in wink.log: the recording/
        screenshot itself would appear to work (OBS did its part), but
        nothing landed on the card, with no indication in the window that
        anything had gone wrong at all."""
        short = (message or "").strip()
        if len(short) > 90:
            short = short[:87] + "..."
        self.status_var.set(f"Failed to attach to Anki: {short}" if short else "Failed to attach to Anki")
        self.status_dot.itemconfig(self._dot, fill=ERROR_COLOR)
        self.root.after(ERROR_DISPLAY_SECONDS, lambda: self.set_status(self._last_state))

    def set_last_card(self, info):
        if info is None:
            self.last_note_id = None
            self.word_var.set("(no note found / AnkiConnect unreachable -- see log)")
            self.deck_var.set("Deck: --")
            self.type_var.set("Type: --")
            self.id_var.set("ID: --")
            self.modified_var.set("Modified: --")
            self._set_poster_placeholder()
            return
        self.last_note_id = info["note_id"]
        self.word_var.set(info["word"])
        self.deck_var.set(f"Deck: {info['deck']}")
        self.type_var.set(f"Type: {info['model']}")
        self.id_var.set(f"ID: {info['note_id']}")
        self.modified_var.set(f"Modified: {info.get('modified', '--')}")
        if info.get("poster_bytes"):
            self._set_poster_image(info["poster_bytes"])
        else:
            self._set_poster_placeholder()

    def _open_last_card_in_anki(self):
        """Opens the last-modified note in Anki's own Browse window --
        AnkiConnect's guiBrowse is a network call, so run it off the Tk
        thread like every other AnkiConnect call here."""
        if self.last_note_id is None:
            logger.info("Open-in-Anki clicked, but there's no last card to open yet.")
            return
        note_id = self.last_note_id
        def worker():
            try:
                anki_client.open_note_in_anki(self.cfg, note_id)
            except Exception as e:
                logger.warning("Could not open note %s in Anki: %s", note_id, e)
        threading.Thread(target=worker, daemon=True).start()

    # -- thread-safe entry points (call from any thread) --------------------

    def push_state(self, state):
        self._queue.put(("state", state))

    def push_error(self, message):
        self._queue.put(("error", message))

    def push_capture_state(self, capture_type, state):
        self._queue.put(("capture_state", (capture_type, state)))

    def request_show(self):
        self._queue.put(("show", None))

    def request_quit(self):
        self._queue.put(("quit", None))

    def refresh_last_card(self, cfg, note_id=None):
        """Fetches a note's summary (including its poster image) from
        Anki in a background thread -- AnkiConnect is a network call,
        never do this on the Tk thread -- and pushes the result once
        done. If note_id is given, fetches that SPECIFIC note (passed by
        wink.py's on_card_sent wiring right after a capture, since
        obs_client.py already knows exactly which note it just wrote to)
        rather than independently re-resolving "most recently modified" --
        see anki_client.get_last_card_summary's docstring for the race
        this closes. The manual refresh icon (see _build_last_card_panel)
        calls this with no note_id, which is the right behavior there."""
        def worker():
            try:
                info = anki_client.get_last_card_summary(cfg, note_id=note_id)
            except Exception as e:
                logger.warning("Could not refresh last-card info: %s", e)
                info = None
            self._queue.put(("last_card", info))
        threading.Thread(target=worker, daemon=True).start()

    # -- Tk-thread-only internals --------------------------------------------

    def _poll_queue(self):
        try:
            while True:
                kind, payload = self._queue.get_nowait()
                if kind == "state":
                    self.set_status(payload)
                elif kind == "error":
                    self._show_error(payload)
                elif kind == "capture_state":
                    capture_type, state = payload
                    self.capture_overlay.set_state(capture_type, state)
                elif kind == "last_card":
                    self.set_last_card(payload)
                elif kind == "show":
                    self._show_now()
                elif kind == "quit":
                    self.root.destroy()
                    return  # don't reschedule -- we're tearing down
        except queue.Empty:
            pass
        self.root.after(100, self._poll_queue)

    def _show_now(self):
        self.root.deiconify()
        self.root.lift()
        self.root.focus_force()

    def _hide_to_tray(self):
        self.root.withdraw()

    def _on_close_button(self):
        """Wired to both the titlebar's close (X) button and the native
        WM_DELETE_WINDOW protocol (e.g. Alt+F4). Configurable via Settings
        -- close_to_tray defaults to True (Wink's original behavior:
        closing just hides the window, since the tray icon is how you
        actually quit), but some people would rather the close button
        just quit outright."""
        if self.cfg.get("close_to_tray", True):
            self._hide_to_tray()
        else:
            self.request_quit()

    def _on_minimize_button(self):
        """Wired to the titlebar's minimize (-) button. Configurable via
        Settings -- minimize_to_tray defaults to True (send to tray, same
        as close), but if disabled this just does a normal OS minimize
        instead, leaving a taskbar entry to restore from (the taskbar fix
        in _fix_taskbar_visibility is what makes that entry show up at all
        for this overrideredirect window)."""
        if self.cfg.get("minimize_to_tray", True):
            self._hide_to_tray()
        else:
            self.root.iconify()

    def _on_unmap(self, _event):
        # Defensive fallback: catches minimize paths that don't go through
        # our own minimize button (taskbar right-click, Win+Down, etc.),
        # which can still iconify the window despite overrideredirect.
        # Only withdraws (sends to tray) if minimize_to_tray is enabled --
        # otherwise leave it iconified normally so it stays in the
        # taskbar.
        if self.root.state() == "iconic" and self.cfg.get("minimize_to_tray", True):
            self.root.withdraw()

    def mainloop(self):
        self.root.mainloop()


class ShortcutCapture:
    """A click-to-record hotkey field, styled like a single input box
    (replaces the old separate Ctrl/Alt/Shift checkboxes + key-letter
    entry). Click it, then press the combo you want directly -- no typing
    into a text box:

      - Empty: "Click here and press key to record"
      - Mid-capture (modifiers held, waiting for the final key):
        "Ctrl+Shift+" -- updates live as you hold/release modifiers
      - Set: the finalized combo, e.g. "Ctrl+Shift+X"

    Capture uses Tk's own KeyPress/KeyRelease events on this widget (it
    takes real keyboard focus via focus_set() when clicked), not the
    global `keyboard` library hooks Wink uses elsewhere -- those are for
    when the app *doesn't* have focus, which is the opposite of what's
    needed here. Escape cancels back to the previous value; clicking
    away (FocusOut) while still mid-capture does the same."""

    MODIFIER_KEYSYMS = {
        "Control_L": "ctrl", "Control_R": "ctrl",
        "Shift_L": "shift", "Shift_R": "shift",
        "Alt_L": "alt", "Alt_R": "alt",
    }

    def __init__(self, parent, hk, on_activity=None):
        self.value = dict(hk)
        self._listening = False
        self._held = set()
        # Called with (is_press, keysym) on every KeyPress/KeyRelease this
        # widget sees, regardless of listening state -- lets a tester dot
        # elsewhere in the dialog track "is this combo currently held"
        # even when this widget (not the dialog itself) is the one
        # actually receiving the raw key events. See SettingsDialog's
        # _on_tester_keyevent.
        self._on_activity = on_activity or (lambda is_press, keysym: None)

        self.widget = tk.Label(
            parent, bg=BG_INPUT, fg=FG, font=("Segoe UI", 9),
            anchor="w", padx=8, pady=5, cursor="hand2", takefocus=1,
            highlightthickness=1, highlightbackground=BORDER, highlightcolor=ACCENT,
        )
        self._render_idle()

        self.widget.bind("<Button-1>", self._start_listening)
        self.widget.bind("<KeyPress>", self._on_key_press)
        self.widget.bind("<KeyRelease>", self._on_key_release)
        self.widget.bind("<FocusOut>", self._on_focus_out)

    def pack(self, **kwargs):
        self.widget.pack(**kwargs)

    def get(self):
        return dict(self.value)

    @staticmethod
    def _combo_label(hk):
        parts = []
        if hk.get("ctrl"):
            parts.append("Ctrl")
        if hk.get("alt"):
            parts.append("Alt")
        if hk.get("shift"):
            parts.append("Shift")
        key = hk.get("key") or ""
        parts.append(key.upper() if len(key) == 1 else key.capitalize())
        return "+".join(parts)

    def _render_idle(self):
        if self.value.get("key"):
            self.widget.config(text=self._combo_label(self.value), fg=FG)
        else:
            self.widget.config(text="Click here and press key to record", fg=FG_MUTED)

    def _render_listening(self):
        parts = [m.capitalize() for m in ("ctrl", "alt", "shift") if m in self._held]
        text = "+".join(parts)
        text = (text + "+") if text else "Press keys..."
        self.widget.config(text=text, fg=ACCENT)

    def _start_listening(self, _event=None):
        self._listening = True
        self._held = set()
        self.widget.focus_set()
        _force_foreground(self.widget.winfo_toplevel())
        self._render_listening()

    def _on_key_press(self, event):
        self._on_activity(True, event.keysym)
        if not self._listening:
            return "break"
        keysym = event.keysym
        if keysym == "Escape":
            self._listening = False
            self._render_idle()
            return "break"
        mod = self.MODIFIER_KEYSYMS.get(keysym)
        if mod:
            self._held.add(mod)
            self._render_listening()
            return "break"
        # Any non-modifier key finalizes the combo. len(keysym) == 1 for
        # ordinary printable keys ("x", "1", ...); longer keysyms are named
        # keys ("F1", "space", "Escape" already handled above) -- lowercase
        # either way to match the `keyboard` library's naming convention.
        key = keysym.lower()
        self.value = {
            "ctrl": "ctrl" in self._held,
            "alt": "alt" in self._held,
            "shift": "shift" in self._held,
            "key": key,
        }
        self._listening = False
        self._render_idle()
        return "break"

    def _on_key_release(self, event):
        self._on_activity(False, event.keysym)
        # Deliberately not removing from self._held on release -- capture
        # is meant to read as "hold these, then tap the key", and the
        # live "Ctrl+Shift+" display should stay put while the user is
        # still in the middle of pressing the combo, not flicker as they
        # naturally release modifiers in a different order than they
        # pressed them.
        return "break"

    def _on_focus_out(self, _event):
        if self._listening:
            self._listening = False
            self._render_idle()


class TesterDot:
    """Small circular indicator beside a shortcut field -- gray at rest,
    green while the exact combo (modifiers + key) currently configured
    in that field is actually being held down. Lets you sanity-check a
    shortcut works (and doesn't collide with something else stealing the
    keys) without leaving Settings or triggering a real capture."""

    IDLE_COLOR = "#5a5a5a"
    ACTIVE_COLOR = "#43a047"

    def __init__(self, parent, size=14):
        self.canvas = tk.Canvas(parent, width=size, height=size, highlightthickness=0, bg=BG)
        pad = 2
        self._oval = self.canvas.create_oval(pad, pad, size - pad, size - pad, fill=self.IDLE_COLOR, outline="")

    def pack(self, **kwargs):
        self.canvas.pack(**kwargs)

    def set_active(self, active):
        self.canvas.itemconfig(self._oval, fill=self.ACTIVE_COLOR if active else self.IDLE_COLOR)


class SettingsDialog(tk.Toplevel):
    """OBS connection (with a "Detect from OBS" shortcut), all three
    hotkeys, and Anki fields -- everything that used to require
    hand-editing config.json. Saving writes config.json and calls back
    into wink.py to reconnect OBS and re-register all three hotkeys with
    whatever changed."""

    def __init__(self, parent, cfg, on_save):
        super().__init__(parent)
        self.cfg = cfg
        self.on_save = on_save

        # Shared state for the tester dots -- one set of "what's currently
        # held" tracked centrally rather than per-field, since key events
        # only ever reach whichever single widget currently has Tk focus.
        # See _on_tester_keyevent.
        self._testers = []  # [(ShortcutCapture, TesterDot), ...]
        self._tester_held_mods = set()
        self._tester_held_key = None

        self.configure(bg=BG)
        self.overrideredirect(True)
        self.transient(parent)
        self.geometry(f"+{parent.winfo_x() + 30}+{parent.winfo_y() + 30}")

        build_titlebar(self, "Wink Settings", on_close=self.destroy)
        self.body = tk.Frame(self, bg=BG)
        self.body.pack(fill="both", expand=True)

        self._build_form()

        # Fallback path for the tester dots: fires when some OTHER widget
        # (an Entry, a Checkbutton, or nothing in particular) has focus,
        # since those don't swallow the event the way ShortcutCapture does
        # (see ShortcutCapture's on_activity callback for the other half
        # of this -- when a ShortcutCapture itself has focus, it reports
        # activity directly instead of relying on this propagating up).
        self.bind("<KeyPress>", lambda e: self._on_tester_keyevent(True, e.keysym), add="+")
        self.bind("<KeyRelease>", lambda e: self._on_tester_keyevent(False, e.keysym), add="+")

        self.update_idletasks()
        self.geometry(f"420x{self.winfo_reqheight()}")

        # No grab_set() here -- deliberately. A local grab on an
        # overrideredirect Toplevel is fragile on Windows: if the app loses
        # OS-level foreground focus entirely while the grab is active (e.g.
        # the user clicks a different application, or alt-tabs away), the
        # grab and the OS's own activation state can end up fighting each
        # other, and Tk's event loop gets stuck waiting -- the whole app
        # freezes and needs to be killed. transient(parent) above already
        # keeps this dialog associated with and stacked above the main
        # window, which is enough for the common case (it doesn't get lost
        # behind the main window); we're trading strict modality (nothing
        # technically stops you from clicking back into the main window
        # while Settings is open) for not being able to freeze the whole
        # app, which is the right side of that trade.
        self.deiconify()
        self.wait_visibility()
        self.lift()
        # focus_set() only sets Tk's internal focus model -- with
        # overrideredirect(True) (a borderless popup-style window), Windows
        # can leave real OS-level keyboard focus on the parent window even
        # though Tk thinks this dialog has it. Clicking a field then looks
        # like it worked (a cursor may even appear) but typed keys go
        # nowhere, since the OS is routing them elsewhere. focus_force()
        # explicitly forces OS-level window activation, which is what was
        # actually missing here.
        self.focus_force()
        # Tk's focus_force() turned out not to be reliable enough on its
        # own for an overrideredirect popup on Windows -- go straight to
        # the Win32 APIs as well (see _force_foreground's docstring).
        _force_foreground(self)
        # This needs to keep firing for the dialog's whole lifetime, not
        # just once: if the app loses OS focus (click another app,
        # alt-tab away) and the user clicks back into this dialog, Tk's
        # own click-to-focus behavior doesn't reliably restore real OS
        # keyboard focus for an overrideredirect popup -- clicking looks
        # like it worked but typing does nothing, every time, until we
        # force it again. So: re-assert on every click, and also on Tk's
        # own FocusIn event as a second trigger (fires sometimes even
        # when the raw click path doesn't).
        self.bind("<Button-1>", lambda _e: _force_foreground(self))
        self.bind("<FocusIn>", lambda _e: _force_foreground(self))

    def _section(self, text):
        ttk.Label(self.body, text=text, font=("Segoe UI", 10, "bold")).pack(anchor="w", padx=16, pady=(14, 4))

    def _field(self, label, value, show=None, parent=None):
        row = ttk.Frame(parent if parent is not None else self.body)
        row.pack(fill="x", padx=16, pady=3)
        ttk.Label(row, text=label, width=16).pack(side="left")
        var = tk.StringVar(value=str(value))
        entry = ttk.Entry(row, textvariable=var, show=show, width=26)
        entry.pack(side="left", fill="x", expand=True)
        return var

    def _shortcut_row(self, label, hk):
        row = ttk.Frame(self.body)
        row.pack(fill="x", padx=16, pady=3)
        ttk.Label(row, text=label, width=16).pack(side="left")
        capture = ShortcutCapture(row, hk, on_activity=self._on_tester_keyevent)
        capture.pack(side="left", fill="x", expand=True)
        dot = TesterDot(row)
        dot.pack(side="left", padx=(8, 0))
        self._testers.append((capture, dot))
        return capture

    def _on_tester_keyevent(self, is_press, keysym):
        """Feeds the tester dots -- called both from ShortcutCapture's
        on_activity callback (when a shortcut field itself has focus) and
        from this dialog's own KeyPress/KeyRelease bindings (fallback for
        when focus is elsewhere). Tracks currently-held modifiers and the
        currently-held non-modifier key, then lights up any dot whose
        field's current combo matches exactly."""
        mod = ShortcutCapture.MODIFIER_KEYSYMS.get(keysym)
        if mod:
            if is_press:
                self._tester_held_mods.add(mod)
            else:
                self._tester_held_mods.discard(mod)
        else:
            key = keysym.lower()
            if is_press:
                self._tester_held_key = key
            elif self._tester_held_key == key:
                self._tester_held_key = None
        self._refresh_testers()

    def _refresh_testers(self):
        for capture, dot in self._testers:
            hk = capture.get()
            match = (
                hk.get("key") is not None
                and hk.get("key") == self._tester_held_key
                and bool(hk.get("ctrl")) == ("ctrl" in self._tester_held_mods)
                and bool(hk.get("alt")) == ("alt" in self._tester_held_mods)
                and bool(hk.get("shift")) == ("shift" in self._tester_held_mods)
            )
            dot.set_active(match)

    def _build_form(self):
        cfg = self.cfg

        self._section("OBS connection")

        self.obs_mode_var = tk.StringVar(value=cfg.get("obs_connection_mode", "own"))
        mode_row = ttk.Frame(self.body)
        mode_row.pack(fill="x", padx=16, pady=(0, 4))
        ttk.Radiobutton(
            mode_row, text="Use my own OBS installation", variable=self.obs_mode_var,
            value="own", command=self._on_obs_mode_changed,
        ).pack(anchor="w")
        ttk.Radiobutton(
            mode_row, text="Let Wink manage OBS for me (Bundle)", variable=self.obs_mode_var,
            value="bundle", command=self._on_obs_mode_changed,
        ).pack(anchor="w")

        if _detect_existing_obs_installation():
            ttk.Label(
                self.body, text="OBS installation detected on this machine.", style="Muted.TLabel"
            ).pack(anchor="w", padx=16, pady=(0, 4))

        # "Own install" fields (host/port/password/Detect) and the
        # "Bundle" status/setup controls live in their own frames so the
        # whole group can be shown/hidden together based on obs_mode_var
        # without rebuilding either one. Both get created here (only one
        # ever packed at a time -- see _update_obs_mode_visibility) so
        # their widgets exist upfront and just need to be shown/hidden.
        self._obs_own_frame = ttk.Frame(self.body)
        self.obs_host_var = self._field("Host", cfg["obs_host"], parent=self._obs_own_frame)
        self.obs_port_var = self._field("Port", cfg["obs_port"], parent=self._obs_own_frame)

        pw_row = ttk.Frame(self._obs_own_frame)
        pw_row.pack(fill="x", padx=16, pady=3)
        ttk.Label(pw_row, text="Password", width=16).pack(side="left")
        self.obs_password_var = tk.StringVar(value=cfg["obs_password"])
        self._pw_entry = ttk.Entry(pw_row, textvariable=self.obs_password_var, show="*", width=26)
        self._pw_entry.pack(side="left", fill="x", expand=True)
        self._show_pw_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(
            self._obs_own_frame, text="Show password", variable=self._show_pw_var, command=self._toggle_password
        ).pack(anchor="w", padx=16)

        detect_row = ttk.Frame(self._obs_own_frame)
        detect_row.pack(fill="x", padx=16, pady=(6, 0))
        ttk.Button(detect_row, text="Detect from OBS", command=self._detect_from_obs).pack(side="left")
        self._detect_status_var = tk.StringVar(value="")
        ttk.Label(detect_row, textvariable=self._detect_status_var, style="Muted.TLabel", wraplength=260).pack(
            side="left", padx=(8, 0)
        )

        self._obs_bundle_frame = ttk.Frame(self.body)
        self._bundle_status_var = tk.StringVar(value="")
        ttk.Label(
            self._obs_bundle_frame, textvariable=self._bundle_status_var, style="Muted.TLabel", wraplength=380
        ).pack(anchor="w", padx=16, pady=(0, 6))
        self._bundle_setup_btn = ttk.Button(
            self._obs_bundle_frame, text="Set up now", command=self._start_bundle_download
        )
        self._bundle_setup_btn.pack(anchor="w", padx=16)

        # Fixed marker at the end of the OBS section -- toggling which
        # of the two frames above is shown later (via the radio buttons)
        # needs a stable `before=` reference, since pack() otherwise
        # re-adds a re-shown frame at the *end* of the whole dialog's
        # packing order instead of back where it belongs.
        self._obs_section_end = ttk.Frame(self.body, height=0)
        self._obs_section_end.pack(fill="x")

        self._update_obs_mode_visibility()
        self._poll_bundle_status()

        self._section("Hotkeys (hold Video/Audio/Everything, press Screenshot)")
        self.video_shortcut = self._shortcut_row("Video", cfg["hotkey_video"])
        self.audio_shortcut = self._shortcut_row("Audio", cfg["hotkey_audio"])
        self.shot_shortcut = self._shortcut_row("Screenshot", cfg["hotkey_screenshot"])
        # "Everything": hold to record video, derive+attach audio from that
        # same recording, and use the 17th frame after the button is
        # pressed as the poster/picture -- one hotkey combining what the
        # other three do separately. See obs_client.Recorder's "everything"
        # branch for the actual capture logic.
        self.everything_shortcut = self._shortcut_row("Everything", cfg["hotkey_everything"])

        self._section("Anki")
        self.anki_field_var = self._field("Video field", cfg["anki_field"])
        self.anki_poster_var = self._field("Poster field", cfg["anki_poster_field"])
        self.anki_picture_var = self._field("Picture field", cfg.get("anki_picture_field", "Picture"))
        self.anki_audio_var = self._field("Audio field", cfg["anki_audio_field"])
        self.lookback_var = self._field("Lookback (days)", cfg["lookback_days"])
        self.anki_url_var = self._field("AnkiConnect URL", cfg["anki_connect_url"])
        self.max_seconds_var = self._field("Max record (sec)", cfg["max_record_seconds"])

        self._section("Window")
        self.close_to_tray_var = tk.BooleanVar(value=cfg.get("close_to_tray", True))
        ttk.Checkbutton(
            self.body, text="Close button (X) sends to tray instead of quitting",
            variable=self.close_to_tray_var,
        ).pack(anchor="w", padx=16)
        self.minimize_to_tray_var = tk.BooleanVar(value=cfg.get("minimize_to_tray", True))
        ttk.Checkbutton(
            self.body, text="Minimize button (–) sends to tray instead of the taskbar",
            variable=self.minimize_to_tray_var,
        ).pack(anchor="w", padx=16, pady=(2, 0))
        self.always_on_top_var = tk.BooleanVar(value=cfg.get("always_on_top", False))
        ttk.Checkbutton(
            self.body, text="Keep Wink's window on top of other windows",
            variable=self.always_on_top_var,
        ).pack(anchor="w", padx=16, pady=(2, 0))

        self._error_var = tk.StringVar(value="")
        ttk.Label(self.body, textvariable=self._error_var, foreground="#e57373", wraplength=380).pack(
            anchor="w", padx=16, pady=(8, 0)
        )

        btn_row = ttk.Frame(self.body)
        btn_row.pack(fill="x", padx=16, pady=16)
        ttk.Button(btn_row, text="Cancel", command=self.destroy).pack(side="right")
        ttk.Button(btn_row, text="Save", command=self._save).pack(side="right", padx=(0, 8))

    def _toggle_password(self):
        self._pw_entry.config(show="" if self._show_pw_var.get() else "*")

    def _update_obs_mode_visibility(self):
        """Shows whichever of _obs_own_frame/_obs_bundle_frame matches
        the current radio selection, hides the other. Always packs with
        before=self._obs_section_end so the visible frame lands back in
        its correct position in the dialog regardless of how many times
        this has toggled back and forth -- pack() has no memory of where
        a forgotten widget used to be, it just appends to the end unless
        told otherwise."""
        if self.obs_mode_var.get() == "bundle":
            self._obs_own_frame.pack_forget()
            self._obs_bundle_frame.pack(fill="x", before=self._obs_section_end)
        else:
            self._obs_bundle_frame.pack_forget()
            self._obs_own_frame.pack(fill="x", before=self._obs_section_end)

    def _on_obs_mode_changed(self):
        self._update_obs_mode_visibility()
        self._refresh_bundle_status_label()

    def _refresh_bundle_status_label(self):
        """Updates the Bundle-mode status label/button from the shared
        obs_bundle.download_status -- called on a poll loop
        (_poll_bundle_status) rather than only on user action, since a
        download running in the background needs to update this label
        on its own timeline, not just in response to a click."""
        status = obs_bundle.download_status
        if status.state == "downloading":
            pct = f"{status.progress * 100:.0f}%" if status.progress is not None else "..."
            self._bundle_status_var.set(f"Downloading OBS... {pct}")
            self._bundle_setup_btn.config(state="disabled", text="Downloading...")
        elif status.state == "unpacking":
            self._bundle_status_var.set("Unpacking OBS...")
            self._bundle_setup_btn.config(state="disabled", text="Setting up...")
        elif status.state == "error":
            self._bundle_status_var.set(f"Setup failed: {status.error}")
            self._bundle_setup_btn.config(state="normal", text="Try again")
        elif obs_bundle.find_bundled_obs_exe() is not None:
            self._bundle_status_var.set("Bundled OBS is set up and ready.")
            self._bundle_setup_btn.config(state="normal", text="Re-download")
        else:
            self._bundle_status_var.set(
                "Wink will download and manage a private copy of OBS (about 300-500MB) so you "
                "don't have to install or configure anything yourself."
            )
            self._bundle_setup_btn.config(state="normal", text="Set up now")

    def _poll_bundle_status(self):
        """Keeps the Bundle status label live while a download runs in
        the background. Checks winfo_exists() and simply stops
        rescheduling if the dialog has been closed -- self.after() on a
        destroyed Toplevel raises, and there's nothing to update anyway;
        the download itself (see obs_bundle.start_download_in_background)
        keeps running regardless and updates the shared download_status,
        so reopening Settings later still shows accurate progress."""
        if not self.winfo_exists():
            return
        self._refresh_bundle_status_label()
        self.after(300, self._poll_bundle_status)

    def _start_bundle_download(self):
        obs_bundle.start_download_in_background()
        self._refresh_bundle_status_label()

    def _detect_from_obs(self):
        port, password, checked_path, error = _detect_obs_settings()
        if error:
            self._detect_status_var.set(f"Couldn't read OBS's config: {error}")
            return
        if port is None and password is None:
            self._detect_status_var.set(
                f"Not found at {checked_path}. If OBS has never had WebSocket Server Settings "
                "opened, open it once in OBS and try again. If you're running a portable copy "
                "of OBS, its config lives next to the OBS folder instead -- type the port/password "
                "in above (shown in OBS's own Tools > WebSocket Server Settings dialog)."
            )
            return
        if port is not None:
            self.obs_port_var.set(str(port))
        if password is not None:
            self.obs_password_var.set(password)
        self._detect_status_var.set("Detected from OBS's own config.")

    def _save(self):
        new_cfg = dict(self.cfg)
        try:
            new_cfg["obs_connection_mode"] = self.obs_mode_var.get()
            new_cfg["obs_host"] = self.obs_host_var.get().strip() or "localhost"
            new_cfg["obs_port"] = int(self.obs_port_var.get())
            new_cfg["obs_password"] = self.obs_password_var.get()
            new_cfg["max_record_seconds"] = int(self.max_seconds_var.get())
            new_cfg["anki_field"] = self.anki_field_var.get().strip() or "Video"
            new_cfg["anki_poster_field"] = self.anki_poster_var.get().strip()
            new_cfg["anki_picture_field"] = self.anki_picture_var.get().strip()
            new_cfg["anki_audio_field"] = self.anki_audio_var.get().strip()
            new_cfg["lookback_days"] = int(self.lookback_var.get())
            new_cfg["anki_connect_url"] = self.anki_url_var.get().strip() or "http://127.0.0.1:8765"
            new_cfg["close_to_tray"] = self.close_to_tray_var.get()
            new_cfg["minimize_to_tray"] = self.minimize_to_tray_var.get()
            new_cfg["always_on_top"] = self.always_on_top_var.get()

            video_hk = self.video_shortcut.get()
            audio_hk = self.audio_shortcut.get()
            shot_hk = self.shot_shortcut.get()
            everything_hk = self.everything_shortcut.get()

            combos = [
                ("Video", video_hk), ("Audio", audio_hk),
                ("Screenshot", shot_hk), ("Everything", everything_hk),
            ]
            for i in range(len(combos)):
                for j in range(i + 1, len(combos)):
                    name_a, hk_a = combos[i]
                    name_b, hk_b = combos[j]
                    if hk_a == hk_b:
                        raise ValueError(f"{name_a} and {name_b} hotkeys are identical -- give them different combos")

            new_cfg["hotkey_video"] = video_hk
            new_cfg["hotkey_audio"] = audio_hk
            new_cfg["hotkey_screenshot"] = shot_hk
            new_cfg["hotkey_everything"] = everything_hk
        except ValueError as e:
            self._error_var.set(f"Please check your input: {e}")
            return

        self.on_save(new_cfg)
        self.destroy()
