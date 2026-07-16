"""
test_obs_client.py

Covers obs_client.py's two main pieces of pure logic:

1. _attach_with_retry / _toast_message -- the retry-with-backoff wrapper
   around the Anki-attach step, and how a failure gets formatted for the
   on-screen toast depending on its errors.py classification.

2. Recorder's capture state machine, end to end, with a fake OBS client
   and fake media/anki_client functions standing in for ffmpeg and
   AnkiConnect -- covers the two real bugs this session found and fixed:
   a screenshot taken mid-recording must suppress that recording's own
   auto-poster extraction, and a FAILED mid-recording screenshot must NOT
   suppress it (only a successful one actually changed anything worth
   protecting).

Recorder is constructed via `Recorder.__new__(Recorder)` and has its
fields set directly rather than going through __init__ -- __init__ calls
self.connect(), which would try to build a real obsws_python.ReqClient
and reach out to an actual OBS instance. This is standard practice for
unit-testing a class whose constructor has a side effect you don't want
in a test; see make_recorder() below.
"""

import os
import threading

import anki_client as anki_client_module
import errors
import media as media_module
import obs_client
import pytest


# ---------------------------------------------------------------------------
# _attach_with_retry / _toast_message
# ---------------------------------------------------------------------------

def test_attach_with_retry_succeeds_on_first_try(monkeypatch):
    monkeypatch.setattr(obs_client.time, "sleep", lambda s: None)
    calls = []

    def fn(note_id):
        calls.append(note_id)
        return 42

    result = obs_client._attach_with_retry(fn, "cap-a")
    assert result == 42
    assert calls == [None]  # first attempt always resolves fresh


def test_attach_with_retry_recovers_and_pins_note_id_on_retry(monkeypatch):
    sleeps = []
    monkeypatch.setattr(obs_client.time, "sleep", lambda s: sleeps.append(s))
    calls = []
    attempt = {"n": 0}

    def fn(note_id):
        attempt["n"] += 1
        calls.append(note_id)
        if attempt["n"] == 1:
            raise errors.TransientUserError("Anki busy", note_id=999)
        return 999

    result = obs_client._attach_with_retry(fn, "cap-b")
    assert result == 999
    assert calls == [None, 999]  # retry pinned to the note the exception carried
    assert sleeps == [obs_client._ATTACH_BASE_DELAY]


def test_attach_with_retry_gives_up_after_max_attempts_with_doubling_backoff(monkeypatch):
    sleeps = []
    monkeypatch.setattr(obs_client.time, "sleep", lambda s: sleeps.append(s))
    calls = []

    def fn(note_id):
        calls.append(note_id)
        raise errors.TransientUserError("still busy", note_id=123)

    with pytest.raises(errors.TransientUserError):
        obs_client._attach_with_retry(fn, "cap-c", max_attempts=4, base_delay=1.5)

    assert len(calls) == 4
    assert calls[1:] == [123, 123, 123]  # every retry pinned
    assert sleeps == [1.5, 3.0, 6.0]


def test_attach_with_retry_does_not_retry_nontransient_user_error(monkeypatch):
    monkeypatch.setattr(obs_client.time, "sleep", lambda s: (_ for _ in ()).throw(AssertionError("should never sleep")))
    calls = []

    def fn(note_id):
        calls.append(note_id)
        raise errors.UserError("bad field name")

    with pytest.raises(errors.UserError, match="bad field name"):
        obs_client._attach_with_retry(fn, "cap-d")
    assert len(calls) == 1  # no retry attempted


def test_attach_with_retry_does_not_retry_unrecognized_exception(monkeypatch):
    calls = []

    def fn(note_id):
        calls.append(note_id)
        raise RuntimeError("some ffmpeg bug")

    with pytest.raises(RuntimeError):
        obs_client._attach_with_retry(fn, "cap-e")
    assert len(calls) == 1


def test_toast_message_shows_user_error_verbatim():
    msg = obs_client._toast_message(errors.UserError("Field 'Video' missing"), "cap-f")
    assert msg == "Field 'Video' missing"


def test_toast_message_generic_for_unrecognized_exception():
    msg = obs_client._toast_message(RuntimeError("KeyError: 'x' at line 42"), "cap-g")
    assert "KeyError" not in msg  # never leak a raw exception repr into the toast
    assert "cap-g" in msg
    assert "wink.log" in msg


# ---------------------------------------------------------------------------
# Recorder capture flow
# ---------------------------------------------------------------------------

class _FakeStopResp:
    def __init__(self, output_path):
        self.output_path = output_path


class FakeObsClient:
    def __init__(self, output_path):
        self._output_path = output_path

    def get_version(self):
        return type("V", (), {"obs_version": "30.0", "obs_web_socket_version": "5.0"})()

    def start_record(self):
        pass

    def stop_record(self):
        return _FakeStopResp(self._output_path)

    def send(self, action, params=None, raw=False):
        if action == "GetCurrentProgramScene":
            return {"currentProgramSceneName": "Scene1"}
        if action == "GetSourceScreenshot":
            return {"imageData": "data:image/png;base64,AAAA"}
        raise AssertionError(f"unexpected action {action}")


