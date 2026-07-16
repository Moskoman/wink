"""
errors.py

A small error classification used throughout the capture pipeline
(capture_common.py, ffmpeg_capture.py, anki_client.py, media.py) to
answer two questions about
any failure: (1) is this something a normal user could plausibly act on
themselves, or is it a bug/inconsistency in Wink's own code that no
amount of clicking around in Settings or Anki will fix, and (2) if it's
the former, is it worth Wink automatically retrying before bothering the
user at all.

UserError (and its subclass TransientUserError) are raised deliberately,
only at the specific points in the code where we can say with real
confidence "this is something outside Wink itself" -- Anki/AnkiConnect
not being reachable, a misconfigured field name, a note that no longer
exists, ffmpeg missing or the disk being full. Everything else -- an
unexpected response shape, a genuine ffmpeg bug, an assertion that should
never fail, any exception we didn't specifically anticipate -- is
deliberately left as a plain exception rather than being force-fit into
this hierarchy. That absence of a UserError IS the classification: "not
recognized as user-fixable" is treated as a Wink-side ("pipe") problem,
which is the safe default -- telling someone "this is your fault, go fix
it" when we're not sure is worse than just admitting it needs a look and
pointing at the log.

See capture_common.py's _attach_with_retry() for how `transient` is used
(only TransientUserErrors get automatically retried) and _toast_message()
for how the category changes what shows up in the on-screen toast.
"""


class UserError(Exception):
    """Something outside Wink's own code caused this, and a normal user
    could plausibly fix it themselves -- Anki isn't running, a field name
    in Settings doesn't match the note type, the disk is full, etc. The
    message should always be written as something directly actionable to
    show in the toast, not just a description of what broke.

    note_id, when known, is the Anki note this error happened while
    targeting (set once note resolution has succeeded -- see
    anki_client.send_capture_to_anki/send_screenshot_as_poster). A retry
    can reuse this to reattach to the SAME note instead of re-resolving
    "most recently modified" from scratch, which matters -- see
    capture_common.py's _attach_with_retry docstring for why re-resolving
    on retry would be risky."""
    transient = False

    def __init__(self, message, note_id=None):
        super().__init__(message)
        self.note_id = note_id


class TransientUserError(UserError):
    """A UserError worth automatically retrying a few times before
    surfacing to the user at all -- AnkiConnect being momentarily
    unreachable (Anki mid-launch, a brief network hiccup) or a
    verification mismatch (usually a sync/collection-lock timing issue,
    per anki_client._verify_fields_written's docstring). Not for anything
    a retry -- with no user action happening in between attempts -- has
    any realistic chance of fixing: a wrong field name will be wrong on
    the 4th attempt exactly as much as the 1st, so that stays a plain
    (non-transient) UserError instead."""
    transient = True
