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
    style.configure("TSeparator", background=BORDER)
    style.configure("TLabelframe", background=BG, foreground=FG, bordercolor=BORDER)
    style.configure("TLabelframe.Label", background=BG, foreground=FG)


def build_titlebar(win, title_text, on_close, on_minimize=None):
    """Draws a custom title bar strip (icon-less, just text + buttons) at
    the top of `win` (a Tk root or Toplevel that's already had
    overrideredirect(True) applied) and wires dragging. Returns the bar
    frame in case the caller wants it, but callers should pack their own
    content into the window *after* calling this, since it packs itself
    to the top first."""
    bar = tk.Frame(win, bg=BG_TITLEBAR, height=32)
    bar.pack(fill="x", side="top")
    bar.pack_propagate(False)

    title_lbl = tk.Label(bar, text=title_text, bg=BG_TITLEBAR, fg=FG, font=("Segoe UI", 9))
    title_lbl.pack(side="left", padx=10)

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

    for widget in (bar, title_lbl):
        widget.bind("<ButtonPress-1>", start_drag)
        widget.bind("<B1-Motion>", do_drag)

    return bar


def _fix_taskbar_visibility(root):
    """overrideredirect windows don't show up in the taskbar or respond to
    Alt-Tab on Windows by default. This is the standard workaround: strip
    WS_EX_TOOLWINDOW and add WS_EX_APPWINDOW on the underlying HWND, then
    briefly withdraw/deiconify to force the taskbar to pick it up.
    Best-effort -- worth having, not worth crashing the app over."""
    if sys.platform != "win32":
        return
    try:
        import ctypes

        GWL_EXSTYLE = -20
        WS_EX_APPWINDOW = 0x00040000
        WS_EX_TOOLWINDOW = 0x00000080

        hwnd = ctypes.windll.user32.GetParent(root.winfo_id())
        style = ctypes.windll.user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        style = (style & ~WS_EX_TOOLWINDOW) | WS_EX_APPWINDOW
        ctypes.windll.user32.SetWindowLongW(hwnd, GWL_EXSTYLE, style)
        root.withdraw()
        root.after(10, root.deiconify)
    except Exception as e:
        logger.warning("Could not adjust taskbar visibility for the custom title bar: %s", e)


def _detect_obs_settings():
    """Reads OBS's own WebSocket server config (port + password) straight
    from its plugin config file, if it exists. Returns (port, password),
    either of which may be None -- and both are None if OBS's WebSocket
    server has never been configured (the file doesn't exist until you've
    opened WebSocket Server Settings in OBS at least once). Read-only --
    see design notes in TROUBLESHOOTING.md for why Wink doesn't write to
    this file."""
    appdata = os.environ.get("APPDATA")
    if not appdata:
        return None, None
    path = pathlib.Path(appdata) / "obs-studio" / "plugin_config" / "obs-websocket" / "config.json"
    if not path.exists():
        return None, None
    try:
        data = json.loads(path.read_text())
        return data.get("server_port"), data.get("server_password")
    except Exception as e:
        logger.warning("Could not read OBS's WebSocket config at %s: %s", path, e)
        return None, None


