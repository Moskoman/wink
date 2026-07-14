"""
window.py

Wink's main window -- where settings and future functionality will live.
For now it shows live status (OBS connection / recording / processing) and
the app version, with a placeholder note about settings moving in here.

Minimizing or closing the window hides it to the tray instead of exiting;
the tray icon (always present -- see tray.py) is how you bring it back or
actually quit.

Threading note: Tk is not thread-safe. Recorder state changes and tray
menu actions happen on background threads, so they can't touch widgets
directly -- they go through push_state()/request_show()/request_quit(),
which just drop a message on a queue.Queue that the Tk main loop polls.
"""

import logging
import queue
import tkinter as tk
from tkinter import ttk

logger = logging.getLogger("wink")

STATUS_TEXT = {
    "disconnected": "Not connected to OBS",
    "idle": "Idle -- ready to record",
    "recording": "Recording...",
    "processing": "Processing clip...",
}

STATUS_COLOR = {
    "disconnected": "#969696",
    "idle": "#009688",
    "recording": "#d32f2f",
    "processing": "#f5a623",
}


class WinkWindow:
    def __init__(self, version):
        self.version = version
        self._queue = queue.Queue()

        self.root = tk.Tk()
        self.root.title(f"Wink v{version}")
        self.root.geometry("420x300")
        self.root.minsize(360, 240)
        self.root.protocol("WM_DELETE_WINDOW", self._hide_to_tray)
        self.root.bind("<Unmap>", self._on_unmap)

        self._build_layout()
        self.root.after(100, self._poll_queue)

    def _build_layout(self):
        header = ttk.Label(self.root, text="Wink", font=("Segoe UI", 16, "bold"))
        header.pack(anchor="w", padx=16, pady=(16, 4))

        status_row = ttk.Frame(self.root)
        status_row.pack(anchor="w", fill="x", padx=16)
        self.status_dot = tk.Canvas(status_row, width=12, height=12, highlightthickness=0)
        self.status_dot.pack(side="left")
        self._dot = self.status_dot.create_oval(2, 2, 10, 10, fill="#969696", outline="")
        self.status_var = tk.StringVar(value="Starting...")
        ttk.Label(status_row, textvariable=self.status_var).pack(side="left", padx=(8, 0))

        ttk.Label(
            self.root,
            text="Hold your hotkey while watching video in OBS's captured window to record.",
            foreground="#666666", wraplength=380, justify="left",
        ).pack(anchor="w", padx=16, pady=(6, 0))

        ttk.Separator(self.root).pack(fill="x", padx=16, pady=16)

        ttk.Label(
            self.root,
            text="Settings (hotkey, OBS connection, Anki fields) live in config.json for now\n"
                 "-- an in-app settings screen is planned but not built yet.",
            foreground="#666666", justify="left",
        ).pack(anchor="w", padx=16)

        ttk.Label(
            self.root,
            text="Closing or minimizing this window sends Wink to the tray -- it keeps\n"
                 "running. Use the tray icon's menu to reopen this window or quit.",
            foreground="#999999", justify="left",
        ).pack(anchor="w", padx=16, pady=(16, 8), side="bottom")

    def set_status(self, state):
        text = STATUS_TEXT.get(state, state)
        color = STATUS_COLOR.get(state, "#969696")
        self.status_var.set(text)
        self.status_dot.itemconfig(self._dot, fill=color)

    # -- thread-safe entry points (call from any thread) --------------------

    def push_state(self, state):
        self._queue.put(("state", state))

    def request_show(self):
        self._queue.put(("show", None))

    def request_quit(self):
        self._queue.put(("quit", None))

    # -- Tk-thread-only internals --------------------------------------------

    def _poll_queue(self):
        try:
            while True:
                kind, payload = self._queue.get_nowait()
                if kind == "state":
                    self.set_status(payload)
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
