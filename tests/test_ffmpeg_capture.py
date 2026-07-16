"""
test_ffmpeg_capture.py

Covers ffmpeg_capture.py's pure logic (_compute_trim_seconds) and
Recorder's mode guards / mutual-exclusion / screenshot-during-recording
routing. The actual capture mechanics (ddagrab against a real screen,
PyAudioWPatch against real WASAPI loopback hardware) can't be exercised
in this sandbox -- there's no display to capture and no Windows audio
stack to loop back from, and PyAudioWPatch itself is a Windows-only
package that can't be installed here. What CAN be verified: the
offset-math this module's AV sync depends on, the IDLE/RECORDING/
PROCESSING state guards and mode-based mutual exclusion between Video/
Audio/Everything, that Audio mode never starts ddagrab at all, that a
missing dependency (ffmpeg, PyAudioWPatch) surfaces as a clear,
actionable on_error message rather than an unhandled exception or a
silently wrong state, and capture_screenshot()'s side-channel-vs-
fresh-capture routing logic.

Conveniently, this sandbox's own constraints double as a real test case
rather than a mocked one: pyaudiowpatch genuinely isn't installed here
(same as it wouldn't be on a fresh Windows machine that hasn't run `pip
install PyAudioWPatch` yet), so start()'s ImportError branch is
exercised for real below, not simulated -- see
test_start_reports_missing_pyaudiowpatch.
"""

import os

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
# _ddagrab_video_cmd -- the screenshot side-channel filter graph
# ---------------------------------------------------------------------------

def test_ddagrab_video_cmd_wires_the_split_filter_and_both_outputs():
    cmd = ffmpeg_capture._ddagrab_video_cmd("ffmpeg", "out.mp4", "latest.jpg", framerate=30)
    assert "ddagrab=output_idx=0:framerate=30" in cmd
    joined = " ".join(cmd)
    assert "split=2[rec][shotsrc]" in joined
    assert "[shotsrc]fps=1[shot]" in joined
    assert "-map" in cmd and "[rec]" in cmd
    assert "[shot]" in cmd
    assert "out.mp4" in cmd
    assert "latest.jpg" in cmd
    assert "-update" in cmd  # image2 muxer's rolling-overwrite flag


def test_ddagrab_screenshot_cmd_is_a_single_frame_capture():
    cmd = ffmpeg_capture._ddagrab_screenshot_cmd("ffmpeg", "shot.jpg")
    assert "-frames:v" in cmd
    idx = cmd.index("-frames:v")
    assert cmd[idx + 1] == "1"
    assert "shot.jpg" in cmd


# ---------------------------------------------------------------------------
# Recorder.start() -- error-handling branches, all modes
# ---------------------------------------------------------------------------

def test_start_reports_missing_ffmpeg(monkeypatch):
    def fake_require_ffmpeg():
        raise errors.UserError("ffmpeg not found on PATH.")
    monkeypatch.setattr(ffmpeg_capture.media, "require_ffmpeg", fake_require_ffmpeg)

    errs, capture_states = [], []
    rec = ffmpeg_capture.Recorder(
        {}, on_error=lambda msg: errs.append(msg),
        on_capture_state=lambda ct, st: capture_states.append((ct, st)),
    )
    rec.start(mode="video")

    assert errs and "ffmpeg not found" in errs[0]
    assert ("video", "error") in capture_states
    assert rec.state == ffmpeg_capture._CaptureState.IDLE


