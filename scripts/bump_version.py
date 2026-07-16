#!/usr/bin/env python3
"""
bump_version.py

Auto-bumps wink/wink.py's __version__ before every successful commit --
called from scripts/pre-commit, after the test suite passes (so a
commit that gets blocked for failing tests never eats a version number
it didn't earn).

Two-part scheme, MAJOR.MINOR (e.g. "0.217"):
  - Every commit, on every branch, bumps MINOR by one.
  - A commit made directly on the main branch instead bumps MAJOR by
    one and resets MINOR to 0 -- main is the only branch meant to
    reflect a real release/milestone (same reasoning as post-commit's
    main/develop build gating, except this is main-only: develop and
    feature branches both just accumulate MINOR bumps like any other
    in-progress work).

Never blocks the commit -- if anything here goes wrong (wink.py
missing, __version__ unparseable, git rev-parse fails, ...), it prints
a warning and leaves wink.py untouched rather than failing
scripts/pre-commit over a version string. Stages its own edit (git add)
so the bump lands in the SAME commit being created, not a separate
follow-up commit.
"""

import pathlib
import re
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
WINK_PY = ROOT / "wink" / "wink.py"
VERSION_RE = re.compile(r'^__version__ = "(\d+)\.(\d+)"$', re.MULTILINE)

MAIN_BRANCH = "main"


def _bump(major, minor, branch):
    """Pure version arithmetic, no file/git I/O -- kept separate from
    main() so it's directly unit-testable (see
    tests/test_bump_version.py) without needing a real git repo or
    wink.py on disk."""
    if branch == MAIN_BRANCH:
        return major + 1, 0
    return major, minor + 1


def _current_branch():
    result = subprocess.run(
        ["git", "rev-parse", "--abbrev-ref", "HEAD"],
        cwd=ROOT, capture_output=True, text=True,
    )
    return result.stdout.strip() if result.returncode == 0 else None


def main():
    if not WINK_PY.exists():
        print(f"[wink] bump_version: {WINK_PY} not found -- skipping version bump.")
        return 0

    text = WINK_PY.read_text()
    match = VERSION_RE.search(text)
    if not match:
        print(f"[wink] bump_version: couldn't find __version__ = \"X.Y\" in {WINK_PY} -- skipping version bump.")
        return 0

    major, minor = int(match.group(1)), int(match.group(2))
    branch = _current_branch()
    new_major, new_minor = _bump(major, minor, branch)
    new_version = f"{new_major}.{new_minor}"

    new_text = VERSION_RE.sub(f'__version__ = "{new_version}"', text, count=1)
    WINK_PY.write_text(new_text)

    add_result = subprocess.run(["git", "add", str(WINK_PY)], cwd=ROOT)
    if add_result.returncode != 0:
        print(f"[wink] bump_version: 'git add {WINK_PY}' failed -- version bumped in the working tree but may not be staged.")

    kind = "MAJOR (on main)" if branch == MAIN_BRANCH else f"minor (on {branch or 'unknown branch'})"
    print(f"[wink] bump_version: {kind} bump -> {new_version}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
