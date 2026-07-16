"""
test_anki_client.py

Covers anki_client.py's error classification, note_id pinning (no silent
fallback to "most recently modified" on the write path -- see
send_capture_to_anki's docstring for why that's deliberate), and the
read-after-write verification that closes the false-positive bug where
Anki reported success but the field never actually took.

All AnkiConnect network calls are faked by monkeypatching
anki_client.anki_connect for the duration of each test -- these are unit
tests of Wink's own logic, not integration tests against a real Anki, so
nothing here needs AnkiConnect actually running.
"""

import requests

import anki_client
import errors
import pytest


def test_anki_connect_classifies_connection_error_as_transient():
    def fake_post(*a, **k):
        raise requests.exceptions.ConnectionError("Connection refused")

    real_post = requests.post
    requests.post = fake_post
    try:
        with pytest.raises(errors.TransientUserError, match="AnkiConnect"):
            anki_client.anki_connect("http://127.0.0.1:8765", "version")
    finally:
        requests.post = real_post


def test_anki_connect_classifies_timeout_as_transient():
    def fake_post(*a, **k):
        raise requests.exceptions.Timeout("timed out")

    real_post = requests.post
    requests.post = fake_post
    try:
        with pytest.raises(errors.TransientUserError):
            anki_client.anki_connect("http://127.0.0.1:8765", "version")
    finally:
        requests.post = real_post


def test_verify_fields_written_passes_when_fields_match(monkeypatch):
    monkeypatch.setattr(
        anki_client, "anki_connect",
        lambda url, action, **params: [{"noteId": 123, "fields": {"Video": {"value": "wink-1.webm"}}}],
    )
    # Should not raise.
    anki_client._verify_fields_written("http://x", 123, {"Video": "wink-1.webm"}, corr_id="cap-a")


def test_verify_fields_written_raises_transient_on_mismatch(monkeypatch):
    monkeypatch.setattr(
        anki_client, "anki_connect",
        lambda url, action, **params: [{"noteId": 123, "fields": {"Video": {"value": "STALE"}}}],
    )
    with pytest.raises(errors.TransientUserError, match="Video") as exc_info:
        anki_client._verify_fields_written("http://x", 123, {"Video": "wink-1.webm"}, corr_id="cap-b")
    # capture_common._attach_with_retry pins retries to this note_id -- must be set.
    assert exc_info.value.note_id == 123


def test_verify_fields_written_raises_nontransient_when_note_vanished(monkeypatch):
    monkeypatch.setattr(anki_client, "anki_connect", lambda url, action, **params: [])
    with pytest.raises(errors.UserError) as exc_info:
        anki_client._verify_fields_written("http://x", 999, {"Video": "x"}, corr_id="cap-c")
    assert exc_info.value.transient is False
    assert "999" in str(exc_info.value)


class _FakeAnkiConnectPinnedVanished:
    """note_id was pinned by a previous attempt, but the note has since
    vanished -- send_capture_to_anki must NOT fall back to "most recently
    modified" here, unlike the read-only get_last_card_summary path."""

    def __call__(self, url, action, **params):
        if action == "notesInfo":
            return []
        if action == "findNotes":
            raise AssertionError("must not fall back to findNotes when note_id was explicitly pinned")
        raise AssertionError(f"unexpected action {action}")


def test_send_capture_to_anki_pinned_vanished_note_raises_without_fallback(monkeypatch):
    monkeypatch.setattr(anki_client, "anki_connect", _FakeAnkiConnectPinnedVanished())
    cfg = {"anki_connect_url": "http://x", "lookback_days": 2, "anki_field": "Video"}
    with pytest.raises(errors.UserError) as exc_info:
        anki_client.send_capture_to_anki(cfg, video_path="/tmp/x.webm", note_id=555, corr_id="cap-d")
    assert exc_info.value.transient is False  # retrying the same vanished note_id can't help
    assert "555" in str(exc_info.value)


