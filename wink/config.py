"""
config.py

Loads (and creates, on first run) config.json, and saves it back out when
edited from the in-app settings screen. No longer exits on a missing
config -- Wink is a windowed/tray app now, so first-run just means
starting up "disconnected" with a freshly-written default config.json.

Schema note: versions before 0.204 stored a single "hotkey" key (used for
video capture only). That's migrated automatically into "hotkey_video" on
load, and the old key is dropped the next time the config is saved.
"""

import json
import logging
import threading

from paths import get_app_dir

logger = logging.getLogger("wink")

CONFIG_PATH = get_app_dir() / "config.json"

DEFAULT_CONFIG = {
    "obs_host": "localhost",
    "obs_port": 4455,
    "obs_password": "",
    # "own" (default -- the obs_host/obs_port/obs_password above point at
    # a user-installed, user-managed OBS, exactly as before) or "bundle"
    # (Wink launches and owns a portable OBS itself -- see obs_bundle.py
    # and docs/obs_bundle_roadmap.md). No Settings UI to toggle this yet
    # (that's a later roadmap phase); for now it's only settable by
    # hand-editing config.json, which is enough to test the bundle
    # lifecycle end to end ahead of that UI existing.
    "obs_connection_mode": "own",
    "hotkey_video": {"ctrl": True, "shift": True, "alt": False, "key": "x"},
    "hotkey_audio": {"ctrl": True, "shift": True, "alt": False, "key": "a"},
    "hotkey_screenshot": {"ctrl": True, "shift": True, "alt": False, "key": "s"},
    # "Everything": hold to record video, derive+attach audio from that
    # same recording, and use the 17th frame after the button is pressed
    # as the poster/picture -- see obs_client.Recorder's "everything" mode.
    "hotkey_everything": {"ctrl": True, "shift": True, "alt": False, "key": "e"},
    # Experimental: hold to record via ffmpeg_capture.FfmpegAvCapture
    # (ddagrab + PyAudioWPatch) instead of OBS -- a separate, dedicated
    # hotkey so this candidate OBS replacement can be evaluated side by
    # side with the existing video hotkey rather than replacing it. No
    # Settings UI to change this yet (test-only, see wink.py's
    # register_hotkeys) -- hand-edit config.json if you want a different combo.
    "hotkey_test_ffmpeg": {"ctrl": True, "shift": True, "alt": False, "key": "f"},
    "max_record_seconds": 60,
    "anki_field": "Video",
    "anki_poster_field": "VideoPoster",
    "anki_picture_field": "Picture",
    "anki_audio_field": "Audio",
    "lookback_days": 2,
    "anki_connect_url": "http://127.0.0.1:8765",
    "close_to_tray": True,
    "minimize_to_tray": True,
    # Keeps the main window above other windows (Tk's -topmost attribute --
    # see window.py's _apply_always_on_top). Off by default since it's a
    # behavior change, not obviously wanted by everyone the way close/
    # minimize-to-tray are.
    "always_on_top": False,
}

# Guards concurrent access to config.json -- the settings dialog saves on
# the Tk thread, while nothing else currently writes it, but this keeps
# load/save atomic with respect to each other if that ever changes.
_lock = threading.Lock()


def _merge_hotkey(default, saved):
    return {**default, **(saved or {})}


def load_config():
    with _lock:
        first_run = not CONFIG_PATH.exists()
        if first_run:
            logger.info("No config.json found -- creating one from defaults at: %s", CONFIG_PATH)
            CONFIG_PATH.write_text(json.dumps(DEFAULT_CONFIG, indent=2))

        cfg = json.loads(CONFIG_PATH.read_text())
        merged = {**DEFAULT_CONFIG, **cfg}

        # Migrate the pre-0.204 single "hotkey" key (video only) if present
        # and the new key hasn't already been saved over it.
        if "hotkey" in cfg and "hotkey_video" not in cfg:
            merged["hotkey_video"] = _merge_hotkey(DEFAULT_CONFIG["hotkey_video"], cfg["hotkey"])
        else:
            merged["hotkey_video"] = _merge_hotkey(DEFAULT_CONFIG["hotkey_video"], cfg.get("hotkey_video"))
        merged["hotkey_audio"] = _merge_hotkey(DEFAULT_CONFIG["hotkey_audio"], cfg.get("hotkey_audio"))
        merged["hotkey_screenshot"] = _merge_hotkey(DEFAULT_CONFIG["hotkey_screenshot"], cfg.get("hotkey_screenshot"))
        merged["hotkey_everything"] = _merge_hotkey(DEFAULT_CONFIG["hotkey_everything"], cfg.get("hotkey_everything"))
        merged["hotkey_test_ffmpeg"] = _merge_hotkey(DEFAULT_CONFIG["hotkey_test_ffmpeg"], cfg.get("hotkey_test_ffmpeg"))
        merged.pop("hotkey", None)  # fully migrated -- don't write the old key back out

        merged["_first_run"] = first_run
        return merged


def save_config(cfg):
    """Writes cfg back to config.json (dropping the internal _first_run
    flag, which isn't a real setting). Used by the settings dialog."""
    with _lock:
        to_write = {k: v for k, v in cfg.items() if not k.startswith("_")}
        CONFIG_PATH.write_text(json.dumps(to_write, indent=2))
        logger.info("Saved config.json.")
