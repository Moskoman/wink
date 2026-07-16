"""
anki_client.py

Thin wrapper around the AnkiConnect HTTP API.

send_capture_to_anki() handles the video-hotkey and audio-hotkey outcomes
(any combination of video/poster/audio, whichever were produced) and
send_screenshot_as_poster() handles the screenshot hotkey (which bypasses
the recording pipeline entirely and just replaces the poster). Both patch
only the field(s) they're given -- multiple captures landing on the same
card in quick succession (e.g. a video capture followed by a screenshot a
moment later) don't stomp on each other, since each call independently
looks up "most recently modified note" and updates only its own field(s).
Both now also verify the write actually took (see _verify_fields_written)
and return the note_id they wrote to, so callers can display exactly that
note afterward instead of re-resolving "most recently modified" a second
time -- see get_last_card_summary's note_id parameter, and the false
positive this closes described in its docstring.

get_last_card_summary() backs the "last card" panel in the main window,
including fetching the poster image itself for the thumbnail preview.

corr_id (a short per-capture correlation id minted by capture_common.py)
is threaded through most functions here purely for log tagging -- grep
wink.log for "[cap-xxxxxxxx]" and every stage of one specific capture
(recording/screenshot, media prep, Anki lookup, media store, field
write, verification) shows up together, in order, instead of being
interleaved with unrelated log lines from other captures or the
background "last card" refresh. Optional and defaults to None (a plain,
untagged log line) so this file's functions stay usable/testable on
their own without a real capture pipeline behind them.
"""

import base64
import logging
import os
import pathlib
import re
import time

import requests

from errors import TransientUserError, UserError

logger = logging.getLogger("wink")

_HTML_TAG = re.compile(r"<[^>]+>")


def _tag(corr_id):
    return f"[{corr_id}] " if corr_id else ""


def anki_connect(url, action, **params):
    try:
        resp = requests.post(url, json={"action": action, "version": 6, "params": params}, timeout=10)
        resp.raise_for_status()
    except (requests.exceptions.ConnectionError, requests.exceptions.Timeout) as e:
        # Classified as a TransientUserError (not a bare exception) --
        # this is far and away the most common "capture succeeded but the
        # Anki insert didn't" case in practice: Anki isn't open yet, the
        # AnkiConnect add-on isn't loaded, or Anki is momentarily busy
        # enough not to answer. All of those are things that either fix
        # themselves within a few seconds or are worth telling the user
        # about directly -- see capture_common.py's _attach_with_retry,
        # which is what actually retries on this.
        raise TransientUserError(
            f"Can't reach AnkiConnect at {url} -- make sure Anki is running with the AnkiConnect "
            f"add-on installed and enabled ({e.__class__.__name__})."
        ) from e
    data = resp.json()
    if data.get("error"):
        # Left as a plain (unclassified/"pipe") error deliberately --
        # AnkiConnect's own error strings cover everything from "note was
        # not found" to internal Anki exceptions, and guessing at which
        # of those are user-fixable from text alone would be more likely
        # to mislabel something than to help. The exact message is still
        # fully visible in wink.log and the toast either way.
        raise RuntimeError(f"AnkiConnect error on '{action}': {data['error']}")
    return data.get("result")


def get_most_recent_note(url, lookback_days, corr_id=None):
    note_ids = anki_connect(url, "findNotes", query=f"edited:{lookback_days}")
    if not note_ids:
        raise RuntimeError(f"No notes edited in the last {lookback_days} day(s) found")
    infos = anki_connect(url, "notesInfo", notes=note_ids)
    infos.sort(key=lambda n: n["mod"], reverse=True)
    logger.info(
        "%sstage=anki-lookup matched %d note(s) edited in the last %s day(s), most recent is note %s.",
        _tag(corr_id), len(infos), lookback_days, infos[0]["noteId"],
    )
    return infos[0]


