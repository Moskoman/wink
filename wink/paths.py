"""
paths.py

Where Wink reads/writes its own data (config.json, wink.log). In dev mode
(running wink.py directly) that's just next to the script, same as always.
Once packaged as a PyInstaller exe, __file__-relative paths point into a
temp extraction directory that's wiped between runs (onefile) or sits
next to a binary you might not have write access to install-wide -- so a
frozen build instead uses the standard per-user app-data folder
(%APPDATA%\\Wink on Windows, ~/.wink elsewhere), created on first run.
"""

import os
import pathlib
import sys


def get_app_dir():
    if getattr(sys, "frozen", False):
        base = os.environ.get("APPDATA") or str(pathlib.Path.home())
        app_dir = pathlib.Path(base) / "Wink"
        app_dir.mkdir(parents=True, exist_ok=True)
        return app_dir
    return pathlib.Path(__file__).resolve().parent


def get_bundled_dir():
    """The directory PyInstaller extracted --add-binary/--add-data files
    into at runtime (onefile: a temp dir; onedir: next to the exe). None
    when not running frozen -- callers should fall back to PATH lookups."""
    if getattr(sys, "frozen", False):
        return pathlib.Path(getattr(sys, "_MEIPASS", pathlib.Path(sys.executable).parent))
    return None
