"""
media.py

ffmpeg-based media prep: converting a raw capture (see ffmpeg_capture.py)
into an Anki-compatible WebM (VP9/Opus) copy, extracting/decorating a
poster thumbnail, pulling out an audio-only mp3, and normalizing a
screenshot into the same poster format.
"""

import base64
import io
import logging
import os
import pathlib
import shutil
import subprocess
import sys
import time

from errors import UserError
from paths import get_bundled_dir, get_vendor_ffmpeg_dir

logger = logging.getLogger("wink")


def _looks_like_disk_full(stderr):
    """Best-effort sniff of ffmpeg's stderr for a disk-full condition --
    there's no distinct exit code for this, ffmpeg just reports it as
    plain text, so this is inherently a heuristic rather than a fully
    reliable signal. Matches both Windows' and Linux's wording (Wink's
    dev sandbox runs on Linux even though the shipped app is
    Windows-only, so both get exercised). A disk-full that doesn't match
    either phrase just falls through to the generic "pipe" error path --
    less specific, but not wrong."""
    lowered = (stderr or "").lower()
    return "no space left on device" in lowered or "there is not enough space" in lowered


def run_ffmpeg(cmd):
    """subprocess.run() wrapper for ffmpeg invocations. On Windows,
    ffmpeg.exe is a console-subsystem executable, so a plain
    subprocess.run() call pops up a visible (briefly flashing) console
    window every time -- even though we only want its captured
    stdout/stderr, never an interactive window. CREATE_NO_WINDOW tells
    Windows not to allocate a console for the child process at all. No-op
    kwarg on other platforms, where this was never an issue.

    Public (no longer a leading-underscore module-private helper) since
    ffmpeg_capture.py's ddagrab+PyAudioWPatch capture path also needs
    this exact same console-suppression behavior for its own one-shot
    mux step -- see ffmpeg_capture._mux_with_trim()."""
    kwargs = {}
    if sys.platform == "win32":
        kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
    return subprocess.run(cmd, capture_output=True, text=True, **kwargs)


def get_ffmpeg_exe():
    """Path to invoke for ffmpeg. Priority order:

    1. A frozen PyInstaller build's bundled copy (see build.py /
       paths.get_bundled_dir()) -- the packaged .exe never touches PATH.
    2. wink/vendor/ffmpeg/ffmpeg.exe -- a specific, pinned ffmpeg
       version fetched by fetch_ffmpeg.py (run it once; see its
       docstring). Added after a system-PATH ffmpeg turned out to be a
       real, silent failure mode: testing ffmpeg_capture.py's ddagrab
       capture against a stale ffmpeg 4.2.3 on PATH failed with an
       opaque "No such file or directory" several stages downstream,
       and the actual cause (ddagrab was only added in ffmpeg 6.0) only
       showed up once the raw ffmpeg stderr was captured and read by
       hand. Vendoring a known-good pinned version means dev mode
       doesn't depend on whatever happens to be globally installed.
    3. Whatever's on PATH -- the original fallback, unchanged, so
       nothing breaks for anyone who hasn't run fetch_ffmpeg.py yet."""
    bundled = get_bundled_dir()
    if bundled is not None:
        candidate = bundled / "ffmpeg" / "ffmpeg.exe"
        if candidate.exists():
            return str(candidate)

    vendored = get_vendor_ffmpeg_dir() / "ffmpeg.exe"
    if vendored.exists():
        return str(vendored)

    return "ffmpeg"


def require_ffmpeg():
    exe = get_ffmpeg_exe()
    if exe == "ffmpeg" and shutil.which("ffmpeg") is None:
        raise UserError(
            "ffmpeg not found on PATH. Install it (https://ffmpeg.org/download.html) "
            "and make sure ffmpeg's folder is added to your system PATH, then restart Wink."
        )


