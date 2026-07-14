"""
window.py

Wink's main window: live status, the "last card" panel, and the settings
screen (OBS connection, Anki fields, hotkey) -- no more hand-editing
config.json for day-to-day changes. Dark themed throughout.

Minimizing or closing the window hides it to the tray instead of exiting;
the tray icon (always present -- see tray.py) is how you bring it back or
actually quit.

Threading note: Tk is not thread-safe. Recorder state changes, "last
card" lookups, and tray menu actions happen on background threads, so
they can't touch widgets directly -- they go through push_state() /
refresh_last_card() / request_show() / request_quit(), which just drop a
message on a queue.Queue that the Tk main loop polls.
"""

import logging
import queue
import threading
import tkinter as tk
from tkinter import ttk

import anki_client

logger = logging.getLogger("wink")

# -- dark theme palette ------------------------------------------------------

BG = "#1e1e1e"          # window background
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
    style.configure("Header.TLabel", background=BG, foreground=FG, font=("Segoe UI", 16, "bold"))
    style.configure("TButton", background=BG_INPUT, foreground=FG, bordercolor=BORDER, focuscolor=BG)
    style.map("TButton", background=[("active", ACCENT)], foreground=[("active", "#ffffff")])
    style.configure("TEntry", fieldbackground=BG_INPUT, foreground=FG, bordercolor=BORDER, insertcolor=FG)
    style.configure("TCheckbutton", background=BG, foreground=FG)
    style.map("TCheckbutton", background=[("active", BG)])
    style.configure("TSeparator", background=BORDER)
    style.configure("TLabelframe", background=BG, foreground=FG, bordercolor=BORDER)
    style.configure("TLabelframe.Label", background=BG, foreground=FG)


