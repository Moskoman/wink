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
    "hotkey_video": {"ctrl": True, "shift": True, "alt": False, "key": "x"},
    "hotkey_audio": {"ctrl": True, "shift": True, "alt": False, "key": "a"},
    "hotkey_screenshot": {"ctrl": True, "shift": True, "alt": False, "key": "s"},
    # "Everything": hold to record video, derive+attach audio from that
    # same recording, and use the 17th frame after the button is pressed
    # as the poster/picture -- see ffmpeg_capture.Recorder's "everything" mode.
    "hotkey_everything": {"ctrl": True, "shift": True, "alt": False, "key": "e"},
    "max_record_seconds": 60,
    # Which monitor ddagrab captures (DXGI output index, 0-based) --
    # set from Settings > Recording > Capture monitor. On typical
    # single-GPU setups this matches the order Windows/Qt list the
    # displays in.
    "capture_monitor": 0,
    # Monitor-picker glow tuning (see animations.GlowLayer). All live-
    # tunable from the picker's slider panel; stored here so a tuned
    # look survives restarts.
    "glow_size": 0.48,
    "glow_range": 1.6,
    "glow_speed": 1.0,
    "glow_size_variation": 0.4,
    "glow_shape_variation": 0.71,
    "glow_opacity": 0.85,
    "glow_acceleration": 2.0,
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
    # Set True once first-run onboarding finishes; when False
    # (a fresh config), the app opens straight into onboarding.
    "onboarding_complete": False,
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
        merged.pop("hotkey", None)  # fully migrated -- don't write the old key back out
        # obs_host/obs_port/obs_password/obs_connection_mode/hotkey_test_ffmpeg
        # are all retired (OBS removed -- see archive/obs-integration/) --
        # drop them from an old config.json rather than carrying them
        # forward forever.
        for _retired_key in ("obs_host", "obs_port", "obs_password", "obs_connection_mode", "hotkey_test_ffmpeg"):
            merged.pop(_retired_key, None)

        merged["_first_run"] = first_run
        return merged


def save_config(cfg):
    """Writes cfg back to config.json (dropping the internal _first_run
    flag, which isn't a real setting). Used by the settings dialog."""
    with _lock:
        to_write = {k: v for k, v in cfg.items() if not k.startswith("_")}
        CONFIG_PATH.write_text(json.dumps(to_write, indent=2))
        logger.info("Saved config.json.")
