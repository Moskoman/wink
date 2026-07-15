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

get_last_card_summary() backs the "last card" panel in the main window,
including fetching the poster image itself for the thumbnail preview.
"""

import base64
import logging
import os
import pathlib
import re
import time

import requests

logger = logging.getLogger("wink")

_HTML_TAG = re.compile(r"<[^>]+>")


def anki_connect(url, action, **params):
    resp = requests.post(url, json={"action": action, "version": 6, "params": params}, timeout=10)
    resp.raise_for_status()
    data = resp.json()
    if data.get("error"):
        raise RuntimeError(f"AnkiConnect error on '{action}': {data['error']}")
    return data.get("result")


def get_most_recent_note(url, lookback_days):
    note_ids = anki_connect(url, "findNotes", query=f"edited:{lookback_days}")
    if not note_ids:
        raise RuntimeError(f"No notes edited in the last {lookback_days} day(s) found")
    infos = anki_connect(url, "notesInfo", notes=note_ids)
    infos.sort(key=lambda n: n["mod"], reverse=True)
    return infos[0]


def _store_media(url, path, ts, suffix, label):
    filename = f"wink-{ts}{suffix}"
    logger.info("Storing %s in Anki: %s", label, filename)
    # storeMediaFile accepts a local `path` directly (no base64 needed)
    # since Wink runs on the same machine as Anki.
    anki_connect(url, "storeMediaFile", filename=filename, path=str(pathlib.Path(path).resolve()))
    return filename


def send_capture_to_anki(cfg, video_path=None, thumb_path=None, audio_path=None):
    """Uploads whichever of {video, poster thumbnail, audio} were produced
    by a capture, into their configured fields on the most recently
    modified note. Any of the three may be None/absent -- the video
    hotkey passes all three it has (poster and audio are each optional
    depending on config), the audio-only hotkey passes just audio_path."""
    url = cfg["anki_connect_url"]
    ts = int(time.time() * 1000)
    note = get_most_recent_note(url, cfg["lookback_days"])
    fields_to_update = {}

    if video_path:
        field_name = cfg["anki_field"]
        if field_name not in note["fields"]:
            raise RuntimeError(
                f'Note type "{note["modelName"]}" has no field called "{field_name}". '
                f'Edit anki_field in Settings. Available fields: {list(note["fields"].keys())}'
            )
        # We write the BARE filename into the field, not an HTML tag -- see
        # README.md ("Important" note) for why. We always replace rather
        # than append: a field consumed as a single src= value can only
        # sensibly hold one filename at a time.
        fields_to_update[field_name] = _store_media(url, video_path, ts, pathlib.Path(video_path).suffix, "video")

    poster_field_name = (cfg.get("anki_poster_field") or "").strip()
    if thumb_path and os.path.exists(thumb_path) and poster_field_name:
        if poster_field_name in note["fields"]:
            fields_to_update[poster_field_name] = _store_media(url, thumb_path, ts, ".jpg", "thumbnail")
        else:
            logger.warning(
                'Note type "%s" has no field called "%s" -- skipping poster '
                "(video will still be attached, just without a thumbnail).",
                note["modelName"], poster_field_name,
            )

    audio_field_name = (cfg.get("anki_audio_field") or "").strip()
    if audio_path and os.path.exists(audio_path) and audio_field_name:
        if audio_field_name in note["fields"]:
            # Audio uses Anki's own native [sound:...] tag handling --
            # unlike Video/VideoPoster, this field's raw content IS the
            # tag, not a bare filename for a template to build markup from.
            audio_filename = _store_media(url, audio_path, ts, ".mp3", "audio")
            fields_to_update[audio_field_name] = f"[sound:{audio_filename}]"
        else:
            logger.warning(
                'Note type "%s" has no field called "%s" -- skipping audio.',
                note["modelName"], audio_field_name,
            )

    if not fields_to_update:
        # Previously this just logged a warning and returned -- which meant
        # the audio-only hotkey (video_path/thumb_path both None, so this is
        # the ONLY thing the call was trying to do) could fail completely
        # with nothing but a line in wink.log to show for it: OBS would
        # record fine, but the card would never be touched. Raising here
        # instead means that failure reaches the caller (obs_client.Recorder
        # .stop()) and gets surfaced in the window via on_error, not just
        # the log file. The most common real cause is anki_audio_field in
        # Settings not matching the note type's actual field name exactly
        # (case-sensitive) -- see the warning logged just above this, which
        # names the field it looked for.
        raise RuntimeError(
            "Nothing to attach to Anki -- no matching fields configured for this capture. "
            "Check the field names in Settings match your Anki note type exactly (see wink.log for details)."
        )

    anki_connect(url, "updateNoteFields", note={"id": note["noteId"], "fields": fields_to_update})

    preview_field = next(iter(note["fields"].values()))["value"]
    preview = (preview_field or "")[:60] or str(note["noteId"])
    logger.info('Added to card: "%s"', preview)


def send_screenshot_as_poster(cfg, image_path):
    """Uploads a manually-captured screenshot as the new poster for the
    most recently modified note, replacing whatever was there before (the
    auto-picked video frame, or an earlier screenshot). No separate field
    -- the screenshot hotkey targets anki_poster_field directly."""
    url = cfg["anki_connect_url"]
    poster_field_name = (cfg.get("anki_poster_field") or "").strip()
    if not poster_field_name:
        raise RuntimeError("anki_poster_field isn't configured -- nothing to attach the screenshot to.")

    note = get_most_recent_note(url, cfg["lookback_days"])
    if poster_field_name not in note["fields"]:
        raise RuntimeError(
            f'Note type "{note["modelName"]}" has no field called "{poster_field_name}". '
            f"Edit anki_poster_field in Settings."
        )

    ts = int(time.time() * 1000)
    filename = _store_media(url, image_path, ts, ".jpg", "screenshot")
    anki_connect(url, "updateNoteFields", note={"id": note["noteId"], "fields": {poster_field_name: filename}})
    logger.info("Screenshot set as poster: %s", filename)


def open_note_in_anki(cfg, note_id):
    """Opens Anki's Browse window filtered to a single note -- backs the
    "open" shortcut on the main window's "last card" panel. Uses guiBrowse
    rather than the newer guiEditNote action, since guiBrowse has been a
    standard AnkiConnect action for far longer and is more broadly
    compatible across AnkiConnect versions people might have installed."""
    url = cfg["anki_connect_url"]
    anki_connect(url, "guiBrowse", query=f"nid:{note_id}")


def get_last_card_summary(cfg):
    """Returns {"word", "note_id", "deck", "model", "poster_bytes"} for the
    most recently modified note within the configured lookback window --
    "word" is just that note's first field, HTML-stripped, same as the log
    preview line uses; there's no assumption about your note type's field
    names. "poster_bytes" is the raw image bytes for anki_poster_field's
    current value (None if there's no poster field/value/file), used for
    the thumbnail preview in the "last card" panel. Raises the same way
    get_most_recent_note() does (e.g. no notes found, AnkiConnect
    unreachable) -- callers should catch and treat as "nothing to show"."""
    url = cfg["anki_connect_url"]
    note = get_most_recent_note(url, cfg["lookback_days"])

    raw_word = next(iter(note["fields"].values()))["value"] or ""
    word = _HTML_TAG.sub("", raw_word).strip()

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
                logger.warning("Could not retrieve poster image %s: %s", poster_filename, e)

    return {
        "word": word[:80] or str(note["noteId"]),
        "note_id": note["noteId"],
        "deck": deck,
        "model": note["modelName"],
        "poster_bytes": poster_bytes,
    }
