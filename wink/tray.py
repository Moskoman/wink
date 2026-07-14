"""
tray.py

System tray icon + menu. Wink's main UI lives in a window (window.py); the
tray icon is always present alongside it as a persistent status indicator
and control surface, so recording status is visible even when the window
is hidden. Runs on its own background thread (see wink.py) -- fine on
Windows, where the tray backend doesn't require the main thread the way
macOS's does.
"""

import logging
import os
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


def build_icon_image(state):
    color = STATE_COLORS.get(state, STATE_COLORS["idle"])
    size = 64
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    draw.ellipse([4, 4, size - 4, size - 4], fill=color)
    # A simple "winking" mark (one open eye, one closed) so the icon reads
    # as Wink's own mark at tray size without a bundled font/logo asset.
    eye_y = size * 0.42
    draw.ellipse([size * 0.28, eye_y, size * 0.40, eye_y + size * 0.10], fill=(255, 255, 255, 255))
    draw.line([size * 0.60, eye_y + size * 0.05, size * 0.72, eye_y + size * 0.05], fill=(255, 255, 255, 255), width=3)
    return img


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
