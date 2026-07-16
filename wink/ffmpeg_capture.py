"""
ffmpeg_capture.py

Experimental ddagrab (video) + PyAudioWPatch (audio) capture path --
Wink's candidate replacement for OBS, evaluated here on its own dedicated
test hotkey (see config.py's hotkey_test_ffmpeg / wink.py's
register_hotkeys) before any decision is made to actually replace
obs_client.Recorder's OBS-based capture.

Why two separate tools instead of one: ffmpeg has no native WASAPI
loopback input on Windows (confirmed via ffmpeg's own open feature
request, trac ticket #9408 -- unmerged), so "record system audio" and
"record the screen" can't come from a single ffmpeg invocation the way
OBS's one recording (which captures both internally) does. ddagrab
(a GPU-based DXGI Desktop Duplication capture, the same underlying
Windows API OBS's own Display Capture uses) was confirmed working
against DRM-protected content that gdigrab (older BitBlt-based capture)
could not see. PyAudioWPatch is a PortAudio fork with WASAPI loopback
support built directly into the library, so audio capture needs no
virtual-cable driver or Stereo-Mix-enabled hardware -- it works via the
Windows Core Audio engine itself, which every driver has, regardless of
whether the driver vendor bothered to expose a Stereo Mix recording
device.

The cost of splitting into two independent captures: there's no shared
clock the way there is inside one OBS recording, so video and audio can
start at slightly different real-world moments and need to be
re-aligned afterward. This first pass uses the simplest possible fix --
each capture records the wall-clock time it actually started, and
_compute_trim_seconds() trims whichever stream started first so both
remaining halves begin at the same real moment. This is a naive
approach: it corrects the START offset but does nothing about clock
drift accumulating over a longer capture (video framerate and audio
sample rate are governed by different hardware clocks that aren't
locked together) -- see the project chat's sync discussion for the
alternative (piping PyAudioWPatch's PCM into the same ffmpeg process as
ddagrab, so ffmpeg's own muxer timestamps both streams as they arrive).
That's real, more involved plumbing deliberately deferred until this
naive version is empirically tested (see the AV-sync test plan from
that discussion) and the simpler approach is shown to actually need it.

Once a single muxed source file exists, everything downstream is the
EXACT same, already-tested pipeline OBS-based capture uses --
media.prepare_for_anki / extract_thumbnail / extract_audio /
make_poster_copy, and anki_client.send_capture_to_anki via
obs_client._attach_with_retry / _toast_message. Only the CAPTURE
mechanism is new here; the encode-for-Anki and error-handling/retry
machinery is entirely reused, not reimplemented.

Deliberately its own small, self-contained class (FfmpegAvCapture)
rather than a new mode bolted onto obs_client.Recorder: it shares no
hardware or state with OBS-based recording (no contention over a single
OBS recording output the way video/audio/everything hotkeys have with
each other), and keeping it fully separate means this experimental path
can't destabilize Recorder's already-tested state machine. Only
supports one mode -- hold to record video+audio, release to encode and
attach -- no audio-only/everything/screenshot equivalents yet.
"""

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
from errors import UserError
from obs_client import _attach_with_retry, _new_corr_id, _toast_message

logger = logging.getLogger("wink")


class _CaptureState(enum.Enum):
    """FfmpegAvCapture's own minimal 3-state lifecycle -- deliberately
    NOT obs_client.RecorderState (that enum's DISCONNECTED doesn't apply
    here; there's nothing to "connect" ahead of time, ffmpeg/PyAudioWPatch
    are just invoked on demand). PROCESSING exists for the exact same
    reason obs_client.Recorder's does (see its module docstring): a
    second hotkey press must be rejected immediately while the previous
    capture's mux/transcode/attach pipeline is still running, not
    silently queued behind a lock."""
    IDLE = "idle"
    RECORDING = "recording"
    PROCESSING = "processing"


def _compute_trim_seconds(video_start_ts, audio_start_ts):
    """Given the wall-clock time.time() each capture actually started
    (or as close to "actually started" as each capture mechanism lets us
    observe -- see FfmpegAvCapture.start()'s docstring for the caveats
    on precision), returns (video_trim, audio_trim): how many seconds to
    cut off the FRONT of each stream so both streams' remaining content
    begins at the same real-world moment. Whichever stream started
    first gets a positive trim; the other gets 0.0. Trimming (rather
    than padding the late stream with inserted silence/black) avoids
    inventing content neither capture actually has for that gap.

    Defensive against either timestamp being None (shouldn't happen in
    practice -- FfmpegAvCapture.start() never reaches RECORDING unless
    both captures started successfully -- but a missing timestamp here
    would otherwise raise a TypeError deep inside the capture-stop
    pipeline, which is a worse failure than just skipping the trim)."""
    if video_start_ts is None or audio_start_ts is None:
        logger.warning("Missing a capture start timestamp -- skipping AV trim (video=%s, audio=%s).", video_start_ts, audio_start_ts)
        return 0.0, 0.0
    diff = audio_start_ts - video_start_ts
    if diff > 0:
        return diff, 0.0  # audio started after video -- video has a head start, trim it
    return 0.0, -diff  # video started after (or at the same instant as) audio


