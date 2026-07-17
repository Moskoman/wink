"""
ffmpeg_capture.py

Wink's capture engine -- ddagrab (video) + PyAudioWPatch (audio), driving
all four hotkeys (Video/Audio/Everything/Screenshot). Replaces OBS
entirely as of this module's Recorder class; see archive/obs-integration/
for the retired OBS-based implementation and why it was replaced.

Why two separate tools instead of one: ffmpeg has no native WASAPI
loopback input on Windows (confirmed via ffmpeg's own open feature
request, trac ticket #9408 -- unmerged), so "record system audio" and
"record the screen" can't come from a single ffmpeg invocation the way
OBS's one recording (which captures both internally) did. ddagrab
(a GPU-based DXGI Desktop Duplication capture, the same underlying
Windows API OBS's own Display Capture used) is confirmed working against
DRM-protected content that gdigrab (older BitBlt-based capture) could
not see -- requires ffmpeg 6.0+ and Windows 8+ (see wink/vendor/ffmpeg/,
a pinned known-good build committed directly into the repo -- see
fetch_ffmpeg.py's docstring for the two approaches that were tried and
rejected before landing on vendoring the binary itself). PyAudioWPatch is
a PortAudio fork with WASAPI loopback support built directly into the
library, so audio capture needs no virtual-cable driver or Stereo-Mix-
enabled hardware -- it works via the Windows Core Audio engine itself,
which every driver has, regardless of whether the driver vendor bothered
to expose a Stereo Mix recording device.

The cost of capturing video and audio as two independent processes:
there's no shared clock the way there was inside one OBS recording, so
video and audio can start at slightly different real-world moments and
need to be re-aligned afterward. This uses the simplest possible fix --
each capture records the wall-clock time it actually started, and
_compute_trim_seconds() trims whichever stream started first so both
remaining halves begin at the same real moment. This is a naive
approach: it corrects the START offset but does nothing about clock
drift accumulating over a longer capture (video framerate and audio
sample rate are governed by different hardware clocks that aren't
locked together) -- deliberately deferred until this naive version is
shown to actually need something more involved (piping PyAudioWPatch's
PCM directly into the same ffmpeg process as ddagrab, so ffmpeg's own
muxer timestamps both streams as they arrive).

Four independent hotkeys, one shared Recorder:
  - Video:      hold to record, release to send. Attaches video + poster
                (+ audio, if an audio field is configured) to the most
                recently modified note. Poster/picture is the 10th frame
                (frame_index=9) after the button is pressed.
  - Audio:      hold to record, release to send -- skips ddagrab entirely
                (no video capture at all, not even discarded afterward --
                a real efficiency win over OBS, which always recorded
                video internally even for audio-only capture since it
                only had one recording output). Only the extracted audio
                is attached; no video/poster.
  - Everything: hold to record, release to send -- same pipeline as
                Video, except the poster/picture comes from the 17th
                frame (frame_index=16) instead of Video's 10th-frame
                default. One hotkey for "just capture all of it."
  - Screenshot: press once, instantly. Works even while a Video/
                Everything recording is in progress -- see
                capture_screenshot()'s docstring for how, without
                needing a second concurrent Desktop Duplication session
                (uncertain whether a given GPU/driver even permits two of
                those against the same output at once, and not worth
                gambling on).

Video, Audio, and Everything share one Recorder state machine and can't
run concurrently with each other (mirrors OBS-based Wink's original
behavior, where they shared OBS's single recording output) -- see
_CaptureState and start()'s IDLE guard. Screenshot doesn't touch that
state machine's mutual exclusion at all, so it works regardless of
whether a recording is in progress.

Once a single muxed source file exists (Video/Everything) or a raw WAV
(Audio), everything downstream is the same pipeline: media.
prepare_for_anki / extract_thumbnail / extract_audio / make_poster_copy,
and anki_client.send_capture_to_anki / send_screenshot_as_poster via
capture_common._attach_with_retry / _toast_message. That pipeline lives in
_process_audio_capture() / _process_video_capture() /
_process_screenshot_capture() below rather than inline in stop()/
capture_screenshot(), specifically so retry_pending_attachment() can reuse
the exact same code for a manual re-insertion later, instead of a second,
separately-maintained "insert this file" path.

If _attach_with_retry's own automatic retries are exhausted, the capture
isn't just dropped: stop()/capture_screenshot() hand the raw file(s) off
to pending_attachments.add_pending(), which moves them into a stable,
persistent folder and records enough to retry later. window.py's pending-
badge overlay and dialog are what surface that queue and let the user
manually retry (or discard) each one -- see pending_attachments.py's
module docstring for the full design and retry_pending_attachment() below
for how a manual retry actually re-runs the pipeline.
"""

import concurrent.futures
import enum
import logging
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import wave

import anki_client
import media
import pending_attachments
from capture_common import _attach_with_retry, _new_corr_id, _toast_message
from errors import UserError

logger = logging.getLogger("wink")


class _CaptureState(enum.Enum):
    """Recorder's minimal 3-state lifecycle -- no DISCONNECTED (there's
    nothing to "connect" to ahead of time; ffmpeg/PyAudioWPatch are just
    invoked on demand). PROCESSING exists so a second hotkey press during
    the still-running mux/transcode/attach pipeline is rejected
    immediately, not silently queued behind a lock -- same reasoning the
    old OBS-based Recorder's RecorderState used."""
    IDLE = "idle"
    RECORDING = "recording"
    PROCESSING = "processing"


