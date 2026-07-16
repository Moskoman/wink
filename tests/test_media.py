"""
test_media.py

Covers media.py's error classification (disk-full detection, missing
ffmpeg) -- both raise errors.UserError so they get a directly-actionable
toast instead of a generic "pipe" message, per capture_common._toast_message.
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


# ---------------------------------------------------------------------------
# get_ffmpeg_exe -- priority order added for fetch_ffmpeg.py's vendored
# copy (see media.get_ffmpeg_exe's docstring: bundled > vendored > PATH).
# ---------------------------------------------------------------------------

def test_get_ffmpeg_exe_prefers_vendored_over_path(monkeypatch, tmp_path):
    vendor_dir = tmp_path / "vendor_ffmpeg"
    vendor_dir.mkdir()
    (vendor_dir / "ffmpeg.exe").write_text("fake")
    monkeypatch.setattr(media, "get_bundled_dir", lambda: None)
    monkeypatch.setattr(media, "get_vendor_ffmpeg_dir", lambda: vendor_dir)
    assert media.get_ffmpeg_exe() == str(vendor_dir / "ffmpeg.exe")


def test_get_ffmpeg_exe_falls_back_to_path_when_nothing_vendored(monkeypatch, tmp_path):
    monkeypatch.setattr(media, "get_bundled_dir", lambda: None)
    monkeypatch.setattr(media, "get_vendor_ffmpeg_dir", lambda: tmp_path / "does_not_exist")
    assert media.get_ffmpeg_exe() == "ffmpeg"


def test_get_ffmpeg_exe_prefers_bundled_over_vendored(monkeypatch, tmp_path):
    bundled_dir = tmp_path / "bundled"
    (bundled_dir / "ffmpeg").mkdir(parents=True)
    (bundled_dir / "ffmpeg" / "ffmpeg.exe").write_text("fake-bundled")
    vendor_dir = tmp_path / "vendor_ffmpeg"
    vendor_dir.mkdir()
    (vendor_dir / "ffmpeg.exe").write_text("fake-vendored")
    monkeypatch.setattr(media, "get_bundled_dir", lambda: bundled_dir)
    monkeypatch.setattr(media, "get_vendor_ffmpeg_dir", lambda: vendor_dir)
    assert media.get_ffmpeg_exe() == str(bundled_dir / "ffmpeg" / "ffmpeg.exe")


class _FakeFfmpegResult:
    def __init__(self, returncode, stderr):
        self.returncode = returncode
        self.stderr = stderr


def test_prepare_for_anki_disk_full_raises_user_error(monkeypatch):
    monkeypatch.setattr(media, "require_ffmpeg", lambda: None)
    monkeypatch.setattr(media, "run_ffmpeg", lambda cmd: _FakeFfmpegResult(1, "Error writing trailer: No space left on device"))
    monkeypatch.setattr(media.time, "sleep", lambda s: None)
    with pytest.raises(errors.UserError, match="space"):
        media.prepare_for_anki("/tmp/fake.mp4", "/tmp")


def test_prepare_for_anki_unrelated_failure_stays_plain_runtime_error(monkeypatch):
    # Deliberately NOT classified as UserError -- an ffmpeg failure that
    # doesn't match a known user-fixable pattern should default to
    # "pipe" (unclassified), per errors.py's safe-default design.
    monkeypatch.setattr(media, "require_ffmpeg", lambda: None)
    monkeypatch.setattr(media, "run_ffmpeg", lambda cmd: _FakeFfmpegResult(1, "Unknown encoder 'libvpx-vp9'"))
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