def make_recorder(output_path, card_sent_log, error_log):
    r = obs_client.Recorder.__new__(obs_client.Recorder)
    r.cfg = {
        "obs_host": "localhost", "obs_port": 4455, "obs_password": "",
        "max_record_seconds": 60, "anki_field": "Video", "anki_poster_field": "VideoPoster",
        "anki_picture_field": "Picture", "anki_audio_field": "", "lookback_days": 2,
        "anki_connect_url": "http://x",
    }
    r.client = FakeObsClient(output_path)
    r.is_recording = False
    r.active_mode = None
    r._corr_id = None
    r._screenshot_during_recording = False
    r.connected = True
    r.safety_timer = None
    r.lock = threading.Lock()
    r.on_state_change = lambda state: None
    r.on_card_sent = lambda note_id: card_sent_log.append(note_id)
    r.on_error = lambda msg: error_log.append(msg)
    r.on_capture_state = lambda ct, st: None
    return r


@pytest.fixture
def fake_output_file(tmp_path):
    path = tmp_path / "fake_recording.mp4"
    path.write_bytes(b"FAKE_VIDEO_DATA")
    return str(path)


def _patch_media_and_anki(monkeypatch, media_calls, capture_calls, screenshot_calls,
                           note_id_capture=42, note_id_screenshot=77,
                           send_screenshot_raises=False):
    monkeypatch.setattr(obs_client.media, "wait_for_file_ready", lambda path: media_calls.append(("wait_for_file_ready", path)))

    def fake_prepare(path, tmp_dir):
        media_calls.append(("prepare_for_anki", path))
        out = os.path.join(tmp_dir, "video.webm")
        open(out, "wb").close()
        return out
    monkeypatch.setattr(obs_client.media, "prepare_for_anki", fake_prepare)

    def fake_extract_thumbnail(path, tmp_dir, frame_index):
        media_calls.append(("extract_thumbnail", path, frame_index))
        out = os.path.join(tmp_dir, f"thumb_{frame_index}.jpg")
        open(out, "wb").close()
        return out
    monkeypatch.setattr(obs_client.media, "extract_thumbnail", fake_extract_thumbnail)

    def fake_extract_audio(path, tmp_dir):
        media_calls.append(("extract_audio", path))
        out = os.path.join(tmp_dir, "audio.mp3")
        open(out, "wb").close()
        return out
    monkeypatch.setattr(obs_client.media, "extract_audio", fake_extract_audio)

    def fake_make_poster_copy(thumb_path, tmp_dir):
        media_calls.append(("make_poster_copy", thumb_path))
        out = os.path.join(tmp_dir, "poster.jpg")
        open(out, "wb").close()
        return out
    monkeypatch.setattr(obs_client.media, "make_poster_copy", fake_make_poster_copy)

    def fake_save_screenshot(data_url, tmp_dir):
        media_calls.append(("save_screenshot_data_url", data_url))
        out = os.path.join(tmp_dir, "screenshot.jpg")
        open(out, "wb").close()
        return out
    monkeypatch.setattr(obs_client.media, "save_screenshot_data_url", fake_save_screenshot)

    def fake_send_capture(cfg, video_path=None, thumb_path=None, poster_path=None, audio_path=None, note_id=None, corr_id=None):
        capture_calls.append({
            "video_path": video_path, "thumb_path": thumb_path,
            "poster_path": poster_path, "audio_path": audio_path, "corr_id": corr_id,
        })
        return note_id_capture
    monkeypatch.setattr(obs_client.anki_client, "send_capture_to_anki", fake_send_capture)

    def fake_send_screenshot(cfg, plain_path=None, poster_path=None, note_id=None, corr_id=None):
        if send_screenshot_raises:
            raise RuntimeError("simulated AnkiConnect failure")
        screenshot_calls.append({"plain_path": plain_path, "poster_path": poster_path, "corr_id": corr_id})
        return note_id_screenshot
    monkeypatch.setattr(obs_client.anki_client, "send_screenshot_as_poster", fake_send_screenshot)


def test_video_capture_without_mid_recording_screenshot_runs_auto_poster(monkeypatch, fake_output_file):
    media_calls, capture_calls, screenshot_calls = [], [], []
    _patch_media_and_anki(monkeypatch, media_calls, capture_calls, screenshot_calls)

    card_sent, errs = [], []
    r = make_recorder(fake_output_file, card_sent, errs)
    r.start(mode="video")
    corr_id = r._corr_id
    assert corr_id is not None and corr_id.startswith("cap-")
    assert r.is_recording is True

    r.stop(mode="video")
    assert r.is_recording is False
    last_call = capture_calls[-1]
    assert last_call["thumb_path"] is not None  # auto-poster ran
    assert any(c[0] == "extract_thumbnail" and c[2] == 9 for c in media_calls)  # video default frame
    assert last_call["corr_id"] == corr_id
    assert card_sent == [42]