def get_note_by_id(url, note_id, corr_id=None):
    """Fetches one specific note by id, in the same shape notesInfo/
    get_most_recent_note return. Returns None if the note no longer
    exists (deleted, or a stale id from before a full Anki restore) --
    callers should treat that as "fall back to most-recent" rather than
    raising, since the note having vanished isn't itself an error in
    Wink's own capture pipeline."""
    infos = anki_connect(url, "notesInfo", notes=[note_id])
    if not infos:
        logger.warning("%sstage=anki-lookup note %s no longer exists.", _tag(corr_id), note_id)
        return None
    return infos[0]


def _verify_fields_written(url, note_id, expected_fields, corr_id=None):
    """Re-fetches note_id immediately after updateNoteFields and confirms
    every field we just wrote actually shows the value we sent.

    This closes a real gap: AnkiConnect's updateNoteFields can return
    successfully (no "error" in its response) without every field
    actually taking -- e.g. a stale note reference, a sync/collection
    lock timing issue, or (per AnkiConnect's own docs) a field write that
    silently no-ops if something about the note changed between the
    lookup and the write. Previously Wink treated "no exception raised"
    as "definitely saved" and moved straight to on_card_sent(), which is
    exactly the kind of false positive that's hard to notice: the Last
    Card panel shows the new capture (it just re-reads whatever's on the
    note moments later, sometimes from a request that raced the failed
    write and briefly saw stale-but-plausible data), but the real note in
    Anki never got the new value.

    Raises with the specific mismatching field name(s) named, rather than
    letting a silent partial write look identical to a real success."""
    tag = _tag(corr_id)
    fresh = anki_connect(url, "notesInfo", notes=[note_id])
    if not fresh:
        # Not transient -- if the note is gone, retrying against the same
        # note_id can't bring it back.
        raise UserError(
            f"{tag}stage=anki-verify failed: note {note_id} no longer exists right after writing to it -- it may "
            "have been deleted or changed in Anki at that exact moment. The capture's media files are still on "
            "disk (see wink.log for the temp folder) but weren't attached to any card.",
            note_id=note_id,
        )
    fresh_fields = fresh[0]["fields"]
    mismatches = []
    for field_name, expected_value in expected_fields.items():
        actual = fresh_fields.get(field_name, {}).get("value")
        if actual != expected_value:
            mismatches.append(field_name)
    if mismatches:
        # Transient -- per this function's own docstring, this is usually
        # a sync/collection-lock timing issue that clears up within a few
        # seconds, so it's worth capture_common.py's _attach_with_retry
        # automatically trying again against this SAME note_id.
        raise TransientUserError(
            f"{tag}stage=anki-verify failed: AnkiConnect reported success, but re-reading note {note_id} shows "
            f"field(s) {mismatches} don't have the new value -- the write did not actually take. This is usually "
            "a sync/collection-lock timing issue; Wink will retry automatically. See wink.log for the exact "
            "values compared.",
            note_id=note_id,
        )
    logger.info("%sstage=anki-verify confirmed all %d written field(s) on note %s.", tag, len(expected_fields), note_id)


def _store_media(url, path, ts, suffix, label, tag="", corr_id=None):
    """tag distinguishes multiple files generated from the same capture at
    the same timestamp -- e.g. the plain "picture" frame and the
    overlaid "poster" copy of that same frame both get filenames built
    from the same `ts`, so without a tag they'd collide on an identical
    filename ("wink-<ts>.jpg" for both) and one would silently overwrite
    the other in Anki's media folder."""
    filename = f"wink-{ts}{tag}{suffix}"
    logger.info("%sstage=anki-media-store storing %s: %s", _tag(corr_id), label, filename)
    # storeMediaFile accepts a local `path` directly (no base64 needed)
    # since Wink runs on the same machine as Anki.
    result = anki_connect(url, "storeMediaFile", filename=filename, path=str(pathlib.Path(path).resolve()))
    # AnkiConnect returns the (possibly deduplicated/renamed) filename it
    # actually stored under -- normally identical to what we asked for,
    # but falling back to our own filename if the response shape is ever
    # unexpected is safer than silently writing a field that points at a
    # media file that may not match what's really on disk.
    stored_name = result if isinstance(result, str) and result else filename
    if stored_name != filename:
        logger.warning(
            "%sstage=anki-media-store AnkiConnect stored %s under a different name (%s) than requested -- using its name.",
            _tag(corr_id), label, stored_name,
        )
    return stored_name


