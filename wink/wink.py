#!/usr/bin/env python3
"""
wink.py

Wink -- push-to-talk video capture via OBS -> Anki.

Hold a global hotkey to start an OBS recording, release to stop it, then the
resulting clip is pushed into Anki (via AnkiConnect) as a [sound:...] tag on
the most recently modified note.

Why this exists: some sites (DRM-protected streams like Crunchyroll) block
in-browser frame capture at the GPU level. OBS's window/screen capture can
still see real frames there (typically once hardware acceleration is turned
off in the browser), and a global OS-level hotkey can't be stolen by a page's
own JavaScript the way an in-page listener can.

OBS can be left recording in any format (e.g. MKV, if other tooling depends
on that) -- this script converts a copy to WebM (VP9/Opus) via ffmpeg before
sending it to Anki, and never touches the original recording.

Runs windowed: a status window opens on launch (settings and other
functionality will grow here over time), with a system tray icon alongside
it for live status and quick access. Closing or minimizing the window sends
Wink to the tray instead of exiting -- use the tray menu to reopen it or
quit for real. This module just wires the pieces together; see config.py,
obs_client.py, media.py, anki_client.py, tray.py and window.py for the
actual logic.

Setup: see README.md in this folder.
"""

import logging
import threading

import keyboard

from config import load_config
from logging_setup import configure_logging, LOG_PATH
from obs_client import Recorder
from tray import TrayIcon
from window import WinkWindow

# Bump the last number (x.yyy) any time this script changes, so the version
# shown in the window/tray always tells you exactly what's running.
__version__ = "0.200"


def main():
    logger = configure_logging()
    logger.info("Wink v%s starting.", __version__)

    cfg = load_config()
    if cfg.get("_first_run"):
        logger.warning(
            "First run -- created a default config.json. Use 'Open Config Folder' from the "
            "tray menu to set your obs_password, then 'Restart OBS Connection'."
        )

    window = WinkWindow(__version__)
    recorder = Recorder(cfg, on_state_change=window.push_state)
    tray_icon = TrayIcon(window, recorder, LOG_PATH, __version__)

    # Recorder was wired to update the window directly above; now that the
    # tray icon exists too, broadcast state changes to both.
    notify_window = recorder.on_state_change

    def broadcast_state(state):
        notify_window(state)
        tray_icon.set_state(state)

    recorder.on_state_change = broadcast_state
    broadcast_state("idle" if recorder.connected else "disconnected")

    hk = cfg["hotkey"]

    def modifiers_held():
        return (
            keyboard.is_pressed("ctrl") == hk["ctrl"]
            and keyboard.is_pressed("alt") == hk["alt"]
            and keyboard.is_pressed("shift") == hk["shift"]
        )

    def on_key_press(_event):
        if modifiers_held():
            recorder.start()

    def on_key_release(_event):
        recorder.stop()

    keyboard.on_press_key(hk["key"], on_key_press, suppress=False)
    keyboard.on_release_key(hk["key"], on_key_release, suppress=False)

    combo_label = "+".join(
        filter(
            None,
            [
                "Ctrl" if hk["ctrl"] else "",
                "Alt" if hk["alt"] else "",
                "Shift" if hk["shift"] else "",
                hk["key"].upper(),
            ],
        )
    )
    logger.info("Hotkey armed: hold %s to record, release to stop and send to Anki.", combo_label)

    tray_thread = threading.Thread(target=tray_icon.run, daemon=True)
    tray_thread.start()

    window.mainloop()  # blocks on the main thread until Quit is chosen

    logger.info("Shutting down.")
    tray_icon.stop()


if __name__ == "__main__":
    main()
