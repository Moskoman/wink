"""
test_errors.py

Covers errors.py's UserError/TransientUserError classification -- the
foundation the retry logic (capture_common._attach_with_retry) and toast
formatting (capture_common._toast_message) both build on. See errors.py's
module docstring for the reasoning behind the "absence of UserError means
pipe error" design.
"""

import errors


def test_user_error_is_not_transient_by_default():
    e = errors.UserError("something broke")
    assert e.transient is False


def test_transient_user_error_is_transient():
    e = errors.TransientUserError("Anki is momentarily busy")
    assert e.transient is True


def test_transient_user_error_is_a_user_error():
    # This is what lets capture_common._toast_message's isinstance(e, UserError)
    # check catch both flavors uniformly, and what lets
    # anki_client.py's `except UserError as e:` note_id-backfill blocks
    # catch a TransientUserError too.
    assert issubclass(errors.TransientUserError, errors.UserError)


def test_user_error_carries_note_id_when_given():
    e = errors.UserError("bad field name", note_id=42)
    assert e.note_id == 42


def test_user_error_note_id_defaults_to_none():
    e = errors.UserError("bad field name")
    assert e.note_id is None


def test_user_error_message_is_preserved():
    e = errors.UserError("Can't reach AnkiConnect")
    assert str(e) == "Can't reach AnkiConnect"