class WinkWindow:
    def __init__(self, version, cfg):
        self.version = version
        self.cfg = cfg
        self.on_settings_saved = lambda new_cfg: None  # wired by wink.py after Recorder exists
        self._queue = queue.Queue()
        self._poster_photo = None  # keep a reference -- Tk drops PhotoImages with no live ref

        self.root = tk.Tk()
        self.root.overrideredirect(True)
        self.root.geometry("440x430+200+200")
        apply_dark_theme(self.root)
        self.root.protocol("WM_DELETE_WINDOW", self._hide_to_tray)
        self.root.bind("<Unmap>", self._on_unmap)

        build_titlebar(self.root, f"Wink v{version}", on_close=self._hide_to_tray, on_minimize=self._hide_to_tray)
        _fix_taskbar_visibility(self.root)

        self.body = tk.Frame(self.root, bg=BG)
        self.body.pack(fill="both", expand=True)

        self._build_layout()
        self.root.after(100, self._poll_queue)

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

        refresh_lbl = tk.Label(info_row, text="⟳", bg=BG_PANEL, fg=FG_MUTED, font=("Segoe UI", 14), cursor="hand2")
        refresh_lbl.pack(side="right", anchor="e")
        refresh_lbl.bind("<Button-1>", lambda _e: self.refresh_last_card(self.cfg))
        refresh_lbl.bind("<Enter>", lambda _e: refresh_lbl.config(fg=ACCENT))
        refresh_lbl.bind("<Leave>", lambda _e: refresh_lbl.config(fg=FG_MUTED))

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
        self.on_settings_saved(new_cfg)

    def set_status(self, state):
        text = STATUS_TEXT.get(state, state)
        color = STATUS_COLOR.get(state, "#969696")
        self.status_var.set(text)
        self.status_dot.itemconfig(self._dot, fill=color)

    def set_last_card(self, info):
        if info is None:
            self.word_var.set("(no note found / AnkiConnect unreachable -- see log)")
            self.deck_var.set("Deck: --")
            self.type_var.set("Type: --")
            self.id_var.set("ID: --")
            self._set_poster_placeholder()
            return
        self.word_var.set(info["word"])
        self.deck_var.set(f"Deck: {info['deck']}")
        self.type_var.set(f"Type: {info['model']}")
        self.id_var.set(f"ID: {info['note_id']}")
        if info.get("poster_bytes"):
            self._set_poster_image(info["poster_bytes"])
        else:
            self._set_poster_placeholder()

    # -- thread-safe entry points (call from any thread) --------------------

    def push_state(self, state):
        self._queue.put(("state", state))

    def request_show(self):
        self._queue.put(("show", None))

    def request_quit(self):
        self._queue.put(("quit", None))

    def refresh_last_card(self, cfg):
        """Fetches the most-recently-modified note's summary (including
        its poster image) from Anki in a background thread -- AnkiConnect
        is a network call, never do this on the Tk thread -- and pushes
        the result once done."""
        def worker():
            try:
                info = anki_client.get_last_card_summary(cfg)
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

    def _on_unmap(self, _event):
        # Defensive fallback: with the native frame gone, minimizing only
        # ever happens via our own button (which already withdraws
        # directly) -- but some external paths (taskbar right-click,
        # Win+Down) might still iconify the window despite
        # overrideredirect, so catch that case too.
        if self.root.state() == "iconic":
            self.root.withdraw()

    def mainloop(self):
        self.root.mainloop()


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

        self.configure(bg=BG)
        self.overrideredirect(True)
        self.transient(parent)
        self.geometry(f"+{parent.winfo_x() + 30}+{parent.winfo_y() + 30}")

        build_titlebar(self, "Wink Settings", on_close=self.destroy)
        self.body = tk.Frame(self, bg=BG)
        self.body.pack(fill="both", expand=True)

        self._build_form()

        self.update_idletasks()
        self.geometry(f"420x{self.winfo_reqheight()}")

        self.grab_set()
        self.focus_set()

    def _section(self, text):
        ttk.Label(self.body, text=text, font=("Segoe UI", 10, "bold")).pack(anchor="w", padx=16, pady=(14, 4))

    def _field(self, label, value, show=None):
        row = ttk.Frame(self.body)
        row.pack(fill="x", padx=16, pady=3)
        ttk.Label(row, text=label, width=16).pack(side="left")
        var = tk.StringVar(value=str(value))
        entry = ttk.Entry(row, textvariable=var, show=show, width=26)
        entry.pack(side="left", fill="x", expand=True)
        return var

    def _hotkey_row(self, label, hk):
        row = ttk.Frame(self.body)
        row.pack(fill="x", padx=16, pady=3)
        ttk.Label(row, text=label, width=16).pack(side="left")
        ctrl_var = tk.BooleanVar(value=hk["ctrl"])
        alt_var = tk.BooleanVar(value=hk["alt"])
        shift_var = tk.BooleanVar(value=hk["shift"])
        ttk.Checkbutton(row, text="Ctrl", variable=ctrl_var).pack(side="left")
        ttk.Checkbutton(row, text="Alt", variable=alt_var).pack(side="left", padx=(6, 0))
        ttk.Checkbutton(row, text="Shift", variable=shift_var).pack(side="left", padx=(6, 0))
        ttk.Label(row, text="+").pack(side="left", padx=(6, 2))
        key_var = tk.StringVar(value=hk["key"])
        ttk.Entry(row, textvariable=key_var, width=3).pack(side="left")
        return {"ctrl": ctrl_var, "alt": alt_var, "shift": shift_var, "key": key_var}

    def _build_form(self):
        cfg = self.cfg

        self._section("OBS connection")
        self.obs_host_var = self._field("Host", cfg["obs_host"])
        self.obs_port_var = self._field("Port", cfg["obs_port"])

        pw_row = ttk.Frame(self.body)
        pw_row.pack(fill="x", padx=16, pady=3)
        ttk.Label(pw_row, text="Password", width=16).pack(side="left")
        self.obs_password_var = tk.StringVar(value=cfg["obs_password"])
        self._pw_entry = ttk.Entry(pw_row, textvariable=self.obs_password_var, show="*", width=26)
        self._pw_entry.pack(side="left", fill="x", expand=True)
        self._show_pw_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(
            self.body, text="Show password", variable=self._show_pw_var, command=self._toggle_password
        ).pack(anchor="w", padx=16)

        detect_row = ttk.Frame(self.body)
        detect_row.pack(fill="x", padx=16, pady=(6, 0))
        ttk.Button(detect_row, text="Detect from OBS", command=self._detect_from_obs).pack(side="left")
        self._detect_status_var = tk.StringVar(value="")
        ttk.Label(detect_row, textvariable=self._detect_status_var, style="Muted.TLabel", wraplength=260).pack(
            side="left", padx=(8, 0)
        )

        self._section("Hotkeys (hold Video/Audio to record, press Screenshot)")
        self.video_hk = self._hotkey_row("Video", cfg["hotkey_video"])
        self.audio_hk = self._hotkey_row("Audio", cfg["hotkey_audio"])
        self.shot_hk = self._hotkey_row("Screenshot", cfg["hotkey_screenshot"])

        self._section("Anki")
        self.anki_field_var = self._field("Video field", cfg["anki_field"])
        self.anki_poster_var = self._field("Poster field", cfg["anki_poster_field"])
        self.anki_audio_var = self._field("Audio field", cfg["anki_audio_field"])
        self.lookback_var = self._field("Lookback (days)", cfg["lookback_days"])
        self.anki_url_var = self._field("AnkiConnect URL", cfg["anki_connect_url"])
        self.max_seconds_var = self._field("Max record (sec)", cfg["max_record_seconds"])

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

    def _detect_from_obs(self):
        port, password = _detect_obs_settings()
        if port is None and password is None:
            self._detect_status_var.set("Not found -- open WebSocket Server Settings in OBS once, then try again.")
            return
        if port is not None:
            self.obs_port_var.set(str(port))
        if password is not None:
            self.obs_password_var.set(password)
        self._detect_status_var.set("Detected from OBS's own config.")

    def _read_hotkey(self, hk_vars):
        key = hk_vars["key"].get().strip().lower()
        if not key:
            raise ValueError("a hotkey's key can't be empty")
        return {
            "ctrl": hk_vars["ctrl"].get(),
            "alt": hk_vars["alt"].get(),
            "shift": hk_vars["shift"].get(),
            "key": key[0],
        }

    def _save(self):
        new_cfg = dict(self.cfg)
        try:
            new_cfg["obs_host"] = self.obs_host_var.get().strip() or "localhost"
            new_cfg["obs_port"] = int(self.obs_port_var.get())
            new_cfg["obs_password"] = self.obs_password_var.get()
            new_cfg["max_record_seconds"] = int(self.max_seconds_var.get())
            new_cfg["anki_field"] = self.anki_field_var.get().strip() or "Video"
            new_cfg["anki_poster_field"] = self.anki_poster_var.get().strip()
            new_cfg["anki_audio_field"] = self.anki_audio_var.get().strip()
            new_cfg["lookback_days"] = int(self.lookback_var.get())
            new_cfg["anki_connect_url"] = self.anki_url_var.get().strip() or "http://127.0.0.1:8765"

            video_hk = self._read_hotkey(self.video_hk)
            audio_hk = self._read_hotkey(self.audio_hk)
            shot_hk = self._read_hotkey(self.shot_hk)

            combos = [("Video", video_hk), ("Audio", audio_hk), ("Screenshot", shot_hk)]
            for i in range(len(combos)):
                for j in range(i + 1, len(combos)):
                    name_a, hk_a = combos[i]
                    name_b, hk_b = combos[j]
                    if hk_a == hk_b:
                        raise ValueError(f"{name_a} and {name_b} hotkeys are identical -- give them different combos")

            new_cfg["hotkey_video"] = video_hk
            new_cfg["hotkey_audio"] = audio_hk
            new_cfg["hotkey_screenshot"] = shot_hk
        except ValueError as e:
            self._error_var.set(f"Please check your input: {e}")
            return

        self.on_save(new_cfg)
        self.destroy()
