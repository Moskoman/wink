# Video to Anki (OBS mode)

A companion script for when the browser extension can't capture a video —
mainly DRM-protected streams (Crunchyroll, Netflix, etc.) where the browser
deliberately blanks frames handed to any in-page capture API. This tool works
outside the browser entirely: OBS captures your screen/window (which can see
real frames once hardware acceleration is disabled), and a global hotkey —
which can't be hijacked by a page's own JavaScript — starts/stops the
recording and sends the result to Anki.

This doesn't replace the browser extension. For non-DRM sites (YouTube, etc.)
the extension is simpler and doesn't require OBS running. Use this specifically
for sites where the extension gives you a black/silent clip or won't inject.

For setup instructions, see **[INSTALLATION.md](INSTALLATION.md)**. If
something isn't working, see **[TROUBLESHOOTING.md](TROUBLESHOOTING.md)**.

## How it works

1. You hold a global hotkey (default **Ctrl+Shift+X**, same default as the
   browser extension) while watching video in OBS's captured window.
2. On press, the script tells OBS (via its WebSocket API) to start recording.
3. On release, it tells OBS to stop and gets the saved file's path back.
4. The script prepares an Anki-compatible copy of the recording in a temp
   folder via `ffmpeg` — your original recording is never touched or moved.
   The copy is always encoded as **WebM (VP9 video + Opus audio)**. This
   isn't just a container swap: VP9 and Opus are royalty-free codecs that
   are guaranteed to ship in every Chromium/QtWebEngine build without
   exception, which sidesteps the possibility of Anki's embedded video
   player lacking licensed decoder support for other codecs (H.264/AAC in
   particular, which some Anki installs can fail to play even though the
   file itself is perfectly valid — see TROUBLESHOOTING.md if you're
   chasing exactly that symptom). It's also exactly what the companion
   browser extension already uses for its own captures, so both tools now
   produce the same format.
5. The script also grabs the clip's 10th frame as a JPEG poster image (via
   `ffmpeg`), so the card can show a real thumbnail instead of a blank/black
   box before you press play — and overlays a translucent play-button icon
   on top of it (via Pillow), so the thumbnail reads as a playable video
   preview at a glance rather than just a plain still frame.
6. Both files are stored in Anki's media folder (`storeMediaFile`, passing
   local file paths directly — no base64 round-trip needed, since this
   script runs on the same machine as Anki) and attached to your
   most-recently-modified note (searches notes edited within a configurable
   lookback window and picks the one with the latest modification time).

**Important: this script writes bare filenames into your fields, not HTML.**
It sets your `anki_field` (default `Video`) to just the clip's filename, and
your `anki_poster_field` (default `VideoPoster`) to just the thumbnail's
filename — nothing else. Your card's own template is what turns those into
an actual `<video>` element (e.g. `<video src="{{text:Video}}">`). This
matters because Anki's `{{text:...}}` template helper strips any HTML you'd
try to store in a field, so a field can never contain a `<video>` tag itself
— see INSTALLATION.md for the exact template to use.

## Prerequisites

- **OBS Studio** (28.0+ has the WebSocket server built in — no plugin needed).
- **Python 3.9+**.
- **ffmpeg** (including `ffprobe`, which ships with it), available on your
  system `PATH` — required, and must have `libvpx-vp9` and `libopus` encoder
  support built in (both are included in essentially every standard ffmpeg
  build/download, including the official Windows builds). Download from
  https://ffmpeg.org/download.html.
- **Anki** running with the **AnkiConnect** add-on (code `2055492159`), same
  as for the browser extension.
- **Pillow** (installed automatically via `requirements.txt`) — draws the
  play-button icon overlaid on each thumbnail. If it's ever missing, the
  script just skips the overlay rather than failing the capture.

## Files

- `obs_to_anki.py` — the script itself.
- `requirements.txt` — Python dependencies.
- `config.json` — created on first run; your local settings (not tracked/shared).
- `README.md` — this file.
- `INSTALLATION.md` — setup steps.
- `TROUBLESHOOTING.md` — fixes for common problems.

The first line the script prints at startup (`Video to Anki (OBS mode)
vX.YYY`) is its version. Handy to have on hand if you're troubleshooting,
since a running terminal needs to be restarted after any script update for
the new code to actually take effect.
