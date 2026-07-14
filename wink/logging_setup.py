"""
logging_setup.py

Wink runs as a windowed/tray app with no console attached by default, so
all output goes to a rotating log file next to config.json instead of
stdout. The tray's "Open Console" menu action tails this file live in a
new terminal window when you actually want to watch it happen in real
time, and if you do launch wink.py from an interactive terminal (e.g.
while developing), output is mirrored there too automatically.
"""

import logging
import logging.handlers
import pathlib
import sys

LOG_PATH = pathlib.Path(__file__).with_name("wink.log")


def configure_logging():
    logger = logging.getLogger("wink")
    logger.setLevel(logging.INFO)

    if logger.handlers:
        # Already configured (e.g. re-entrant call) -- don't add duplicate handlers.
        return logger

    handler = logging.handlers.RotatingFileHandler(
        LOG_PATH, maxBytes=1_000_000, backupCount=3, encoding="utf-8"
    )
    handler.setFormatter(logging.Formatter("%(asctime)s  %(levelname)-7s  %(message)s", "%Y-%m-%d %H:%M:%S"))
    logger.addHandler(handler)

    if sys.stdout is not None and sys.stdout.isatty():
        console = logging.StreamHandler()
        console.setFormatter(logging.Formatter("%(message)s"))
        logger.addHandler(console)

    return logger
