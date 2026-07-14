# Wink

Push-to-talk video capture into Anki, driven by OBS. Hold a global hotkey
while watching video, release to stop, and the clip is attached to the Anki
card you most recently edited — via AnkiConnect.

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

1. **Wink runs windowed**, with a status window on launch and a system tray
   icon alongside it. The tray icon's color reflects live status (grey =
   not connected to OBS, teal = idle/ready, amber = processing a clip, red
   = recording), so you always have an at-a-glance read even with the
   window minimized. Closing or minimizing the window sends Wink to the
   tray instead of exiting — use the tray menu's **Open Wink** to bring it
   back, or **Quit** to actually exit. Settings and other functionality are
   planned to live in this window over time; for now it's status-only and
   `config.json` is still hand-edited (see INSTALLATION.md).
2. You hold a global hotkey (default **Ctrl+Shift+X**) while watching video
   in OBS's captured window.
3. On press, Wink tells OBS (via its WebSocket API) to start recording.
4. On release, it tells OBS to stop and gets the saved file's path back.
5. Wink prepares an Anki-compatible copy of the recording in a temp folder
   via `ffmpeg` — your original recording is never touched or moved. The
   copy is always encoded as **WebM (VP9 video + Opus audio)**. This isn't
   just a container swap: VP9 and Opus are royalty-free codecs guaranteed
   to ship in every Chromium/QtWebEngine build without exception, which
   sidesteps the possibility of Anki's embedded video player lacking
   licensed decoder support for other codecs (H.264/AAC in particular,
   which some Anki installs can fail to play even though the file itself is
   perfectly valid — see TROUBLESHOOTING.md if you're chasing exactly that
   symptom).
6. Wink also grabs the clip's 10th frame as a JPEG poster image (via
   `ffmpeg`), so the card can show a real thumbnail instead of a blank/black
   box before you press play — and overlays a translucent play-button icon
   on top of it (via Pillow), so the thumbnail reads as a playable video
   preview at a glance rather than just a plain still frame.
7. Both files are stored in Anki's media folder (`storeMediaFile`, passing
   local file paths directly — no base64 round-trip needed, since Wink runs
   on the same machine as Anki) and attached to your most-recently-modified
   note (searches notes edited within a configurable lookback window and
   picks the one with the latest modification time).

**Important: Wink writes bare filenames into your fields, not HTML.** It
sets your `anki_field` (default `Video`) to just the clip's filename, and
your `anki_poster_field` (default `VideoPoster`) to just the thumbnail's
filename — nothing else. Your card's own template is what turns those into
an actual `<video>` element (e.g. `<video src="{{text:Video}}">`). This
matters because Anki's `{{text:...}}` template helper strips any HTML you'd
try to store in a field, so a field can never contain a `<video>` tag itself
— see INSTALLATION.md for the exact template to use.

## Prerequisites

- **OBS Studio** (28.0+ has the WebSocket server built in — no plugin needed).
- **Python 3.9+**, with **Tkinter** available (bundled with the standard
  python.org Windows installer by default — no extra step needed there).
- **ffmpeg** (including `ffprobe`, which ships with it), available on your
  system `PATH` — required, and must have `libvpx-vp9` and `libopus` encoder
  support built in (both are included in essentially every standard ffmpeg
  build/download, including the official Windows builds). Download from
  https://ffmpeg.org/download.html.
- **Anki** running with the **AnkiConnect** add-on (code `2055492159`).
- **Pillow** and **pystray** (installed automatically via `requirements.txt`)
  — thumbnail/play-icon rendering and the system tray icon, respectively.

## Files

- `wink.py` — entry point; wires everything below together.
- `config.py` — loads/creates `config.json`.
- `obs_client.py` — OBS WebSocket connection + start/stop recording.
- `media.py` — ffmpeg conversion (WebM/VP9/Opus) + thumbnail/play-icon.
- `anki_client.py` — AnkiConnect calls (upload clip + poster, update note).
- `window.py` — the main status window (Tkinter).
- `tray.py` — the system tray icon and its menu (pystray).
- `logging_setup.py` — rotating log file (`wink.log`), console mirroring
  when run from an interactive terminal.
- `requirements.txt` — Python dependencies.
- `config.json` — created on first run; your local settings (not tracked/shared).
- `wink.log` — created at runtime; rotating log (not tracked/shared).
- `INSTALLATION.md` / `TROUBLESHOOTING.md` — setup and fixes.

The version shown in the window title and tray tooltip (`Wink vX.YYY`) is
handy to have on hand if you're troubleshooting, since Wink needs to be
restarted after any update for the new code to actually take effect.