def wait_for_file_ready(path, timeout=5.0, poll_interval=0.2, stable_checks=2):
    """Waits for a file's size to stop changing across a couple of checks
    (and be non-zero) before handing it to ffmpeg, up to a timeout -- if
    it never stabilizes this just proceeds anyway and lets ffmpeg's own
    error surface normally.

    Built for the old OBS-based Recorder, whose StopRecord response could
    return slightly before the recording file was fully flushed/finalized
    on disk -- ffmpeg would then see a truncated or still-being-written
    file and fail with something like "EBML header parsing failed" /
    "Invalid data found when processing input", even though the exact
    same file was completely valid moments later (see
    archive/obs-integration/). Not currently called anywhere:
    ffmpeg_capture.py's own capture mechanisms don't have an equivalent
    async-response race -- _stop_ddagrab() blocks until the ffmpeg
    process has actually exited, and _WasapiLoopbackCapture.stop() closes
    the WAV file synchronously before returning -- but kept here in case
    a future capture mechanism reintroduces a similar race."""
    last_size = -1
    stable_count = 0
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            size = os.path.getsize(path)
        except OSError:
            size = -1
        if size > 0 and size == last_size:
            stable_count += 1
            if stable_count >= stable_checks:
                return True
        else:
            stable_count = 0
        last_size = size
        time.sleep(poll_interval)
    logger.warning("File size for %s did not stabilize within %.1fs -- proceeding anyway.", path, timeout)
    return False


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
    Chromium/QtWebEngine build without exception. We always re-encode
    (rather than trying a fast copy-through path first) since these are
    short clips and reliability matters more than shaving a couple of
    seconds off.

    VP9 is inherently much slower to encode than H.264 -- that's the real
    cost of the compatibility fix above, not something wrong with this
    machine. libvpx-vp9 also doesn't parallelize across CPU cores by
    default the way most encoders do; -row-mt/-tile-columns/-threads
    below turn that on explicitly, which is the single biggest lever for
    wall-clock speed on a multi-core machine. -cpu-used bumped from 4 to
    5 (a faster search preset, small compression-efficiency cost) -- fine
    here since these are short screen-capture clips, not archival
    masters."""
    require_ffmpeg()
    ffmpeg_exe = get_ffmpeg_exe()
    webm_path = os.path.join(tmp_dir, pathlib.Path(source_path).stem + ".webm")
    threads = str(min(os.cpu_count() or 4, 8))

    encode_cmd = [
        ffmpeg_exe, "-y", "-i", source_path,
        "-c:v", "libvpx-vp9", "-b:v", "0", "-crf", "32", "-deadline", "good", "-cpu-used", "5",
        "-row-mt", "1", "-tile-columns", "2", "-threads", threads,
        "-c:a", "libopus", "-b:a", "128k",
        webm_path,
    ]

    logger.info("Encoding to WebM (VP9/Opus) for Anki compatibility...")
    result = run_ffmpeg(encode_cmd)

    if result.returncode != 0:
        # Belt-and-suspenders against the same file-not-flushed-yet race
        # wait_for_file_ready() targets: if the first attempt fails, give
        # OBS/Windows a moment longer and try exactly once more before
        # giving up for real.
        logger.warning("First encode attempt failed -- retrying once after a short delay: %s", result.stderr[-300:])
        time.sleep(1.0)
        result = run_ffmpeg(encode_cmd)

    if result.returncode != 0:
        if _looks_like_disk_full(result.stderr):
            raise UserError(
                "ffmpeg ran out of disk space while encoding this capture for Anki. Free up space on the drive "
                f"Wink's temp folder lives on and try again.\n{result.stderr[-500:]}"
            )
        raise RuntimeError(f"ffmpeg conversion failed:\n{result.stderr[-1000:]}")

    return webm_path


def extract_audio(source_path, tmp_dir):
    """Extracts just the audio track from the original capture as an mp3,
    in the given temp directory. Used by both the audio-only hotkey
    (which never even captures video, see ffmpeg_capture.Recorder --
    source_path is the raw WAV directly) and by the video/everything
    hotkeys (which also always attach audio alongside the video, when an
    audio field is configured -- source_path there is the muxed AV file).
    Runs off the source directly, same as extract_thumbnail() -- no
    reason to wait on or depend on the WebM conversion just for the audio
    track.

    mp3 rather than Opus/AAC here specifically because Anki's native
    `[sound:...]` tag handling plays mp3 everywhere without exception --
    this sidesteps the exact kind of codec-support gap that motivated the
    video pipeline's move to WebM/VP9/Opus in the first place."""
    require_ffmpeg()
    ffmpeg_exe = get_ffmpeg_exe()
    mp3_path = os.path.join(tmp_dir, pathlib.Path(source_path).stem + ".mp3")

    encode_cmd = [ffmpeg_exe, "-y", "-i", source_path, "-vn", "-c:a", "libmp3lame", "-q:a", "2", mp3_path]

    logger.info("Extracting audio (mp3) for Anki...")
    result = run_ffmpeg(encode_cmd)

    if result.returncode != 0:
        logger.warning("First audio extraction attempt failed -- retrying once after a short delay: %s", result.stderr[-300:])
        time.sleep(1.0)
        result = run_ffmpeg(encode_cmd)

    if result.returncode != 0:
        if _looks_like_disk_full(result.stderr):
            raise UserError(
                "ffmpeg ran out of disk space while extracting audio for Anki. Free up space on the drive "
                f"Wink's temp folder lives on and try again.\n{result.stderr[-500:]}"
            )
        raise RuntimeError(f"ffmpeg audio extraction failed:\n{result.stderr[-1000:]}")

    return mp3_path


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