def _compute_trim_seconds(video_start_ts, audio_start_ts):
    """Given the wall-clock time.time() each capture actually started
    (or as close to "actually started" as each capture mechanism lets us
    observe -- see _start_ddagrab()'s docstring for the caveats on
    precision), returns (video_trim, audio_trim): how many seconds to
    cut off the FRONT of each stream so both streams' remaining content
    begins at the same real-world moment. Whichever stream started
    first gets a positive trim; the other gets 0.0. Trimming (rather
    than padding the late stream with inserted silence/black) avoids
    inventing content neither capture actually has for that gap.

    Defensive against either timestamp being None (shouldn't happen in
    practice -- Recorder.start() never reaches RECORDING unless both
    captures started successfully -- but a missing timestamp here would
    otherwise raise a TypeError deep inside the capture-stop pipeline,
    which is a worse failure than just skipping the trim)."""
    if video_start_ts is None or audio_start_ts is None:
        logger.warning("Missing a capture start timestamp -- skipping AV trim (video=%s, audio=%s).", video_start_ts, audio_start_ts)
        return 0.0, 0.0
    diff = audio_start_ts - video_start_ts
    if diff > 0:
        return diff, 0.0  # audio started after video -- video has a head start, trim it
    return 0.0, -diff  # video started after (or at the same instant as) audio


def _ddagrab_video_cmd(ffmpeg_exe, output_path, latest_frame_path, framerate=30, output_idx=0):
    """ddagrab is a lavfi source wrapping DXGI Desktop Duplication
    (GPU-based, the same underlying Windows API OBS's Display Capture
    used) -- confirmed by hand against DRM-protected content that
    gdigrab (the older BitBlt-based capture) could not see. Encodes to a
    fast intermediate codec (libx264 ultrafast) rather than straight to
    the final VP9/Opus Anki format -- real-time VP9 software encoding
    can't reliably keep up with live capture, so this mirrors the same
    "fast intermediate now, quality transcode after stop()" shape the
    old OBS-based recording used (see media.prepare_for_anki, called on
    the muxed result in Recorder.stop()).

    A second output is always attached, writing to latest_frame_path: the
    same captured frames are split (ffmpeg's own `split` filter, zero
    extra capture cost -- no second Desktop Duplication session) into a
    ~1fps side stream that continuously overwrites a single rolling JPEG
    via the image2 muxer's -update 1. This is what lets
    capture_screenshot() take a screenshot DURING this recording without
    starting a second, concurrent ddagrab process -- see
    capture_screenshot()'s docstring for the full reasoning (this was a
    hard requirement: screenshots must work mid-recording, and gambling
    on whether a given GPU/driver permits two concurrent Desktop
    Duplication sessions against the same output was the alternative)."""
    filter_complex = (
        "[0:v]hwdownload,format=bgra,format=yuv420p,split=2[rec][shotsrc];"
        "[shotsrc]fps=1[shot]"
    )
    return [
        ffmpeg_exe, "-y",
        "-f", "lavfi", "-i", f"ddagrab=output_idx={output_idx}:framerate={framerate}",
        "-filter_complex", filter_complex,
        "-map", "[rec]", "-c:v", "libx264", "-preset", "ultrafast", output_path,
        "-map", "[shot]", "-f", "image2", "-update", "1", "-q:v", "5", latest_frame_path,
    ]


def _ddagrab_screenshot_cmd(ffmpeg_exe, output_path, framerate=1, output_idx=0):
    """A fresh, short-lived single-frame ddagrab capture -- used by
    capture_screenshot() when there's no in-progress Video/Everything
    recording to piggyback a rolling frame off of: either Wink is idle,
    or the active recording is Audio-only (which never starts ddagrab at
    all, see Recorder.start())."""
    return [
        ffmpeg_exe, "-y",
        "-f", "lavfi", "-i", f"ddagrab=output_idx={output_idx}:framerate={framerate}",
        "-vf", "hwdownload,format=bgra,format=yuv420p",
        "-frames:v", "1", "-q:v", "5",
        output_path,
    ]


def _popen_kwargs():
    kwargs = {"stdin": subprocess.PIPE, "stdout": subprocess.DEVNULL, "stderr": subprocess.PIPE}
    if sys.platform == "win32":
        kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
    return kwargs


class _DdagrabHandle:
    """Bundles the ddagrab ffmpeg Popen with a background thread that
    continuously drains its stderr into an in-memory buffer.

    Two independent reasons this exists, found by debugging the first
    real-world test run (video.mp4 was never created, and the only clue
    was an opaque "ffmpeg AV mux failed: ... No such file or directory"
    several stages later, from a completely different ffmpeg invocation):

    1. stderr=PIPE with nothing ever reading it is a real deadlock risk,
       not just a diagnostics gap -- ffmpeg writes its banner plus
       ongoing encode-progress lines to stderr continuously, and once
       the OS pipe buffer fills (64KB-ish on Windows), ffmpeg blocks on
       the write() and stops making progress entirely, including never
       reacting to the 'q' stdin command -- exactly matching the
       "didn't stop gracefully on 'q' -- terminating" warning that led
       nowhere useful. Continuously draining stderr on its own thread
       prevents this regardless of how long the hotkey is held.
    2. It gives _stop_ddagrab()/Recorder.stop() something to show the
       user (and put in the log) when ddagrab exits early or never
       produces output_path -- ddagrab can fail for reasons that have
       nothing to do with Wink's own code (wrong output_idx, Desktop
       Duplication unavailable over RDP/on this GPU driver, an
       exclusive-fullscreen app blocking capture, ...), and previously
       that failure was completely silent -- the mux step several
       seconds later was the first thing to notice, with no indication
       of *why*."""

    def __init__(self, proc, start_ts):
        self.proc = proc
        self.start_ts = start_ts
        self._stderr_lines = []
        self._thread = threading.Thread(target=self._drain_stderr, daemon=True)
        self._thread.start()

    def _drain_stderr(self):
        try:
            if self.proc.stderr:
                for raw_line in self.proc.stderr:
                    self._stderr_lines.append(raw_line.decode("utf-8", errors="replace"))
        except Exception:
            pass

    def stderr_text(self):
        self._thread.join(timeout=2)
        return "".join(self._stderr_lines)