def test_everything_capture_uses_17th_frame(monkeypatch, fake_output_file):
    media_calls, capture_calls, screenshot_calls = [], [], []
    _patch_media_and_anki(monkeypatch, media_calls, capture_calls, screenshot_calls)

    card_sent, errs = [], []
    r = make_recorder(fake_output_file, card_sent, errs)
    r.start(mode="everything")
    r.stop(mode="everything")
    assert any(c[0] == "extract_thumbnail" and c[2] == 16 for c in media_calls)


def test_screenshot_during_recording_suppresses_auto_poster(monkeypatch, fake_output_file):
    media_calls, capture_calls, screenshot_calls = [], [], []
    _patch_media_and_anki(monkeypatch, media_calls, capture_calls, screenshot_calls)

    card_sent, errs = [], []
    r = make_recorder(fake_output_file, card_sent, errs)
    r.start(mode="video")
    assert r._screenshot_during_recording is False

    r.capture_screenshot()
    assert r._screenshot_during_recording is True
    assert len(screenshot_calls) == 1
    assert card_sent == [77]

    calls_before_stop = len(media_calls)
    r.stop(mode="video")
    calls_during_stop = media_calls[calls_before_stop:]

    assert not any(c[0] == "extract_thumbnail" for c in calls_during_stop)
    assert not any(c[0] == "make_poster_copy" for c in calls_during_stop)
    video_call = capture_calls[-1]
    assert video_call["thumb_path"] is None  # won't overwrite the screenshot's poster
    assert video_call["poster_path"] is None
    assert video_call["video_path"] is not None  # the video itself still attaches
    assert card_sent == [77, 42]  # screenshot's card_sent, then the video's


def test_failed_mid_recording_screenshot_does_not_suppress_auto_poster(monkeypatch, fake_output_file):
    media_calls, capture_calls, screenshot_calls = [], [], []
    _patch_media_and_anki(monkeypatch, media_calls, capture_calls, screenshot_calls, send_screenshot_raises=True)

    card_sent, errs = [], []
    r = make_recorder(fake_output_file, card_sent, errs)
    r.start(mode="video")
    r.capture_screenshot()

    assert r._screenshot_during_recording is False  # failure -- did NOT suppress
    assert len(errs) == 1

    r.stop(mode="video")
    assert any(c[0] == "extract_thumbnail" for c in media_calls)  # auto-poster still ran


def test_stop_surfaces_specific_underlying_error(monkeypatch, fake_output_file):
    media_calls, capture_calls, screenshot_calls = [], [], []
    _patch_media_and_anki(monkeypatch, media_calls, capture_calls, screenshot_calls)

    # Raised as errors.UserError here, matching how the real
    # anki_client.send_capture_to_anki actually raises a missing-field
    # failure -- a UserError's message shows verbatim in the toast (see
    # _toast_message), unlike an unrecognized/"pipe" exception, which
    # gets a generic message instead.
    def fake_send_capture_fails(cfg, **kwargs):
        raise errors.UserError("field 'Video' not found on note type")
    monkeypatch.setattr(obs_client.anki_client, "send_capture_to_anki", fake_send_capture_fails)

    card_sent, errs = [], []
    r = make_recorder(fake_output_file, card_sent, errs)
    r.start(mode="video")
    r.stop(mode="video")

    assert errs and "field 'Video' not found" in errs[0]


def test_stop_gives_generic_toast_for_unrecognized_capture_failure(monkeypatch, fake_output_file):
    media_calls, capture_calls, screenshot_calls = [], [], []
    _patch_media_and_anki(monkeypatch, media_calls, capture_calls, screenshot_calls)

    def fake_send_capture_bug(cfg, **kwargs):
        raise RuntimeError("unexpected KeyError somewhere in the pipeline")
    monkeypatch.setattr(obs_client.anki_client, "send_capture_to_anki", fake_send_capture_bug)

    card_sent, errs = [], []
    r = make_recorder(fake_output_file, card_sent, errs)
    r.start(mode="video")
    r.stop(mode="video")

    assert errs
    assert "KeyError" not in errs[0]  # raw exception text never shown for an unclassified failure
    assert "wink.log" in errs[0]


def test_stop_with_missing_output_file_gives_specific_error(monkeypatch, tmp_path):
    media_calls, capture_calls, screenshot_calls = [], [], []
    _patch_media_and_anki(monkeypatch, media_calls, capture_calls, screenshot_calls)

    missing_path = str(tmp_path / "does_not_exist.mp4")
    card_sent, errs = [], []
    r = make_recorder(missing_path, card_sent, errs)
    r.start(mode="video")
    r.stop(mode="video")

    assert errs and "isn't there" in errs[0]
