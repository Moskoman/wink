#!/usr/bin/env python3
"""
obs_to_anki.py

Push-to-talk video capture via OBS -> Anki.

Hold a global hotkey to start an OBS recording, release to stop it, then the
resulting clip is pushed into Anki (via AnkiConnect) as a [sound:...] tag on
the most recently modified note -- the same UX as the "Video to Anki Clipper"
browser extension, but driven by OBS's window/screen capture instead of the
browser's captureStream() API.

Why this exists: some sites (DRM-protected streams like Crunchyroll) block
in-browser frame capture at the GPU level. OBS's window/screen capture can
still see real frames there (typically once hardware acceleration is turned
off in the browser), and a global OS-level hotkey can't be stolen by a page's
own JavaScript the way an in-page listener can.

OBS can be left recording in any format (e.g. MKV, if other tooling depends
on that) -- this script converts a copy to WebM (VP9/Opus) via ffmpeg before
sending it to Anki, and never touches the original recording.

Setup: see README.md in this folder.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import pathlib

import requests
import keyboard
import obsws_python as obs

# Bump the last number (x.yyy) any time this script changes, so the version
# printed at startup always tells you exactly what's running.
__version__ = "0.027"

CONFIG_PATH = pathlib.Path(__file__).with_name("config.json")

DEFAULT_CONFIG = {
    "obs_host": "localhost",
    "obs_port": 4455,
    "obs_password": "",
    "hotkey": {"ctrl": True, "shift": True, "alt": False, "key": "x"},
    "max_record_seconds": 60,
    "anki_field": "Video",
    "anki_poster_field": "VideoPoster",
    "lookback_days": 2,
    "anki_connect_url": "http://127.0.0.1:8765",
}


def load_config():
    if not CONFIG_PATH.exists():
        print(f"No config.json found next to this script. Creating one from defaults at:\n  {CONFIG_PATH}")
        CONFIG_PATH.write_text(json.dumps(DEFAULT_CONFIG, indent=2))
        print("Edit config.json (at least obs_password) and run this script again.")
        sys.exit(1)
    cfg = json.loads(CONFIG_PATH.read_text())
    merged = {**DEFAULT_CONFIG, **cfg}
    merged["hotkey"] = {**DEFAULT_CONFIG["hotkey"], **cfg.get("hotkey", {})}
    return merged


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


def require_ffmpeg():
    if shutil.which("ffmpeg") is None:
        raise RuntimeError(
            "ffmpeg not found on PATH. Install it (https://ffmpeg.org/download.html) "
            "and make sure ffmpeg's folder is added to your system PATH, then restart this script."
        )


def prepare_for_anki(source_path, tmp_dir):
    """Produces a WebM (VP9 video + Opus audio) copy of the recording for
    Anki, in the given temp directory, without ever touching the original
    recording.

    We moved to WebM/VP9 after ruling out every other explanation for clips
    that played perfectly in VLC (and passed every ffprobe sanity check --
    correct H.264 High profile, yuv420p, standard AAC audio, faststart
    metadata placement) but still refused to play in Anki specifically. The
    remaining explanation: some Anki installations run a QtWebEngine build
    without licensed H.264/AAC decoder support at all -- a licensing-driven
    omission that has nothing to do with the file itself, and is separate
    from Anki's own native playback paths for `[sound:]` audio and images,
    which is why those keep working fine on the same card.

    VP9 + Opus are royalty-free and guaranteed to be bundled in every
    Chromium/QtWebEngine build without exception -- it's also exactly what
    the companion browser extension already uses for its own captures. We
    always re-encode (rather than trying a fast copy-through path first)
    since these are short clips and reliability matters more than shaving a
    couple of seconds off."""
    require_ffmpeg()
    webm_path = os.path.join(tmp_dir, pathlib.Path(source_path).stem + ".webm")

    print("  Encoding to WebM (VP9/Opus) for Anki compatibility...")
    encode_cmd = [
        "ffmpeg", "-y", "-i", source_path,
        "-c:v", "libvpx-vp9", "-b:v", "0", "-crf", "32", "-deadline", "good", "-cpu-used", "4",
        "-c:a", "libopus", "-b:a", "128k",
        webm_path,
    ]
    result = subprocess.run(encode_cmd, capture_output=True, text=True)
    if result.returncode != 0:
        raise RuntimeError(f"ffmpeg conversion failed:\n{result.stderr[-1000:]}")

    return webm_path


def generate_play_icon(size):
    """Draws a translucent dark circle with a white play triangle, as an
    RGBA image, for overlaying onto thumbnail frames so they read as
    playable video previews at a glance instead of a plain still frame."""
    from PIL import Image, ImageDraw

    icon = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(icon)
    draw.ellipse([0, 0, size - 1, size - 1], fill=(0, 0, 0, 140))
    inset = size * 0.32
    top = size * 0.28
    bottom = size * 0.72
    # Triangle nudged slightly right of dead-center so it looks visually
    # centered (a play triangle's own "weight" sits left of its bounding box).
    draw.polygon(
        [(inset, top), (inset, bottom), (size - inset * 0.8, size / 2)],
        fill=(255, 255, 255, 235),
    )
    return icon


def overlay_play_icon(thumb_path):
    """Composites a play-button icon onto the center of an existing
    thumbnail JPEG, in place. Sized relative to the thumbnail's own
    dimensions so it looks right at any capture resolution. Non-fatal if
    Pillow isn't installed or anything goes wrong -- a plain thumbnail
    without the icon is still a fine fallback."""
    try:
        from PIL import Image
    except ImportError:
        print("  Pillow not installed -- skipping play icon overlay (pip install Pillow to enable).")
        return
    try:
        with Image.open(thumb_path) as frame:
            frame = frame.convert("RGBA")
            icon_size = max(48, int(min(frame.width, frame.height) * 0.32))
            icon = generate_play_icon(icon_size)
            pos = ((frame.width - icon.width) // 2, (frame.height - icon.height) // 2)
            frame.alpha_composite(icon, pos)
            frame.convert("RGB").save(thumb_path, "JPEG", quality=90)
    except Exception as e:
        print(f"  Could not overlay play icon on thumbnail (continuing with a plain thumbnail): {e}")


def extract_thumbnail(source_path, tmp_dir):
    """Grab the 10th frame of the clip as a JPEG poster image, writing into
    the given temp directory. Falls back to the first available frame if the
    clip has fewer than 10 frames. Returns None (rather than raising) if
    ffmpeg isn't available or extraction fails either way -- a missing poster
    shouldn't block the rest of the capture from reaching Anki. When
    successful, also overlays a play-button icon onto the frame."""
    if shutil.which("ffmpeg") is None:
        print("  ffmpeg not found on PATH -- skipping thumbnail (video will still be sent).")
        return None

    thumb_path = os.path.join(tmp_dir, "thumb.jpg")

    primary_cmd = [
        "ffmpeg", "-y", "-i", source_path,
        "-vf", "select=eq(n\\,9)", "-vframes", "1", "-q:v", "3",
        thumb_path,
    ]
    result = subprocess.run(primary_cmd, capture_output=True, text=True)

    if result.returncode != 0 or not os.path.exists(thumb_path) or os.path.getsize(thumb_path) == 0:
        fallback_cmd = ["ffmpeg", "-y", "-i", source_path, "-vframes", "1", "-q:v", "3", thumb_path]
        result = subprocess.run(fallback_cmd, capture_output=True, text=True)
        if result.returncode != 0 or not os.path.exists(thumb_path) or os.path.getsize(thumb_path) == 0:
            print(f"  Could not extract a thumbnail, continuing without a poster: {result.stderr[-300:]}")
            return None

    overlay_play_icon(thumb_path)
    return thumb_path


def send_clip_to_anki(cfg, file_path, thumb_path=None):
    url = cfg["anki_connect_url"]
    field_name = cfg["anki_field"]
    poster_field_name = (cfg.get("anki_poster_field") or "").strip()

    ts = int(time.time() * 1000)
    filename = f"obs-to-anki-{ts}{pathlib.Path(file_path).suffix}"

    print(f"  Storing media file in Anki: {filename}")
    # storeMediaFile accepts a local `path` directly (no base64 needed) since
    # this script runs on the same machine as Anki.
    anki_connect(url, "storeMediaFile", filename=filename, path=str(pathlib.Path(file_path).resolve()))

    note = get_most_recent_note(url, cfg["lookback_days"])
    if field_name not in note["fields"]:
        raise RuntimeError(
            f'Note type "{note["modelName"]}" has no field called "{field_name}". '
            f'Edit anki_field in config.json. Available fields: {list(note["fields"].keys())}'
        )

    # We write the BARE filename into the field, not an HTML tag. Card
    # templates that reference this field (e.g. a Back Template with
    # `<video src="{{text:Video}}">`) build the actual <video> element
    # themselves from that plain text -- writing our own <video>/<img> markup
    # here would get HTML-stripped by {{text:...}} and produce a broken
    # (empty) src. We always replace rather than append: a field consumed as
    # a single src= value can only sensibly hold one filename at a time.
    fields_to_update = {field_name: filename}

    if thumb_path and os.path.exists(thumb_path) and poster_field_name:
        if poster_field_name in note["fields"]:
            poster_filename = f"obs-to-anki-{ts}.jpg"
            print(f"  Storing thumbnail in Anki: {poster_filename}")
            anki_connect(url, "storeMediaFile", filename=poster_filename, path=str(pathlib.Path(thumb_path).resolve()))
            fields_to_update[poster_field_name] = poster_filename
        else:
            print(
                f'  Note type "{note["modelName"]}" has no field called "{poster_field_name}" '
                f"-- skipping poster (video will still be attached, just without a thumbnail)."
            )

    anki_connect(
        url,
        "updateNoteFields",
        note={"id": note["noteId"], "fields": fields_to_update},
    )

    preview_field = next(iter(note["fields"].values()))["value"]
    preview = (preview_field or "")[:60] or str(note["noteId"])
    print(f'  Added to card: "{preview}"')


class Recorder:
    def __init__(self, cfg):
        self.cfg = cfg
        self.client = obs.ReqClient(
            host=cfg["obs_host"], port=cfg["obs_port"], password=cfg["obs_password"], timeout=5
        )
        self.is_recording = False
        self.safety_timer = None
        self.lock = threading.Lock()
        version = self.client.get_version()
        print(f"Connected to OBS {version.obs_version} (WebSocket API v{version.obs_web_socket_version})")

    def start(self):
        with self.lock:
            if self.is_recording:
                return
            try:
                self.client.start_record()
            except Exception as e:
                print(f"  Failed to start OBS recording: {e}")
                return
            self.is_recording = True
            print("Recording started...")
            self.safety_timer = threading.Timer(self.cfg["max_record_seconds"], self._safety_stop)
            self.safety_timer.daemon = True
            self.safety_timer.start()

    def _safety_stop(self):
        print(f"  Hit max recording length ({self.cfg['max_record_seconds']}s), stopping automatically.")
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
                print(f"  Failed to stop OBS recording: {e}")
                return

            output_path = getattr(resp, "output_path", None)
            print(f"Recording stopped. Output: {output_path}")
            if not output_path:
                print(f"  Unexpected StopRecord response shape, could not find output path: {vars(resp)}")
                return
            if not os.path.exists(output_path):
                print("  Could not find the recorded file on disk -- check OBS's recording path/permissions.")
                return

            tmp_dir = tempfile.mkdtemp(prefix="obs_to_anki_")
            try:
                print("  Preparing a copy for Anki (your original recording is left untouched)...")
                send_path = prepare_for_anki(output_path, tmp_dir)

                # Extract the thumbnail from the original recording (any
                # container ffmpeg can read works fine for a single frame
                # grab), not the possibly-converted copy -- no need to wait
                # on the conversion step just to get a poster image.
                thumb_path = extract_thumbnail(output_path, tmp_dir)

                send_clip_to_anki(self.cfg, send_path, thumb_path)
            except Exception as e:
                print(f"  Failed to prepare/send clip to Anki: {e}")
                print(f"  (temp files, if any, left at {tmp_dir} in case you want to inspect them)")
                return
            shutil.rmtree(tmp_dir, ignore_errors=True)


def main():
    cfg = load_config()
    hk = cfg["hotkey"]
    combo_label = "+".join(
        filter(
            None,
            [
                "Ctrl" if hk["ctrl"] else "",
                "Alt" if hk["alt"] else "",
                "Shift" if hk["shift"] else "",
                hk["key"].upper(),
            ],
        )
    )

    print(f"Video to Anki (OBS mode) v{__version__}")
    print(f"Hotkey: hold {combo_label} to record, release to stop and send to Anki.")
    print("Press Ctrl+C in this window to quit.\n")

    try:
        recorder = Recorder(cfg)
    except Exception as e:
        print(f"Could not connect to OBS at {cfg['obs_host']}:{cfg['obs_port']} -- {e}")
        print("Make sure OBS is running and Tools > WebSocket Server Settings has the server enabled,")
        print("and that obs_password in config.json matches.")
        sys.exit(1)

    def modifiers_held():
        return (
            keyboard.is_pressed("ctrl") == hk["ctrl"]
            and keyboard.is_pressed("alt") == hk["alt"]
            and keyboard.is_pressed("shift") == hk["shift"]
        )

    def on_key_press(_event):
        if not modifiers_held():
            return
        recorder.start()

    def on_key_release(_event):
        recorder.stop()

    keyboard.on_press_key(hk["key"], on_key_press, suppress=False)
    keyboard.on_release_key(hk["key"], on_key_release, suppress=False)

    try:
        keyboard.wait()  # blocks forever until Ctrl+C
    except KeyboardInterrupt:
        print("\nExiting.")


if __name__ == "__main__":
    main()