def _start_ddagrab(output_path, latest_frame_path, framerate=30, output_idx=0):
    """Spawns a long-running ffmpeg ddagrab capture, left running (no
    -t) until _stop_ddagrab() tells it to finish -- a capture's length
    is however long the hotkey is held, not known up front. Returns a
    _DdagrabHandle; handle.start_ts is measured right after Popen()
    returns, which is an approximation of "capture actually began"
    (there's unavoidable process spin-up latency -- ffmpeg loading,
    DXGI initializing -- between Popen() returning and the first real
    frame being grabbed) rather than a precise first-frame timestamp.
    Good enough for the naive trim-based sync this uses; see this
    module's docstring for the more precise alternative if that turns
    out not to be good enough."""
    media.require_ffmpeg()
    ffmpeg_exe = media.get_ffmpeg_exe()
    cmd = _ddagrab_video_cmd(ffmpeg_exe, output_path, latest_frame_path, framerate,
                             output_idx=output_idx)
    proc = subprocess.Popen(cmd, **_popen_kwargs())
    start_ts = time.time()
    return _DdagrabHandle(proc, start_ts)


def _stop_ddagrab(handle, timeout=10):
    """Asks a running ddagrab ffmpeg process to stop gracefully by
    sending 'q' on stdin -- the same key ffmpeg's own interactive
    console listens for to finish encoding and properly finalize the
    output file (moov atom / index), rather than leaving a truncated
    file behind the way killing the process outright would. Falls back
    to terminate()/kill() if it doesn't exit in time."""
    if handle is None:
        return
    proc = handle.proc
    try:
        if proc.stdin:
            proc.stdin.write(b"q")
            proc.stdin.flush()
        proc.wait(timeout=timeout)
    except Exception:
        logger.warning(
            "ddagrab process didn't stop gracefully on 'q' (already exited=%s) -- terminating.",
            proc.poll() is not None,
        )
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:
            proc.kill()


def _mux_with_trim(video_path, audio_path, video_trim, audio_trim, tmp_dir, corr_id):
    """Muxes the independently-captured video and audio into one file,
    trimming whichever stream started first by the measured offset (see
    _compute_trim_seconds) so playback starts at the moment both
    streams were actually running. Not a frame-perfect correction --
    see this module's docstring -- just the naive timestamp-based
    approach this uses. Video is stream-copied (no quality loss, no time
    spent re-encoding here); the real transcode to Anki's WebM/VP9/Opus
    format happens afterward via media.prepare_for_anki on this muxed
    file."""
    media.require_ffmpeg()
    ffmpeg_exe = media.get_ffmpeg_exe()
    muxed_path = os.path.join(tmp_dir, "muxed.mkv")

    cmd = [ffmpeg_exe, "-y"]
    if video_trim > 0:
        cmd += ["-ss", f"{video_trim:.3f}"]
    cmd += ["-i", video_path]
    if audio_trim > 0:
        cmd += ["-ss", f"{audio_trim:.3f}"]
    cmd += ["-i", audio_path]
    cmd += ["-map", "0:v", "-map", "1:a", "-c:v", "copy", "-c:a", "pcm_s16le", "-shortest", muxed_path]

    result = media.run_ffmpeg(cmd)
    if result.returncode != 0:
        raise RuntimeError(f"ffmpeg AV mux failed:\n{result.stderr[-1000:]}")
    return muxed_path


def _capture_single_frame(tmp_dir, corr_id, output_idx=0):
    """See _ddagrab_screenshot_cmd's docstring -- the no-side-channel
    screenshot fallback path."""
    media.require_ffmpeg()
    ffmpeg_exe = media.get_ffmpeg_exe()
    out_path = os.path.join(tmp_dir, "screenshot.jpg")
    cmd = _ddagrab_screenshot_cmd(ffmpeg_exe, out_path, output_idx=output_idx)
    result = media.run_ffmpeg(cmd)
    if result.returncode != 0 or not os.path.exists(out_path) or os.path.getsize(out_path) == 0:
        raise RuntimeError(f"ffmpeg single-frame screenshot capture failed:\n{result.stderr[-1000:]}")
    return out_path


