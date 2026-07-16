"""
obs_client.py

Wraps the OBS WebSocket connection. Two things happen here:

1. Recording (video hotkey + audio hotkey + everything hotkey) -- all
   three drive the exact same OBS recording (start_record/stop_record);
   the only difference is what Recorder.stop() does with the result
   afterward, tracked via self.active_mode ("video", "audio", or
   "everything"), set by whichever hotkey's start() call actually began
   the recording. "everything" runs the same pipeline as "video" (encode
   + poster + optional audio) but takes its poster from the 17th frame
   after the button was pressed instead of "video"'s 10th-frame default
   -- see stop()'s frame_index. Since OBS only has one recording output,
   these hotkeys can't run concurrently -- start() just no-ops (logged)
   if a recording from another mode is already in progress, and stop()
   only acts if the mode releasing it matches the mode that started it,
   so one hotkey's release can never cut off a recording another hotkey
   started.

   If a screenshot is taken while a video/everything recording is in
   progress, that screenshot -- a deliberate, explicit action -- wins
   over the recording's own automatic poster/picture extraction once the
   recording finishes; see self._screenshot_during_recording and stop()'s
   skip_auto_poster.

2. Screenshots (screenshot hotkey) -- capture_screenshot() doesn't touch
   the recording state at all; it's a single instant GetSourceScreenshot
   request against whatever OBS's current program scene is, so it works
   even mid-recording.

connect() is retryable -- used both at startup and from Settings (Detect
from OBS / Save), since Wink now starts up (with a window and tray icon)
even if OBS isn't reachable yet, rather than exiting.

on_state_change(state) is called with one of "disconnected", "idle",
"recording", "processing" -- the window and tray icon both subscribe to
this to reflect live status without polling. on_card_sent(note_id) is
called after any successful attach (video/audio/everything capture or
screenshot), so the window can refresh its "last card" panel against
that exact note -- see anki_client.get_last_card_summary's note_id
parameter for why that matters instead of just re-resolving "most
recently modified" again from scratch.

Debugging: every capture (a recording, or a screenshot) mints a short
correlation id (self._corr_id / a local corr_id) at the moment it starts,
threaded through every log line and into anki_client.py's own stage
logs, and into on_error's message. Grep wink.log for "[cap-xxxxxxxx]" to
see one specific capture's whole story -- which stage it was in, in
order, when something failed -- instead of a single generic "Failed to
prepare/send capture to Anki" line with no indication of where.

Error handling: failures raised anywhere in the pipeline are either an
errors.UserError (something outside Wink's own code that a normal user
could plausibly fix -- Anki unreachable, a misconfigured field, the disk
being full) or left as a plain/unrecognized exception (treated as a
Wink-side "pipe" problem -- see errors.py's module docstring for the
reasoning). UserError further splits into transient (worth automatically
retrying -- Anki being momentarily unreachable, or a verify-after-write
mismatch, usually a sync/collection-lock timing issue) and not (a wrong
field name is exactly as wrong on a retry). _attach_with_retry() is what
actually retries the Anki-attach step of a capture -- the OBS
recording/encode itself is never redone, only the "send what's already
processed to Anki" step -- and always pins every retry to the exact note
the first attempt resolved, never re-resolving "most recently modified"
mid-retry (see _attach_with_retry's docstring for why that matters).
_toast_message() picks what actually shows in the on-screen toast based
on this classification.
"""

import concurrent.futures
import logging
import os
import shutil
import tempfile
import threading
import time
import uuid

import obsws_python as obs

import anki_client
import media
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
    return "cap-" + uuid.uuid4().hex[:8]