def overlay_play_icon(image_path):
    """Composites a play-button icon onto the center of an existing JPEG,
    in place. Sized relative to the image's own dimensions so it looks
    right at any capture resolution. Non-fatal if Pillow isn't installed
    or anything goes wrong -- a plain image without the icon is still a
    fine fallback.

    Called on a dedicated COPY of a frame/screenshot (see
    make_poster_copy()), never on the original -- anki_poster_field is
    meant to visually read as "click here to play the video," so it gets
    this overlay, but anki_picture_field is meant to be a plain still
    image and must not be mutated by this."""
    try:
        from PIL import Image
    except ImportError:
        logger.warning("Pillow not installed -- skipping play icon overlay (pip install Pillow to enable).")
        return
    try:
        with Image.open(image_path) as frame:
            frame = frame.convert("RGBA")
            icon_size = max(48, int(min(frame.width, frame.height) * 0.32))
            icon = generate_play_icon(icon_size)
            pos = ((frame.width - icon.width) // 2, (frame.height - icon.height) // 2)
            frame.alpha_composite(icon, pos)
            frame.convert("RGB").save(image_path, "JPEG", quality=90)
    except Exception as e:
        logger.warning("Could not overlay play icon (continuing with a plain image): %s", e)


def make_poster_copy(image_path, tmp_dir):
    """Duplicates image_path into tmp_dir and overlays the play-button icon
    onto ONLY the copy, leaving the original untouched. VideoPoster and
    Picture are both meant to show the exact same source frame/screenshot,
    but VideoPoster should carry the "play" overlay (it represents the
    video) while Picture should be the plain image -- this is how the two
    end up as genuinely different files instead of accidentally sharing
    one (which is what caused Picture to show the play icon too)."""
    poster_path = os.path.join(tmp_dir, "poster-" + os.path.basename(image_path))
    shutil.copyfile(image_path, poster_path)
    overlay_play_icon(poster_path)
    return poster_path


def extract_thumbnail(source_path, tmp_dir, frame_index=9):
    """Grab a specific frame of the clip (0-indexed -- frame_index=9 is
    the 10th frame, the long-standing default for the Video/Audio
    hotkeys' auto poster) as a plain JPEG poster image (no play-icon
    overlay), writing into the given temp directory. The Everything
    hotkey passes frame_index=16 instead (the 17th frame after the
    button is pressed, since the recording's own frame 0 lines up with
    that press -- ddagrab starts encoding essentially immediately once
    the capture process is spawned). Falls back to the first available frame if
    the clip has fewer frames than requested. Returns None (rather than
    raising) if ffmpeg isn't available or extraction fails either way --
    a missing poster shouldn't block the rest of the capture from
    reaching Anki. Callers that want an overlaid "video poster" variant
    should call make_poster_copy() on the result; this function itself
    always returns the plain frame, since it also backs
    anki_picture_field, which must stay a plain image."""
    ffmpeg_exe = get_ffmpeg_exe()
    if ffmpeg_exe == "ffmpeg" and shutil.which("ffmpeg") is None:
        logger.warning("ffmpeg not found on PATH -- skipping thumbnail (video will still be sent).")
        return None

    thumb_path = os.path.join(tmp_dir, "thumb.jpg")

    primary_cmd = [
        ffmpeg_exe, "-y", "-i", source_path,
        "-vf", f"select=eq(n\\,{frame_index})", "-vframes", "1", "-q:v", "3",
        thumb_path,
    ]
    result = run_ffmpeg(primary_cmd)

    if result.returncode != 0 or not os.path.exists(thumb_path) or os.path.getsize(thumb_path) == 0:
        fallback_cmd = [ffmpeg_exe, "-y", "-i", source_path, "-vframes", "1", "-q:v", "3", thumb_path]
        result = run_ffmpeg(fallback_cmd)
        if result.returncode != 0 or not os.path.exists(thumb_path) or os.path.getsize(thumb_path) == 0:
            logger.warning("Could not extract a thumbnail, continuing without a poster: %s", result.stderr[-300:])
            return None

    return thumb_path


def save_screenshot_data_url(data_url, tmp_dir):
    """Decodes a base64 `data:image/...;base64,...` URL and saves it as a
    plain JPEG (no overlay) in tmp_dir, normalizing whatever source
    format it came from to match every other image Wink produces. Not
    currently called -- ffmpeg_capture.Recorder's screenshot path writes
    JPEG files directly rather than producing a data URL (that shape was
    specific to the old OBS-based Recorder's GetSourceScreenshot call,
    see archive/obs-integration/) -- kept as a small, still-useful
    utility in case a future capture source hands back a data URL again.
    Callers that want an overlaid "video poster" variant should call
    make_poster_copy() on the result -- this function's own output backs
    anki_picture_field directly, and must stay unmodified."""
    from PIL import Image

    _, _, b64data = data_url.partition(",")
    raw = base64.b64decode(b64data)
    path = os.path.join(tmp_dir, "screenshot.jpg")
    with Image.open(io.BytesIO(raw)) as img:
        img.convert("RGB").save(path, "JPEG", quality=92)
    return path