def test_start_reports_missing_pyaudiowpatch():
    # See this file's module docstring -- pyaudiowpatch really isn't
    # installed in this sandbox, so this is the genuine ImportError
    # path, not a monkeypatched simulation. ffmpeg itself IS on PATH
    # here (Linux ffmpeg, but require_ffmpeg() only checks presence),
    # so this isolates specifically the audio-dependency-missing branch.
    # Exercised for every mode -- audio capture is started first
    # regardless of mode (video/audio/everything all need it).
    #
    # "everything" is checked against the "video" overlay slot, not
    # "everything" itself -- _emit_capture_state deliberately maps
    # "everything" onto "video" (see its docstring), since the overlay
    # doesn't have a distinct "everything" indicator.
    for mode, overlay_slot in (("video", "video"), ("audio", "audio"), ("everything", "video")):
        errs, capture_states = [], []
        rec = ffmpeg_capture.Recorder(
            {}, on_error=lambda msg: errs.append(msg),
            on_capture_state=lambda ct, st: capture_states.append((ct, st)),
        )
        rec.start(mode=mode)

        assert errs and "PyAudioWPatch" in errs[0]
        assert (overlay_slot, "error") in capture_states
        assert rec.state == ffmpeg_capture._CaptureState.IDLE


def test_start_is_a_noop_when_already_recording(monkeypatch):
    rec = ffmpeg_capture.Recorder({})
    rec.state = ffmpeg_capture._CaptureState.RECORDING
    rec.active_mode = "video"

    # If start() didn't guard on state before doing anything else, it
    # would reach media.require_ffmpeg() -- this makes sure it never does.
    def _should_not_be_called():
        raise AssertionError("start() should have returned before touching media.require_ffmpeg()")
    monkeypatch.setattr(ffmpeg_capture.media, "require_ffmpeg", _should_not_be_called)

    rec.start(mode="audio")
    assert rec.state == ffmpeg_capture._CaptureState.RECORDING
    assert rec.active_mode == "video"  # untouched -- the audio press was ignored


def test_start_is_a_noop_when_processing(monkeypatch):
    rec = ffmpeg_capture.Recorder({})
    rec.state = ffmpeg_capture._CaptureState.PROCESSING

    def _should_not_be_called():
        raise AssertionError("start() should have returned before touching media.require_ffmpeg()")
    monkeypatch.setattr(ffmpeg_capture.media, "require_ffmpeg", _should_not_be_called)

    rec.start(mode="video")
    assert rec.state == ffmpeg_capture._CaptureState.PROCESSING


def test_audio_mode_never_starts_ddagrab(monkeypatch, tmp_path):
    """Core efficiency claim of the rewrite: Audio-only mode should not
    touch ddagrab at all (unlike the old OBS-based Recorder, which always
    recorded video internally even for audio-only capture)."""
    monkeypatch.setattr(ffmpeg_capture.media, "require_ffmpeg", lambda: None)

    class _FakeAudio:
        def __init__(self, path):
            pass
        def start(self):
            pass

    monkeypatch.setattr(ffmpeg_capture, "_WasapiLoopbackCapture", _FakeAudio)

    def _should_not_be_called(*args, **kwargs):
        raise AssertionError("_start_ddagrab should never be called for audio-only mode")
    monkeypatch.setattr(ffmpeg_capture, "_start_ddagrab", _should_not_be_called)

    rec = ffmpeg_capture.Recorder({})
    rec.start(mode="audio")

    assert rec.state == ffmpeg_capture._CaptureState.RECORDING
    assert rec._video_handle is None
    assert rec._video_path is None
    assert rec._latest_frame_path is None
    rec.safety_timer.cancel()


def test_video_mode_starts_both_audio_and_ddagrab(monkeypatch):
    monkeypatch.setattr(ffmpeg_capture.media, "require_ffmpeg", lambda: None)

    class _FakeAudio:
        def __init__(self, path):
            pass
        def start(self):
            pass

    calls = []

    class _FakeHandle:
        start_ts = 123.0

    def _fake_start_ddagrab(video_path, latest_frame_path, framerate=30):
        calls.append((video_path, latest_frame_path))
        return _FakeHandle()

    monkeypatch.setattr(ffmpeg_capture, "_WasapiLoopbackCapture", _FakeAudio)
    monkeypatch.setattr(ffmpeg_capture, "_start_ddagrab", _fake_start_ddagrab)

    rec = ffmpeg_capture.Recorder({})
    rec.start(mode="video")

    assert rec.state == ffmpeg_capture._CaptureState.RECORDING
    assert len(calls) == 1
    assert rec._video_handle is not None
    assert rec._latest_frame_path is not None
    rec.safety_timer.cancel()


