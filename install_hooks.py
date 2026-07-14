#!/usr/bin/env python3
"""
install_hooks.py

One-time setup: copies scripts/post-commit into .git/hooks/post-commit so
Wink.exe rebuilds automatically after every local commit. Safe to re-run
any time -- it just overwrites the installed hook with the current
version of scripts/post-commit.

    python install_hooks.py

Requires requirements-dev.txt to be installed (pyinstaller) and ffmpeg on
PATH, same as running wink/build.py directly.
"""

import pathlib
import shutil
import stat
import sys

ROOT = pathlib.Path(__file__).resolve().parent
SRC = ROOT / "scripts" / "post-commit"
DEST = ROOT / ".git" / "hooks" / "post-commit"


def main():
    if not SRC.exists():
        print(f"ERROR: {SRC} not found.")
        sys.exit(1)
    if not (ROOT / ".git").exists():
        print("ERROR: no .git folder here -- run this from the repo root (D:\\Repos\\Wink).")
        sys.exit(1)

    DEST.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy(SRC, DEST)
    # Harmless no-op on Windows; needed for the hook to be executable if
    # this repo is ever used on macOS/Linux (Git for Windows' bundled
    # sh.exe doesn't check the executable bit the way POSIX git does).
    DEST.chmod(DEST.stat().st_mode | stat.S_IEXEC | stat.S_IXGRP | stat.S_IXOTH)

    print(f"Installed post-commit hook -> {DEST}")
    print("Wink.exe will now rebuild automatically after every local commit.")
    print("Delete .git/hooks/post-commit any time to turn this back off.")


if __name__ == "__main__":
    main()
