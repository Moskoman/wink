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

    # Deliberately not a plain shutil.copy(). If this checkout has
    # core.autocrlf=true (a very common Windows git default), the working-
    # tree copy of scripts/post-commit may have CRLF line endings -- and a
    # shell script with a CRLF shebang ("#!/bin/sh\r\n") is a classic, silent
    # way for a git hook to just do nothing on Windows. A .gitattributes
    # entry now forces LF for this file too, but that only helps on a fresh
    # checkout; normalizing here means the *installed* hook is always
    # correct regardless of the working tree's line endings or the user's
    # git config.
    raw = SRC.read_bytes()
    normalized = raw.replace(b"\r\n", b"\n").replace(b"\r", b"\n")
    DEST.write_bytes(normalized)
    if normalized != raw:
        print("(normalized CRLF -> LF line endings while installing -- your working tree copy")
        print(" had CRLF endings, which would have silently broken the hook on Windows.)")

    # Harmless no-op on Windows; needed for the hook to be executable if
    # this repo is ever used on macOS/Linux (Git for Windows' bundled
    # sh.exe doesn't check the executable bit the way POSIX git does).
    DEST.chmod(DEST.stat().st_mode | stat.S_IEXEC | stat.S_IXGRP | stat.S_IXOTH)

    print(f"Installed post-commit hook -> {DEST}")
    print("Wink.exe will now rebuild automatically after every local commit.")
    print("Delete .git/hooks/post-commit any time to turn this back off.")
    print("")
    print("Note: some git GUIs (VS Code, GitHub Desktop, SourceTree, etc.) don't show hook")
    print("output anywhere visible. If you commit through one of those, check dist/Wink.exe's")
    print("timestamp after a commit rather than looking for the build log.")


if __name__ == "__main__":
    main()
