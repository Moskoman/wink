"""
test_pending_attachments.py

Covers pending_attachments.py's on-disk queue in isolation -- no ffmpeg,
no AnkiConnect, no Recorder involved. Every test monkeypatches
PENDING_DIR/INDEX_PATH to a location under pytest's tmp_path, since both
are otherwise computed once at import time from paths.get_app_dir() (the
real wink/ folder in dev mode) -- see this module's docstring for why
that's fine for the real app (same convention as config.json/wink.log)
but would make tests read/write real files without this.
"""

import pending_attachments


def _use_tmp_storage(monkeypatch, tmp_path):
    pending_dir = tmp_path / "pending_attachments"
    index_path = tmp_path / "pending_attachments.json"
    monkeypatch.setattr(pending_attachments, "PENDING_DIR", pending_dir)
    monkeypatch.setattr(pending_attachments, "INDEX_PATH", index_path)
    return pending_dir, index_path


def test_list_pending_empty_when_nothing_queued(monkeypatch, tmp_path):
    _use_tmp_storage(monkeypatch, tmp_path)
    assert pending_attachments.list_pending() == []
    assert pending_attachments.count_pending() == 0


def test_add_pending_moves_files_into_a_stable_folder(monkeypatch, tmp_path):
    _use_tmp_storage(monkeypatch, tmp_path)

    source_dir = tmp_path / "source"
    source_dir.mkdir()
    video_src = source_dir / "video.mp4"
    audio_src = source_dir / "audio.wav"
    video_src.write_bytes(b"fake-video-bytes")
    audio_src.write_bytes(b"fake-audio-bytes")

    entry = pending_attachments.add_pending(
        "cap-aaaa1111", "video", "Video encode failed: boom",
        {"video_path": str(video_src), "audio_path": str(audio_src)},
        note_id=42, meta={"video_start_ts": 100.0, "audio_start_ts": 100.5, "skip_auto_poster": False},
    )

    assert entry["corr_id"] == "cap-aaaa1111"
    assert entry["mode"] == "video"
    assert entry["note_id"] == 42
    assert entry["attempts"] == 1
    assert entry["files"]["video_path"] == "video.mp4"
    assert entry["files"]["audio_path"] == "audio.wav"

    # Originals moved out (not copied) -- the pending folder is now the
    # only place these bytes live.
    assert not video_src.exists()
    assert not audio_src.exists()

    stored_video = pending_attachments.resolve_file_path(entry, "video_path")
    stored_audio = pending_attachments.resolve_file_path(entry, "audio_path")
    assert open(stored_video, "rb").read() == b"fake-video-bytes"
    assert open(stored_audio, "rb").read() == b"fake-audio-bytes"

    # Persisted across a fresh load, not just held in memory.
    reloaded = pending_attachments.list_pending()
    assert len(reloaded) == 1
    assert reloaded[0]["corr_id"] == "cap-aaaa1111"


def test_add_pending_missing_source_file_recorded_as_none(monkeypatch, tmp_path):
    _use_tmp_storage(monkeypatch, tmp_path)
    entry = pending_attachments.add_pending(
        "cap-bbbb2222", "audio", "Audio capture produced no output.",
        {"audio_path": None}, note_id=None,
    )
    assert entry["files"]["audio_path"] is None
    assert pending_attachments.resolve_file_path(entry, "audio_path") is None


def test_add_pending_zero_byte_source_file_recorded_as_none(monkeypatch, tmp_path):
    _use_tmp_storage(monkeypatch, tmp_path)
    source_dir = tmp_path / "source"
    source_dir.mkdir()
    empty_file = source_dir / "screenshot.jpg"
    empty_file.write_bytes(b"")

    entry = pending_attachments.add_pending(
        "cap-cccc3333", "screenshot", "AnkiConnect unreachable.",
        {"plain_path": str(empty_file)},
    )
    assert entry["files"]["plain_path"] is None