def _attach_with_retry(fn, corr_id, max_attempts=_ATTACH_MAX_ATTEMPTS, base_delay=_ATTACH_BASE_DELAY):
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

    A non-transient UserError (e.g. a misconfigured field name -- no
    amount of retrying fixes that) or any other/unrecognized exception (a
    "pipe" error -- a bug, not something a retry can help with) is not
    retried at all and propagates on the very first attempt."""
    note_id = None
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


class Recorder:
    def __init__(self, cfg, on_state_change=None, on_card_sent=None, on_error=None, on_capture_state=None):
        self.cfg = cfg
        self.client = None
        self.is_recording = False
        self.active_mode = None  # "video"/"audio"/"everything" -- which hotkey started the current recording
        self._corr_id = None  # set at start(), reused through stop() for this same recording
        # True once a manual screenshot has been taken during the recording
        # currently in progress -- reset at the start of every new
        # recording. Checked in stop() so that deliberate screenshot isn't
        # immediately overwritten by the recording's own auto-extracted
        # poster/picture once it finishes.
        self._screenshot_during_recording = False
        self.connected = False
        self.safety_timer = None
        self.lock = threading.Lock()
        self.on_state_change = on_state_change or (lambda state: None)
        self.on_card_sent = on_card_sent or (lambda note_id: None)
        # Called with a short message when a capture reaches Anki-attach
        # time but fails there (most commonly a misconfigured field name) --
        # separate from on_state_change so the window can show it as a
        # standalone message rather than just cycling back to "idle" as if
        # nothing happened.
        self.on_error = on_error or (lambda message: None)
        # Called with (capture_type, state) at every phase transition of a
        # single capture -- capture_type is "video"/"audio"/"screenshot",
        # state is "capturing"/"processing"/"success"/"error". Feeds the
        # per-type dot indicators in capture_overlay.CaptureOverlay; unlike
        # on_state_change (one shared status line for the whole app) this
        # is per capture type, so e.g. a screenshot taken mid-recording
        # gets its own independent success/error flash without disturbing
        # the video recording's own indicator.
        self.on_capture_state = on_capture_state or (lambda capture_type, state: None)
        self.connect()

    def _emit_capture_state(self, mode, state):
        """Fires on_capture_state for `mode`, and also mirrors it onto
        "audio" whenever mode is "video" -- OBS's recording captures
        video and audio in the same output simultaneously, so a video
        capture's audio track is always being recorded right alongside
        the video one even though only the video hotkey was held. The
        audio dot should reflect that instead of staying dark for the
        whole capture. One-directional on purpose: an audio-only capture
        (mode == "audio") does NOT mirror onto "video" -- that's a
        deliberate audio-only action, and lighting up the video dot for
        it would incorrectly suggest video is being captured/attached.

        "everything" isn't a slot the overlay knows about at all (see
        capture_overlay.SLOT_ORDER) -- it's reported to the overlay as
        "video" (plus the same audio mirroring above), since that's
        exactly what's visibly happening while it's held: a video
        recording, with audio riding along. The 17th-frame poster
        extraction that makes "everything" more than just "video" is
        pure post-processing with no live indicator of its own, same as
        the video hotkey's own (10th-frame) poster extraction today."""
        overlay_mode = "video" if mode == "everything" else mode
        self.on_capture_state(overlay_mode, state)
        if overlay_mode == "video":
            self.on_capture_state("audio", state)

    def connect(self):
        """(Re)connects to OBS. Safe to call again after a failed attempt
        -- also used after settings are edited, to pick up a changed
        host/port/password without restarting Wink."""
        cfg = self.cfg
        try:
            self.client = obs.ReqClient(
                host=cfg["obs_host"], port=cfg["obs_port"], password=cfg["obs_password"], timeout=5
            )
            version = self.client.get_version()
            logger.info(
                "Connected to OBS %s (WebSocket API v%s)", version.obs_version, version.obs_web_socket_version
            )
            self.connected = True
        except Exception as e:
            logger.error("Could not connect to OBS at %s:%s -- %s", cfg["obs_host"], cfg["obs_port"], e)
            logger.error(
                "Make sure OBS is running and Tools > WebSocket Server Settings has the server enabled, "
                "and that obs_password in Settings matches."
            )
            self.client = None
            self.connected = False
        self.on_state_change("idle" if self.connected else "disconnected")
        return self.connected

    def start(self, mode="video"):
        with self.lock:
            if not self.connected or self.client is None:
                logger.warning(
                    "Hotkey pressed, but not connected to OBS -- use 'Restart OBS Connection' from the tray menu."
                )
                # Previously this only flashed the overlay dot red, with
                # nothing in the toast -- exactly the "I don't really know
                # that tasks failed" complaint this whole error-handling
                # pass is meant to fix. Not routed through a UserError/
                # _toast_message, since this isn't an exception flow, but
                # written the same actionable way those messages are.
                self.on_error("Not connected to OBS -- use 'Restart OBS Connection' from the tray menu.")
                self._emit_capture_state(mode, "error")
                return
            if self.is_recording:
                logger.info("Already recording (mode=%s) -- ignoring the %s hotkey.", self.active_mode, mode)
                return
            try:
                self.client.start_record()
            except Exception as e:
                logger.error("Failed to start OBS recording: %s", e)
                self.on_error(f"Could not start the OBS recording: {e}")
                self._emit_capture_state(mode, "error")
                return
            self.is_recording = True
            self.active_mode = mode
            self._corr_id = _new_corr_id()
            self._screenshot_during_recording = False
            logger.info("[%s] %s capture started.", self._corr_id, mode)
            self.on_state_change("recording")
            self._emit_capture_state(mode, "capturing")
            self.safety_timer = threading.Timer(self.cfg["max_record_seconds"], self._safety_stop)
            self.safety_timer.daemon = True
            self.safety_timer.start()

    def _safety_stop(self):
        logger.warning("Hit max recording length (%ss), stopping automatically.", self.cfg["max_record_seconds"])
        self.stop(mode=self.active_mode)

    def stop(self, mode=None):
        """Stops the current recording -- but only if `mode` matches
        whichever mode actually started it (or mode is None, e.g. the
        safety timer). This is what stops the audio hotkey's release from
        cutting off a recording the video hotkey started, and vice versa."""
        with self.lock:
            if not self.is_recording:
                return
            if mode is not None and mode != self.active_mode:
                return

            self.is_recording = False
            active_mode = self.active_mode
            self.active_mode = None
            corr_id = self._corr_id
            skip_auto_poster = self._screenshot_during_recording
            if self.safety_timer:
                self.safety_timer.cancel()
            try:
                resp = self.client.stop_record()
            except Exception as e:
                logger.error("[%s] stage=obs-stop-record failed: %s", corr_id, e)
                self.on_error(f"Could not stop the OBS recording: {e}")
                self._emit_capture_state(active_mode, "error")
                self.on_state_change("idle")
                return

            output_path = getattr(resp, "output_path", None)
            logger.info("[%s] stage=obs-stop-record done (mode=%s). Output: %s", corr_id, active_mode, output_path)
            if not output_path:
                logger.error("[%s] stage=obs-stop-record unexpected response shape, no output path: %s", corr_id, vars(resp))
                self.on_error("OBS's recording stopped, but returned an unexpected response with no output file path.")
                self._emit_capture_state(active_mode, "error")
                self.on_state_change("idle")
                return
            if not os.path.exists(output_path):
                logger.error("[%s] stage=obs-stop-record recorded file missing on disk: %s", corr_id, output_path)
                self.on_error(
                    f"OBS says it recorded to {output_path}, but that file isn't there -- "
                    "check OBS's recording path/permissions."
                )
                self._emit_capture_state(active_mode, "error")
                self.on_state_change("idle")
                return

            self.on_state_change("processing")
            self._emit_capture_state(active_mode, "processing")

            # OBS's StopRecord response can arrive slightly before the file
            # is actually fully flushed to disk -- give it a moment to
            # settle before handing it to ffmpeg (see wait_for_file_ready's
            # docstring for the exact symptom this avoids).
            media.wait_for_file_ready(output_path)

            tmp_dir = tempfile.mkdtemp(prefix="wink_")
            try:
                if active_mode == "audio":
                    # Audio-only: skip the WebM conversion and poster
                    # extraction entirely -- faster, and there's nothing to
                    # attach them to anyway.
                    logger.info("[%s] stage=media-prep starting (audio-only).", corr_id)
                    try:
                        audio_path = media.extract_audio(output_path, tmp_dir)
                    except Exception as e:
                        raise RuntimeError(f"Audio extraction failed: {e}") from e
                    logger.info("[%s] stage=media-prep done.", corr_id)
                    note_id = _attach_with_retry(
                        lambda nid: anki_client.send_capture_to_anki(
                            self.cfg, audio_path=audio_path, note_id=nid, corr_id=corr_id
                        ),
                        corr_id,
                    )
                else:
                    # Covers both "video" and "everything" -- same
                    # pipeline (encode + poster + optional audio), the
                    # only difference being which frame becomes the
                    # poster/picture: "everything" is defined as using
                    # the 17th frame after the button is pressed (index
                    # 16, 0-indexed) instead of "video"'s longstanding
                    # 10th-frame (index 9) default. See media.extract_thumbnail.
                    #
                    # skip_auto_poster (set above, from
                    # self._screenshot_during_recording) means a manual
                    # screenshot already set the poster/picture fields
                    # for this capture -- don't extract or attach a
                    # competing auto-frame that would just overwrite it
                    # the moment this recording's own processing finishes.
                    frame_index = 16 if active_mode == "everything" else 9

                    # The WebM encode, thumbnail grab, and audio extraction
                    # are three independent ffmpeg invocations that all just
                    # read output_path and write their own separate file --
                    # nothing here depends on anything else here. They used
                    # to run one after another, so the (much faster)
                    # thumbnail/audio steps sat waiting on the (much slower)
                    # VP9 encode to finish before even starting. Running them
                    # concurrently means total wall time is roughly the
                    # slowest of the three (almost always the video encode)
                    # instead of the sum of all three.
                    want_audio = bool((self.cfg.get("anki_audio_field") or "").strip())
                    logger.info(
                        "[%s] stage=media-prep starting (video encode%s%s).", corr_id,
                        "" if skip_auto_poster else " + poster (frame %d)" % frame_index,
                        " + audio" if want_audio else "",
                    )
                    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as executor:
                        video_future = executor.submit(media.prepare_for_anki, output_path, tmp_dir)
                        thumb_future = (
                            None if skip_auto_poster
                            else executor.submit(media.extract_thumbnail, output_path, tmp_dir, frame_index)
                        )
                        audio_future = (
                            executor.submit(media.extract_audio, output_path, tmp_dir) if want_audio else None
                        )

                        # Each .result() is wrapped individually so a
                        # failure names exactly which stage it came from,
                        # rather than one generic "something in the
                        # pipeline failed" message.
                        try:
                            send_path = video_future.result()
                        except Exception as e:
                            raise RuntimeError(f"Video encode failed: {e}") from e
                        thumb_path = thumb_future.result() if thumb_future else None  # never raises -- see extract_thumbnail
                        if audio_future:
                            try:
                                audio_path = audio_future.result()
                            except Exception as e:
                                raise RuntimeError(f"Audio extraction failed: {e}") from e
                        else:
                            audio_path = None
                    logger.info("[%s] stage=media-prep done.", corr_id)

                    if skip_auto_poster:
                        logger.info(
                            "[%s] Skipping auto-poster: a screenshot was taken during this recording and "
                            "already set the poster/picture fields.", corr_id,
                        )

                    # Cheap (a file copy + a Pillow composite) compared to
                    # the ffmpeg calls above, so not worth parallelizing --
                    # this just needs thumb_path to already exist.
                    poster_path = media.make_poster_copy(thumb_path, tmp_dir) if thumb_path else None

                    note_id = _attach_with_retry(
                        lambda nid: anki_client.send_capture_to_anki(
                            self.cfg, video_path=send_path, thumb_path=thumb_path,
                            poster_path=poster_path, audio_path=audio_path, note_id=nid, corr_id=corr_id,
                        ),
                        corr_id,
                    )
                self.on_card_sent(note_id)
                self._emit_capture_state(active_mode, "success")
            except Exception as e:
                logger.error("[%s] Capture failed: %s", corr_id, e)
                logger.error("[%s] (temp files, if any, left at %s in case you want to inspect them)", corr_id, tmp_dir)
                self.on_error(_toast_message(e, corr_id))
                self._emit_capture_state(active_mode, "error")
                self.on_state_change("idle")
                return
            shutil.rmtree(tmp_dir, ignore_errors=True)
            self.on_state_change("idle")

    def capture_screenshot(self):
        """Instant screenshot via OBS's GetSourceScreenshot against the
        current program scene -- doesn't touch the recording state at all,
        so it works even mid-recording (and can't conflict with the
        video/audio hotkeys the way they can with each other). Becomes the
        new poster on the most recently modified note.

        Uses ReqClient.send(..., raw=True) with hand-built payloads rather
        than obsws_python's auto-generated typed methods, matching the
        OBS WebSocket v5 protocol's own field names directly (verified
        against obsws_python's source: GetCurrentProgramScene ->
        currentProgramSceneName, GetSourceScreenshot -> imageData). PNG is
        requested from OBS (safest universally-supported format) and
        normalized to JPEG by media.save_screenshot_data_url().

        Deliberately no "processing" capture-state transition here (unlike
        start()/stop()) -- a screenshot's post-capture work (a JPEG resize
        + a Pillow composite for the poster copy, then one AnkiConnect
        call) finishes fast enough that a whole extra indicator phase
        would just be a flash on screen rather than something a person
        actually perceives. The screenshot dot's "capturing" animation
        (still playing, mid-idle-loop by this point) just continues
        uninterrupted until success/error replaces it.

        If a video/everything recording is in progress when this
        succeeds, marks self._screenshot_during_recording so that
        recording's own stop() skips its auto-poster extraction instead
        of overwriting what this screenshot just set (see stop())."""
        corr_id = _new_corr_id()
        if not self.connected or self.client is None:
            logger.warning("[%s] Screenshot hotkey pressed, but not connected to OBS.", corr_id)
            self.on_capture_state("screenshot", "error")
            return

        self.on_capture_state("screenshot", "capturing")

        try:
            logger.info("[%s] stage=obs-screenshot-request starting.", corr_id)
            scene_resp = self.client.send("GetCurrentProgramScene", raw=True)
            scene_name = scene_resp.get("currentProgramSceneName")
            if not scene_name:
                raise RuntimeError(f"Unexpected GetCurrentProgramScene response: {scene_resp}")

            shot_resp = self.client.send(
                "GetSourceScreenshot",
                {"sourceName": scene_name, "imageFormat": "png", "imageCompressionQuality": 90},
                raw=True,
            )
            data_url = shot_resp.get("imageData")
            if not data_url:
                raise RuntimeError(f"Unexpected GetSourceScreenshot response: {shot_resp}")
            logger.info("[%s] stage=obs-screenshot-request done.", corr_id)
        except Exception as e:
            logger.error("[%s] stage=obs-screenshot-request failed: %s", corr_id, e)
            self.on_error(f"Failed to grab screenshot from OBS: {e}")
            self.on_capture_state("screenshot", "error")
            return

        tmp_dir = tempfile.mkdtemp(prefix="wink_shot_")
        try:
            plain_path = media.save_screenshot_data_url(data_url, tmp_dir)
            poster_path = media.make_poster_copy(plain_path, tmp_dir)
            note_id = _attach_with_retry(
                lambda nid: anki_client.send_screenshot_as_poster(
                    self.cfg, plain_path=plain_path, poster_path=poster_path, note_id=nid, corr_id=corr_id
                ),
                corr_id,
            )
            # Only mark "screenshot during recording" on success -- a
            # failed screenshot didn't actually change the poster/picture
            # fields, so the recording's own auto-poster should still be
            # allowed to try (see stop()'s skip_auto_poster).
            with self.lock:
                if self.is_recording:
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
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)
