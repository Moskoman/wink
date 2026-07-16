"""
pending_attachments.py

Persistent queue of captures whose Anki attachment failed even after
ffmpeg_capture.Recorder/capture_common._attach_with_retry's own automatic
retries were exhausted. Without this, a failed capture's raw media files
either sat in an OS temp folder with no record of which one (video/audio,
via Recorder.stop()) or were deleted outright (screenshot, via the old
`finally: shutil.rmtree(tmp_dir, ...)` that ran even on failure) -- either
way, the only way to recover was to hand-hunt through wink.log for a temp
path and attach the file to the note yourself in Anki's editor.

Each entry moves its raw source file(s) -- the same inputs
ffmpeg_capture.py's own processing pipeline started from, not any
partially-processed output -- into a stable folder under
paths.get_app_dir()/pending_attachments/<corr_id>/, and records enough
metadata (mode, corr_id, the note_id pinned so far if one was ever
resolved, the error, and mode-specific timing/flags) for
ffmpeg_capture.retry_pending_attachment() to re-run the *exact* same
processing pipeline a fresh capture would have used, rather than this
module needing to duplicate a separate "insert an already-processed file"
code path.

Kept forever until the user resolves it (a successful retry, or an
explicit discard) -- deliberately no automatic expiry, so a capture never
silently disappears out from under someone. window.py's pending-badge
overlay (pending_overlay.py) and dialog (pending_dialog.py) are what
surface this queue in the UI.

Not thread-safe on its own -- callers (ffmpeg_capture.Recorder, running on
a background thread when a capture fails; the pending dialog, running on
the Tk thread when the user retries/discards) each read-modify-write this
module's on-disk state serially with respect to themselves, never
concurrently with each other in practice (a capture failing and a manual
retry landing at the exact same instant is vanishingly unlikely, and
Wink's own single-instance enforcement -- see single_instance.py -- rules
out a second process ever touching this file at all). A stale read racing
a write could in principle drop the other side's change; a proper file
lock was judged not worth the complexity for how unlikely that overlap is.
"""

import json
import logging
import pathlib
import shutil
import time

from paths import get_app_dir

logger = logging.getLogger("wink")

PENDING_DIR = get_app_dir() / "pending_attachments"
INDEX_PATH = get_app_dir() / "pending_attachments.json"


def _load_index():
    if not INDEX_PATH.exists():
        return []
    try:
        return json.loads(INDEX_PATH.read_text())
    except Exception as e:
        logger.warning("Could not read pending_attachments.json (starting fresh -- any previously queued "
                        "entries' raw files are still on disk under %s, just no longer indexed): %s", PENDING_DIR, e)
        return []


def _save_index(entries):
    INDEX_PATH.parent.mkdir(parents=True, exist_ok=True)
    INDEX_PATH.write_text(json.dumps(entries, indent=2))


def list_pending():
    """Every pending entry, newest-first -- what the pending dialog
    renders directly."""
    entries = _load_index()
    return sorted(entries, key=lambda e: e.get("created_ts", 0), reverse=True)


def count_pending():
    """Cheap count for the overlay badge -- avoids the dialog's caller
    needing to load+sort the whole list just to decide whether to show
    the warning icon at all."""
    return len(_load_index())


def add_pending(corr_id, mode, error, files, note_id=None, meta=None):
    """Moves each path in `files` (a dict of {key: source_path_or_None})
    into a fresh folder under PENDING_DIR, then appends an index entry
    recording where they ended up plus enough metadata to retry later.
    A source path that's missing, or points at a zero-byte file (a stage
    that never actually produced output for this particular failure), is
    just recorded as None in the entry rather than erroring -- retry_
    pending_attachment() already has to handle "this file was never
    captured" for the modes that don't always produce every kind of file
    (e.g. Audio-only never has a video_path).

    Safe to call again for a corr_id that's already queued -- a retry
    that fails again lands here a second time, and since the first
    failure's files are already safely stored, this just bumps the
    attempt count and refreshes the error instead of trying to move
    (now-nonexistent, since retry re-derives its own temp copies) files
    a second time."""
    entries = _load_index()
    existing = next((e for e in entries if e["corr_id"] == corr_id), None)
    if existing is not None:
        existing["attempts"] = existing.get("attempts", 1) + 1
        existing["last_error"] = error
        existing["last_attempt_ts"] = time.time()
        if note_id is not None:
            existing["note_id"] = note_id
        _save_index(entries)
        logger.info("[%s] Retry failed again (attempt %d) -- staying in the pending re-insertion queue.",
                    corr_id, existing["attempts"])
        return existing

    folder = PENDING_DIR / corr_id
    folder.mkdir(parents=True, exist_ok=True)
    stored_files = {}
    for key, source_path in (files or {}).items():
        if not source_path:
            stored_files[key] = None
            continue
        source = pathlib.Path(source_path)
        if not source.exists() or source.stat().st_size == 0:
            stored_files[key] = None
            continue
        dest = folder / source.name
        try:
            shutil.move(str(source), str(dest))
            stored_files[key] = source.name
        except Exception as e:
            logger.warning("[%s] Could not move %s into the pending-attachments folder: %s", corr_id, source, e)
            stored_files[key] = None

    now = time.time()
    entry = {
        "corr_id": corr_id,
        "mode": mode,
        "created_ts": now,
        "last_attempt_ts": now,
        "note_id": note_id,
        "error": error,
        "last_error": error,
        "attempts": 1,
        "folder": str(folder),
        "files": stored_files,
        "meta": meta or {},
    }
    entries.append(entry)
    _save_index(entries)
    saved_count = sum(1 for v in stored_files.values() if v)
    logger.warning(
        "[%s] Automatic Anki attachment failed and gave up -- %s capture moved to the pending "
        "re-insertion queue (%d file(s) saved for manual retry): %s",
        corr_id, mode, saved_count, error,
    )
    return entry


def update_pending(corr_id, **fields):
    """Merges `fields` into the existing entry for corr_id, if any."""
    entries = _load_index()
    for e in entries:
        if e["corr_id"] == corr_id:
            e.update(fields)
            _save_index(entries)
            return e
    return None


def remove_pending(corr_id):
    """Removes the entry and deletes its folder (and whatever files are
    still in it) -- called after a successful retry, or an explicit
    discard from the dialog. Returns False if corr_id wasn't queued."""
    entries = _load_index()
    remaining = [e for e in entries if e["corr_id"] != corr_id]
    if len(remaining) == len(entries):
        return False
    _save_index(remaining)
    shutil.rmtree(PENDING_DIR / corr_id, ignore_errors=True)
    return True


def resolve_file_path(entry, key):
    """Absolute path to entry["files"][key], or None if that file was
    never captured/saved for this entry (either the mode never produces
    it, or it failed to save -- retry_pending_attachment() treats both
    the same way: that input just isn't available to retry with)."""
    filename = (entry.get("files") or {}).get(key)
    if not filename:
        return None
    return str(pathlib.Path(entry["folder"]) / filename)