class _WasapiLoopbackCapture:
    """Records the current default output device's WASAPI loopback
    ("what you hear") to a WAV file, using PyAudioWPatch. Device lookup
    mirrors PyAudioWPatch's own examples/pawp_record_wasapi_loopback.py
    directly (rather than its get_default_wasapi_loopback() convenience
    method, whose exact matching behavior isn't verified against this
    codebase) -- WASAPI loopback devices show up as separate
    "[Loopback]"-suffixed INPUT devices, matched by name against the
    current default output device, not addressable via the output
    device's own index.

    Import of pyaudiowpatch is deferred to construction time (not done
    at module level) so the rest of Wink still imports/runs fine on a
    machine that hasn't installed it yet -- only capture itself fails,
    with a clear message (see Recorder.start())."""

    def __init__(self, output_path):
        import pyaudiowpatch as pyaudio  # deferred -- see class docstring
        self._pyaudio_module = pyaudio
        self._output_path = output_path
        self._pa = pyaudio.PyAudio()
        self._stream = None
        self._wave_file = None
        self.start_ts = None

    def _find_loopback_device(self):
        pyaudio = self._pyaudio_module
        try:
            wasapi_info = self._pa.get_host_api_info_by_type(pyaudio.paWASAPI)
        except OSError as e:
            raise RuntimeError("WASAPI isn't available on this system.") from e

        default_speakers = self._pa.get_device_info_by_index(wasapi_info["defaultOutputDevice"])
        if default_speakers.get("isLoopbackDevice"):
            return default_speakers
        for loopback in self._pa.get_loopback_device_info_generator():
            if default_speakers["name"] in loopback["name"]:
                return loopback
        raise RuntimeError(
            f"Could not find a WASAPI loopback device matching the default output device "
            f"({default_speakers['name']!r}). Run 'python -m pyaudiowpatch' to see available devices."
        )

    def start(self):
        pyaudio = self._pyaudio_module
        device = self._find_loopback_device()
        channels = device["maxInputChannels"]
        rate = int(device["defaultSampleRate"])

        self._wave_file = wave.open(self._output_path, "wb")
        self._wave_file.setnchannels(channels)
        self._wave_file.setsampwidth(pyaudio.get_sample_size(pyaudio.paInt16))
        self._wave_file.setframerate(rate)

        def _callback(in_data, frame_count, time_info, status):
            self._wave_file.writeframes(in_data)
            return (in_data, pyaudio.paContinue)

        self._stream = self._pa.open(
            format=pyaudio.paInt16, channels=channels, rate=rate,
            frames_per_buffer=512, input=True, input_device_index=device["index"],
            stream_callback=_callback,
        )
        self.start_ts = time.time()
        logger.info("WASAPI loopback capture started from: (%s) %s", device["index"], device["name"])

    def stop(self):
        if self._stream:
            self._stream.stop_stream()
            self._stream.close()
        if self._wave_file:
            self._wave_file.close()
        if self._pa:
            self._pa.terminate()
        return self.start_ts


def _process_audio_capture(cfg, audio_path, tmp_dir, corr_id, seed_note_id=None):
    """Extracts+attaches an Audio-only capture. Shared by Recorder.stop()
    (right after a live recording) and retry_pending_attachment() (a
    manual re-insertion, re-run from the exact same raw audio.wav a live
    capture would have started from) -- see this module's docstring.
    Raises on failure; returns the resolved note_id on success."""
    logger.info("[%s] stage=media-prep starting (audio-only).", corr_id)
    if not os.path.exists(audio_path) or os.path.getsize(audio_path) == 0:
        raise RuntimeError("Audio capture produced no output -- see wink log for details.")
    try:
        mp3_path = media.extract_audio(audio_path, tmp_dir)
    except Exception as e:
        raise RuntimeError(f"Audio extraction failed: {e}") from e
    logger.info("[%s] stage=media-prep done.", corr_id)
    return _attach_with_retry(
        lambda nid: anki_client.send_capture_to_anki(cfg, audio_path=mp3_path, note_id=nid, corr_id=corr_id),
        corr_id, seed_note_id=seed_note_id,
    )


