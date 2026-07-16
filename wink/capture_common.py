"""
capture_common.py

Small, capture-mechanism-agnostic helpers shared by every capture path in
Wink. Originally lived inside obs_client.py (back when OBS was the only
capture backend) and were imported from there by ffmpeg_capture.py's
experimental test hotkey; pulled out into their own module once OBS was
removed entirely and ffmpeg_capture.Recorder became the only capture
engine, so nothing here still has to pretend to be OBS-specific.

_new_corr_id() mints a short per-capture correlation id, threaded through
every log line and into anki_client.py's own stage logs, and into
on_error's message. Grep wink.log for "[cap-xxxxxxxx]" to see one specific
capture's whole story -- which stage it was in, in order, when something
failed -- instead of a single generic "Failed to prepare/send capture to
Anki" line with no indication of where.

_attach_with_retry() retries the Anki-attach step of a capture (store
media + write fields + verify) on a TransientUserError, with exponential
backoff, always pinned to the same note across retries. _toast_message()
picks what actually shows in the on-screen toast based on errors.py's
UserError/TransientUserError classification.

See errors.py's module docstring for the full UserError/"pipe error"
reasoning these two functions build on.
"""

import logging
import time

from errors import TransientUserError, UserError

logger = logging.getLogger("wink")

# How many times to retry the Anki-attach step of a capture (store media +
# write fields + verify) after a TransientUserError, and the base delay
# between attempts (doubles each retry: 1.5s, 3s, 6s -- ~10.5s worst case
# added latency across all 4 attempts before giving up). Tuned for "Anki's
# collection was momentarily locked mid-sync" style hiccups, which
# normally clear up within a couple of seconds.
_ATTACH_MAX_ATTEMPTS = 4
_ATTACH_BASE_DELAY = 1.5


def _new_corr_id():
    import uuid
    return "cap-" + uuid.uuid4().hex[:8]


def _attach_with_retry(fn, corr_id, max_attempts=_ATTACH_MAX_ATTEMPTS, base_delay=_ATTACH_BASE_DELAY, seed_note_id=None):
    """Calls fn(note_id) -- a one-arg wrapper around
    anki_client.send_capture_to_anki/send_screenshot_as_poster, taking
    the note_id to pin to (None on the first attempt, which lets those
    functions resolve "most recently modified" themselves as usual).
    Retries on TransientUserError with exponential backoff, up to
    max_attempts total.

    Every retry after the first reuses whatever note the previous attempt
    targeted (via the exception's note_id, set by anki_client.py once
    note resolution succeeds) instead of letting a retry re-resolve
    "most recently modified" from scratch -- something else could touch
    Anki in the few seconds between attempts, and silently reattaching
    this capture to a DIFFERENT note than the one it was actually meant
    for would be a worse failure than just erroring out.

    seed_note_id lets the very FIRST attempt start already pinned, rather
    than None -- used by ffmpeg_capture.retry_pending_attachment() for a
    manual re-insertion, where pending_attachments.py already recorded
    which note_id (if any) the original, now-abandoned attempt had
    resolved. Without this, a manual retry days later would re-resolve
    "most recently modified" from scratch and could silently land on a
    completely different note than the one the capture actually belonged
    to. None (the default) preserves the original "resolve fresh" behavior
    for a brand-new capture that's never been attempted before.

    A non-transient UserError (e.g. a misconfigured field name -- no
    amount of retrying fixes that) or any other/unrecognized exception (a
    "pipe" error -- a bug, not something a retry can help with) is not
    retried at all and propagates on the very first attempt."""
    note_id = seed_note_id
    attempt = 0
    while True:
        attempt += 1
        try:
            return fn(note_id)
        except TransientUserError as e:
            note_id = e.note_id or note_id
            if attempt >= max_attempts:
                logger.error("[%s] Giving up attaching to Anki after %d attempt(s): %s", corr_id, attempt, e)
                raise
            delay = base_delay * (2 ** (attempt - 1))
            logger.warning(
                "[%s] Transient error attaching to Anki (attempt %d/%d) -- retrying in %.1fs: %s",
                corr_id, attempt, max_attempts, delay, e,
            )
            time.sleep(delay)


def _toast_message(e, corr_id):
    """Formats what on_error (the on-screen toast) shows for a capture
    failure, based on its classification (see errors.py). A UserError's
    message is already written to be directly actionable (names the
    misconfigured field, says Anki isn't reachable, etc.) so it's shown
    as-is. Anything else -- an exception not specifically recognized as
    user-fixable -- gets a deliberately generic toast instead of a raw
    Python exception repr (wouldn't fit the status line, wouldn't mean
    anything to a non-developer either way), tagged with the corr_id so
    the full detail is one grep of wink.log away."""
    if isinstance(e, UserError):
        return str(e)
    return f"Something went wrong attaching your capture ([{corr_id}]) -- see wink.log for details."
