"""
test_bump_version.py

Covers scripts/bump_version.py's pure version arithmetic (_bump()) --
the file-write/git-add side effects in main() need a real git repo and
a real wink/wink.py on disk to exercise meaningfully, which is exactly
the kind of thing better verified by hand (make a commit, check
wink.py's __version__ actually changed) than mocked here. See this
repo's own git log for that live verification once this lands.

scripts/ isn't on the path conftest.py sets up (that's for wink/'s own
app modules) -- inserted directly here instead, self-contained.
"""

import pathlib
import sys

SCRIPTS_DIR = pathlib.Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import bump_version


def test_bump_increments_minor_on_feature_branch():
    assert bump_version._bump(0, 217, "feature/ffmpeg-capture") == (0, 218)


def test_bump_increments_minor_on_develop():
    assert bump_version._bump(0, 217, "develop") == (0, 218)


def test_bump_increments_major_and_resets_minor_on_main():
    assert bump_version._bump(0, 217, "main") == (1, 0)


def test_bump_major_again_from_a_nonzero_major():
    assert bump_version._bump(3, 42, "main") == (4, 0)


def test_bump_handles_none_branch_as_non_main():
    # _current_branch() returns None if `git rev-parse` itself fails
    # (e.g. some detached-HEAD edge case) -- treat that as "not main"
    # rather than crashing; a minor bump is the safer default.
    assert bump_version._bump(0, 217, None) == (0, 218)