def _ddagrab_video_cmd(ffmpeg_exe, output_path, framerate=30):
    """ddagrab is a lavfi source wrapping DXGI Desktop Duplication
    (GPU-based, the same underlying Windows API OBS's Display Capture
    uses) -- confirmed by hand against DRM-protected content that
    gdigrab (the older BitBlt-based capture) could not see. Encodes to a
    fast intermediate codec (libx264 ultrafast) rather than straight to
    the final VP9/Opus Anki format -- real-time VP9 software encoding
    can't reliably keep up with live capture, so this mirrors the same
    "fast intermediate now, quality transcode after stop()" shape
    Wink's OBS path already uses (see media.prepare_for_anki, called on
    the muxed result in FfmpegAvCapture.stop())."""
    return [
        ffmpeg_exe, "-y",
        "-f", "lavfi", "-i", f"ddagrab=output_idx=0:framerate={framerate}",
        "-vf", "hwdownload,format=bgra,format=yuv420p",
        "-c:v", "libx264", "-preset", "ultrafast",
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
    2. It gives stop_ddagrab()/FfmpegAvCapture.stop() something to show
       the user (and put in the log) when ddagrab exits early or never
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


def _start_ddagrab(output_path, framerate=30):
    """Spawns a long-running ffmpeg ddagrab capture, left running (no
    -t) until _stop_ddagrab() tells it to finish -- a capture's length
    is however long the hotkey is held, not known up front. Returns a
    _DdagrabHandle; handle.start_ts is measured right after Popen()
    returns, which is an approximation of "capture actually began"
    (there's unavoidable process spin-up latency -- ffmpeg loading,
    DXGI initializing -- between Popen() returning and the first real
    frame being grabbed) rather than a precise first-frame timestamp.
    Good enough for the naive trim-based sync this first pass uses; see
    this module's docstring for the more precise alternative if that
    turns out not to be good enough."""
    media.require_ffmpeg()
    ffmpeg_exe = media.get_ffmpeg_exe()
    cmd = _ddagrab_video_cmd(ffmpeg_exe, output_path, framerate)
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
    approach this first pass uses. Video is stream-copied (no quality
    loss, no time spent re-encoding here); the real transcode to Anki's
    WebM/VP9/Opus format happens afterward via media.prepare_for_anki
    on this muxed file, exactly like OBS's already-muxed recording does
    today."""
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
    machine that hasn't installed it yet -- only this specific test
    hotkey fails, with a clear message (see FfmpegAvCapture.start())."""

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


class FfmpegAvCapture:
    """See this module's docstring for the full design. cfg/callback
    shape mirrors obs_client.Recorder (on_state_change/on_card_sent/
    on_error/on_capture_state) so it plugs into the same window/tray
    status surfaces without any changes there -- on_capture_state calls
    always use "video" as the capture_type, the same slot the
    "everything" mode already shares in capture_overlay, since there's
    no dedicated overlay slot for this experimental path yet."""

    def __init__(self, cfg, on_state_change=None, on_card_sent=None, on_error=None, on_capture_state=None):
        self.cfg = cfg
        self.state = _CaptureState.IDLE
        self.lock = threading.Lock()
        self._corr_id = None
        self._tmp_dir = None
        self._video_path = None
        self._audio_path = None
        self._video_handle = None
        self._audio_capture = None
        self.on_state_change = on_state_change or (lambda state: None)
        self.on_card_sent = on_card_sent or (lambda note_id: None)
        self.on_error = on_error or (lambda message: None)
        self.on_capture_state = on_capture_state or (lambda capture_type, state: None)

    def start(self):
        with self.lock:
            if self.state != _CaptureState.IDLE:
                logger.info("[ffmpeg-test] Already busy (state=%s) -- ignoring the test hotkey.", self.state.value)
                return

            corr_id = _new_corr_id()
            tmp_dir = tempfile.mkdtemp(prefix="wink_fftest_")
            video_path = os.path.join(tmp_dir, "video.mp4")
            audio_path = os.path.join(tmp_dir, "audio.wav")

            try:
                media.require_ffmpeg()
            except UserError as e:
                self.on_error(str(e))
                self.on_capture_state("video", "error")
                shutil.rmtree(tmp_dir, ignore_errors=True)
                return

            try:
                audio_capture = _WasapiLoopbackCapture(audio_path)
                audio_capture.start()
            except ImportError:
                self.on_error(
                    "PyAudioWPatch isn't installed -- run 'pip install PyAudioWPatch' to use the ffmpeg test capture."
                )
                self.on_capture_state("video", "error")
                shutil.rmtree(tmp_dir, ignore_errors=True)
                return
            except Exception as e:
                logger.error("[%s] stage=ffmpeg-test-audio-start failed: %s", corr_id, e)
                self.on_error(f"Could not start WASAPI loopback audio capture: {e}")
                self.on_capture_state("video", "error")
                shutil.rmtree(tmp_dir, ignore_errors=True)
                return

            try:
                video_handle = _start_ddagrab(video_path)
            except Exception as e:
                logger.error("[%s] stage=ffmpeg-test-video-start failed: %s", corr_id, e)
                self.on_error(f"Could not start ddagrab video capture: {e}")
                self.on_capture_state("video", "error")
                audio_capture.stop()
                shutil.rmtree(tmp_dir, ignore_errors=True)
                return

            self._corr_id = corr_id
            self._tmp_dir = tmp_dir
            self._video_path = video_path
            self._audio_path = audio_path
            self._video_handle = video_handle
            self._audio_capture = audio_capture
            self.state = _CaptureState.RECORDING

            logger.info("[%s] ffmpeg-test capture started (ddagrab + WASAPI loopback).", corr_id)
            self.on_state_change("recording")
            self.on_capture_state("video", "capturing")

    def stop(self):
        """Only claiming the recording and moving RECORDING ->
        PROCESSING happens under self.lock -- the slow mux/transcode/
        Anki-attach pipeline that follows runs with the lock released,
        for the exact same reason obs_client.Recorder.stop() does this
        (see its docstring): a second hotkey press during that window
        must see PROCESSING and be rejected immediately, not silently
        queue behind the lock."""
        with self.lock:
            if self.state != _CaptureState.RECORDING:
                return
            corr_id = self._corr_id
            tmp_dir = self._tmp_dir
            video_path = self._video_path
            audio_path = self._audio_path
            video_handle = self._video_handle
            audio_capture = self._audio_capture
            self._video_handle = None
            self._audio_capture = None
            self.state = _CaptureState.PROCESSING
        # Lock released here.

        audio_start_ts = audio_capture.stop() if audio_capture else None
        _stop_ddagrab(video_handle)

        self.on_state_change("processing")
        self.on_capture_state("video", "processing")

        try:
            if not os.path.exists(video_path) or os.path.getsize(video_path) == 0:
                stderr_full = video_handle.stderr_text() if video_handle else ""
                logger.error("[%s] stage=ddagrab-missing-output ddagrab's full stderr:\n%s", corr_id, stderr_full)
                raise RuntimeError(
                    "ddagrab produced no video output -- see wink log (line above this one) for its full ffmpeg "
                    f"stderr.\nLast part of it:\n{stderr_full[-800:]}"
                )
            video_trim, audio_trim = _compute_trim_seconds(video_handle.start_ts, audio_start_ts)
            logger.info("[%s] stage=av-mux trimming video=%.3fs audio=%.3fs to align.", corr_id, video_trim, audio_trim)
            muxed_path = _mux_with_trim(video_path, audio_path, video_trim, audio_trim, tmp_dir, corr_id)

            # From here on, this is the EXACT same pipeline OBS-based
            # capture uses (see obs_client.Recorder.stop()) -- only the
            # capture mechanism above is new.
            send_path = media.prepare_for_anki(muxed_path, tmp_dir)
            thumb_path = media.extract_thumbnail(muxed_path, tmp_dir, frame_index=9)
            want_audio = bool((self.cfg.get("anki_audio_field") or "").strip())
            extracted_audio_path = media.extract_audio(muxed_path, tmp_dir) if want_audio else None
            poster_path = media.make_poster_copy(thumb_path, tmp_dir) if thumb_path else None

            note_id = _attach_with_retry(
                lambda nid: anki_client.send_capture_to_anki(
                    self.cfg, video_path=send_path, thumb_path=thumb_path,
                    poster_path=poster_path, audio_path=extracted_audio_path, note_id=nid, corr_id=corr_id,
                ),
                corr_id,
            )
            self.on_card_sent(note_id)
            self.on_capture_state("video", "success")
        except Exception as e:
            logger.error("[%s] ffmpeg-test capture failed: %s", corr_id, e)
            logger.error("[%s] (temp files, if any, left at %s in case you want to inspect them)", corr_id, tmp_dir)
            self.on_error(_toast_message(e, corr_id))
            self.on_capture_state("video", "error")
            with self.lock:
                self.state = _CaptureState.IDLE
            self.on_state_change("idle")
            return
        shutil.rmtree(tmp_dir, ignore_errors=True)
        with self.lock:
            self.state = _CaptureState.IDLE
        self.on_state_change("idle")
