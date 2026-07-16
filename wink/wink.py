#!/usr/bin/env python3
"""
wink.py

Wink -- push-to-talk video/audio/screenshot capture via OBS -> Anki.

Four independent global hotkeys:
  - Video:      hold to record, release to send. Attaches video + poster
                (+ audio, if an audio field is configured) to the most
                recently modified note.
  - Audio:      hold to record (same OBS recording mechanism as video),
                release to send -- but only the extracted audio is
                attached; no video/poster.
  - Screenshot: press once, instantly. Grabs a screenshot straight from
                OBS's current program scene (no recording involved) and
                sets it as the new poster on the most recently modified
                note, replacing whatever was there.
  - Everything: hold to record, release to send -- same as Video, except
                the poster/picture comes from the 17th frame after the
                button was pressed rather than Video's 10th-frame
                default. One hotkey for "just capture all of it."

Video, audio, and everything share one OBS recording (OBS only has one
recording output), so they can't run concurrently -- see
obs_client.Recorder's active_mode tracking. Screenshot doesn't touch
recording state at all, so it works even mid-capture.

A fifth, experimental hotkey (hotkey_test_ffmpeg) captures via
ffmpeg_capture.FfmpegAvCapture instead -- ddagrab (video) + PyAudioWPatch
(WASAPI loopback audio) rather than OBS, evaluated here side by side with
the OBS-based hotkeys above before any decision is made to actually
replace them. See ffmpeg_capture.py's module docstring for the full
design and its known limitations (naive AV sync, no audio-only/
everything equivalents yet).

Why OBS at all: some sites (DRM-protected streams like Crunchyroll) block
in-browser frame capture at the GPU level. OBS's window/screen capture can
still see real frames there (typically once hardware acceleration is
turned off in the browser), and a global OS-level hotkey can't be stolen
by a page's own JavaScript the way an in-page listener can.

Runs windowed: a dark-themed status window opens on launch, with a system
tray icon alongside it for live status and quick access. Closing or
minimizing the window sends Wink to the tray instead of exiting -- use the
tray menu to reopen it or quit for real. Settings (OBS connection, Anki
fields, all three hotkeys) are editable from the window itself -- no more
hand-editing config.json for day-to-day changes. This module just wires
the pieces together; see config.py, obs_client.py, media.py,
anki_client.py, tray.py and window.py for the actual logic.

Setup: see README.md in this folder.
"""

import logging
import threading

import keyboard

import config
import obs_bundle
from ffmpeg_capture import FfmpegAvCapture
from logging_setup import configure_logging, LOG_PATH
from obs_client import Recorder
from single_instance import SingleInstanceGuard
from tray import TrayIcon
from window import WinkWindow

# Auto-bumped by scripts/bump_version.py on every commit (see that
# script's docstring) -- not meant to be hand-edited day to day, though
# a deliberate manual jump is harmless if ever needed.
__version__ = "0.218"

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


def _maybe_start_bundled_obs(cfg, bundled_obs, logger):
    """If Settings has OBS connection mode set to "bundle" (currently only
    settable by hand-editing config.json -- the Settings UI toggle for
    this is a later phase, see docs/obs_bundle_roadmap.md), starts a
    Wink-managed portable OBS instance and overwrites cfg's obs_host/
    obs_port/obs_password *in memory* with its connection details before
    Recorder ever reads them. Deliberately does not call
    config.save_config() with these -- they're per-session (a fresh
    port+password every launch, see obs_bundle.BundledObs.start()), so
    persisting them would be pointless (invalid next run) and would stomp
    whatever the user's own "own install" fields hold if they switch
    modes later.

    If bundle mode is requested but start() fails (most likely: no
    portable OBS downloaded yet -- Phase 3 of the roadmap isn't built, so
    for now that means manually placing one at obs_bundle.BUNDLE_DIR),
    cfg is left as-is and Recorder.connect() simply fails the same way it
    would for any other bad connection details -- the right fallback
    without any special-casing needed here."""
    if cfg.get("obs_connection_mode") != "bundle":
        return
    result = bundled_obs.start()
    if result is None:
        logger.error(
            "OBS connection mode is 'bundle' but the bundled OBS could not be started -- see the "
            "warnings above. Falling back to whatever obs_host/obs_port/obs_password are currently set to."
        )
        return
    host, port, password = result
    cfg["obs_host"] = host
    cfg["obs_port"] = port
    cfg["obs_password"] = password


