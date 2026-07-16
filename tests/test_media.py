"""
test_media.py

Covers media.py's error classification (disk-full detection, missing
ffmpeg) -- both raise errors.UserError so they get a directly-actionable
toast instead of a generic "pipe" message, per obs_client._toast_message.
Doesn't touch the real ffmpeg-invoking functions' happy paths (those
genuinely need a real ffmpeg binary and a real video file, which is
exactly the kind of thing manual testing after a release is for -- see
conftest.py's docstring for the general philosophy here).
"""

import media
import errors
import pytest


def test_looks_like_disk_full_matches_linux_wording():
    assert media._looks_like_disk_full("Error: No space left on device")


def test_looks_like_disk_full_matches_windows_wording():
    assert media._looks_like_disk_full("There is not enough space on the disk.")


def test_looks_like_disk_full_is_case_insensitive():
    assert media._looks_like_disk_full("NO SPACE LEFT ON DEVICE")


def test_looks_like_disk_full_does_not_match_unrelated_error():
    assert not media._looks_like_disk_full("Invalid data found when processing input")


def test_looks_like_disk_full_handles_none():
    assert not media._looks_like_disk_full(None)


def test_require_ffmpeg_raises_user_error_when_missing(monkeypatch):
    monkeypatch.setattr(media, "get_ffmpeg_exe", lambda: "ffmpeg")
    monkeypatch.setattr(media.shutil, "which", lambda name: None)
    with pytest.raises(errors.UserError, match="PATH"):
        media.require_ffmpeg()


class _FakeFfmpegResult:
    def __init__(self, returncode, stderr):
        self.returncode = returncode
        self.stderr = stderr


def test_prepare_for_anki_disk_full_raises_user_error(monkeypatch):
    monkeypatch.setattr(media, "require_ffmpeg", lambda: None)
    monkeypatch.setattr(media, "_run_ffmpeg", lambda cmd: _FakeFfmpegResult(1, "Error writing trailer: No space left on device"))
    monkeypatch.setattr(media.time, "sleep", lambda s: None)
    with pytest.raises(errors.UserError, match="space"):
        media.prepare_for_anki("/tmp/fake.mp4", "/tmp")


def test_prepare_for_anki_unrelated_failure_stays_plain_runtime_error(monkeypatch):
    # Deliberately NOT classified as UserError -- an ffmpeg failure that
    # doesn't match a known user-fixable pattern should default to
    # "pipe" (unclassified), per errors.py's safe-default design.
    monkeypatch.setattr(media, "require_ffmpeg", lambda: None)
    monkeypatch.setattr(media, "_run_ffmpeg", lambda cmd: _FakeFfmpegResult(1, "Unknown encoder 'libvpx-vp9'"))
    monkeypatch.setattr(media.time, "sleep", lambda s: None)
    with pytest.raises(RuntimeError):
        media.prepare_for_anki("/tmp/fake.mp4", "/tmp")
    # Confirm it's specifically NOT a UserError (a plain RuntimeError is
    # a UserError's sibling, not its parent, so this is a meaningful check).
    try:
        media.prepare_for_anki("/tmp/fake.mp4", "/tmp")
    except errors.UserError:
        assert False, "unrelated ffmpeg failure should not be classified as UserError"
    except RuntimeError:
        pass
