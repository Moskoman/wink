"""
test_ffmpeg_capture.py

Covers ffmpeg_capture.py's pure logic (_compute_trim_seconds) and
FfmpegAvCapture.start()'s error-handling branches. The actual capture
mechanics (ddagrab against a real screen, PyAudioWPatch against real
WASAPI loopback hardware) can't be exercised in this sandbox -- there's
no display to capture and no Windows audio stack to loop back from, and
PyAudioWPatch itself is a Windows-only package that can't be installed
here. What CAN be verified: the offset-math this module's AV sync
depends on, the IDLE/RECORDING/PROCESSING state guards, and that a
missing dependency (ffmpeg, PyAudioWPatch) surfaces as a clear,
actionable on_error message rather than an unhandled exception or a
silently wrong state.

Conveniently, this sandbox's own constraints double as a real test case
rather than a mocked one: pyaudiowpatch genuinely isn't installed here
(same as it wouldn't be on a fresh Windows machine that hasn't run `pip
install PyAudioWPatch` yet), so start()'s ImportError branch is
exercised for real below, not simulated -- see
test_start_reports_missing_pyaudiowpatch.
"""

import errors
import ffmpeg_capture


# ---------------------------------------------------------------------------
# _compute_trim_seconds
# ---------------------------------------------------------------------------

def test_compute_trim_seconds_video_started_first():
    # video_start_ts=100.0, audio_start_ts=100.5 -- video has a half-
    # second head start, so video's front gets trimmed.
    video_trim, audio_trim = ffmpeg_capture._compute_trim_seconds(100.0, 100.5)
    assert video_trim == 0.5
    assert audio_trim == 0.0


def test_compute_trim_seconds_audio_started_first():
    video_trim, audio_trim = ffmpeg_capture._compute_trim_seconds(100.5, 100.0)
    assert video_trim == 0.0
    assert audio_trim == 0.5


def test_compute_trim_seconds_simultaneous_start():
    video_trim, audio_trim = ffmpeg_capture._compute_trim_seconds(100.0, 100.0)
    assert video_trim == 0.0
    assert audio_trim == 0.0


def test_compute_trim_seconds_handles_missing_video_timestamp():
    assert ffmpeg_capture._compute_trim_seconds(None, 100.0) == (0.0, 0.0)


def test_compute_trim_seconds_handles_missing_audio_timestamp():
    assert ffmpeg_capture._compute_trim_seconds(100.0, None) == (0.0, 0.0)


# ---------------------------------------------------------------------------
# FfmpegAvCapture.start() / stop() -- state guards and error handling
# ---------------------------------------------------------------------------

def test_start_reports_missing_ffmpeg(monkeypatch):
    def fake_require_ffmpeg():
        raise errors.UserError("ffmpeg not found on PATH.")
    monkeypatch.setattr(ffmpeg_capture.media, "require_ffmpeg", fake_require_ffmpeg)

    errs, capture_states = [], []
    cap = ffmpeg_capture.FfmpegAvCapture(
        {}, on_error=lambda msg: errs.append(msg),
        on_capture_state=lambda ct, st: capture_states.append((ct, st)),
    )
    cap.start()

    assert errs and "ffmpeg not found" in errs[0]
    assert ("video", "error") in capture_states
    assert cap.state == ffmpeg_capture._CaptureState.IDLE


def test_start_reports_missing_pyaudiowpatch():
    # See this file's module docstring -- pyaudiowpatch really isn't
    # installed in this sandbox, so this is the genuine ImportError
    # path, not a monkeypatched simulation. ffmpeg itself IS on PATH
    # here (Linux ffmpeg, but require_ffmpeg() only checks presence),
    # so this isolates specifically the audio-dependency-missing branch.
    errs, capture_states = [], []
    cap = ffmpeg_capture.FfmpegAvCapture(
        {}, on_error=lambda msg: errs.append(msg),
        on_capture_state=lambda ct, st: capture_states.append((ct, st)),
    )
    cap.start()

    assert errs and "PyAudioWPatch" in errs[0]
    assert ("video", "error") in capture_states
    assert cap.state == ffmpeg_capture._CaptureState.IDLE


def test_start_is_a_noop_when_already_recording(monkeypatch):
    cap = ffmpeg_capture.FfmpegAvCapture({})
    cap.state = ffmpeg_capture._CaptureState.RECORDING

    # If start() didn't guard on state before doing anything else, it
    # would reach media.require_ffmpeg() -- this makes sure it never does.
    def _should_not_be_called():
        raise AssertionError("start() should have returned before touching media.require_ffmpeg()")
    monkeypatch.setattr(ffmpeg_capture.media, "require_ffmpeg", _should_not_be_called)

    cap.start()
    assert cap.state == ffmpeg_capture._CaptureState.RECORDING


def test_start_is_a_noop_when_processing(monkeypatch):
    cap = ffmpeg_capture.FfmpegAvCapture({})
    cap.state = ffmpeg_capture._CaptureState.PROCESSING

    def _should_not_be_called():
        raise AssertionError("start() should have returned before touching media.require_ffmpeg()")
    monkeypatch.setattr(ffmpeg_capture.media, "require_ffmpeg", _should_not_be_called)

    cap.start()
    assert cap.state == ffmpeg_capture._CaptureState.PROCESSING


def test_stop_is_a_noop_when_idle():
    cap = ffmpeg_capture.FfmpegAvCapture({})
    assert cap.state == ffmpeg_capture._CaptureState.IDLE
    cap.stop()  # should just return -- nothing was claimed, nothing to do
    assert cap.state == ffmpeg_capture._CaptureState.IDLE
