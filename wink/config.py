"""
config.py

Loads (and creates, on first run) config.json next to this package. No
longer exits on a missing config -- Wink is a background/windowed app now,
so first-run just means starting up "disconnected" with a freshly-written
default config.json, which you edit via the tray's "Open Config Folder"
and then reconnect via "Restart OBS Connection". (An in-app settings
screen to replace hand-editing config.json is planned but not built yet.)
"""

import json
import logging
import pathlib

logger = logging.getLogger("wink")

CONFIG_PATH = pathlib.Path(__file__).with_name("config.json")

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


def load_config():
    first_run = not CONFIG_PATH.exists()
    if first_run:
        logger.info("No config.json found -- creating one from defaults at: %s", CONFIG_PATH)
        CONFIG_PATH.write_text(json.dumps(DEFAULT_CONFIG, indent=2))

    cfg = json.loads(CONFIG_PATH.read_text())
    merged = {**DEFAULT_CONFIG, **cfg}
    merged["hotkey"] = {**DEFAULT_CONFIG["hotkey"], **cfg.get("hotkey", {})}
    merged["_first_run"] = first_run
    return merged
