# Wink

Push-to-capture video/audio/screenshot into Anki. Four independent global
hotkeys — hold one to record video, hold another to record audio-only, hold
a third to record "everything," press a fourth to grab an instant
screenshot — and whatever you capture is attached to the Anki card you most
recently edited, via AnkiConnect.

Originally built to capture DRM-protected streams (Crunchyroll, Netflix,
etc.) that a browser extension can't touch: the browser deliberately blanks
frames handed to any in-page capture API, but a GPU-based Desktop Duplication
capture can still see real frames once hardware acceleration is disabled,
and a global OS-level hotkey can't be hijacked by a page's own JavaScript.

Wink captures video via **ddagrab** (an ffmpeg lavfi source wrapping
Windows' DXGI Desktop Duplication API — the same underlying mechanism OBS's
own Display Capture used) and audio via **PyAudioWPatch** (WASAPI loopback,
built on a PortAudio fork — no virtual-cable driver or Stereo Mix-enabled
hardware needed). Earlier versions of Wink drove OBS Studio as an external
recording engine over its WebSocket API; that dependency has been removed
entirely as of this version — see `archive/obs-integration/` for the retired
implementation and why it was replaced. There's nothing to install, connect
to, or configure beyond Wink itself and Anki/AnkiConnect.

A previous browser-extension version of this tool (capture via
`captureStream()`, no external recorder required — but DRM sites just come
out black) has been moved to `/archive` and isn't under active development.

For setup instructions, see **[INSTALLATION.md](INSTALLATION.md)**. If
something isn't working, see **[TROUBLESHOOTING.md](TROUBLESHOOTING.md)**.

## How it works

### The window and tray

Wink runs windowed, dark-themed, with a custom title bar (no native OS
window frame) and a system tray icon alongside it. The tray icon's color
reflects live status (teal = idle/ready, amber = processing a clip, red =
recording), so you always have an at-a-glance read even with the window
minimized. Closing or minimizing the window sends Wink to the tray instead
of exiting — use the tray menu's **Open Wink** to bring it back, or **Quit**
to actually exit.

The window also shows a **Last Card Modified** panel: the card's poster
image, the first field's text ("Word"), and its Deck/Type/ID, refreshing
automatically after every capture (or on demand via the refresh icon).

**Settings** (all four hotkeys, Anki fields, lookback window, max recording
length, window behavior) are editable from the window's **Settings...**
button. Saving re-arms all four hotkeys immediately, no restart needed.

### The four hotkeys

1. **Video** (default **Ctrl+Shift+X**) — hold, release to stop. Captures
   the screen via ddagrab and produces a WebM (VP9/Opus) clip plus a poster
   thumbnail (the 10th frame after the button is pressed), both attached to
   the most recently modified note. If an Audio field is configured, the
   WASAPI loopback audio recorded alongside the video is also extracted and
   attached — one hotkey, one recording, up to four fields populated.
2. **Audio** (default **Ctrl+Shift+A**) — hold/release exactly like Video,
   but skips ddagrab entirely: no screen capture happens at all, not even
   discarded afterward. Only the extracted audio (mp3, via Anki's native
   `[sound:...]` tag) is attached — no video or poster.
3. **Everything** (default **Ctrl+Shift+E**) — hold/release, same pipeline
   as Video (video + poster/picture + optional audio), except the
   poster/picture comes from the 17th frame after the button is pressed
   instead of Video's 10th-frame default. One hotkey for "just capture all
   of it."
4. **Screenshot** (default **Ctrl+Shift+S**) — press once, instantly.
   Grabs a frame and sets it as the **new poster/picture** on the most
   recently modified note, replacing whatever was there. Works even while a
   Video/Everything recording is in progress: rather than starting a second,
   concurrent Desktop Duplication session (not guaranteed to be supported on
   every GPU/driver), it reuses a rolling ~1fps frame that recording's own
   ffmpeg process is already writing out as a side channel. During an
   Audio-only recording, or while idle, it falls back to a fresh single-frame
   capture instead.

Video, Audio, and Everything share one recording slot and can't run at the
same time — whichever hotkey started a recording is the only one whose
release can stop it, so an accidental tap of another one mid-recording is
safely ignored rather than cutting the capture short. Screenshot doesn't
touch that shared state at all, so it works regardless of what else is
happening.

### If a capture can't reach Anki

Every capture's Anki attachment step is retried automatically a few times
(with backoff) if the failure looks transient — Anki's collection being
momentarily locked mid-sync, for example. If it still fails after those
retries, the capture isn't dropped: it lands in a persistent queue, and a
small amber warning badge appears at the bottom-right of your screen —
visible even while Wink's window is minimized to the tray, since that's
where it spends most of its time. Click the badge to open a dialog listing
everything pending, with a **Retry** (re-runs the exact same processing a
live capture would have used, starting from the raw file Wink saved) and
**Discard** button per entry. Entries stay queued until you resolve them —
there's no automatic expiry, so a failed capture never silently disappears.

Why WebM/VP9/Opus for video specifically: VP9 and Opus are royalty-free
codecs guaranteed to ship in every Chromium/QtWebEngine build without
exception, which sidesteps the possibility of Anki's embedded video player
lacking licensed decoder support for other codecs (H.264/AAC in particular,
which some Anki installs can fail to play even though the file itself is
perfectly valid — see TROUBLESHOOTING.md if you're chasing exactly that
symptom).

