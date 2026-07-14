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

Runs windowed: a dark-themed status window opens on launch, with a system
tray icon alongside it for live status and quick access. Closing or
minimizing the window sends Wink to the tray instead of exiting -- use the
tray menu to reopen it or quit for real. Settings (OBS connection, Anki
fields, hotkey) are editable from the window itself now -- no more hand-
editing config.json for day-to-day changes. This module just wires the
pieces together; see config.py, obs_client.py, media.py, anki_client.py,
tray.py and window.py for the actual logic.

Setup: see README.md in this folder.
"""

import logging
import threading

import keyboard

import config
from logging_setup import configure_logging, LOG_PATH
from obs_client import Recorder
from tray import TrayIcon
from window import WinkWindow

# Bump the last number (x.yyy) any time this script changes, so the version
# shown in the window/tray always tells you exactly what's running.
__version__ = "0.202"

_hotkey_lock = threading.Lock()


def main():
    logger = configure_logging()
    logger.info("Wink v%s starting.", __version__)

    cfg = config.load_config()
    if cfg.get("_first_run"):
        logger.warning(
            "First run -- created a default config.json. Open Settings from the window to set your "
            "obs_password, then Wink will reconnect automatically."
        )

    window = WinkWindow(__version__, cfg)
    recorder = Recorder(cfg, on_state_change=window.push_state, on_card_sent=lambda: window.refresh_last_card(recorder.cfg))
    tray_icon = TrayIcon(window, recorder, LOG_PATH, __version__)

    # Recorder was wired to update the window directly above; now that the
    # tray icon exists too, broadcast state changes to both.
    notify_window = recorder.on_state_change

    def broadcast_state(state):
        notify_window(state)
        tray_icon.set_state(state)

    recorder.on_state_change = broadcast_state
    broadcast_state("idle" if recorder.connected else "disconnected")

    def register_hotkey(cfg):
        """(Re)registers the global hold-to-record hotkey. Safe to call
        again after config changes -- unhooks everything first, since the
        `keyboard` library doesn't give us a clean single-hotkey swap and
        Wink is the only thing in this process using global hooks anyway."""
        with _hotkey_lock:
            keyboard.unhook_all()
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

    def handle_settings_saved(new_cfg):
        logger.info("Settings saved from the window -- applying changes.")
        config.save_config(new_cfg)
        recorder.cfg = new_cfg
        register_hotkey(new_cfg)
        recorder.connect()
        window.refresh_last_card(new_cfg)

    window.on_settings_saved = handle_settings_saved

    register_hotkey(cfg)
    window.refresh_last_card(cfg)

    tray_thread = threading.Thread(target=tray_icon.run, daemon=True)
    tray_thread.start()

    window.mainloop()  # blocks on the main thread until Quit is chosen

    logger.info("Shutting down.")
    tray_icon.stop()


if __name__ == "__main__":
    main()