# ---------------------------------------------------------------------------
# Recorder.stop() -- mode-matching guard, idle no-op
# ---------------------------------------------------------------------------

def test_stop_is_a_noop_when_idle():
    rec = ffmpeg_capture.Recorder({})
    assert rec.state == ffmpeg_capture._CaptureState.IDLE
    rec.stop()  # should just return -- nothing was claimed, nothing to do
    assert rec.state == ffmpeg_capture._CaptureState.IDLE


def test_stop_ignores_a_mode_that_did_not_start_the_recording(monkeypatch):
    """The audio hotkey's release must never cut off a recording the
    video hotkey started, and vice versa."""
    monkeypatch.setattr(ffmpeg_capture.media, "require_ffmpeg", lambda: None)

    class _FakeAudio:
        def __init__(self, path):
            pass
        def start(self):
            pass
        def stop(self):
            raise AssertionError("audio_capture.stop() should not be called for a mismatched stop()")

    class _FakeHandle:
        start_ts = 123.0

    monkeypatch.setattr(ffmpeg_capture, "_WasapiLoopbackCapture", _FakeAudio)
    # Real _start_ddagrab would spawn the vendored Windows ffmpeg.exe,
    # which can't execute in this Linux sandbox -- stub it out like
    # test_video_mode_starts_both_audio_and_ddagrab does, so this test
    # exercises stop()'s mode-matching guard, not ddagrab's real startup.
    monkeypatch.setattr(ffmpeg_capture, "_start_ddagrab", lambda video_path, latest_frame_path, framerate=30: _FakeHandle())

    rec = ffmpeg_capture.Recorder({})
    rec.start(mode="video")
    assert rec.state == ffmpeg_capture._CaptureState.RECORDING

    rec.stop(mode="audio")  # wrong mode -- must be ignored
    assert rec.state == ffmpeg_capture._CaptureState.RECORDING
    assert rec.active_mode == "video"
    rec.safety_timer.cancel()


# ---------------------------------------------------------------------------
# Recorder.capture_screenshot() -- side-channel vs. fresh-capture routing
# ---------------------------------------------------------------------------

def test_screenshot_reuses_rolling_frame_during_video_recording(monkeypatch, tmp_path):
    rolling_frame = tmp_path / "latest_frame.jpg"
    rolling_frame.write_bytes(b"fake-jpeg-bytes")

    rec = ffmpeg_capture.Recorder({})
    rec.state = ffmpeg_capture._CaptureState.RECORDING
    rec.active_mode = "video"
    rec._latest_frame_path = str(rolling_frame)

    def _should_not_be_called(tmp_dir, corr_id):
        raise AssertionError("_capture_single_frame should not run when a rolling frame is available")
    monkeypatch.setattr(ffmpeg_capture, "_capture_single_frame", _should_not_be_called)
    monkeypatch.setattr(ffmpeg_capture.media, "make_poster_copy", lambda path, tmp_dir: path)

    sent = {}

    def _fake_send_screenshot(cfg, plain_path=None, poster_path=None, note_id=None, corr_id=None):
        # Must read the file's bytes here, inside the call -- capture_screenshot()'s
        # own tmp_dir (holding plain_path) is rmtree'd in its `finally` block right
        # after this returns, same as Recorder.stop()'s cleanup, so plain_path is
        # gone by the time this test function regains control.
        with open(plain_path, "rb") as f:
            sent["plain_bytes"] = f.read()
        return 42

    monkeypatch.setattr(ffmpeg_capture.anki_client, "send_screenshot_as_poster", _fake_send_screenshot)

    rec.capture_screenshot()

    assert sent["plain_bytes"] == b"fake-jpeg-bytes"
    # A screenshot succeeding mid-recording must flag skip_auto_poster.
    assert rec._screenshot_during_recording is True


