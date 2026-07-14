"""
config.py

Loads (and creates, on first run) config.json, and saves it back out when
edited from the in-app settings screen. No longer exits on a missing
config -- Wink is a windowed/tray app now, so first-run just means
starting up "disconnected" with a freshly-written default config.json.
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
    "hotkey": {"ctrl": True, "shift": True, "alt": False, "key": "x"},
    "max_record_seconds": 60,
    "anki_field": "Video",
    "anki_poster_field": "VideoPoster",
    "lookback_days": 2,
    "anki_connect_url": "http://127.0.0.1:8765",
}

# Guards concurrent access to config.json -- the settings dialog saves on
# the Tk thread, while nothing else currently writes it, but this keeps
# load/save atomic with respect to each other if that ever changes.
_lock = threading.Lock()


def load_config():
    with _lock:
        first_run = not CONFIG_PATH.exists()
        if first_run:
            logger.info("No config.json found -- creating one from defaults at: %s", CONFIG_PATH)
            CONFIG_PATH.write_text(json.dumps(DEFAULT_CONFIG, indent=2))

        cfg = json.loads(CONFIG_PATH.read_text())
        merged = {**DEFAULT_CONFIG, **cfg}
        merged["hotkey"] = {**DEFAULT_CONFIG["hotkey"], **cfg.get("hotkey", {})}
        merged["_first_run"] = first_run
        return merged


def save_config(cfg):
    """Writes cfg back to config.json (dropping the internal _first_run
    flag, which isn't a real setting). Used by the settings dialog."""
    with _lock:
        to_write = {k: v for k, v in cfg.items() if not k.startswith("_")}
        CONFIG_PATH.write_text(json.dumps(to_write, indent=2))
        logger.info("Saved config.json.")
