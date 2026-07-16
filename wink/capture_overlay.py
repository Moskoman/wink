"""
capture_overlay.py

A small always-on-top, click-through overlay pinned to the top-left of
the screen with three indicator dots -- Video, Audio, Screenshot, left to
right (matching the order hotkeys are listed everywhere else in the app:
Settings' hotkey section, the main window's hint text, etc.).

Each dot is invisible until its capture type is actually doing something,
then cycles through up to four states as that capture progresses:

  capturing  -- while the hotkey is held and ddagrab/WASAPI are
                recording (Video/Audio) or a screenshot capture is in
                flight (Screenshot). Shows a *per-type* icon -- video/audio/
                screenshot each get their own distinct animation here,
                since this is the one state where which of the three
                dots is lit actually matters visually, not just which
                slot it's in.
  processing -- ffmpeg encode/extraction (video, audio) or the
                AnkiConnect upload (all three). One shared icon
                regardless of which slot is showing it.
  success    -- one shared icon. Lingers for SUCCESS_LINGER_MS then
                clears itself automatically.
  error      -- one shared icon. Lingers for ERROR_LINGER_MS then
                clears itself automatically.

Real animated GIFs are supported per *identity* -- video/audio/screenshot
(only ever shown for the "capturing" state) plus processing/success/error
(shared across all three slots) -- six identities total. Each identity
has two phases: startup (plays once, start to finish, the moment its gif
first appears) and idle (loops forever after startup finishes, until the
state changes again). Drop files into ASSETS_DIR (see below) named
"{identity}_startup.gif" / "{identity}_idle.gif" and they're picked up
automatically, resized with bilinear resampling to fit DOT_SIZE -- no
code changes needed. Either phase missing for a given identity falls back
gracefully (see _load_gif_frames/_play_frames); every phase of every
identity missing falls all the way back to the original placeholder
Canvas drawing (pulsing dot/spinning ring/check/X), so the overlay is
always fully functional either way. The public surface every path uses
is just set_state(capture_type, state), so this fallback is invisible to
ffmpeg_capture.py/window.py.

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
import pathlib
import sys
import tkinter as tk

logger = logging.getLogger("wink")

SLOT_ORDER = ("video", "audio", "screenshot")

DOT_SIZE = 19  # ~2/3 of the original 28px
DOT_GAP = 12
MARGIN = 14

# Where real GIF assets live, if provided -- resolved against sys._MEIPASS
# (PyInstaller's extraction folder) when running as a frozen exe, or this
# file's own folder in dev mode, so the lookup works identically either
# way. build.py bundles this whole folder in via --add-data when it
# exists, so anything dropped in here before building ships with
# dist/Wink.exe automatically.
#
# Naming: "{identity}_{phase}.gif", where identity is one of "video",
# "audio", "screenshot" (capturing-state icons, one per capture type) or
# "processing", "success", "error" (shared icons), and phase is
# "startup" or "idle" -- see this module's docstring for what each
# means. Any square resolution works: frames are resized down to
# DOT_SIZE with bilinear resampling at load time, but authoring larger
# than the live render size (e.g. 128x128px) gives that downscale some
# headroom to stay crisp rather than looking soft, especially at higher
# Windows display-scaling percentages. Use standard single-color GIF
# transparency for the background (not real per-pixel alpha -- GIF
# doesn't support that) so it composites cleanly with the overlay's own
# color-key transparency.
def _resource_base_dir():
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return pathlib.Path(sys._MEIPASS)
    return pathlib.Path(__file__).resolve().parent


ASSETS_DIR = _resource_base_dir() / "assets" / "capture_gifs"

_gif_cache = {}  # (identity, phase) -> [(PhotoImage, frame_duration_ms), ...], or None once confirmed missing/unloadable


def _identity_for(capture_type, state):
    """Maps a (capture_type, state) pair to the GIF identity that should
    represent it. "capturing" is the one state where the specific
    capture type matters visually -- video/audio/screenshot each get
    their own icon -- so the slot's own capture_type IS the identity.
    Every other state (processing/success/error) is a shared icon
    regardless of which slot is showing it, so the state name itself is
    the identity."""
    return capture_type if state == "capturing" else state


def _load_gif_frames(identity, phase):
    """Loads and caches (once per identity+phase, for the process's
    lifetime) the frames for "{identity}_{phase}.gif" from ASSETS_DIR,
    each resized to DOT_SIZE with bilinear resampling. Returns None --
    and callers fall back to something else, see _play_frames/set_state
    -- if there's no file for it yet, Pillow isn't available, or the
    file fails to load; this is the expected, fully-supported state
    until real GIF assets are provided, not an error condition worth
    surfacing."""
    cache_key = (identity, phase)
    if cache_key in _gif_cache:
        return _gif_cache[cache_key]

    path = ASSETS_DIR / f"{identity}_{phase}.gif"
    frames = None
    if path.exists():
        try:
            from PIL import Image, ImageSequence, ImageTk

            try:
                resample = Image.Resampling.BILINEAR  # Pillow >= 9.1
            except AttributeError:
                resample = Image.BILINEAR  # older Pillow

            loaded = []
            with Image.open(path) as img:
                for frame in ImageSequence.Iterator(img):
                    duration = frame.info.get("duration") or ANIM_FRAME_MS
                    resized = frame.convert("RGBA").resize((DOT_SIZE, DOT_SIZE), resample)
                    loaded.append((ImageTk.PhotoImage(resized), duration))
            frames = loaded or None
        except Exception as e:
            logger.warning("Could not load capture overlay GIF %s: %s", path, e)
            frames = None

    _gif_cache[cache_key] = frames
    return frames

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
                "gif_photo_ref": None,  # keeps the current frame's PhotoImage alive -- Tk drops ones with no live ref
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

        # A real GIF pair for this identity (see ASSETS_DIR/_identity_for
        # above) always takes priority over the placeholder Canvas
        # drawing -- falls back automatically if neither phase has been
        # provided yet.
        identity = _identity_for(capture_type, state) if state else None
        startup_frames = _load_gif_frames(identity, "startup") if identity else None
        idle_frames = _load_gif_frames(identity, "idle") if identity else None

        if startup_frames or idle_frames:
            # Prefer starting with the startup phase (plays once, then
            # hands off to idle); if only an idle asset exists, just
            # start looping that directly.
            first_frames = startup_frames or idle_frames
            first_mode = "startup" if startup_frames else "idle"
            self._play_frames(capture_type, slot, state, first_frames, 0, first_mode, idle_frames)
        elif state == "capturing":
            self._animate_pulse(capture_type, slot, 0)
        elif state == "processing":
            self._animate_spin(capture_type, slot, 0)
        elif state == "success":
            self._draw_success(slot)
        elif state == "error":
            self._draw_error(slot)
        # state is None (or anything unrecognized) -- already cleared above, nothing further to draw.

        if state == "success":
            slot["linger_job"] = self.win.after(SUCCESS_LINGER_MS, lambda: self.set_state(capture_type, None))
        elif state == "error":
            slot["linger_job"] = self.win.after(ERROR_LINGER_MS, lambda: self.set_state(capture_type, None))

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

    def _play_frames(self, capture_type, slot, state, frames, index, mode, idle_frames):
        """Plays one frame of a real GIF then schedules the next,
        honoring each frame's own encoded duration (rather than the
        placeholder animations' fixed ANIM_FRAME_MS tick). Mirrors
        _animate_pulse/_animate_spin's "bail out if superseded" guard.

        `mode` is "startup" (plays `frames` once, start to finish, then
        automatically hands off to `idle_frames` on a loop -- or re-loops
        `frames` itself if no idle asset exists, so playback keeps going
        rather than freezing on the last startup frame) or "idle" (loops
        `frames` forever)."""
        if slot["state"] != state:
            return  # superseded by a later set_state() call -- stop rescheduling
        self._clear_slot_canvas(slot)
        x0, y0, x1, y1 = slot["bbox"]
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        photo, duration = frames[index]
        item = self.canvas.create_image(cx, cy, image=photo)
        slot["items"] = [item]
        slot["gif_photo_ref"] = photo

        next_index = index + 1
        if next_index < len(frames):
            slot["anim_job"] = self.win.after(
                duration, lambda: self._play_frames(capture_type, slot, state, frames, next_index, mode, idle_frames)
            )
        elif mode == "startup":
            loop_frames = idle_frames or frames
            slot["anim_job"] = self.win.after(
                duration, lambda: self._play_frames(capture_type, slot, state, loop_frames, 0, "idle", idle_frames)
            )
        elif len(frames) > 1:
            slot["anim_job"] = self.win.after(
                duration, lambda: self._play_frames(capture_type, slot, state, frames, 0, "idle", idle_frames)
            )
        # else: idle mode, single frame -- nothing further to schedule, stays static.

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
