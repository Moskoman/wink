"""
capture_overlay.py

A small always-on-top, click-through overlay pinned to the top-left of
the screen with three indicator dots -- Video, Audio, Screenshot, left to
right (matching the order hotkeys are listed everywhere else in the app:
Settings' hotkey section, the main window's hint text, etc.).

Each dot is invisible until its capture type is actually doing something,
then cycles through up to four states as that capture progresses:

  capturing  -- red pulsing dot. Video/Audio: while the hotkey is held
                and OBS is recording. Screenshot: the brief moment the
                GetSourceScreenshot request is in flight.
  processing -- amber spinning ring. ffmpeg encode/extraction (video,
                audio) or the AnkiConnect upload (all three).
  success    -- green dot with a checkmark. Lingers for
                SUCCESS_LINGER_MS then clears itself automatically.
  error      -- red dot with an X. Lingers for ERROR_LINGER_MS then
                clears itself automatically.

Placeholder graphics for now, per request -- everything here is drawn
with plain Canvas primitives rather than actual GIF files. The public
surface is just set_state(capture_type, state), so swapping in real
animated GIFs later (Pillow's ImageSequence.Iterator to pull frames, a
Label instead of these Canvas draws) only touches this file -- nothing
about how obs_client.py or window.py call in needs to change.

Thread-safety: exactly like WinkWindow, nothing here is safe to touch
from a background thread directly. WinkWindow owns the actual queueing
(push_capture_state() feeds the same queue.Queue as push_state()/
push_error()) and only ever calls CaptureOverlay.set_state() from the Tk
thread, after dequeuing.

Windows-only overlay: -transparentcolor (color-key transparency, a real
Tk attribute on Windows) is what lets the desktop/whatever's behind show
through everywhere except the dots themselves, and the click-through
trick below is Win32-specific. On other platforms the window still works,
it just won't be see-through (a rare case in practice -- Wink as a whole
is Windows-only, per _fix_taskbar_visibility/_force_foreground in
window.py already being Windows-specific).
"""

import logging
import math
import sys
import tkinter as tk

logger = logging.getLogger("wink")

SLOT_ORDER = ("video", "audio", "screenshot")

DOT_SIZE = 28
DOT_GAP = 12
MARGIN = 14

# Arbitrary, unlikely-to-collide color used as the transparency key --
# anywhere this exact color is drawn (i.e. the untouched background)
# becomes see-through; the dots themselves use real colors so only they
# show. Trade-off vs. true per-pixel alpha (WS_EX_LAYERED +
# UpdateLayeredWindow): a hard cutoff with a little edge aliasing on the
# circles rather than smooth anti-aliasing -- fine for a placeholder.
BG_TRANSPARENT_KEY = "#010203"

CAPTURING_COLOR = "#e53935"
PROCESSING_COLOR = "#f5a623"
PROCESSING_TRACK_COLOR = "#5a4020"
SUCCESS_COLOR = "#43a047"
ERROR_COLOR = "#e53935"
CHECK_COLOR = "#ffffff"

SUCCESS_LINGER_MS = 2300
ERROR_LINGER_MS = 2300

PULSE_PERIOD_MS = 900   # capturing dot: one full pulse in/out
SPIN_PERIOD_MS = 900    # processing ring: one full rotation
ANIM_FRAME_MS = 40      # ~25fps for both animations


