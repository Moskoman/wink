#!/usr/bin/env python3
"""
install_hooks.py

One-time setup: copies every hook script in scripts/ into .git/hooks/ so
(a) Wink.exe rebuilds automatically after every local commit on
main/develop, (b) the pytest suite runs -- and blocks the commit on
failure -- before every commit on any branch, (c) wink/wink.py's
__version__ auto-bumps once tests pass (minor version on any branch,
major version + minor reset to 0 on main -- see scripts/bump_version.py),
and (d) Git LFS's own bookkeeping (pre-push/post-checkout/post-merge, plus
a line merged into post-commit) stays wired up -- needed since
wink/vendor/ffmpeg/*.exe live in LFS (each is well over GitHub's 100MB
per-file limit) and `git lfs install` won't overwrite hooks this script
already manages. Safe to re-run any time -- it just overwrites the
installed hooks with the current versions of the scripts/ templates
(scripts/bump_version.py itself isn't installed anywhere -- pre-commit
calls it by path, so editing it takes effect immediately without
re-running this script).

    python install_hooks.py

pre-commit requires requirements-dev.txt to be installed (pytest); it
prints a clear message and blocks the commit (with a `--no-verify`
escape hatch) rather than silently skipping the test run if pytest isn't
available. post-commit's .exe build additionally requires pyinstaller
(also in requirements-dev.txt) and ffmpeg on PATH, same as running
wink/build.py directly -- but a missing/broken build never blocks the
commit itself, only pre-commit's test run does. The LFS hooks
(pre-push/post-checkout/post-commit/post-merge) each degrade to a clear
stderr message + exit 2 if `git-lfs` isn't on PATH, same as `git lfs
install` would generate on its own -- see scripts/pre-push's docstring.
"""

import pathlib
import stat
import sys

ROOT = pathlib.Path(__file__).resolve().parent
HOOK_NAMES = ["pre-commit", "post-commit", "pre-push", "post-checkout", "post-merge"]


def _install_hook(name):
    src = ROOT / "scripts" / name
    dest = ROOT / ".git" / "hooks" / name

    if not src.exists():
        print(f"ERROR: {src} not found.")
        sys.exit(1)

    dest.parent.mkdir(parents=True, exist_ok=True)

    # Deliberately not a plain shutil.copy(). If this checkout has
    # core.autocrlf=true (a very common Windows git default), the working-
    # tree copy of the hook may have CRLF line endings -- and a shell
    # script with a CRLF shebang ("#!/bin/sh\r\n") is a classic, silent
    # way for a git hook to just do nothing on Windows. A .gitattributes
    # entry now forces LF for both hook scripts too, but that only helps
    # on a fresh checkout; normalizing here means the *installed* hook is
    # always correct regardless of the working tree's line endings or the
    # user's git config.
    raw = src.read_bytes()
    normalized = raw.replace(b"\r\n", b"\n").replace(b"\r", b"\n")
    dest.write_bytes(normalized)
    if normalized != raw:
        print(f"(normalized CRLF -> LF line endings while installing {name} -- your working tree copy")
        print(" had CRLF endings, which would have silently broken the hook on Windows.)")

    # Harmless no-op on Windows; needed for the hook to be executable if
    # this repo is ever used on macOS/Linux (Git for Windows' bundled
    # sh.exe doesn't check the executable bit the way POSIX git does).
    dest.chmod(dest.stat().st_mode | stat.S_IEXEC | stat.S_IXGRP | stat.S_IXOTH)

    print(f"Installed {name} hook -> {dest}")


def main():
    if not (ROOT / ".git").exists():
        print("ERROR: no .git folder here -- run this from the repo root (D:\\Repos\\Wink).")
        sys.exit(1)

    for name in HOOK_NAMES:
        _install_hook(name)

    print("")
    print("pre-commit will now run tests/ (and block the commit on failure), then auto-bump")
    print("wink/wink.py's version, before every commit on any branch. post-commit will rebuild")
    print("Wink.exe after every commit on main/develop, and also (like pre-push/post-checkout/")
    print("post-merge) keeps Git LFS's own bookkeeping in sync for wink/vendor/ffmpeg/*.exe.")
    print("Delete .git/hooks/pre-commit or .git/hooks/post-commit any time to turn either back")
    print("off, or use `git commit --no-verify` to skip both (tests AND the version bump) for")
    print("one commit -- note this does NOT skip the LFS hooks merged into post-commit/pre-push,")
    print("since those matter for every commit/push, not just ones going through this repo's")
    print("own checks.")
    print("")
    print("Note: some git GUIs (VS Code, GitHub Desktop, SourceTree, etc.) don't show hook")
    print("output anywhere visible. If you commit through one of those, check dist/Wink.exe's")
    print("timestamp after a commit rather than looking for the build log, and watch for a")
    print("commit that silently didn't go through if a test is failing.")


if __name__ == "__main__":
    main()
