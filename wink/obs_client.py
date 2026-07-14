"""
obs_client.py

Wraps the OBS WebSocket connection and start/stop recording, then hands the
finished clip off to media.py (conversion + thumbnail) and anki_client.py
(upload). connect() is retryable -- used both at startup and from the
tray's "Restart OBS Connection" menu item, since Wink now starts up (with a
window and tray icon) even if OBS isn't reachable yet, rather than exiting.

on_state_change(state) is called with one of "disconnected", "idle",
"recording", "processing" -- the window and tray icon both subscribe to
this to reflect live status without polling. on_card_sent() is called
(with no arguments) right after a clip is successfully attached to a
note, so the window can refresh its "last card" panel.
"""

import logging
import os
import shutil
import tempfile
import threading

import obsws_python as obs

import anki_client
import media

logger = logging.getLogger("wink")


class Recorder:
    def __init__(self, cfg, on_state_change=None, on_card_sent=None):
        self.cfg = cfg
        self.client = None
        self.is_recording = False
        self.connected = False
        self.safety_timer = None
        self.lock = threading.Lock()
        self.on_state_change = on_state_change or (lambda state: None)
        self.on_card_sent = on_card_sent or (lambda: None)
        self.connect()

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
                "and that obs_password in config.json matches."
            )
            self.client = None
            self.connected = False
        self.on_state_change("idle" if self.connected else "disconnected")
        return self.connected

    def start(self):
        with self.lock:
            if not self.connected or self.client is None:
                logger.warning(
                    "Hotkey pressed, but not connected to OBS -- use 'Restart OBS Connection' from the tray menu."
                )
                return
            if self.is_recording:
                return
            try:
                self.client.start_record()
            except Exception as e:
                logger.error("Failed to start OBS recording: %s", e)
                return
            self.is_recording = True
            logger.info("Recording started...")
            self.on_state_change("recording")
            self.safety_timer = threading.Timer(self.cfg["max_record_seconds"], self._safety_stop)
            self.safety_timer.daemon = True
            self.safety_timer.start()

    def _safety_stop(self):
        logger.warning("Hit max recording length (%ss), stopping automatically.", self.cfg["max_record_seconds"])
        self.stop()

    def stop(self):
        with self.lock:
            if not self.is_recording:
                return
            self.is_recording = False
            if self.safety_timer:
                self.safety_timer.cancel()
            try:
                resp = self.client.stop_record()
            except Exception as e:
                logger.error("Failed to stop OBS recording: %s", e)
                self.on_state_change("idle")
                return

            output_path = getattr(resp, "output_path", None)
            logger.info("Recording stopped. Output: %s", output_path)
            if not output_path:
                logger.error("Unexpected StopRecord response shape, could not find output path: %s", vars(resp))
                self.on_state_change("idle")
                return
            if not os.path.exists(output_path):
                logger.error("Could not find the recorded file on disk -- check OBS's recording path/permissions.")
                self.on_state_change("idle")
                return

            self.on_state_change("processing")

            # OBS's StopRecord response can arrive slightly before the file
            # is actually fully flushed to disk -- give it a moment to
            # settle before handing it to ffmpeg (see wait_for_file_ready's
            # docstring for the exact symptom this avoids).
            media.wait_for_file_ready(output_path)

            tmp_dir = tempfile.mkdtemp(prefix="wink_")
            try:
                logger.info("Preparing a copy for Anki (your original recording is left untouched)...")
                send_path = media.prepare_for_anki(output_path, tmp_dir)

                # Extract the thumbnail from the original recording (any
                # container ffmpeg can read works fine for a single frame
                # grab), not the possibly-converted copy -- no need to wait
                # on the conversion step just to get a poster image.
                thumb_path = media.extract_thumbnail(output_path, tmp_dir)

                anki_client.send_clip_to_anki(self.cfg, send_path, thumb_path)
                self.on_card_sent()
            except Exception as e:
                logger.error("Failed to prepare/send clip to Anki: %s", e)
                logger.error("(temp files, if any, left at %s in case you want to inspect them)", tmp_dir)
                self.on_state_change("idle")
                return
            shutil.rmtree(tmp_dir, ignore_errors=True)
            self.on_state_change("idle")