def test_add_pending_same_corr_id_twice_bumps_attempts_without_removing_first_files(monkeypatch, tmp_path):
    _use_tmp_storage(monkeypatch, tmp_path)
    source_dir = tmp_path / "source"
    source_dir.mkdir()
    plain_src = source_dir / "screenshot.jpg"
    plain_src.write_bytes(b"jpeg-bytes")

    first = pending_attachments.add_pending(
        "cap-dddd4444", "screenshot", "first failure", {"plain_path": str(plain_src)},
    )
    assert first["attempts"] == 1

    # A retry that fails again re-queues under the SAME corr_id -- must not
    # try to move files a second time (there's nothing left at the
    # original source path to move), just bump the attempt count.
    second = pending_attachments.add_pending(
        "cap-dddd4444", "screenshot", "second failure (retry)", {},
    )
    assert second["attempts"] == 2
    assert second["last_error"] == "second failure (retry)"
    assert second["error"] == "first failure"  # original error preserved

    entries = pending_attachments.list_pending()
    assert len(entries) == 1
    stored_path = pending_attachments.resolve_file_path(entries[0], "plain_path")
    assert open(stored_path, "rb").read() == b"jpeg-bytes"


def test_update_pending_merges_fields(monkeypatch, tmp_path):
    _use_tmp_storage(monkeypatch, tmp_path)
    pending_attachments.add_pending("cap-eeee5555", "audio", "boom", {})
    updated = pending_attachments.update_pending("cap-eeee5555", note_id=99, attempts=3)
    assert updated["note_id"] == 99
    assert updated["attempts"] == 3
    assert pending_attachments.list_pending()[0]["note_id"] == 99


def test_update_pending_unknown_corr_id_returns_none(monkeypatch, tmp_path):
    _use_tmp_storage(monkeypatch, tmp_path)
    assert pending_attachments.update_pending("cap-does-not-exist", note_id=1) is None


def test_remove_pending_deletes_entry_and_folder(monkeypatch, tmp_path):
    pending_dir, _ = _use_tmp_storage(monkeypatch, tmp_path)
    source_dir = tmp_path / "source"
    source_dir.mkdir()
    audio_src = source_dir / "audio.wav"
    audio_src.write_bytes(b"wav-bytes")

    pending_attachments.add_pending("cap-ffff6666", "audio", "boom", {"audio_path": str(audio_src)})
    assert (pending_dir / "cap-ffff6666").exists()

    removed = pending_attachments.remove_pending("cap-ffff6666")
    assert removed is True
    assert pending_attachments.list_pending() == []
    assert not (pending_dir / "cap-ffff6666").exists()


def test_remove_pending_unknown_corr_id_returns_false(monkeypatch, tmp_path):
    _use_tmp_storage(monkeypatch, tmp_path)
    assert pending_attachments.remove_pending("cap-does-not-exist") is False


def test_list_pending_sorted_newest_first(monkeypatch, tmp_path):
    _use_tmp_storage(monkeypatch, tmp_path)
    entries = pending_attachments._load_index()  # sanity: starts empty
    assert entries == []

    e1 = pending_attachments.add_pending("cap-1111aaaa", "audio", "boom-1", {})
    pending_attachments.update_pending("cap-1111aaaa", created_ts=100.0)
    e2 = pending_attachments.add_pending("cap-2222bbbb", "audio", "boom-2", {})
    pending_attachments.update_pending("cap-2222bbbb", created_ts=200.0)

    ordered = pending_attachments.list_pending()
    assert [e["corr_id"] for e in ordered] == ["cap-2222bbbb", "cap-1111aaaa"]


def test_count_pending_matches_list_length(monkeypatch, tmp_path):
    _use_tmp_storage(monkeypatch, tmp_path)
    pending_attachments.add_pending("cap-3333cccc", "screenshot", "boom", {})
    pending_attachments.add_pending("cap-4444dddd", "screenshot", "boom", {})
    assert pending_attachments.count_pending() == 2
    assert len(pending_attachments.list_pending()) == 2


def test_resolve_file_path_missing_key_returns_none(monkeypatch, tmp_path):
    _use_tmp_storage(monkeypatch, tmp_path)
    entry = pending_attachments.add_pending("cap-5555eeee", "audio", "boom", {})
    assert pending_attachments.resolve_file_path(entry, "video_path") is None
