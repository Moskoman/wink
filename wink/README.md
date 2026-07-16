# Wink

Push-to-talk video/audio/screenshot capture into Anki, driven by OBS.
Three independent global hotkeys — hold one to record video, hold another
to record audio-only, press a third to grab an instant screenshot — and
whatever you capture is attached to the Anki card you most recently
edited, via AnkiConnect.

Originally built to capture DRM-protected streams (Crunchyroll, Netflix,
etc.) that a browser extension can't touch: the browser deliberately blanks
frames handed to any in-page capture API, but OBS's screen/window capture
can still see real frames once hardware acceleration is disabled, and a
global OS-level hotkey can't be hijacked by a page's own JavaScript.

A previous browser-extension version of this tool (capture via
`captureStream()`, no OBS required — but DRM sites just come out black) has
been moved to `/archive` and isn't under active development for now; Wink is
the OBS-based capture path going forward.

For setup instructions, see **[INSTALLATION.md](INSTALLATION.md)**. If
something isn't working, see **[TROUBLESHOOTING.md](TROUBLESHOOTING.md)**.

## How it works

### The window and tray

Wink runs windowed, dark-themed, with a custom title bar (no native OS
window frame) and a system tray icon alongside it. The tray icon's color
reflects live status (grey = not connected to OBS, teal = idle/ready, amber
= processing a clip, red = recording), so you always have an at-a-glance
read even with the window minimized. Closing or minimizing the window sends
Wink to the tray instead of exiting — use the tray menu's **Open Wink** to
bring it back, or **Quit** to actually exit.

The window also shows a **Last Card Modified** panel: the card's poster
image, the first field's text ("Word"), and its Deck/Type/ID, refreshing
automatically after every capture (or on demand via the refresh icon).

**Settings** (OBS host/port/password — with a **Detect from OBS** shortcut
that reads the port/password straight out of OBS's own config — all three
hotkeys, Anki fields, lookback window, max recording length) are editable
from the window's **Settings...** button. Saving reconnects to OBS and
re-arms all three hotkeys immediately, no restart needed.

### The three hotkeys

1. **Video** (default **Ctrl+Shift+X**) — hold while watching video in
   OBS's captured window, release to stop. Produces a WebM (VP9/Opus) clip
   and a poster thumbnail, both attached to the most recently modified
   note. If an Audio field is configured, the audio track is *also*
   extracted from the same recording and attached alongside the video —
   one hotkey, one recording, up to three fields populated.
2. **Audio** (default **Ctrl+Shift+A**) — hold/release exactly like Video,
   and uses the exact same underlying OBS recording, but only the
   extracted audio (mp3, via Anki's native `[sound:...]` tag) is attached
   — no video or poster. Since OBS only has one recording output, Video
   and Audio can't run at the same time; whichever hotkey started a
   recording is the only one whose release can stop it, so an accidental
   tap of the other one mid-recording is safely ignored rather than
   cutting the capture short.
3. **Screenshot** (default **Ctrl+Shift+S**) — press once, instantly. Asks
   OBS for a screenshot of whatever its current program scene is (not a
   monitor index Wink has to guess — this guarantees it matches your OBS
   capture exactly) and sets it as the **new poster** on the most recently
   modified note, replacing whatever was there (the auto-picked video
   frame, or an earlier screenshot). Doesn't touch the recording state at
   all, so it works even while a Video/Audio capture is being processed.

Why WebM/VP9/Opus for video specifically: VP9 and Opus are royalty-free
codecs guaranteed to ship in every Chromium/QtWebEngine build without
exception, which sidesteps the possibility of Anki's embedded video player
lacking licensed decoder support for other codecs (H.264/AAC in particular,
which some Anki installs can fail to play even though the file itself is
perfectly valid — see TROUBLESHOOTING.md if you're chasing exactly that
symptom).

**Important: Wink writes bare filenames into your Video/Poster fields, not
HTML.** It sets `anki_field` (default `Video`) to just the clip's filename,
and `anki_poster_field` (default `VideoPoster`) to just the poster's
filename — nothing else. Your card's own template is what turns those into
an actual `<video>` element (e.g. `<video src="{{text:Video}}">`), because
Anki's `{{text:...}}` template helper strips any HTML you'd try to store in
a field directly. The Audio field is different: it holds a literal
`[sound:filename.mp3]` tag, which Anki renders natively with no template
changes needed. See INSTALLATION.md for the exact video/poster template.

## Running it: source vs. a standalone .exe

You can run Wink either way:

- **From source** (`python wink.py`) — needs Python + the dependencies in
  `requirements.txt`, and `ffmpeg` on your system `PATH`.
- **As a standalone `Wink.exe`** (`python build.py`, see INSTALLATION.md) —
  a single file with ffmpeg bundled inside it, nothing else to install.
  Optionally rebuilt automatically after every local commit — see
  `../install_hooks.py`.

## Prerequisites

- **OBS Studio** (28.0+ has the WebSocket server built in — no plugin needed).
- **Python 3.9+**, with **Tkinter** available (bundled with the standard
  python.org Windows installer by default — no extra step needed there).
- **ffmpeg** (including `ffprobe`, which ships with it), needed when
  running from source. Two ways to get it:
  - **Recommended:** `python fetch_ffmpeg.py` (needs `py7zr`, in
    `requirements-dev.txt`) — downloads a specific, pinned ffmpeg
    version into `wink/vendor/ffmpeg/`, which `media.get_ffmpeg_exe()`
    then prefers over anything on PATH. Run this once per checkout.
    Also required for the experimental ffmpeg-test hotkey
    (`ffmpeg_capture.py`), which needs ffmpeg 6.0+ for the `ddagrab`
    filter — a plain system-PATH ffmpeg install is very often older
    than that and will silently fail that one hotkey with no useful
    error (see `fetch_ffmpeg.py`'s docstring for the real incident that
    motivated this).
  - Or: any ffmpeg on your system `PATH` with `libvpx-vp9`, `libopus`,
    and `libmp3lame` encoder support (all included in essentially every
    standard build). Fine for the OBS-based hotkeys; not new enough for
    the ffmpeg-test hotkey unless it's 6.0+.

  Not needed separately if you're running the packaged `Wink.exe` —
  ffmpeg is bundled inside it (`build.py` uses the vendored copy above
  if present, else falls back to PATH the same way).
- **Anki** running with the **AnkiConnect** add-on (code `2055492159`).
- **Pillow** and **pystray** (installed automatically via `requirements.txt`)
  — thumbnail/play-icon rendering and the system tray icon, respectively.

## Files

- `wink.py` — entry point; wires everything below together, including all
  three hotkeys.
- `paths.py` — where config.json/wink.log live (dev vs. packaged .exe).
- `config.py` — loads/saves `config.json`.
- `obs_client.py` — OBS WebSocket connection, dual-mode recording
  (video/audio), and instant screenshots.
- `media.py` — ffmpeg conversion (WebM/VP9/Opus), audio extraction (mp3),
  thumbnail/play-icon, screenshot normalization.
- `anki_client.py` — AnkiConnect calls (upload capture(s), update note,
  fetch last-card summary incl. poster image).
- `window.py` — the main window (Tkinter): custom title bar, status, last
  card + thumbnail, settings dialog.
- `tray.py` — the system tray icon and its menu (pystray).
- `logging_setup.py` — rotating log file (`wink.log`), console mirroring
  when run from an interactive terminal.
- `build.py` �