def test_screenshot_falls_back_to_fresh_capture_when_idle(monkeypatch):
    rec = ffmpeg_capture.Recorder({})
    assert rec.state == ffmpeg_capture._CaptureState.IDLE

    calls = []

    def _fake_single_frame(tmp_dir, corr_id):
        calls.append(tmp_dir)
        path = os.path.join(tmp_dir, "screenshot.jpg")
        with open(path, "wb") as f:
            f.write(b"fresh-capture")
        return path

    monkeypatch.setattr(ffmpeg_capture, "_capture_single_frame", _fake_single_frame)
    monkeypatch.setattr(ffmpeg_capture.media, "make_poster_copy", lambda path, tmp_dir: path)
    monkeypatch.setattr(
        ffmpeg_capture.anki_client, "send_screenshot_as_poster",
        lambda cfg, plain_path=None, poster_path=None, note_id=None, corr_id=None: 7,
    )

    rec.capture_screenshot()

    assert len(calls) == 1
    assert rec._screenshot_during_recording is False  # never touched -- wasn't recording


def test_screenshot_falls_back_to_fresh_capture_during_audio_only_recording(monkeypatch):
    """Audio-only mode never starts ddagrab, so there's no rolling frame
    to reuse even though a recording IS in progress."""
    rec = ffmpeg_capture.Recorder({})
    rec.state = ffmpeg_capture._CaptureState.RECORDING
    rec.active_mode = "audio"
    rec._latest_frame_path = None

    calls = []

    def _fake_single_frame(tmp_dir, corr_id):
        calls.append(tmp_dir)
        path = os.path.join(tmp_dir, "screenshot.jpg")
        with open(path, "wb") as f:
            f.write(b"fresh-capture")
        return path

    monkeypatch.setattr(ffmpeg_capture, "_capture_single_frame", _fake_single_frame)
    monkeypatch.setattr(ffmpeg_capture.media, "make_poster_copy", lambda path, tmp_dir: path)
    monkeypatch.setattr(
        ffmpeg_capture.anki_client, "send_screenshot_as_poster",
        lambda cfg, plain_path=None, poster_path=None, note_id=None, corr_id=None: 7,
    )

    rec.capture_screenshot()

    assert len(calls) == 1
    # Still recording (audio-only) -- but not video/everything, so the
    # skip-auto-poster flag is irrelevant here and must stay False.
    assert rec._screenshot_during_recording is False


# ---------------------------------------------------------------------------
# _emit_capture_state -- mode mirroring
# ---------------------------------------------------------------------------

def test_emit_capture_state_mirrors_video_onto_audio():
    seen = []
    rec = ffmpeg_capture.Recorder({}, on_capture_state=lambda ct, st: seen.append((ct, st)))
    rec._emit_capture_state("video", "capturing")
    assert ("video", "capturing") in seen
    assert ("audio", "capturing") in seen


def test_emit_capture_state_maps_everything_onto_video_slot():
    seen = []
    rec = ffmpeg_capture.Recorder({}, on_capture_state=lambda ct, st: seen.append((ct, st)))
    rec._emit_capture_state("everything", "processing")
    assert ("video", "processing") in seen
    assert ("audio", "processing") in seen
    assert not any(ct == "everything" for ct, st in seen)


def test_emit_capture_state_audio_does_not_mirror_onto_video():
    seen = []
    rec = ffmpeg_capture.Recorder({}, on_capture_state=lambda ct, st: seen.append((ct, st)))
    rec._emit_capture_state("audio", "capturing")
    assert seen == [("audio", "capturing")]