def _make_ts():
    """Timestamp used in every media filename produced by a single capture,
    e.g. "wink-20260715-143205123.webm" -- date+time so filenames are
    identifiable at a glance when browsing Anki's media folder, plus
    milliseconds so two captures landing in the same second (e.g.
    rapid-fire screenshots) still get distinct filenames."""
    now = time.time()
    return time.strftime("%Y%m%d-%H%M%S", time.localtime(now)) + f"{int((now % 1) * 1000):03d}"


def send_capture_to_anki(cfg, video_path=None, thumb_path=None, poster_path=None, audio_path=None, note_id=None, corr_id=None):
    """Uploads whichever of {video, picture frame, video poster, audio}
    were produced by a capture, into their configured fields on the
    target note. Any of the four may be None/absent -- the video hotkey
    passes video_path/thumb_path/poster_path/audio_path (poster and audio
    each optional depending on config), the audio-only hotkey passes just
    audio_path, and a video/everything capture that had a manual
    screenshot taken mid-recording passes thumb_path/poster_path as None
    on purpose (see ffmpeg_capture.Recorder.stop()) so it doesn't
    overwrite that screenshot's already-attached poster.

    note_id: if None (the normal, first-attempt case), the target note is
    resolved as "most recently modified" the same as always. If given, it
    is used AS-IS via get_note_by_id -- no fallback to "most recently
    modified" if it's since vanished, unlike get_last_card_summary's
    read-only lookup. This is deliberate: this function *writes* to Anki,
    and a write landing on some other note than the one this specific
    capture was meant for (because a retry silently re-resolved "most
    recent" and something else had touched Anki in between) would be a
    worse failure mode than just erroring out. note_id is how
    capture_common.py's _attach_with_retry pins retries to the exact note
    the first attempt resolved -- see its docstring.

    thumb_path and poster_path are two DIFFERENT files generated from the
    same source frame (see media.make_poster_copy): thumb_path is the
    plain frame, for anki_picture_field; poster_path is a copy with the
    play-icon overlay composited on, for anki_poster_field. They used to
    be the same single file written into both fields, which meant Picture
    incorrectly showed the "play" overlay too.

    Returns the note_id written to, verified (see _verify_fields_written)
    to actually hold the new values -- callers should pass this straight
    to on_card_sent so the UI displays this exact note rather than
    independently re-resolving "most recently modified", which can race
    against anything else touching notes in the meantime.

    Raises errors.UserError (see errors.py) for anything a normal user
    could plausibly fix themselves -- AnkiConnect unreachable, a
    misconfigured field name, the target note having vanished -- and lets
    everything else (an unrecognized/"pipe" failure) propagate as-is."""
    url = cfg["anki_connect_url"]
    ts = _make_ts()

    if note_id is not None:
        note = get_note_by_id(url, note_id, corr_id=corr_id)
        if note is None:
            raise UserError(
                f"{_tag(corr_id)}The note Wink was attaching this capture to (id {note_id}) no longer exists -- "
                "it may have been deleted or changed in Anki while this capture was being processed. The "
                "capture's media files are still on disk if you want to attach them by hand; see wink.log.",
                note_id=note_id,
            )
    else:
        note = get_most_recent_note(url, cfg["lookback_days"], corr_id=corr_id)

    try:
        fields_to_update = {}

        if video_path:
            field_name = cfg["anki_field"]
            if field_name not in note["fields"]:
                raise UserError(
                    f'Note type "{note["modelName"]}" has no field called "{field_name}". '
                    f'Edit anki_field in Settings. Available fields: {list(note["fields"].keys())}'
                )
            # We write the BARE filename into the field, not an HTML tag --
            # see README.md ("Important" note) for why. We always replace
            # rather than append: a field consumed as a single src= value
            # can only sensibly hold one filename at a time.
            fields_to_update[field_name] = _store_media(
                url, video_path, ts, pathlib.Path(video_path).suffix, "video", corr_id=corr_id
            )

        # anki_poster_field keeps this app's established bare-filename
        # convention (it's consumed by the same kind of custom card template
        # as anki_field/Video -- see the comment above). Gets the overlaid
        # "play" copy.
        poster_field_name = (cfg.get("anki_poster_field") or "").strip()
        if poster_path and os.path.exists(poster_path) and poster_field_name:
            if poster_field_name in note["fields"]:
                fields_to_update[poster_field_name] = _store_media(
                    url, poster_path, ts, ".jpg", "poster", tag="-poster", corr_id=corr_id
                )
            else:
                logger.warning(
                    '%sstage=anki-field-write note type "%s" has no field called "%s" -- skipping poster field '
                    "(video will still be attached, just without a poster).",
                    _tag(corr_id), note["modelName"], poster_field_name,
                )

        # anki_picture_field is treated as a normal Anki media field, not a
        # bare-filename one -- most note types render {{Picture}} expecting
        # actual <img> HTML the way Anki's own note editor writes it, so a
        # bare filename here just shows as literal text instead of an image.
        # Gets the plain (non-overlaid) frame.
        picture_field_name = (cfg.get("anki_picture_field") or "").strip()
        if thumb_path and os.path.exists(thumb_path) and picture_field_name:
            if picture_field_name in note["fields"]:
                picture_filename = _store_media(url, thumb_path, ts, ".jpg", "picture", tag="-picture", corr_id=corr_id)
                fields_to_update[picture_field_name] = f'<img src="{picture_filename}">'
            else:
                logger.warning(
                    '%sstage=anki-field-write note type "%s" has no field called "%s" -- skipping picture field '
                    "(video will still be attached, just without this field's image).",
                    _tag(corr_id), note["modelName"], picture_field_name,
                )

        audio_field_name = (cfg.get("anki_audio_field") or "").strip()
        if audio_path and os.path.exists(audio_path) and audio_field_name:
            if audio_field_name in note["fields"]:
                # Audio uses Anki's own native [sound:...] tag handling --
                # unlike Video/VideoPoster, this field's raw content IS the
                # tag, not a bare filename for a template to build markup from.
                audio_filename = _store_media(url, audio_path, ts, ".mp3", "audio", corr_id=corr_id)
                fields_to_update[audio_field_name] = f"[sound:{audio_filename}]"
            else:
                logger.warning(
                    '%sstage=anki-field-write note type "%s" has no field called "%s" -- skipping audio.',
                    _tag(corr_id), note["modelName"], audio_field_name,
                )

        if not fields_to_update:
            # Previously this just logged a warning and returned -- which
            # meant the audio-only hotkey (video_path/thumb_path both None,
            # so this is the ONLY thing the call was trying to do) could
            # fail completely with nothing but a line in wink.log to show
            # for it. Raising here instead means it reaches the caller and
            # gets surfaced via on_error, not just the log file. The most
            # common real cause is anki_audio_field in Settings not
            # matching the note type's actual field name exactly
            # (case-sensitive) -- see the warning logged just above this.
            raise UserError(
                f"{_tag(corr_id)}stage=anki-field-write nothing to attach -- no matching fields configured for this "
                "capture. Check the field names in Settings match your Anki note type exactly (see wink.log for details)."
            )

        logger.info("%sstage=anki-field-write writing fields: %s", _tag(corr_id), list(fields_to_update.keys()))
        anki_connect(url, "updateNoteFields", note={"id": note["noteId"], "fields": fields_to_update})
        _verify_fields_written(url, note["noteId"], fields_to_update, corr_id=corr_id)
    except UserError as e:
        # Backfill note_id for anything raised without already knowing it
        # (e.g. a TransientUserError from anki_connect() itself, which has
        # no idea what note it was called on behalf of) -- this is what
        # lets _attach_with_retry pin a retry to this exact note.
        if e.note_id is None:
            e.note_id = note["noteId"]
        raise

    preview_field = next(iter(note["fields"].values()))["value"]
    preview = (preview_field or "")[:60] or str(note["noteId"])
    logger.info('%sAdded to card: "%s"', _tag(corr_id), preview)
    return note["noteId"]


