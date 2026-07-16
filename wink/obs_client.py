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

State: Recorder's capture lifecycle is tracked as one explicit
RecorderState (DISCONNECTED/IDLE/RECORDING/PROCESSING, see its docstring)
instead of the handful of separately-mutated fields (an is_recording
bool, a connected bool that could in principle drift out of sync with
it, and an implicit "processing" phase that used to have no field at
all -- just a docstring's worth of assumptions about what self.lock being
held meant) this used to be. Every transition goes through
_transition(), which checks the move against _TRANSITIONS and refuses
(loudly) anything not listed there, so a caller mistake shows up as an
immediate log line instead of a silently wrong status indicator later.

stop() only holds self.lock long enough to claim the recording and
decide RECORDING -> PROCESSING/IDLE; the slow part (ffmpeg encode/
extract, then _attach_with_retry's possibly-multi-second-with-backoff
Anki write) runs with the lock released. This used to all happen under
one lock held for the entire method, which meant a start() for a
different mode -- or even an unrelated capture_screenshot() call's own
brief end-of-capture check -- would silently block for that whole
window rather than getting an immediate answer. Now start() can see and
reject a hotkey pressed while the previous capture is still PROCESSING
right away (with a clear log line), instead of queuing behind it and
unpredictably kicking off a new recording once the lock frees up.
"""

import concurrent.futures
import enum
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


class RecorderState(enum.Enum):
    """Recorder's explicit capture lifecycle -- the single source of
    truth for what Recorder is doing, always mutated under self.lock via
    _transition(). See obs_client's module docstring for why this
    replaced a handful of independently-mutated fields.

    DISCONNECTED -- not connected to OBS. Every hotkey press here just
        surfaces "not connected" and does nothing else.
    IDLE -- connected, nothing in progress. The only state start() can
        actually begin a recording from.
    RECORDING -- OBS is recording. self.active_mode says which hotkey
        started it ("video"/"audio"/"everything"), self._corr_id
        identifies this capture in the logs.
    PROCESSING -- OBS has stopped recording and handed back a real file;
        Wink is encoding/extracting/attaching it to Anki (including any
        _attach_with_retry backoff). Entered only once stop() has
        confirmed there's an actual file to process -- an early failure
        in stop_record() itself (OBS error, missing output path, file
        not on disk) goes straight back to IDLE without ever visiting
        PROCESSING, since there's nothing left to process.

    capture_screenshot() deliberately never transitions self.state at
    all (see its own docstring) -- it's a single instant OBS call that
    works regardless of RECORDING/IDLE, tracked through its own
    on_capture_state callback instead, not this state machine."""
    DISCONNECTED = "disconnected"
    IDLE = "idle"
    RECORDING = "recording"
    PROCESSING = "processing"


# Legal (from_state -> {to_states}) transitions, checked by _transition().
# Only genuine state changes are listed -- the various "already busy,
# ignore this hotkey" / "nothing to stop" no-ops in start()/stop() are
# handled by early-return guards before ever calling _transition(), not
# by looping a state back onto itself here. DISCONNECTED and IDLE do get
# self-loops, since connect() can legitimately be called again (from
# Settings, or the tray's "Restart OBS Connection") while already in
# either of those states, and both a successful and failed reconnect
# need somewhere to legally land.
_TRANSITIONS = {
    RecorderState.DISCONNECTED: {RecorderState.DISCONNECTED, RecorderState.IDLE},
    RecorderState.IDLE: {RecorderState.IDLE, RecorderState.DISCONNECTED, RecorderState.RECORDING},
    RecorderState.RECORDING: {RecorderState.IDLE, RecorderState.PROCESSING},
    RecorderState.PROCESSING: {RecorderState.IDLE},
}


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
        self.state = RecorderState.DISCONNECTED
        self.active_mode = None  # "video"/"audio"/"everything" -- which hotkey started the current recording
        self._corr_id = None  # set at start(), reused through stop() for this same recording
        # True once a manual screenshot has been taken during the recording
        # currently in progress -- reset at the start of every new
        # recording. Checked in stop() so that deliberate screenshot isn't
        # immediately overwritten by the recording's own auto-extracted
        # poster/picture once it finishes.
        self._screenshot_during_recording = False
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

    @property
    def connected(self):
        """True whenever self.state is anything other than DISCONNECTED.
        A read-only derived property rather than its own field -- there's
        no situation where "connected" and "state" should ever disagree,
        so there's nothing to keep in sync anymore. tray.py and wink.py
        both still read recorder.connected directly; neither ever
        assigns to it, so this stays a drop-in replacement for them."""
        return self.state != RecorderState.DISCONNECTED

    @property
    def is_recording(self):
        """True only while self.state is RECORDING (not PROCESSING --
        matches this field's original meaning exactly: it went False the
        instant stop() claimed the recording, before any encode/attach
        work began). tray.py's status line and capture_screenshot()'s
        own "did this land mid-recording" check both still read this
        directly."""
        return self.state == RecorderState.RECORDING

    def _transition(self, new_state):
        """Must be called with self.lock held. Moves self.state to
        new_state if that move is listed in _TRANSITIONS, fires
        on_state_change with the new state's string value (the same
        "disconnected"/"idle"/"recording"/"processing" strings the
        window and tray have always subscribed to -- RecorderState's
        values were chosen to match exactly), and logs the move at debug
        level. A transition NOT listed in _TRANSITIONS is refused rather
        than applied -- that would mean somewhere in this class's own
        code called _transition() in a situation that shouldn't be
        reachable, and silently allowing it would just turn into a
        confusing status indicator discovered much later. Refusing it
        loudly, right here, is the entire point of making this explicit
        in the first place."""
        if new_state not in _TRANSITIONS.get(self.state, set()):
            logger.error(
                "Recorder: refusing illegal state transition %s -> %s (this is a Wink bug, not a user error).",
                self.state.value, new_state.value,
            )
            return
        logger.debug("Recorder: %s -> %s", self.state.value, new_state.value)
        self.state = new_state
        self.on_state_change(new_state.value)

    def _finish_capture(self):
        """Must be called with self.lock held, at every exit point of a
        capture stop() has claimed (success or any failure branch) --
        clears the per-capture fields and moves back to IDLE. Pulled out
        into one place instead of repeating "clear active_mode, clear
        corr_id, go idle" at each of stop()'s several early-return
        points, so a future new failure branch can't forget one of them
        the way the old implicit-field version made easy to get subtly
        wrong."""
        self.active_mode = None
        self._corr_id = None
        self._transition(RecorderState.IDLE)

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
        host/port/password without restarting Wink.

        Now acquires self.lock for its whole body, unlike the original
        version -- it used to mutate self.client/self.connected with no
        locking at all, which meant it could race with a start()/stop()
        running on another thread with no protection whatsoever. Also
        now refuses to run at all while a capture is RECORDING or
        PROCESSING: reconnecting mid-recording would swap out the OBS
        client out from under a recording that's still using the old
        one, and stop() would then call stop_record() on the wrong
        client entirely."""
        with self.lock:
            if self.state in (RecorderState.RECORDING, RecorderState.PROCESSING):
                logger.warning(
                    "Ignoring connect() while a capture is in progress (state=%s) -- reconnecting mid-capture "
                    "could swap out the OBS client a recording/attach is still using.", self.state.value,
                )
                self.on_error(
                    f"Can't reconnect to OBS while a capture is {self.state.value} -- try again once it finishes."
                )
                return self.connected

            cfg = self.cfg
            try:
                self.client = obs.ReqClient(
                    host=cfg["obs_host"], port=cfg["obs_port"], password=cfg["obs_password"], timeout=5
                )
                version = self.client.get_version()
                logger.info(
                    "Connected to OBS %s (WebSocket API v%s)", version.obs_version, version.obs_web_socket_version
                )
                self._transition(RecorderState.IDLE)
            except Exception as e:
                logger.error("Could not connect to OBS at %s:%s -- %s", cfg["obs_host"], cfg["obs_port"], e)
                logger.error(
                    "Make sure OBS is running and Tools > WebSocket Server Settings has the server enabled, "
                    "and that obs_password in Settings matches."
                )
                self.client = None
                self._transition(RecorderState.DISCONNECTED)
            return self.connected

    def start(self, mode="video"):
        """Starts a recording for `mode`, unless Recorder isn't IDLE --
        DISCONNECTED gets its own message (nothing to even try), while
        RECORDING or PROCESSING both mean a capture is already in
        flight and this hotkey press is ignored.

        The PROCESSING case is new behavior: previously, stop() held
        self.lock for its entire encode/attach pipeline, so a start()
        call arriving during that window would simply block on lock
        acquisition -- once the previous capture finally finished and
        the lock freed up, start() would proceed and silently kick off
        a brand new recording, often several seconds after the user
        actually pressed the key, with no feedback in between. Now that
        stop() releases the lock during that slow part (see stop()'s
        docstring), start() sees PROCESSING immediately and rejects the
        press right away instead -- more honest than a multi-second
        silent stall that eventually does something the user didn't
        necessarily still want by the time it happened."""
        with self.lock:
            if self.state == RecorderState.DISCONNECTED:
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
            if self.state != RecorderState.IDLE:
                logger.info(
                    "Already busy (state=%s, mode=%s) -- ignoring the %s hotkey.",
                    self.state.value, self.active_mode, mode,
                )
                return
            try:
                self.client.start_record()
            except Exception as e:
                logger.error("Failed to start OBS recording: %s", e)
                self.on_error(f"Could not start the OBS recording: {e}")
                self._emit_capture_state(mode, "error")
                return
            self.active_mode = mode
            self._corr_id = _new_corr_id()
            self._screenshot_during_recording = False
            self._transition(RecorderState.RECORDING)
            logger.info("[%s] %s capture started.", self._corr_id, mode)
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
        cutting off a recording the video hotkey started, and vice versa.

        Only claiming the recording and deciding RECORDING ->
        PROCESSING/IDLE happens under self.lock -- the slow encode/
        extract/Anki-attach pipeline that follows runs with the lock
        released (see the `with self.lock:` block below, and
        obs_client's module docstring for why). self.lock is
        re-acquired just long enough to call _finish_capture() at every
        exit point after that, success or failure."""
        with self.lock:
            if self.state != RecorderState.RECORDING:
                return
            if mode is not None and mode != self.active_mode:
                return

            active_mode = self.active_mode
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
                self._finish_capture()
                return

            output_path = getattr(resp, "output_path", None)
            logger.info("[%s] stage=obs-stop-record done (mode=%s). Output: %s", corr_id, active_mode, output_path)
            if not output_path:
                logger.error("[%s] stage=obs-stop-record unexpected response shape, no output path: %s", corr_id, vars(resp))
                self.on_error("OBS's recording stopped, but returned an unexpected response with no output file path.")
                self._emit_capture_state(active_mode, "error")
                self._finish_capture()
                return
            if not os.path.exists(output_path):
                logger.error("[%s] stage=obs-stop-record recorded file missing on disk: %s", corr_id, output_path)
                self.on_error(
                    f"OBS says it recorded to {output_path}, but that file isn't there -- "
                    "check OBS's recording path/permissions."
                )
                self._emit_capture_state(active_mode, "error")
                self._finish_capture()
                return

            self._transition(RecorderState.PROCESSING)
            self._emit_capture_state(active_mode, "processing")
        # self.lock released here -- everything below is the slow encode/
        # attach pipeline. self.state stays PROCESSING for all of it;
        # _finish_capture() (re-acquiring the lock just below) is the
        # only thing allowed to move it back to IDLE.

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
            with self.lock:
                self._finish_capture()
            return
        shutil.rmtree(tmp_dir, ignore_errors=True)
        with self.lock:
            self._finish_capture()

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
