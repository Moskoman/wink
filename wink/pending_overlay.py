"""
pending_overlay.py

A small always-on-top warning badge, pinned to the bottom-right corner of
the screen, that appears only when pending_attachments.py's queue is
non-empty -- i.e. at least one capture's automatic Anki attachment failed
even after capture_common._attach_with_retry's own retries were exhausted,
and is now waiting for the user to manually retry or discard it (see
pending_attachments.py's module docstring for the full design).

Deliberately NOT click-through (unlike capture_overlay.py's status dots --
see its docstring for why THAT one needs to be) -- this badge exists
specifically to be clicked, so clicking anywhere on it opens the pending
re-insertion dialog (see pending_dialog.py). Positioned at the bottom-right
of the screen rather than inside Wink's own window, since Wink spends most
of its time minimized to the tray (see window.py) and a failed capture is
exactly the kind of thing that shouldn't go unnoticed just because the
window happens to be hidden at the moment.

Thread-safety: exactly like CaptureOverlay, only ever touched from the Tk
thread. WinkWindow.push_pending_changed() is the thread-safe entry point
background threads (ffmpeg_capture.Recorder, via its on_pending_change
callback) actually call; it just queues a message that _poll_queue
dequeues and turns into a call to this class's set_count().
"""

import logging
import tkinter as tk

logger = logging.getLogger("wink")

BADGE_SIZE = 44
MARGIN = 16

BG_COLOR = "#e5a000"     # amber -- a recoverable warning, not the red used for an active failure elsewhere in the app
BG_HOVER = "#f5b514"
FG_COLOR = "#1e1e1e"
BORDER_COLOR = "#c98600"
COUNT_BADGE_COLOR = "#c0392b"


class PendingOverlay:
    """Hidden by default; call set_count(n) whenever the pending queue's
    size might have changed -- window.py does this once at startup (after
    loading whatever's already queued from a previous session) and again
    every time Recorder reports a newly-queued or resolved entry via
    on_pending_change."""

    def __init__(self, parent, on_click):
        self._on_click = on_click
        self._count = 0

        self.win = tk.Toplevel(parent)
        self.win.overrideredirect(True)
        self.win.attributes("-topmost", True)
        self.win.withdraw()  # hidden until the first set_count(n > 0)

        self.canvas = tk.Canvas(
            self.win, width=BADGE_SIZE, height=BADGE_SIZE, highlightthickness=0, bg=BG_COLOR, cursor="hand2",
        )
        self.canvas.pack()
        self._draw()

        self.canvas.bind("<Button-1>", lambda _e: self._on_click())
        self.canvas.bind("<Enter>", lambda _e: self.canvas.config(bg=BG_HOVER))
        self.canvas.bind("<Leave>", lambda _e: self.canvas.config(bg=BG_COLOR))

    def _draw(self):
        """Draws the static "!" badge once, plus a small count sub-badge
        (top-right of the main circle) that set_count() toggles and
        retextes rather than redrawing from scratch every time."""
        self.canvas.delete("all")
        self.canvas.create_oval(2, 2, BADGE_SIZE - 2, BADGE_SIZE - 2, fill=BG_COLOR, outline=BORDER_COLOR, width=2)

        cx, cy = BADGE_SIZE / 2, BADGE_SIZE / 2 - 2
        self.canvas.create_line(cx, cy - 10, cx, cy + 4, fill=FG_COLOR, width=4, capstyle="round")
        self.canvas.create_oval(cx - 2.2, cy + 9, cx + 2.2, cy + 13.4, fill=FG_COLOR, outline="")

        # Count sub-badge -- only actually shown (see set_count) once
        # there's more than one pending item; a single one is already
        # fully conveyed by the "!" alone.
        badge_r = 9
        bx, by = BADGE_SIZE - badge_r - 1, badge_r + 1
        self._count_badge = self.canvas.create_oval(
            bx - badge_r, by - badge_r, bx + badge_r, by + badge_r,
            fill=COUNT_BADGE_COLOR, outline=BG_COLOR, width=2, state="hidden",
        )
        self._count_text = self.canvas.create_text(
            bx, by, text="", fill="#ffffff", font=("Segoe UI", 8, "bold"), state="hidden",
        )

    def _position(self):
        self.win.update_idletasks()
        screen_w = self.win.winfo_screenwidth()
        screen_h = self.win.winfo_screenheight()
        x = screen_w - BADGE_SIZE - MARGIN
        y = screen_h - BADGE_SIZE - MARGIN
        self.win.geometry(f"{BADGE_SIZE}x{BADGE_SIZE}+{x}+{y}")

    def set_count(self, count):
        """Tk-thread only -- see this module's docstring. count <= 0
        hides the badge entirely; otherwise shows it (positioning it
        fresh each time, in case screen resolution changed since it was
        last shown) with the count sub-badge visible only once there's
        more than one pending item."""
        self._count = count
        if count <= 0:
            self.win.withdraw()
            return

        state = "normal" if count > 1 else "hidden"
        self.canvas.itemconfig(self._count_badge, state=state)
        self.canvas.itemconfig(self._count_text, text=(str(count) if count < 10 else "9+"), state=state)

        self._position()
        self.win.deiconify()
        self.win.lift()