def send_screenshot_as_poster(cfg, plain_path=None, poster_path=None, note_id=None, corr_id=None):
    """Uploads a manually-captured screenshot, replacing whatever was on
    the target note before (the auto-picked video frame, or an earlier
    screenshot). plain_path and poster_path are two different files from
    the same screenshot (see media.make_poster_copy) -- plain_path (no
    overlay) goes into anki_picture_field as <img> HTML, poster_path
    (with the play-icon overlay) goes into anki_poster_field as a bare
    filename, matching send_capture_to_anki's split for the same reasons
    (see its docstring).

    note_id: same contract as send_capture_to_anki's note_id parameter --
    None resolves "most recently modified" as before; given, it's used
    as-is with no silent fallback, so a retry always lands on the exact
    note the first attempt targeted. See send_capture_to_anki's docstring
    for why that matters.

    Returns the note_id written to (verified -- see
    _verify_fields_written), same contract as send_capture_to_anki.
    Raises errors.UserError for user-fixable failures -- see
    send_capture_to_anki's docstring."""
    url = cfg["anki_connect_url"]
    poster_field_name = (cfg.get("anki_poster_field") or "").strip()
    picture_field_name = (cfg.get("anki_picture_field") or "").strip()
    if not poster_field_name and not picture_field_name:
        raise UserError(
            f"{_tag(corr_id)}stage=anki-field-write neither anki_poster_field nor anki_picture_field is "
            "configured -- nothing to attach the screenshot to."
        )

    if note_id is not None:
        note = get_note_by_id(url, note_id, corr_id=corr_id)
        if note is None:
            raise UserError(
                f"{_tag(corr_id)}The note Wink was attaching this screenshot to (id {note_id}) no longer exists -- "
                "it may have been deleted or changed in Anki while this screenshot was being processed. The "
                "screenshot's image files are still on disk if you want to attach them by hand; see wink.log.",
                note_id=note_id,
            )
    else:
        note = get_most_recent_note(url, cfg["lookback_days"], corr_id=corr_id)

    try:
        ts = _make_ts()
        fields_to_update = {}

        if poster_path and poster_field_name:
            if poster_field_name in note["fields"]:
                fields_to_update[poster_field_name] = _store_media(
                    url, poster_path, ts, ".jpg", "screenshot poster", tag="-poster", corr_id=corr_id
                )
            else:
                logger.warning(
                    '%sstage=anki-field-write note type "%s" has no field called "%s" -- skipping poster field for this screenshot.',
                    _tag(corr_id), note["modelName"], poster_field_name,
                )

        if plain_path and picture_field_name:
            if picture_field_name in note["fields"]:
                picture_filename = _store_media(
                    url, plain_path, ts, ".jpg", "screenshot picture", tag="-picture", corr_id=corr_id
                )
                fields_to_update[picture_field_name] = f'<img src="{picture_filename}">'
            else:
                logger.warning(
                    '%sstage=anki-field-write note type "%s" has no field called "%s" -- skipping picture field for this screenshot.',
                    _tag(corr_id), note["modelName"], picture_field_name,
                )

        if not fields_to_update:
            raise UserError(
                f'{_tag(corr_id)}stage=anki-field-write note type "{note["modelName"]}" has neither a '
                f'"{poster_field_name}" nor a "{picture_field_name}" field. '
                "Edit anki_poster_field/anki_picture_field in Settings."
            )

        logger.info("%sstage=anki-field-write writing fields: %s", _tag(corr_id), list(fields_to_update.keys()))
        anki_connect(url, "updateNoteFields", note={"id": note["noteId"], "fields": fields_to_update})
        _verify_fields_written(url, note["noteId"], fields_to_update, corr_id=corr_id)
    except UserError as e:
        if e.note_id is None:
            e.note_id = note["noteId"]
        raise

    logger.info("%sScreenshot set (fields: %s)", _tag(corr_id), list(fields_to_update.keys()))
    return note["noteId"]