class CaptureOverlay:
    def __init__(self, parent):
        self.win = tk.Toplevel(parent)
        self.win.overrideredirect(True)
        self.win.attributes("-topmost", True)
        self.win.configure(bg=BG_TRANSPARENT_KEY)

        width = MARGIN * 2 + DOT_SIZE * 3 + DOT_GAP * 2
        height = MARGIN * 2 + DOT_SIZE
        self.win.geometry(f"{width}x{height}+0+0")

        self.canvas = tk.Canvas(self.win, width=width, height=height, highlightthickness=0, bg=BG_TRANSPARENT_KEY)
        self.canvas.pack()

        self._slots = {}
        for i, capture_type in enumerate(SLOT_ORDER):
            x0 = MARGIN + i * (DOT_SIZE + DOT_GAP)
            y0 = MARGIN
            self._slots[capture_type] = {
                "bbox": (x0, y0, x0 + DOT_SIZE, y0 + DOT_SIZE),
                "state": None,
                "anim_job": None,
                "linger_job": None,
                "items": [],  # canvas item ids currently drawn for this slot -- cleared before every redraw
            }

        # Transparency + click-through are set up together in one Win32
        # call rather than Tk's own "-transparentcolor" attribute followed
        # by a separate SetWindowLongW -- doing it in two steps (tried in
        # v0.213) was the actual bug: SetWindowLongW to add
        # WS_EX_TRANSPARENT for click-through was silently discarding the
        # color-key transparency Tk had just set up, leaving the window
        # opaque again. See _apply_transparency_and_clickthrough's
        # docstring for the full explanation.
        self.win.update_idletasks()
        _apply_transparency_and_clickthrough(self.win, BG_TRANSPARENT_KEY)

    def set_state(self, capture_type, state):
        """state is one of "capturing"/"processing"/"success"/"error", or
        None to clear the slot immediately. Tk-thread only -- see this
        module's docstring."""
        slot = self._slots.get(capture_type)
        if slot is None:
            logger.warning("CaptureOverlay: unknown capture type %r", capture_type)
            return

        # A new state always supersedes whatever this slot was doing --
        # e.g. a fresh "capturing" arriving while an old "success" is
        # still lingering (screenshot fired again quickly) should cut
        # the linger short rather than fight over the same dot.
        self._cancel_slot_jobs(slot)
        self._clear_slot_canvas(slot)
        slot["state"] = state

        if state == "capturing":
            self._animate_pulse(capture_type, slot, 0)
        elif state == "processing":
            self._animate_spin(capture_type, slot, 0)
        elif state == "success":
            self._draw_success(slot)
            slot["linger_job"] = self.win.after(SUCCESS_LINGER_MS, lambda: self.set_state(capture_type, None))
        elif state == "error":
            self._draw_error(slot)
            slot["linger_job"] = self.win.after(ERROR_LINGER_MS, lambda: self.set_state(capture_type, None))
        # state is None (or anything unrecognized) -- already cleared above, nothing further to draw.

    def _cancel_slot_jobs(self, slot):
        for key in ("anim_job", "linger_job"):
            if slot[key] is not None:
                try:
                    self.win.after_cancel(slot[key])
                except Exception:
                    pass
                slot[key] = None

    def _clear_slot_canvas(self, slot):
        for item_id in slot["items"]:
            self.canvas.delete(item_id)
        slot["items"] = []

    def _animate_pulse(self, capture_type, slot, tick):
        if slot["state"] != "capturing":
            return  # superseded by a later set_state() call -- stop rescheduling
        self._clear_slot_canvas(slot)
        x0, y0, x1, y1 = slot["bbox"]
        phase = (tick * ANIM_FRAME_MS % PULSE_PERIOD_MS) / PULSE_PERIOD_MS
        scale = 0.75 + 0.25 * abs(math.sin(phase * math.pi))
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        r = (DOT_SIZE / 2) * scale
        item = self.canvas.create_oval(cx - r, cy - r, cx + r, cy + r, fill=CAPTURING_COLOR, outline="")
        slot["items"] = [item]
        slot["anim_job"] = self.win.after(ANIM_FRAME_MS, lambda: self._animate_pulse(capture_type, slot, tick + 1))

    def _animate_spin(self, capture_type, slot, tick):
        if slot["state"] != "processing":
            return
        self._clear_slot_canvas(slot)
        x0, y0, x1, y1 = slot["bbox"]
        angle = (tick * ANIM_FRAME_MS % SPIN_PERIOD_MS) / SPIN_PERIOD_MS * 360
        track = self.canvas.create_oval(x0, y0, x1, y1, outline=PROCESSING_TRACK_COLOR, width=3)
        arc = self.canvas.create_arc(
            x0, y0, x1, y1, start=angle, extent=100, style="arc", outline=PROCESSING_COLOR, width=3
        )
        slot["items"] = [track, arc]
        slot["anim_job"] = self.win.after(ANIM_FRAME_MS, lambda: self._animate_spin(capture_type, slot, tick + 1))

    def _draw_success(self, slot):
        x0, y0, x1, y1 = slot["bbox"]
        dot = self.canvas.create_oval(x0, y0, x1, y1, fill=SUCCESS_COLOR, outline="")
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        check = self.canvas.create_line(
            cx - 6, cy, cx - 2, cy + 5, cx + 7, cy - 6,
            fill=CHECK_COLOR, width=2.5, capstyle="round", joinstyle="round",
        )
        slot["items"] = [dot, check]

    def _draw_error(self, slot):
        x0, y0, x1, y1 = slot["bbox"]
        dot = self.canvas.create_oval(x0, y0, x1, y1, fill=ERROR_COLOR, outline="")
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        r = DOT_SIZE * 0.22
        line1 = self.canvas.create_line(cx - r, cy - r, cx + r, cy + r, fill=CHECK_COLOR, width=2.5, capstyle="round")
        line2 = self.canvas.create_line(cx - r, cy + r, cx + r, cy - r, fill=CHECK_COLOR, width=2.5, capstyle="round")
        slot["items"] = [dot, line1, line2]