def test_send_capture_to_anki_missing_field_raises_nontransient_with_note_id(monkeypatch):
    def fake_anki_connect(url, action, **params):
        if action == "findNotes":
            return [999]
        if action == "notesInfo":
            return [{"noteId": 999, "modelName": "Basic", "fields": {"Front": {"value": "hi"}}, "mod": 1, "cards": [1]}]
        raise AssertionError(f"unexpected action {action}")

    monkeypatch.setattr(anki_client, "anki_connect", fake_anki_connect)
    cfg = {"anki_connect_url": "http://x", "lookback_days": 2, "anki_field": "Video"}
    with pytest.raises(errors.UserError, match="Video") as exc_info:
        anki_client.send_capture_to_anki(cfg, video_path="/tmp/x.webm", corr_id="cap-e")
    assert exc_info.value.transient is False
    # Backfilled from the note that WAS resolved, even though the error
    # itself was raised before the write ever happened.
    assert exc_info.value.note_id == 999


def test_send_capture_to_anki_pinned_note_found_uses_get_note_by_id_not_find_notes(monkeypatch):
    note_state = {"Video": {"value": ""}}
    notes_info_calls = []

    def fake_anki_connect(url, action, **params):
        if action == "notesInfo":
            notes_info_calls.append(params.get("notes"))
            return [{"noteId": 777, "modelName": "Basic", "fields": dict(note_state), "mod": 1, "cards": [1]}]
        if action == "findNotes":
            raise AssertionError("must not call findNotes when note_id was explicitly given and found")
        if action == "storeMediaFile":
            return "wink-x.webm"
        if action == "updateNoteFields":
            for field_name, value in params["note"]["fields"].items():
                note_state[field_name] = {"value": value}
            return None
        raise AssertionError(f"unexpected action {action}")

    monkeypatch.setattr(anki_client, "anki_connect", fake_anki_connect)
    cfg = {"anki_connect_url": "http://x", "lookback_days": 2, "anki_field": "Video"}
    note_id = anki_client.send_capture_to_anki(cfg, video_path="/tmp/x.webm", note_id=777, corr_id="cap-f")

    assert note_id == 777
    assert [777] in notes_info_calls


def test_get_last_card_summary_with_note_id_fetches_that_specific_note(monkeypatch):
    specific = {"noteId": 555, "fields": {"Word": {"value": "hello"}}, "modelName": "Basic", "mod": 1000, "cards": [1]}
    most_recent = {"noteId": 999, "fields": {"Word": {"value": "other"}}, "modelName": "Basic", "mod": 2000, "cards": [2]}
    calls = []

    def fake_anki_connect(url, action, **params):
        calls.append(action)
        if action == "notesInfo" and params.get("notes") == [555]:
            return [specific]
        if action == "findNotes":
            return [999]
        if action == "notesInfo" and params.get("notes") == [999]:
            return [most_recent]
        if action == "cardsInfo":
            return [{"deckName": "TestDeck"}]
        if action == "retrieveMediaFile":
            return None
        raise AssertionError(f"unexpected action {action} params={params}")

    monkeypatch.setattr(anki_client, "anki_connect", fake_anki_connect)
    cfg = {"anki_connect_url": "http://x", "lookback_days": 2, "anki_poster_field": ""}
    result = anki_client.get_last_card_summary(cfg, note_id=555, corr_id="cap-g")

    assert result["note_id"] == 555
    assert "findNotes" not in calls  # didn't need to re-resolve "most recent"


def test_get_last_card_summary_falls_back_when_pinned_note_vanished(monkeypatch):
    most_recent = {"noteId": 999, "fields": {"Word": {"value": "other"}}, "modelName": "Basic", "mod": 2000, "cards": [2]}

    def fake_anki_connect(url, action, **params):
        if action == "notesInfo" and params.get("notes") == [555]:
            return []  # vanished
        if action == "findNotes":
            return [999]
        if action == "notesInfo" and params.get("notes") == [999]:
            return [most_recent]
        if action == "cardsInfo":
            return [{"deckName": "TestDeck"}]
        if action == "retrieveMediaFile":
            return None
        raise AssertionError(f"unexpected action {action} params={params}")

    monkeypatch.setattr(anki_client, "anki_connect", fake_anki_connect)
    cfg = {"anki_connect_url": "http://x", "lookback_days": 2, "anki_poster_field": ""}
    result = anki_client.get_last_card_summary(cfg, note_id=555, corr_id="cap-h")

    # Read-only lookup path -- unlike send_capture_to_anki, falling back
    # here is fine (nothing gets written to the wrong note).
    assert result["note_id"] == 999