def _process_video_capture(cfg, mode, video_path, audio_path, video_start_ts, audio_start_ts,
                            tmp_dir, corr_id, skip_auto_poster, seed_note_id=None, video_stderr_fn=None):
    """Mux+encode+thumbnail+optional-audio+attach for Video/Everything.
    Shared by Recorder.stop() and retry_pending_attachment(), same
    reasoning as _process_audio_capture above. Raises on failure; returns
    the resolved note_id on success.

    video_stderr_fn, if given, is called to fetch ddagrab's full stderr
    output for the "no video output" error below -- only meaningful right
    after a live recording (Recorder.stop() passes video_handle.
    stderr_text), since the ddagrab process itself is long gone by the
    time a later manual retry runs."""
    if not os.path.exists(video_path) or os.path.getsize(video_path) == 0:
        stderr_full = video_stderr_fn() if video_stderr_fn else ""
        if stderr_full:
            logger.error("[%s] stage=video-missing-output ffmpeg's full stderr:\n%s", corr_id, stderr_full)
            raise RuntimeError(
                "Screen capture produced no video output -- see wink log (line above this one) for its "
                f"full ffmpeg stderr.\nLast part of it:\n{stderr_full[-800:]}"
            )
        raise RuntimeError("Screen capture produced no video output -- see wink.log for details.")
    if not audio_path or not os.path.exists(audio_path) or os.path.getsize(audio_path) == 0:
        raise RuntimeError("The audio track for this recording is missing -- see wink.log for details.")

    video_trim, audio_trim = _compute_trim_seconds(video_start_ts, audio_start_ts)
    logger.info("[%s] stage=av-mux trimming video=%.3fs audio=%.3fs to align.", corr_id, video_trim, audio_trim)
    muxed_path = _mux_with_trim(video_path, audio_path, video_trim, audio_trim, tmp_dir, corr_id)

    frame_index = 16 if mode == "everything" else 9

    # skip_auto_poster means a manual screenshot already set the poster/
    # picture fields for this capture -- don't extract or attach a
    # competing auto-frame that would just overwrite it the moment this
    # recording's own processing finishes.
    #
    # The WebM encode, thumbnail grab, and audio extraction are three
    # independent ffmpeg invocations that all just read muxed_path and
    # write their own separate file -- run concurrently so total wall
    # time is roughly the slowest of the three (almost always the video
    # encode) instead of the sum of all three.
    want_audio = bool((cfg.get("anki_audio_field") or "").strip())
    logger.info(
        "[%s] stage=media-prep starting (video encode%s%s).", corr_id,
        "" if skip_auto_poster else " + poster (frame %d)" % frame_index,
        " + audio" if want_audio else "",
    )
    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as executor:
        video_future = executor.submit(media.prepare_for_anki, muxed_path, tmp_dir)
        thumb_future = (
            None if skip_auto_poster
            else executor.submit(media.extract_thumbnail, muxed_path, tmp_dir, frame_index)
        )
        audio_future = (
            executor.submit(media.extract_audio, muxed_path, tmp_dir) if want_audio else None
        )

        try:
            send_path = video_future.result()
        except Exception as e:
            raise RuntimeError(f"Video encode failed: {e}") from e
        thumb_path = thumb_future.result() if thumb_future else None  # never raises -- see extract_thumbnail
        if audio_future:
            try:
                extracted_audio_path = audio_future.result()
            except Exception as e:
                raise RuntimeError(f"Audio extraction failed: {e}") from e
        else:
            extracted_audio_path = None
    logger.info("[%s] stage=media-prep done.", corr_id)

    if skip_auto_poster:
        logger.info(
            "[%s] Skipping auto-poster: a screenshot was taken during this recording and "
            "already set the poster/picture fields.", corr_id,
        )

    poster_path = media.make_poster_copy(thumb_path, tmp_dir) if thumb_path else None

    return _attach_with_retry(
        lambda nid: anki_client.send_capture_to_anki(
            cfg, video_path=send_path, thumb_path=thumb_path,
            poster_path=poster_path, audio_path=extracted_audio_path, note_id=nid, corr_id=corr_id,
        ),
        corr_id, seed_note_id=seed_note_id,
    )


def _process_screenshot_capture(cfg, plain_path, tmp_dir, corr_id, seed_note_id=None):
    """Poster-copy+attach for a screenshot. Shared by
    Recorder.capture_screenshot() and retry_pending_attachment(), same
    reasoning as _process_audio_capture above."""
    poster_path = media.make_poster_copy(plain_path, tmp_dir)
    return _attach_with_retry(
        lambda nid: anki_client.send_screenshot_as_poster(
            cfg, plain_path=plain_path, poster_path=poster_path, note_id=nid, corr_id=corr_id
        ),
        corr_id, seed_note_id=seed_note_id,
    )


def retry_pending_attachment(cfg, entry):
    """Re-runs the exact processing pipeline a live capture would have
    used, starting from the raw file(s) pending_attachments.add_pending()
    saved when the original automatic attempt exhausted its own retries
    (see capture_common._attach_with_retry) -- reuses _process_audio_
    capture()/_process_video_capture()/_process_screenshot_capture()
    above so a manual retry behaves identically to what a fresh capture
    would have done, rather than a separately-maintained "insert this
    file" shortcut that could quietly drift out of sync with it.

    Pinned to entry["note_id"] from the start (via seed_note_id) if one
    was ever resolved, rather than re-resolving "most recently modified"
    -- see capture_common._attach_with_retry's docstring for why that
    matters even more for a retry that might happen days later, once
    other cards have since been edited.

    On success, removes the entry from the pending queue (and its saved
    files) and returns the note_id. On failure, updates the entry (bumps
    its attempt count, records the new error) and re-raises -- the entry
    is deliberately left in the queue rather than being silently dropped
    a second time; the caller (the pending dialog) is expected to catch
    the exception and show it."""
    corr_id = entry["corr_id"]
    mode = entry["mode"]
    note_id = entry.get("note_id")
    meta = entry.get("meta") or {}
    tmp_dir = tempfile.mkdtemp(prefix="wink_retry_")
    try:
        if mode == "screenshot":
            plain_path = pending_attachments.resolve_file_path(entry, "plain_path")
            if not plain_path or not os.path.exists(plain_path):
                raise RuntimeError(
                    "The saved screenshot file is missing -- it may have been moved or deleted by hand."
                )
            result_note_id = _process_screenshot_capture(cfg, plain_path, tmp_dir, corr_id, seed_note_id=note_id)
        elif mode == "audio":
            audio_path = pending_attachments.resolve_file_path(entry, "audio_path")
            if not audio_path or not os.path.exists(audio_path):
                raise RuntimeError(
                    "The saved audio recording is missing -- it may have been moved or deleted by hand."
                )
            result_note_id = _process_audio_capture(cfg, audio_path, tmp_dir, corr_id, seed_note_id=note_id)
        else:  # "video" or "everything"
            video_path = pending_attachments.resolve_file_path(entry, "video_path")
            audio_path = pending_attachments.resolve_file_path(entry, "audio_path")
            if not video_path or not os.path.exists(video_path):
                raise RuntimeError(
                    "The saved video recording is missing -- it may have been moved or deleted by hand."
                )
            if not audio_path or not os.path.exists(audio_path):
                raise RuntimeError(
                    "The saved audio track for this recording is missing -- it may have been moved or deleted by hand."
                )
            result_note_id = _process_video_capture(
                cfg, mode, video_path, audio_path,
                meta.get("video_start_ts"), meta.get("audio_start_ts"),
                tmp_dir, corr_id, bool(meta.get("skip_auto_poster")), seed_note_id=note_id,
            )
    except Exception as e:
        # Files stay exactly where they already were (in the pending
        # folder) -- pass an empty files dict since add_pending() only
        # moves files for a BRAND NEW entry; for one that already exists
        # (this one does, from the original failure) it just bumps the
        # attempt count and refreshes the error. See its docstring.
        pending_attachments.add_pending(
            corr_id, mode, str(e), {}, note_id=getattr(e, "note_id", None) or note_id, meta=meta,
        )
        raise
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)

    pending_attachments.remove_pending(corr_id)
    return result_note_id