def open_note_in_anki(cfg, note_id):
    """Opens Anki's Browse window filtered to a single note -- backs the
    "open" shortcut on the main window's "last card" panel. Uses guiBrowse
    rather than the newer guiEditNote action, since guiBrowse has been a
    standard AnkiConnect action for far longer and is more broadly
    compatible across AnkiConnect versions people might have installed."""
    url = cfg["anki_connect_url"]
    anki_connect(url, "guiBrowse", query=f"nid:{note_id}")


def get_last_card_summary(cfg, note_id=None, corr_id=None):
    """Returns {"word", "note_id", "deck", "model", "poster_bytes",
    "modified"} for a note within the configured lookback window --
    "word" is just that note's first field, HTML-stripped, same as the
    log preview line uses; there's no assumption about your note type's
    field names. "poster_bytes" is the raw image bytes for
    anki_poster_field's current value (None if there's no poster
    field/value/file), used for the thumbnail preview in the "last card"
    panel. "modified" is note["mod"] (AnkiConnect's Unix seconds mod
    time) formatted as a local date/time string, shown in the same panel
    so it's obvious at a glance whether this really is the capture you
    just made.

    If note_id is given, fetches that SPECIFIC note (falling back to the
    usual "most recently modified" lookup only if it's since vanished --
    logged as a warning either way) instead of independently re-resolving
    "most recently modified". This is what wink.py's on_card_sent wiring
    passes right after a capture: send_capture_to_anki/
    send_screenshot_as_poster already know exactly which note they just
    wrote to, and displaying anything else here would reopen the same
    race this was built to close (two things landing on Anki close
    together, whichever one's own independent "most recent" re-query
    happens to run last wins the display -- regardless of which one the
    person is actually looking at the result of). The manual refresh
    icon in the window still calls this with no note_id, which is the
    right behavior there -- that's a deliberate "show me whatever's most
    recently modified right now" action.

    Raises the same way get_most_recent_note() does (e.g. no notes
    found, AnkiConnect unreachable) -- callers should catch and treat as
    "nothing to show"."""
    url = cfg["anki_connect_url"]
    note = None
    if note_id is not None:
        note = get_note_by_id(url, note_id, corr_id=corr_id)
        if note is None:
            logger.warning(
                "%sstage=anki-lookup note %s not found for Last Card refresh -- falling back to most-recently-modified.",
                _tag(corr_id), note_id,
            )
    if note is None:
        note = get_most_recent_note(url, cfg["lookback_days"], corr_id=corr_id)

    raw_word = next(iter(note["fields"].values()))["value"] or ""
    word = _HTML_TAG.sub("", raw_word).strip()

    mod_ts = note.get("mod")
    modified = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(mod_ts)) if mod_ts else "?"

    deck = "?"
    card_ids = note.get("cards") or []
    if card_ids:
        cards_info = anki_connect(url, "cardsInfo", cards=card_ids)
        if cards_info:
            deck = cards_info[0].get("deckName", "?")

    poster_bytes = None
    poster_field_name = (cfg.get("anki_poster_field") or "").strip()
    if poster_field_name and poster_field_name in note["fields"]:
        poster_filename = (note["fields"][poster_field_name]["value"] or "").strip()
        if poster_filename:
            try:
                b64 = anki_connect(url, "retrieveMediaFile", filename=poster_filename)
                if b64:
                    poster_bytes = base64.b64decode(b64)
            except Exception as e:
                logger.warning("%sCould not retrieve poster image %s: %s", _tag(corr_id), poster_filename, e)

    return {
        "word": word[:80] or str(note["noteId"]),
        "note_id": note["noteId"],
        "deck": deck,
        "model": note["modelName"],
        "poster_bytes": poster_bytes,
        "modified": modified,
    }
