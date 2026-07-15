"""
tray.py

System tray icon + menu. Wink's main UI lives in a window (window.py); the
tray icon is always present alongside it as a persistent status indicator
and control surface, so recording status is visible even when the window
is hidden. Runs on its own background thread (see wink.py) -- fine on
Windows, where the tray backend doesn't require the main thread the way
macOS's does.
"""

import colorsys
import logging
import os
import pathlib
import subprocess
import sys

from PIL import Image, ImageDraw
import pystray

logger = logging.getLogger("wink")

STATE_COLORS = {
    "disconnected": (150, 150, 150),   # grey  -- not connected to OBS yet
    "idle": (0, 150, 136),             # teal  -- connected, ready
    "recording": (211, 47, 47),        # red   -- recording now
    "processing": (245, 166, 35),      # amber -- converting/uploading
}

# The live tray icon renders at a small size (16-32px depending on Windows
# display scaling) -- handing pystray the full 256px logo and letting it
# (or Windows) scale down at render time produced visibly jagged edges,
# since that scaling step isn't guaranteed to use a smooth filter. Instead
# we downscale to this size ourselves with Lanczos resampling before
# handing the image off, so the edge antialiasing is already baked in and
# whatever scaling happens after that has much less distance to travel.
TRAY_ICON_SIZE = 64

try:
    _LANCZOS = Image.Resampling.LANCZOS
except AttributeError:  # Pillow < 9.1
    _LANCZOS = Image.LANCZOS


def _resource_base_dir():
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return pathlib.Path(sys._MEIPASS)
    return pathlib.Path(__file__).resolve().parent


# Wink's real logo (a solid-color circle, a lighter inner circle of the
# same hue, and a white "wink" mark) -- same _resource_base_dir pattern
# capture_overlay.py uses for its GIF assets, so this resolves correctly
# both in dev mode and from a frozen exe. build.py bundles wink/assets/
# in via --add-data whenever it exists, so this ships with dist/Wink.exe
# automatically.
LOGO_PATH = _resource_base_dir() / "assets" / "logo.png"
_logo_cache = "unset"  # sentinel distinct from None, so a genuine "missing" result is only logged once


def _load_logo():
    global _logo_cache
    if _logo_cache != "unset":
        return _logo_cache
    img = None
    if LOGO_PATH.exists():
        try:
            img = Image.open(LOGO_PATH).convert("RGBA")
        except Exception as e:
            logger.warning("Could not load Wink's logo at %s: %s", LOGO_PATH, e)
            img = None
    _logo_cache = img
    return img


def _recolor_logo(logo, target_rgb):
    """Retints `logo` to `target_rgb`: every pixel's hue is replaced with
    the target's hue, and saturation is rescaled so the logo's peak
    saturation lands on the target's saturation (value is left alone).
    Rescaling saturation, not just swapping hue, matters for the grey
    "disconnected" state specifically -- grey is achromatic (R=G=B), so
    it has no real hue at all, and a pure hue-swap would leave the
    original pink's full saturation in place and render disconnected as
    red instead of grey. Scaling saturation down to ~0 for that state
    desaturates the icon properly instead.

    The logo's white "wink" mark already has near-zero saturation, so
    scaling it (by any factor) keeps it at ~0 -- it stays white regardless
    of state. The two-tone circle (a solid color plus a lighter inner
    shade of that same color, which is mostly a saturation difference)
    keeps that same relative two-tone relationship after rescaling. This
    is what lets one source image serve as every tray state color instead
    of needing four separately-authored variants."""
    r, g, b = [c / 255.0 for c in target_rgb]
    target_h, target_s, _ = colorsys.rgb_to_hsv(r, g, b)
    h, s, v = logo.convert("RGB").convert("HSV").split()
    _, max_s = s.getextrema()
    scale = (target_s * 255.0 / max_s) if max_s > 0 else 0.0
    new_s = s.point(lambda p: min(255, int(p * scale)))
    new_h = Image.new("L", h.size, int(round(target_h * 255)))
    recolored = Image.merge("HSV", (new_h, new_s, v)).convert("RGB")
    recolored.putalpha(logo.split()[3])
    return recolored