class Recorder:
    """Wink's single capture engine, replacing the old OBS-based
    Recorder (see archive/obs-integration/). Same public surface that
    class had (start(mode)/stop(mode)/capture_screenshot()/
    is_recording/connected), same constructor signature
    (cfg/on_state_change/on_card_sent/on_error/on_capture_state), so
    wink.py's wiring, window.py, and tray.py all plug into this exactly
    the way they did before -- only the capture mechanism underneath
    changed, from an OBS WebSocket connection to ddagrab+PyAudioWPatch
    subprocesses invoked directly.

    `connected` is vestigial here (always True) -- there's nothing to
    "connect" to ahead of time the way there was with OBS, but tray.py
    and window.py's startup status broadcast still read it, so it stays
    as a trivial property rather than requiring changes in both places
    for something that's now always true.

    See this module's docstring for the full per-mode behavior and the
    screenshot-during-recording design."""

    def __init__(self, cfg, on_state_change=None, on_card_sent=None, on_error=None, on_capture_state=None,
                 on_pending_change=None):
        self.cfg = cfg
        self.state = _CaptureState.IDLE
        self.lock = threading.Lock()
        self.active_mode = None  # "video"/"audio"/"everything" -- which hotkey started the current recording
        self._corr_id = None  # set at start(), reused through stop() for this same capture
        # True once a manual screenshot has been taken during the recording
        # currently in progress -- reset at the start of every new
        # recording. Checked in stop() so that deliberate screenshot isn't
        # immediately overwritten by the recording's own auto-extracted
        # poster/picture once it finishes.
        self._screenshot_during_recording = False
        self.safety_timer = None
        self._tmp_dir = None
        self._video_path = None
        self._audio_path = None
        self._latest_frame_path = None  # rolling ~1fps JPEG a Video/Everything capture's ffmpeg keeps overwriting
        self._video_handle = None
        self._audio_capture = None
        self.on_state_change = on_state_change or (lambda state: None)
        self.on_card_sent = on_card_sent or (lambda note_id: None)
        self.on_error = on_error or (lambda message: None)
        self.on_capture_state = on_capture_state or (lambda capture_type, state: None)
        # Fired (no arguments) whenever a capture is added to, or removed
        # from, pending_attachments.py's queue -- lets window.py refresh
        # the pending-badge overlay live, without needing a restart to
        # notice a capture that just exhausted its automatic retries.
        self.on_pending_change = on_pending_change or (lambda: None)

    @property
    def connected(self):
        """Always True -- see class docstring. Kept as a property (not a
        plain attribute) so it stays a drop-in read for tray.py/window.py,
        exactly like the OBS-based Recorder's own derived property."""
        return True

    @property
    def is_recording(self):
        return self.state == _CaptureState.RECORDING

    def _emit_capture_state(self, mode, state):
        """Fires on_capture_state for `mode`, and also mirrors it onto
        "audio" whenever mode is "video" -- a video capture's audio
        track is always being recorded right alongside the video one
        even though only the video hotkey was held, so the audio dot
        should reflect that instead of staying dark for the whole
        capture. One-directional on purpose: an audio-only capture
        (mode == "audio") does NOT mirror onto "video".

        "everything" isn't a slot the overlay knows about at all (see
        capture_overlay.SLOT_ORDER) -- it's reported to the overlay as
        "video" (plus the same audio mirroring above), since that's
        exactly what's visibly happening while it's held."""
        overlay_mode = "video" if mode == "everything" else mode
        self.on_capture_state(overlay_mode, state)
        if overlay_mode == "video":
            self.on_capture_state("audio", state)

    def _finish_capture(self):
        """Must be called with self.lock held, at every exit point of a
        capture stop() has claimed (success or any failure branch) --
        clears the per-capture fields and moves back to IDLE, firing
        on_state_change."""
        self.active_mode = None
        self._corr_id = None
        self.state = _CaptureState.IDLE
        self.on_state_change("idle")

    def start(self, mode="video"):
        """Starts a capture for `mode` ("video"/"audio"/"everything"),
        unless a capture is already RECORDING or PROCESSING, in which
        case this hotkey press is ignored (logged, not surfaced as an
        error -- pressing a second hotkey while one's already held is a
        normal thing to do, not a mistake worth a toast).

        Audio-only mode skips ddagrab entirely (no video capture started
        at all) -- a real efficiency win over the old OBS-based Recorder,
        which always recorded video internally for every mode since OBS
        only had one recording output. Video and Everything both start
        ddagrab with the screenshot side-channel enabled (see
        _ddagrab_video_cmd's docstring)."""
        with self.lock:
            if self.state != _CaptureState.IDLE:
                logger.info(
                    "Already busy (state=%s, mode=%s) -- ignoring the %s hotkey.",
                    self.state.value, self.active_mode, mode,
                )
                return

            corr_id = _new_corr_id()
            tmp_dir = tempfile.mkdtemp(prefix="wink_cap_")
            video_path = os.path.join(tmp_dir, "video.mp4")
            audio_path = os.path.join(tmp_dir, "audio.wav")
            latest_frame_path = os.path.join(tmp_dir, "latest_frame.jpg")

            try:
                media.require_ffmpeg()
            except UserError as e:
                self.on_error(str(e))
                self._emit_capture_state(mode, "error")
                shutil.rmtree(tmp_dir, ignore_errors=True)
                return

            try:
                audio_capture = _WasapiLoopbackCapture(audio_path)
                audio_capture.start()
            except ImportError:
                self.on_error(
                    "PyAudioWPatch isn't installed -- run 'pip install PyAudioWPatch' to capture audio."
                )
                self._emit_capture_state(mode, "error")
                shutil.rmtree(tmp_dir, ignore_errors=True)
                return
            except Exception as e:
                logger.error("[%s] stage=audio-start failed: %s", corr_id, e)
                self.on_error(f"Could not start WASAPI loopback audio capture: {e}")
                self._emit_capture_state(mode, "error")
                shutil.rmtree(tmp_dir, ignore_errors=True)
                return

            video_handle = None
            if mode in ("video", "everything"):
                try:
                    video_handle = _start_ddagrab(
                        video_path, latest_frame_path,
                        output_idx=int(self.cfg.get("capture_monitor", 0)))
                except Exception as e:
                    logger.error("[%s] stage=video-start failed: %s", corr_id, e)
                    self.on_error(f"Could not start screen capture: {e}")
                    self._emit_capture_state(mode, "error")
                    audio_capture.stop()
                    shutil.rmtree(tmp_dir, ignore_errors=True)
                    return

            self._corr_id = corr_id
            self._tmp_dir = tmp_dir
            self._video_path = video_path if video_handle else None
            self._audio_path = audio_path
            self._latest_frame_path = latest_frame_path if video_handle else None
            self._video_handle = video_handle
            self._audio_capture = audio_capture
            self.active_mode = mode
            self._screenshot_during_recording = False
            self.state = _CaptureState.RECORDING

            logger.info("[%s] %s capture started.", corr_id, mode)
            self.on_state_change("recording")
            self._emit_capture_state(mode, "capturing")

            self.safety_timer = threading.Timer(self.cfg.get("max_record_seconds", 60), self._safety_stop)
            self.safety_timer.daemon = True
            self.safety_timer.start()

    def _safety_stop(self):
        logger.warning("Hit max recording length (%ss), stopping automatically.", self.cfg.get("max_record_seconds", 60))
        self.stop(mode=self.active_mode)

    def stop(self, mode=None):
        """Stops the current capture -- but only if `mode` matches
        whichever mode actually started it (or mode is None, e.g. the
        safety timer). This is what stops the audio hotkey's release from
        cutting off a recording the video hotkey started, and vice versa.

        Only claiming the recording and moving RECORDING -> PROCESSING
        happens under self.lock -- the slow mux/transcode/Anki-attach
        pipeline that follows runs with the lock released, so a second
        hotkey press during that window sees PROCESSING and is rejected
        immediately rather than silently queuing."""
        with self.lock:
            if self.state != _CaptureState.RECORDING:
                return
            if mode is not None and mode != self.active_mode:
                return

            active_mode = self.active_mode
            corr_id = self._corr_id
            tmp_dir = self._tmp_dir
            video_path = self._video_path
            audio_path = self._audio_path
            video_handle = self._video_handle
            audio_capture = self._audio_capture
            skip_auto_poster = self._screenshot_during_recording
            if self.safety_timer:
                self.safety_timer.cancel()
            self._video_handle = None
            self._audio_capture = None
            self._latest_frame_path = None  # side channel stops being live once the recording stops
            self.state = _CaptureState.PROCESSING
            self.on_state_change("processing")
            self._emit_capture_state(active_mode, "processing")
        # Lock released here.

        audio_start_ts = audio_capture.stop() if audio_capture else None
        if video_handle:
            _stop_ddagrab(video_handle)

        video_start_ts = video_handle.start_ts if video_handle else None
        try:
            if active_mode == "audio":
                note_id = _process_audio_capture(self.cfg, audio_path, tmp_dir, corr_id)
            else:
                # Covers both "video" and "everything" -- same pipeline
                # (mux + encode + poster + optional audio), the only
                # difference being which frame becomes the poster/
                # picture: "everything" uses the 17th frame after the
                # button is pressed (index 16, 0-indexed) instead of
                # "video"'s 10th-frame (index 9) default. See
                # _process_video_capture's docstring.
                note_id = _process_video_capture(
                    self.cfg, active_mode, video_path, audio_path, video_start_ts, audio_start_ts,
                    tmp_dir, corr_id, skip_auto_poster,
                    video_stderr_fn=(video_handle.stderr_text if video_handle else None),
                )
            self.on_card_sent(note_id)
            self._emit_capture_state(active_mode, "success")
        except Exception as e:
            logger.error("[%s] Capture failed: %s", corr_id, e)
            self.on_error(_toast_message(e, corr_id))
            self._emit_capture_state(active_mode, "error")
            self._queue_for_manual_retry(
                active_mode, e, corr_id,
                video_path=video_path, audio_path=audio_path,
                video_start_ts=video_start_ts, audio_start_ts=audio_start_ts,
                skip_auto_poster=skip_auto_poster,
            )
            with self.lock:
                self._finish_capture()
            return
        shutil.rmtree(tmp_dir, ignore_errors=True)
        with self.lock:
            self._finish_capture()

    def _queue_for_manual_retry(self, mode, exc, corr_id, **files_and_meta):
        """Called from stop()/capture_screenshot()'s except branch once
        _process_*_capture's own call to capture_common._attach_with_retry
        has already exhausted its automatic retries (or the capture never
        even produced usable output to retry with in the first place --
        either way, `exc` is what ultimately failed). Moves whatever raw
        files this capture produced into pending_attachments.py's
        persistent queue (see its module docstring) and notifies the
        window so the pending-badge overlay can appear without a restart.

        Never raises -- a failure here shouldn't compound the capture
        failure that's already being reported via on_error above."""
        try:
            note_id = getattr(exc, "note_id", None)
            if mode == "audio":
                files = {"audio_path": files_and_meta.get("audio_path")}
                meta = {}
            elif mode == "screenshot":
                files = {"plain_path": files_and_meta.get("plain_path")}
                meta = {}
            else:  # "video" or "everything"
                files = {
                    "video_path": files_and_meta.get("video_path"),
                    "audio_path": files_and_meta.get("audio_path"),
                }
                meta = {
                    "video_start_ts": files_and_meta.get("video_start_ts"),
                    "audio_start_ts": files_and_meta.get("audio_start_ts"),
                    "skip_auto_poster": bool(files_and_meta.get("skip_auto_poster")),
                }
            pending_attachments.add_pending(corr_id, mode, str(exc), files, note_id=note_id, meta=meta)
        except Exception as e:
            logger.error("[%s] Could not queue this failed capture for manual re-insertion: %s", corr_id, e)
        finally:
            self.on_pending_change()

    def capture_screenshot(self):
        """Instant screenshot -- works even while a Video/Everything
        recording is in progress, without starting a second concurrent
        ddagrab/Desktop Duplication session (uncertain whether a given
        GPU/driver even permits two of those against the same output at
        once, and this sidesteps having to find out): if a Video/
        Everything recording is currently RECORDING, its own ffmpeg
        process is already continuously overwriting a rolling ~1fps
        latest_frame.jpg (see _ddagrab_video_cmd's docstring) -- this
        just copies that file directly. Otherwise (idle, or the active
        recording is Audio-only, which never starts ddagrab at all)
        falls back to a fresh, short-lived single-frame ddagrab capture.

        Deliberately no "processing" capture-state transition (unlike
        start()/stop()) -- a screenshot's post-capture work (a JPEG
        resize/copy + a Pillow composite for the poster copy, then one
        AnkiConnect call) finishes fast enough that a whole extra
        indicator phase would just be a flash on screen.

        If a video/everything recording is in progress when this
        succeeds, marks self._screenshot_during_recording so that
        recording's own stop() skips its auto-poster extraction instead
        of overwriting what this screenshot just set (see stop())."""
        corr_id = _new_corr_id()
        self.on_capture_state("screenshot", "capturing")

        tmp_dir = tempfile.mkdtemp(prefix="wink_shot_")
        plain_path = None  # set once captured -- referenced in except below even if capture itself failed
        try:
            with self.lock:
                side_channel = self._latest_frame_path
                mid_video_recording = self.state == _CaptureState.RECORDING and self.active_mode in ("video", "everything")

            if mid_video_recording and side_channel and os.path.exists(side_channel):
                logger.info("[%s] stage=screenshot-capture reusing in-progress recording's rolling frame.", corr_id)
                plain_path = os.path.join(tmp_dir, "screenshot.jpg")
                shutil.copyfile(side_channel, plain_path)
            else:
                logger.info("[%s] stage=screenshot-capture taking a fresh single-frame capture.", corr_id)
                plain_path = _capture_single_frame(
                    tmp_dir, corr_id,
                    output_idx=int(self.cfg.get("capture_monitor", 0)))

            note_id = _process_screenshot_capture(self.cfg, plain_path, tmp_dir, corr_id)

            # Only mark "screenshot during recording" on success -- a
            # failed screenshot didn't actually change the poster/picture
            # fields, so the recording's own auto-poster should still be
            # allowed to try (see stop()'s skip_auto_poster).
            with self.lock:
                if self.state == _CaptureState.RECORDING and self.active_mode in ("video", "everything"):
                    self._screenshot_during_recording = True
                    logger.info(
                        "[%s] Screenshot landed mid-recording (%s) -- its auto-poster will be skipped on stop().",
                        corr_id, self.active_mode,
                    )
            self.on_card_sent(note_id)
            self.on_capture_state("screenshot", "success")
        except Exception as e:
            logger.error("[%s] Screenshot capture failed: %s", corr_id, e)
            self.on_error(_toast_message(e, corr_id))
            self.on_capture_state("screenshot", "error")
            self._queue_for_manual_retry("screenshot", e, corr_id, plain_path=plain_path)
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)