class WinkWindow:
    def __init__(self, version, cfg):
        self.version = version
        self.cfg = cfg
        self.on_settings_saved = lambda new_cfg: None  # wired by wink.py after Recorder exists
        self._queue = queue.Queue()

        self.root = tk.Tk()
        self.root.title(f"Wink v{version}")
        self.root.geometry("440x420")
        self.root.minsize(380, 360)
        apply_dark_theme(self.root)
        self.root.protocol("WM_DELETE_WINDOW", self._hide_to_tray)
        self.root.bind("<Unmap>", self._on_unmap)

        self._build_layout()
        self.root.after(100, self._poll_queue)

    def _build_layout(self):
        ttk.Label(self.root, text="Wink", style="Header.TLabel").pack(anchor="w", padx=16, pady=(16, 4))

        status_row = ttk.Frame(self.root)
        status_row.pack(anchor="w", fill="x", padx=16)
        self.status_dot = tk.Canvas(status_row, width=12, height=12, highlightthickness=0, bg=BG)
        self.status_dot.pack(side="left")
        self._dot = self.status_dot.create_oval(2, 2, 10, 10, fill="#969696", outline="")
        self.status_var = tk.StringVar(value="Starting...")
        ttk.Label(status_row, textvariable=self.status_var).pack(side="left", padx=(8, 0))

        ttk.Label(
            self.root,
            text="Hold your hotkey while watching video in OBS's captured window to record.",
            style="Muted.TLabel", wraplength=400, justify="left",
        ).pack(anchor="w", padx=16, pady=(6, 0))

        ttk.Separator(self.root).pack(fill="x", padx=16, pady=14)

        self._build_last_card_panel()

        ttk.Separator(self.root).pack(fill="x", padx=16, pady=14)

        settings_row = ttk.Frame(self.root)
        settings_row.pack(anchor="w", fill="x", padx=16)
        ttk.Button(settings_row, text="Settings...", command=self._open_settings).pack(side="left")

        ttk.Label(
            self.root,
            text="Closing or minimizing this window sends Wink to the tray -- it keeps\n"
                 "running. Use the tray icon's menu to reopen this window or quit.",
            style="Muted.TLabel", justify="left",
        ).pack(anchor="w", padx=16, pady=(16, 8), side="bottom")

    def _build_last_card_panel(self):
        panel = ttk.Frame(self.root, style="Panel.TFrame")
        panel.pack(fill="x", padx=16)

        header_row = ttk.Frame(panel, style="Panel.TFrame")
        header_row.pack(fill="x", padx=12, pady=(10, 4))
        ttk.Label(header_row, text="Last card modified", style="Panel.TLabel", font=("Segoe UI", 10, "bold")).pack(side="left")
        ttk.Button(header_row, text="Refresh", width=9, command=lambda: self.refresh_last_card(self.cfg)).pack(side="right")

        self.last_card_var = tk.StringVar(value="Word: --")
        self.last_deck_var = tk.StringVar(value="Deck: --")
        self.last_type_var = tk.StringVar(value="Type: --")
        self.last_id_var = tk.StringVar(value="ID: --")

        grid = ttk.Frame(panel, style="Panel.TFrame")
        grid.pack(fill="x", padx=12, pady=(0, 10))
        ttk.Label(grid, textvariable=self.last_card_var, style="Panel.TLabel", wraplength=380, justify="left").grid(
            row=0, column=0, sticky="w", pady=1
        )
        ttk.Label(grid, textvariable=self.last_deck_var, style="Panel.TLabel").grid(row=1, column=0, sticky="w", pady=1)
        ttk.Label(grid, textvariable=self.last_type_var, style="Panel.TLabel").grid(row=2, column=0, sticky="w", pady=1)
        ttk.Label(grid, textvariable=self.last_id_var, style="Panel.TLabel").grid(row=3, column=0, sticky="w", pady=1)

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
            self.last_card_var.set("Word: -- (no note found / AnkiConnect unreachable -- see log)")
            self.last_deck_var.set("Deck: --")
            self.last_type_var.set("Type: --")
            self.last_id_var.set("ID: --")
            return
        self.last_card_var.set(f"Word: {info['word']}")
        self.last_deck_var.set(f"Deck: {info['deck']}")
        self.last_type_var.set(f"Type: {info['model']}")
        self.last_id_var.set(f"ID: {info['note_id']}")

    # -- thread-safe entry points (call from any thread) --------------------

    def push_state(self, state):
        self._queue.put(("state", state))

    def request_show(self):
        self._queue.put(("show", None))

    def request_quit(self):
        self._queue.put(("quit", None))

    def refresh_last_card(self, cfg):
        """Fetches the most-recently-modified note's summary from Anki in
        a background thread (AnkiConnect is a network call -- never do
        this on the Tk thread) and pushes the result once done."""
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
        self.root.state("normal")
        self.root.lift()
        self.root.focus_force()

    def _hide_to_tray(self):
        self.root.withdraw()

    def _on_unmap(self, _event):
        # <Unmap> fires for both iconify (minimize) and withdraw() itself.
        # Only react to a real OS-level minimize; withdraw() is already us.
        if self.root.state() == "iconic":
            self.root.withdraw()

    def mainloop(self):
        self.root.mainloop()