def build_icon_image(state):
    """The live tray icon -- Wink's logo, retinted to `state`'s color so
    the tray keeps signalling connection/recording status at a glance
    (grey/teal/red/amber), exactly like the icon did before the real logo
    existed. Falls back to a simple drawn placeholder if the logo asset
    isn't available for some reason, so the tray icon is never just
    missing."""
    color = STATE_COLORS.get(state, STATE_COLORS["idle"])
    logo = _load_logo()
    if logo is not None:
        recolored = _recolor_logo(logo, color)
        return recolored.resize((TRAY_ICON_SIZE, TRAY_ICON_SIZE), _LANCZOS)

    size = TRAY_ICON_SIZE
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    draw.ellipse([4, 4, size - 4, size - 4], fill=color)
    # A simple "winking" mark (one open eye, one closed) so the icon reads
    # as Wink's own mark at tray size even without the logo asset.
    eye_y = size * 0.42
    draw.ellipse([size * 0.28, eye_y, size * 0.40, eye_y + size * 0.10], fill=(255, 255, 255, 255))
    draw.line([size * 0.60, eye_y + size * 0.05, size * 0.72, eye_y + size * 0.05], fill=(255, 255, 255, 255), width=3)
    return img


def build_app_icon_image():
    """Wink's static brand mark at its own natural color -- used for the
    packaged exe's file icon (see build.py's build_icon()), which
    represents the app itself rather than any live connection/recording
    state, unlike build_icon_image(state) above. Falls back to the same
    idle-colored placeholder if the logo asset isn't available."""
    logo = _load_logo()
    if logo is not None:
        return logo
    return build_icon_image("idle")


class TrayIcon:
    """`window` must provide request_show() and request_quit() (both
    thread-safe -- see window.py); `recorder` provides .connected /
    .is_recording for the status line."""

    def __init__(self, window, recorder, log_path, version):
        self.window = window
        self.recorder = recorder
        self.log_path = log_path
        self.version = version
        self.icon = pystray.Icon(
            "wink",
            build_icon_image("idle" if recorder.connected else "disconnected"),
            f"Wink v{version}",
            menu=self._build_menu(),
        )

    def _build_menu(self):
        return pystray.Menu(
            pystray.MenuItem(f"Wink v{self.version}", None, enabled=False),
            pystray.MenuItem(lambda item: self._status_label(), None, enabled=False),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Open Wink", self._on_open, default=True),
            pystray.MenuItem("Restart OBS Connection", self._on_restart_obs),
            pystray.MenuItem("Open Console (live log)", self._on_open_console),
            pystray.MenuItem("Open Config Folder", self._on_open_config_folder),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Quit", self._on_quit),
        )

    def _status_label(self):
        if not self.recorder.connected:
            return "Status: not connected to OBS"
        if self.recorder.is_recording:
            return "Status: recording..."
        return "Status: idle"

    def set_state(self, state):
        try:
            self.icon.icon = build_icon_image(state)
        except Exception as e:
            logger.warning("Could not update tray icon: %s", e)

    def _on_open(self, icon, item):
        self.window.request_show()

    def _on_restart_obs(self, icon, item):
        logger.info("Restarting OBS connection (from tray menu)...")
        self.recorder.connect()

    def _on_open_console(self, icon, item):
        if sys.platform != "win32":
            logger.warning("Open Console is only implemented for Windows right now.")
            return
        try:
            subprocess.Popen(
                ["powershell", "-NoExit", "-Command",
                 f"Get-Content -Path '{self.log_path}' -Wait -Tail 100"],
                creationflags=subprocess.CREATE_NEW_CONSOLE,
            )
        except Exception as e:
            logger.error("Could not open a console window: %s", e)

    def _on_open_config_folder(self, icon, item):
        folder = str(self.log_path.parent)
        try:
            if sys.platform == "win32":
                os.startfile(folder)
            else:
                subprocess.Popen(["xdg-open", folder])
        except Exception as e:
            logger.error("Could not open config folder: %s", e)

    def _on_quit(self, icon, item):
        logger.info("Quitting Wink (from tray menu).")
        self.window.request_quit()

    def run(self):
        self.icon.run()

    def stop(self):
        try:
            self.icon.stop()
        except Exception:
            pass