def register_hotkeys(cfg, recorder, logger, ffmpeg_test_capture=None):
    """(Re)registers all four global hotkeys against `recorder`, plus the
    experimental ffmpeg-test hotkey against `ffmpeg_test_capture` if one
    is given (main() always passes one; tests that don't care about it
    can omit it, since it's a no-op when None -- see tests/test_wink.py).
    Safe to call again after config changes -- unhooks everything first,
    since the `keyboard` library doesn't give us a clean single-hotkey
    swap and Wink is the only thing in this process using global hooks
    anyway.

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
    obs_client._attach_with_retry), and blocking the hook thread for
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

        if ffmpeg_test_capture is not None:
            ff_hk = cfg["hotkey_test_ffmpeg"]
            ff_combo = _hotkey_combo_string(ff_hk)
            # Debounced the same way the screenshot hotkey is (see
            # on_shot_press above) -- OS key-repeat otherwise re-fires the
            # press callback continuously while the combo is held, and
            # since ffmpeg_test_capture.start() is a no-op once already
            # recording, that was previously just log spam ("Already busy
            # (state=recording)" dozens of times a second), not a
            # functional bug -- but it drowned out real log output while
            # debugging capture failures.
            ff_state = {"down": False}

            def on_ff_press():
                if ff_state["down"]:
                    return
                ff_state["down"] = True
                threading.Thread(target=ffmpeg_test_capture.start, daemon=True).start()

            def on_ff_release():
                ff_state["down"] = False
                threading.Thread(target=ffmpeg_test_capture.stop, daemon=True).start()

            keyboard.add_hotkey(ff_combo, on_ff_press, suppress=True, trigger_on_release=False)
            keyboard.add_hotkey(ff_combo, on_ff_release, suppress=True, trigger_on_release=True)
            logger.info(
                "ffmpeg-test hotkey armed (suppressed): hold %s to record via ddagrab+PyAudioWPatch instead of OBS.",
                _combo_label(ff_hk),
            )


def main():
    logger = configure_logging()
    logger.info("Wink v%s starting.", __version__)

    # Checked before anything else touches config.json, OBS, or global
    # hotkeys -- see single_instance.py's docstring for why running two
    # instances at once is genuinely dangerous, not just untidy.
    guard = SingleInstanceGuard()
    if guard.already_running:
        logger.warning("Another Wink instance is already running -- focusing it and exiting.")
        guard.notify_existing_instance()
        return

    cfg = config.load_config()
    if cfg.get("_first_run"):
        logger.warning(
            "First run -- created a default config.json. Open Settings from the window to set your "
            "obs_password, then Wink will reconnect automatically."
        )

    window = WinkWindow(__version__, cfg)

    bundled_obs = obs_bundle.BundledObs()
    _maybe_start_bundled_obs(cfg, bundled_obs, logger)

    recorder = Recorder(
        cfg,
        on_state_change=window.push_state,
        on_card_sent=lambda note_id: window.refresh_last_card(recorder.cfg, note_id=note_id),
        on_error=window.push_error,
        on_capture_state=window.push_capture_state,
    )
    tray_icon = TrayIcon(window, recorder, LOG_PATH, __version__)

    # Recorder was wired to update the window directly above; now that the
    # tray icon exists too, broadcast state changes to both.
    notify_window = recorder.on_state_change

    def broadcast_state(state):
        notify_window(state)
        tray_icon.set_state(state)

    recorder.on_state_change = broadcast_state
    broadcast_state("idle" if recorder.connected else "disconnected")

    # Experimental ddagrab+PyAudioWPatch capture path, on its own
    # dedicated hotkey -- see ffmpeg_capture.py's module docstring.
    # Constructed after tray_icon/broadcast_state exist so it can share
    # the exact same status surfaces recorder uses directly, without
    # needing the notify_window indirection recorder needed above (that
    # was only necessary because recorder is built before tray_icon
    # exists).
    ffmpeg_test_capture = FfmpegAvCapture(
        cfg,
        on_state_change=broadcast_state,
        on_card_sent=lambda note_id: window.refresh_last_card(ffmpeg_test_capture.cfg, note_id=note_id),
        on_error=window.push_error,
        on_capture_state=window.push_capture_state,
    )

    def handle_settings_saved(new_cfg):
        logger.info("Settings saved from the window -- applying changes.")
        config.save_config(new_cfg)
        recorder.cfg = new_cfg
        ffmpeg_test_capture.cfg = new_cfg
        register_hotkeys(new_cfg, recorder, logger, ffmpeg_test_capture=ffmpeg_test_capture)
        recorder.connect()
        window.refresh_last_card(new_cfg)

    window.on_settings_saved = handle_settings_saved

    register_hotkeys(cfg, recorder, logger, ffmpeg_test_capture=ffmpeg_test_capture)
    window.refresh_last_card(cfg)

    # Now that window exists, start listening for a second launch asking
    # this instance to come to front (see single_instance.py's docstring).
    guard.start_listener(window.request_show)

    tray_thread = threading.Thread(target=tray_icon.run, daemon=True)
    tray_thread.start()

    window.mainloop()  # blocks on the main thread until Quit is chosen

    logger.info("Shutting down.")
    tray_icon.stop()
    bundled_obs.stop()  # no-op if bundle mode was never started
    guard.release()


if __name__ == "__main__":
    main()
