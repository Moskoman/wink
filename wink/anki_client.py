"""
anki_client.py

Thin wrapper around the AnkiConnect HTTP API. send_clip_to_anki() is the
main entry point, called by obs_client.Recorder once a clip (and optional
thumbnail) are ready on disk.
"""

import logging
import os
import pathlib
import time

import requests

logger = logging.getLogger("wink")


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


def send_clip_to_anki(cfg, file_path, thumb_path=None):
    url = cfg["anki_connect_url"]
    field_name = cfg["anki_field"]
    poster_field_name = (cfg.get("anki_poster_field") or "").strip()

    ts = int(time.time() * 1000)
    filename = f"wink-{ts}{pathlib.Path(file_path).suffix}"

    logger.info("Storing media file in Anki: %s", filename)
    # storeMediaFile accepts a local `path` directly (no base64 needed) since
    # this script runs on the same machine as Anki.
    anki_connect(url, "storeMediaFile", filename=filename, path=str(pathlib.Path(file_path).resolve()))

    note = get_most_recent_note(url, cfg["lookback_days"])
    if field_name not in note["fields"]:
        raise RuntimeError(
            f'Note type "{note["modelName"]}" has no field called "{field_name}". '
            f'Edit anki_field in config.json. Available fields: {list(note["fields"].keys())}'
        )

    # We write the BARE filename into the field, not an HTML tag -- see
    # README.md ("Important" note) for why. We always replace rather than
    # append: a field consumed as a single src= value can only sensibly
    # hold one filename at a time.
    fields_to_update = {field_name: filename}

    if thumb_path and os.path.exists(thumb_path) and poster_field_name:
        if poster_field_name in note["fields"]:
            poster_filename = f"wink-{ts}.jpg"
            logger.info("Storing thumbnail in Anki: %s", poster_filename)
            anki_connect(url, "storeMediaFile", filename=poster_filename, path=str(pathlib.Path(thumb_path).resolve()))
            fields_to_update[poster_field_name] = poster_filename
        else:
            logger.warning(
                'Note type "%s" has no field called "%s" -- skipping poster '
                "(video will still be attached, just without a thumbnail).",
                note["modelName"], poster_field_name,
            )

    anki_connect(url, "updateNoteFields", note={"id": note["noteId"], "fields": fields_to_update})

    preview_field = next(iter(note["fields"].values()))["value"]
    preview = (preview_field or "")[:60] or str(note["noteId"])
    logger.info('Added to card: "%s"', preview)
