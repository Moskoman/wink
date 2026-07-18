#!/usr/bin/env python3
"""
wink.py

Wink -- push-to-talk video/audio/screenshot capture, straight to Anki.

Four independent global hotkeys, all driven by ffmpeg_capture.Recorder
(ddagrab for video, PyAudioWPatch for WASAPI loopback audio -- no OBS
involved; see archive/obs-integration/ for the retired OBS-based
implementation this replaced):
  - Video:      hold to record, release to send. Attaches video + poster
                (+ audio, if an audio field is configured) to the most
                recently modified note.
  - Audio:      hold to record, release to send -- no video capture is
                started at all for this mode, only the extracted audio is
                attached; no video/poster.
  - Screenshot: press once, instantly. Works even mid-recording -- see
                ffmpeg_capture.Recorder.capture_screenshot()'s docstring.
                Replaces the poster on the most recently modified note.
  - Everything: hold to record, release to send -- same as Video, except
                the poster/picture comes from the 17th frame after the
                button was pressed rather than Video's 10th-frame
                default. One hotkey for "just capture all of it."

Video, audio, and everything share one Recorder and can't run
concurrently with each other -- see ffmpeg_capture.Recorder's
active_mode tracking. Screenshot doesn't touch that state at all, so it
works even mid-capture.

Why not just use the browser directly: some sites (DRM-protected streams
like Crunchyroll) block in-browser frame capture at the GPU level.
ddagrab's Desktop Duplication capture can still see real frames there,
and a global OS-level hotkey can't be stolen by a page's own JavaScript
the way an in-page listener can.

Runs windowed: a dark-themed status window opens on launch, with a system
tray icon alongside it for live status and quick access. Closing or
minimizing the window sends Wink to the tray instead of exiting -- use the
tray menu to reopen it or quit for real. Settings (Anki fields, all four
hotkeys) are editable from the window itself -- no more hand-editing
config.json for day-to-day changes. This module just wires the pieces
together; see config.py, ffmpeg_capture.py, media.py, anki_client.py,
tray.py and window.py for the actual logic.

If a capture's automatic Anki attachment ultimately fails (see
capture_common._attach_with_retry), it isn't just dropped -- it lands in
pending_attachments.py's persistent queue, and window.py shows a small
warning badge (pending_overlay.py) at the bottom-right of the screen so
it's noticeable even while the window is hidden in the tray. Clicking it
opens a dialog (pending_dialog.py) to manually retry or discard each one.
recorder.on_pending_change (wired below) is what tells the window to
refresh that badge live, without needing a restart.

Setup: see README.md in this folder.
"""

import logging
import os
import threading

import keyboard

import config
from ffmpeg_capture import Recorder
from logging_setup import configure_logging, LOG_PATH
from single_instance import SingleInstanceGuard
from tray import TrayIcon
from window import WinkWindow

# Auto-bumped by scripts/bump_version.py on every commit (see that
# script's docstring) -- not meant to be hand-edited day to day, though
# a deliberate manual jump is harmless if ever needed.
__version__ = "0.263"

_hotkey_lock = threading.Lock()


