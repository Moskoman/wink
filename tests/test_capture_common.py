"""
test_capture_common.py

Covers capture_common.py's pure logic: _attach_with_retry (the retry-
with-backoff wrapper around the Anki-attach step) and _toast_message (how
a failure gets formatted for the on-screen toast depending on its
errors.py classification). These used to live in obs_client.py and were
tested in the now-archived tests/test_obs_client.py -- ported here
unchanged (aside from the module reference) once the helpers moved to
their own OBS-agnostic module, see capture_common.py's docstring.
"""

import errors
import capture_common
import pytest


def test_attach_with_retry_succeeds_on_first_try(monkeypatch):
    monkeypatch.setattr(capture_common.time, "sleep", lambda s: None)
    calls = []

    def fn(note_id):
        calls.append(note_id)
        return 42

    result = capture_common._attach_with_retry(fn, "cap-a")
    assert result == 42
    assert calls == [None]  # first attempt always resolves fresh


def test_attach_with_retry_recovers_and_pins_note_id_on_retry(monkeypatch):
    sleeps = []
    monkeypatch.setattr(capture_common.time, "sleep", lambda s: sleeps.append(s))
    calls = []
    attempt = {"n": 0}

    def fn(note_id):
        attempt["n"] += 1
        calls.append(note_id)
        if attempt["n"] == 1:
            raise errors.TransientUserError("Anki busy", note_id=999)
        return 999

    result = capture_common._attach_with_retry(fn, "cap-b")
    assert result == 999
    assert calls == [None, 999]  # retry pinned to the note the exception carried
    assert sleeps == [capture_common._ATTACH_BASE_DELAY]


def test_attach_with_retry_gives_up_after_max_attempts_with_doubling_backoff(monkeypatch):
    sleeps = []
    monkeypatch.setattr(capture_common.time, "sleep", lambda s: sleeps.append(s))
    calls = []

    def fn(note_id):
        calls.append(note_id)
        raise errors.TransientUserError("still busy", note_id=123)

    with pytest.raises(errors.TransientUserError):
        capture_common._attach_with_retry(fn, "cap-c", max_attempts=4, base_delay=1.5)

    assert len(calls) == 4
    assert calls[1:] == [123, 123, 123]  # every retry pinned
    assert sleeps == [1.5, 3.0, 6.0]


def test_attach_with_retry_does_not_retry_nontransient_user_error(monkeypatch):
    monkeypatch.setattr(capture_common.time, "sleep", lambda s: (_ for _ in ()).throw(AssertionError("should never sleep")))
    calls = []

    def fn(note_id):
        calls.append(note_id)
        raise errors.UserError("bad field name")

    with pytest.raises(errors.UserError, match="bad field name"):
        capture_common._attach_with_retry(fn, "cap-d")
    assert len(calls) == 1  # no retry attempted


def test_attach_with_retry_does_not_retry_unrecognized_exception(monkeypatch):
    calls = []

    def fn(note_id):
        calls.append(note_id)
        raise RuntimeError("some ffmpeg bug")

    with pytest.raises(RuntimeError):
        capture_common._attach_with_retry(fn, "cap-e")
    assert len(calls) == 1


def test_toast_message_shows_user_error_verbatim():
    msg = capture_common._toast_message(errors.UserError("Field 'Video' missing"), "cap-f")
    assert msg == "Field 'Video' missing"


def test_toast_message_generic_for_unrecognized_exception():
    msg = capture_common._toast_message(RuntimeError("KeyError: 'x' at line 42"), "cap-g")
    assert "KeyError" not in msg  # never leak a raw exception repr into the toast
    assert "cap-g" in msg
    assert "wink.log" in msg


def test_new_corr_id_has_expected_shape():
    corr_id = capture_common._new_corr_id()
    assert corr_id.startswith("cap-")
    assert len(corr_id) == len("cap-") + 8