class SettingsDialog(tk.Toplevel):
    """OBS connection, Anki fields, and hotkey -- everything that used to
    require hand-editing config.json. Saving writes config.json and calls
    back into wink.py to reconnect OBS and re-register the hotkey with
    whatever changed."""

    def __init__(self, parent, cfg, on_save):
        super().__init__(parent)
        self.cfg = cfg
        self.on_save = on_save

        self.title("Wink Settings")
        self.configure(bg=BG)
        self.resizable(False, False)
        self.transient(parent)

        self._build_form()

        self.grab_set()
        self.focus_set()

    def _section(self, text):
        ttk.Label(self, text=text, font=("Segoe UI", 10, "bold")).pack(anchor="w", padx=16, pady=(14, 4))

    def _field(self, label, value, show=None):
        row = ttk.Frame(self)
        row.pack(fill="x", padx=16, pady=3)
        ttk.Label(row, text=label, width=18).pack(side="left")
        var = tk.StringVar(value=str(value))
        entry = ttk.Entry(row, textvariable=var, show=show, width=28)
        entry.pack(side="left", fill="x", expand=True)
        return var

    def _build_form(self):
        cfg = self.cfg

        self._section("OBS connection")
        self.obs_host_var = self._field("Host", cfg["obs_host"])
        self.obs_port_var = self._field("Port", cfg["obs_port"])

        pw_row = ttk.Frame(self)
        pw_row.pack(fill="x", padx=16, pady=3)
        ttk.Label(pw_row, text="Password", width=18).pack(side="left")
        self.obs_password_var = tk.StringVar(value=cfg["obs_password"])
        self._pw_entry = ttk.Entry(pw_row, textvariable=self.obs_password_var, show="*", width=28)
        self._pw_entry.pack(side="left", fill="x", expand=True)
        self._show_pw_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(
            self, text="Show password", variable=self._show_pw_var, command=self._toggle_password
        ).pack(anchor="w", padx=16)

        self._section("Hotkey (hold to record)")
        hk = cfg["hotkey"]
        hk_row = ttk.Frame(self)
        hk_row.pack(fill="x", padx=16, pady=3)
        self.hk_ctrl_var = tk.BooleanVar(value=hk["ctrl"])
        self.hk_alt_var = tk.BooleanVar(value=hk["alt"])
        self.hk_shift_var = tk.BooleanVar(value=hk["shift"])
        ttk.Checkbutton(hk_row, text="Ctrl", variable=self.hk_ctrl_var).pack(side="left")
        ttk.Checkbutton(hk_row, text="Alt", variable=self.hk_alt_var).pack(side="left", padx=(8, 0))
        ttk.Checkbutton(hk_row, text="Shift", variable=self.hk_shift_var).pack(side="left", padx=(8, 0))
        ttk.Label(hk_row, text="+ key:").pack(side="left", padx=(12, 4))
        self.hk_key_var = tk.StringVar(value=hk["key"])
        ttk.Entry(hk_row, textvariable=self.hk_key_var, width=3).pack(side="left")

        self._section("Anki")
        self.anki_field_var = self._field("Video field", cfg["anki_field"])
        self.anki_poster_var = self._field("Poster field", cfg["anki_poster_field"])
        self.lookback_var = self._field("Lookback (days)", cfg["lookback_days"])
        self.anki_url_var = self._field("AnkiConnect URL", cfg["anki_connect_url"])
        self.max_seconds_var = self._field("Max record (sec)", cfg["max_record_seconds"])

        self._error_var = tk.StringVar(value="")
        ttk.Label(self, textvariable=self._error_var, foreground="#e57373").pack(anchor="w", padx=16, pady=(8, 0))

        btn_row = ttk.Frame(self)
        btn_row.pack(fill="x", padx=16, pady=16)
        ttk.Button(btn_row, text="Cancel", command=self.destroy).pack(side="right")
        ttk.Button(btn_row, text="Save", command=self._save).pack(side="right", padx=(0, 8))

    def _toggle_password(self):
        self._pw_entry.config(show="" if self._show_pw_var.get() else "*")

    def _save(self):
        new_cfg = dict(self.cfg)
        try:
            new_cfg["obs_host"] = self.obs_host_var.get().strip() or "localhost"
            new_cfg["obs_port"] = int(self.obs_port_var.get())
            new_cfg["obs_password"] = self.obs_password_var.get()
            new_cfg["max_record_seconds"] = int(self.max_seconds_var.get())
            new_cfg["anki_field"] = self.anki_field_var.get().strip() or "Video"
            new_cfg["anki_poster_field"] = self.anki_poster_var.get().strip()
            new_cfg["lookback_days"] = int(self.lookback_var.get())
            new_cfg["anki_connect_url"] = self.anki_url_var.get().strip() or "http://127.0.0.1:8765"
            key = self.hk_key_var.get().strip().lower()
            if not key:
                raise ValueError("hotkey key can't be empty")
            new_cfg["hotkey"] = {
                "ctrl": self.hk_ctrl_var.get(),
                "alt": self.hk_alt_var.get(),
                "shift": self.hk_shift_var.get(),
                "key": key[0],
            }
        except ValueError as e:
            self._error_var.set(f"Please check your input: {e}")
            return

        self.on_save(new_cfg)
        self.destroy()