**Important: Wink writes bare filenames into your Video/VideoPoster fields,
not HTML.** It sets `anki_field` (default `Video`) to just the clip's
filename, and `anki_poster_field` (default `VideoPoster`) to just the
poster's filename — nothing else. Your card's own template is what turns
those into an actual `<video>` element (e.g. `<video src="{{text:Video}}">`),
because Anki's `{{text:...}}` template helper strips any HTML you'd try to
store in a field directly. `anki_picture_field` (default `Picture`) is
different again — it holds real `<img src="...">` HTML directly, matching
how Anki's own note editor writes an image field, so `{{Picture}}` alone
renders it with no template change needed. The Audio field is also
different: it holds a literal `[sound:filename.mp3]` tag, which Anki
renders natively with no template changes needed either. See
INSTALLATION.md for the exact video/poster template.

## Running it: source vs. a standalone .exe

You can run Wink either way:

- **From source** (`python wink.py`) — needs Python + the dependencies in
  `requirements.txt`. ffmpeg ships vendored in the repo (see Prerequisites
  below), so nothing extra to install there.
- **As a standalone `Wink.exe`** (`python build.py`, see INSTALLATION.md) —
  a single file with ffmpeg bundled inside it, nothing else to install.
  Optionally rebuilt automatically after every local commit — see
  `../install_hooks.py`.

## Prerequisites

- **Windows 8+** — ddagrab (DXGI Desktop Duplication) and WASAPI loopback
  are both Windows-only. Wink's dev/test sandbox runs on Linux, but that's
  only for exercising the parts of the codebase that don't touch actual
  capture hardware (see `tests/`'s docstrings) — the shipped app targets
  Windows exclusively.
- **Python 3.9+**, with **Tkinter** available (bundled with the standard
  python.org Windows installer by default — no extra step needed there).
- **ffmpeg 6.0+** — already included: `wink/vendor/ffmpeg/ffmpeg.exe` and
  `ffprobe.exe` ship directly in the repo, and `media.get_ffmpeg_exe()`
  prefers them over anything on system `PATH`. Nothing to install or
  download for this — clone and go. This is deliberately committed rather
  than fetched on demand (see `fetch_ffmpeg.py`'s docstring for why: a
  downloaded pin can silently 404 or come from an unvetted automated build,
  both of which happened while chasing this down). The 6.0+ requirement is
  specifically for the `ddagrab` filter Video/Everything/Screenshot depend
  on — a plain system-PATH ffmpeg install is very often older than that,
  which is exactly why the vendored copy is preferred.

  To intentionally swap in a different ffmpeg version later, see
  `fetch_ffmpeg.py` (optional helper, not run automatically) or just
  replace the two files in `wink/vendor/ffmpeg/` by hand and commit.
- **Anki** running with the **AnkiConnect** add-on (code `2055492159`).
- **Pillow**, **pystray**, **keyboard**, and **PyAudioWPatch** (installed
  automatically via `requirements.txt`) — thumbnail/play-icon rendering,
  the system tray icon, global hotkeys, and WASAPI loopback audio capture,
  respectively.

## Files

- `wink.py` — entry point; wires everything below together, including all
  four hotkeys.
- `paths.py` — where config.json/wink.log live (dev vs. packaged .exe).
- `config.py` — loads/saves `config.json`.
- `ffmpeg_capture.py` — Wink's capture engine: ddagrab (video) +
  PyAudioWPatch (audio) driving all four hotkeys via a single `Recorder`
  class. Replaces the old OBS WebSocket integration entirely.
- `capture_common.py` — shared correlation-ID / retry-with-backoff / toast
  formatting helpers used by both the capture engine and `anki_client.py`.
- `media.py` — ffmpeg conversion (WebM/VP9/Opus), audio extraction (mp3),
  thumbnail/play-icon, screenshot normalization.
- `anki_client.py` — AnkiConnect calls (upload capture(s), update note,
  fetch last-card summary incl. poster image).
- `window.py` — the main window (Tkinter): custom title bar, status, last
  card + thumbnail, settings dialog.
- `tray.py` — the system tray icon and its menu (pystray).
- `capture_overlay.py` — the small always-on-top overlay showing live
  per-type (video/audio/screenshot) capture status.
- `pending_attachments.py` — persistent queue for captures whose automatic
  Anki attachment exhausted its retries; keeps the raw file(s) so a manual
  retry can re-run the same pipeline a live capture would have used.
- `pending_overlay.py` — the always-on-top warning badge (bottom-right of
  the screen) shown while anything is queued in `pending_attachments.py`.
- `pending_dialog.py` — the dialog (opened by clicking the badge) listing
  pending captures with Retry/Discard buttons and live retry progress.
- `single_instance.py` — prevents two Wink processes from running (and
  fighting over the same hotkeys/devices/config.json) at once.
- `logging_setup.py` — rotating log file (`wink.log`), console mirroring
  when run from an interactive terminal.
- `build.py` — builds a standalone `Wink.exe` via PyInstaller (see
  INSTALLATION.md).
- `requirements.txt` / `requirements-dev.txt` — Python dependencies (the
  latter adds PyInstaller, only needed for building the .exe).
- `vendor/ffmpeg/` — a pinned, known-good ffmpeg build committed directly
  into the repo (see Prerequisites above).
- `config.json` — created on first run; your local settings, editable via
  the app's Settings screen (not tracked/shared).
- `wink.log` — created at runtime; rotating log (not tracked/shared).
- `INSTALLATION.md` / `TROUBLESHOOTING.md` — setup and fixes.

The version shown in the window title and tray tooltip (`Wink vX.YYY`) is
handy to have on hand if you're troubleshooting, since Wink needs to be
restarted after any update for the new code to actually take effect.