def _combo_label(hk):
    return "+".join(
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


def _hotkey_combo_string(hk):
    """Builds the "ctrl+shift+x" style combo string keyboard.add_hotkey
    expects, from Wink's own {"ctrl": bool, "alt": bool, "shift": bool,
    "key": str} hotkey dict (the shape ShortcutCapture/config.py use
    everywhere else)."""
    parts = []
    if hk["ctrl"]:
        parts.append("ctrl")
    if hk["alt"]:
        parts.append("alt")
    if hk["shift"]:
        parts.append("shift")
    parts.append(hk["key"])
    return "+".join(parts)


def register_hotkeys(cfg, recorder, logger):
    """(Re)registers all four global hotkeys against `recorder`. Safe to
    call again after config changes -- unhooks everything first, since
    the `keyboard` library doesn't give us a clean single-hotkey swap and
    Wink is the only thing in this process using global hooks anyway.

    Pulled out of main() as a top-level function (it used to be a nested
    closure capturing recorder/logger implicitly) specifically so it's
    unit-testable on its own -- see tests/test_wink.py, which stubs
    `keyboard` and a fake Recorder and asserts on exactly what gets
    registered, without needing to run the whole app (window, tray,
    mainloop) just to exercise this one piece of wiring.

    Registered via keyboard.add_hotkey(..., suppress=True) rather than
    the old on_press_key/on_release_key(..., suppress=False) + manual
    is_pressed() modifier-polling this used to do. suppress=True is what
    actually stops the physical keypress from reaching whatever window
    has OS focus once the exact combo matches -- without it, the key
    event still lands wherever focus is, e.g. a browser tab underneath,
    and a lot of custom (non-native) web video players treat ANY
    keydown/mousemove on the page as "user activity" and pop their
    controls bar back up mid-capture, even though the combo isn't bound
    to anything in the page itself. Critically, add_hotkey's suppression
    is scoped to the whole combo -- it only swallows the key when the
    configured modifiers are ALSO held -- not the bare key, so e.g. plain
    "x" typed anywhere else (without Wink's modifiers held) is untouched.
    This applies automatically to whatever combo is currently configured
    in Settings for each of the four hotkeys, not just the defaults.

    start()/stop()/capture_screenshot() still run on background threads
    rather than directly in the hotkey callback -- stop() can take a few
    seconds (ffmpeg encoding, plus any Anki-attach retries -- see
    capture_common._attach_with_retry), and blocking the hook thread for
    that long would delay every other hotkey, including the screenshot
    one, which is specifically meant to still work while a capture is
    being processed."""
    with _hotkey_lock:
        keyboard.unhook_all()

        def bind_recording_hotkey(mode, hk):
            combo = _hotkey_combo_string(hk)

            def on_press():
                threading.Thread(target=recorder.start, kwargs={"mode": mode}, daemon=True).start()

            def on_release():
                threading.Thread(target=recorder.stop, kwargs={"mode": mode}, daemon=True).start()

            keyboard.add_hotkey(combo, on_press, suppress=True, trigger_on_release=False)
            keyboard.add_hotkey(combo, on_release, suppress=True, trigger_on_release=True)
            logger.info("%s hotkey armed (suppressed): hold %s to record.", mode.capitalize(), _combo_label(hk))

        bind_recording_hotkey("video", cfg["hotkey_video"])
        bind_recording_hotkey("audio", cfg["hotkey_audio"])
        bind_recording_hotkey("everything", cfg["hotkey_everything"])

        # Screenshot is instant, not hold-to-record -- still debounced
        # against OS key-repeat so holding the key down doesn't fire it
        # repeatedly, only the first physical press does. add_hotkey's
        # own combo-tracking already avoids re-firing the press
        # callback on OS key-repeat in practice, but this stays as a
        # cheap, explicit belt-and-suspenders guard.
        shk = cfg["hotkey_screenshot"]
        shot_combo = _hotkey_combo_string(shk)
        screenshot_state = {"down": False}

        def on_shot_press():
            if screenshot_state["down"]:
                return
            screenshot_state["down"] = True
            threading.Thread(target=recorder.capture_screenshot, daemon=True).start()

        def on_shot_release():
            screenshot_state["down"] = False

        keyboard.add_hotkey(shot_combo, on_shot_press, suppress=True, trigger_on_release=False)
        keyboard.add_hotkey(shot_combo, on_shot_release, suppress=True, trigger_on_release=True)
        logger.info("Screenshot hotkey armed (suppressed): press %s to capture.", _combo_label(shk))


def main():
    logger = configure_logging()
    logger.info("Wink v%s starting.", __version__)

    # Checked before anything else touches config.json or global hotkeys
    # -- see single_instance.py's docstring for why running two instances
    # at once is genuinely dangerous, not just untidy.
    guard = SingleInstanceGuard()
    if guard.already_running:
        logger.warning("Another Wink instance is already running -- focusing it and exiting.")
        guard.notify_existing_instance()
        return

    cfg = config.load_config()
    if cfg.get("_first_run"):
        logger.warning("First run -- created a default config.json. Open Settings from the window to review it.")

    # On the feature/ui-overhaul branch the new PySide6 UI is the
    # default; WINK_OLD_UI=1 falls back to the Tkinter window (kept
    # fully working as the safety net until the overhaul ships).
    use_new_ui = os.environ.get("WINK_OLD_UI") != "1"
    if use_new_ui:
        from PySide6.QtWidgets import QApplication
        qt_app = QApplication([])
        qt_app.setQuitOnLastWindowClosed(False)
        from ui.main_window import MainWindow
        window = MainWindow(__version__, cfg, log_path=str(LOG_PATH))
    else:
        window = WinkWindow(__version__, cfg)

    recorder = Recorder(
        cfg,
        on_state_change=window.push_state,
        on_card_sent=lambda note_id: window.refresh_last_card(recorder.cfg, note_id=note_id),
        on_error=window.push_error,
        on_capture_state=window.push_capture_state,
        on_pending_change=window.push_pending_changed,
    )
    # The new UI has its own Qt tray icon built into MainWindow (with
    # Show / Open log / Quit); pystray only runs for the old window.
    tray_icon = None if use_new_ui else TrayIcon(window, recorder, LOG_PATH, __version__)

    # Recorder was wired to update the window directly above; now that the
    # tray icon exists too, broadcast state changes to both.
    notify_window = recorder.on_state_change

    def broadcast_state(state):
        notify_window(state)
        if tray_icon is not None:
            tray_icon.set_state(state)

    recorder.on_state_change = broadcast_state
    broadcast_state("idle")

    def handle_settings_saved(new_cfg):
        logger.info("Settings saved from the window -- applying changes.")
        config.save_config(new_cfg)
        recorder.cfg = new_cfg
        register_hotkeys(new_cfg, recorder, logger)
        window.refresh_last_card(new_cfg)

    window.on_settings_saved = handle_settings_saved

    register_hotkeys(cfg, recorder, logger)
    window.refresh_last_card(cfg)

    # First run (or WINK_ONBOARDING=1 to force it) -> open straight into
    # onboarding inside the same window; persist config when it finishes.
    force_onboarding = os.environ.get("WINK_ONBOARDING") == "1"
    if use_new_ui and (force_onboarding or not cfg.get("onboarding_complete")):
        def _onboarding_finished(new_cfg):
            config.save_config(new_cfg)
            recorder.cfg = new_cfg
            register_hotkeys(new_cfg, recorder, logger)
            logger.info("Onboarding complete -- config saved.")
        window.start_onboarding(on_finished=_onboarding_finished)

    # Now that window exists, start listening for a second launch asking
    # this instance to come to front (see single_instance.py's docstring).
    guard.start_listener(window.request_show)

    if tray_icon is not None:
        tray_thread = threading.Thread(target=tray_icon.run, daemon=True)
        tray_thread.start()

    window.mainloop()  # blocks on the main thread until Quit is chosen

    logger.info("Shutting down.")
    if tray_icon is not None:
        tray_icon.stop()
    guard.release()


if __name__ == "__main__":
    main()