def _apply_transparency_and_clickthrough(win, key_color_hex):
    """Makes `win` both see-through (everywhere `key_color_hex` is drawn)
    and click-through (clicks pass to whatever's underneath) on Windows,
    via raw Win32 calls -- same direct ctypes approach as window.py's
    _force_foreground()/_fix_taskbar_visibility() (Tk has no
    cross-platform API for either of these).

    v0.213 tried to get transparency from Tk's own "-transparentcolor"
    attribute and click-through from a separate, later SetWindowLongW
    call. That's the wrong order: Tk's "-transparentcolor" works by
    calling SetWindowLongW (to add WS_EX_LAYERED) followed by
    SetLayeredWindowAttributes (to set the actual color key). A *second*,
    independent SetWindowLongW call afterward -- ours, adding
    WS_EX_TRANSPARENT for click-through -- silently discards whatever
    SetLayeredWindowAttributes had configured, leaving the window layered
    but with no color key at all, which Windows then renders as a plain
    opaque window instead of a transparent one. Hence the solid black
    square instead of just the dots.

    The fix is to never let Tk touch this window's layered attributes at
    all: do the whole sequence ourselves, in the order that actually
    sticks -- one SetWindowLongW call that sets WS_EX_LAYERED |
    WS_EX_TRANSPARENT together, followed by SetLayeredWindowAttributes
    with the color key, called *after* that style change rather than
    before it.

    Best-effort -- if this fails (non-Windows, or something unexpected),
    falls back to Tk's own "-transparentcolor" so the window is at least
    functional, just not click-through."""
    if sys.platform != "win32":
        try:
            win.attributes("-transparentcolor", key_color_hex)
        except tk.TclError:
            logger.warning("This Tk build doesn't support -transparentcolor -- overlay won't be see-through.")
        return
    try:
        import ctypes

        win.update_idletasks()
        GWL_EXSTYLE = -20
        WS_EX_LAYERED = 0x00080000
        WS_EX_TRANSPARENT = 0x00000020
        LWA_COLORKEY = 0x00000001

        user32 = ctypes.windll.user32
        hwnd = win.winfo_id()

        style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        user32.SetWindowLongW(hwnd, GWL_EXSTYLE, style | WS_EX_LAYERED | WS_EX_TRANSPARENT)

        # COLORREF is 0x00BBGGRR (byte order reversed from the usual
        # "#RRGGBB" hex Tk/HTML use).
        hexcolor = key_color_hex.lstrip("#")
        r, g, b = int(hexcolor[0:2], 16), int(hexcolor[2:4], 16), int(hexcolor[4:6], 16)
        colorref = r | (g << 8) | (b << 16)

        # Called *after* SetWindowLongW above, deliberately -- see this
        # function's docstring for why that order is what actually makes
        # the transparency stick instead of getting silently discarded.
        if not user32.SetLayeredWindowAttributes(hwnd, colorref, 0, LWA_COLORKEY):
            logger.warning("SetLayeredWindowAttributes failed (error=%s) -- overlay may render opaque.", ctypes.get_last_error())
    except Exception as e:
        logger.warning("Could not set up capture overlay transparency/click-through: %s", e)
