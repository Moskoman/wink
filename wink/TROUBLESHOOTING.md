# Troubleshooting

See [README.md](README.md) for what Wink does, and
[INSTALLATION.md](INSTALLATION.md) for setup steps.

Wink logs everything to `wink.log` next to `config.json` (rotated at ~1MB,
3 backups kept) rather than a console, since it runs windowed/tray by
default. Use the tray menu's **Open Console (live log)** to tail it live,
or **Open Config Folder** to browse to it directly. Most of the messages
below are things you'll see in that log. Every capture also gets a short
correlation ID (e.g. `[cap-a1b2c3d4]`) prefixed to its log lines, so if
you're chasing a specific failed capture, search `wink.log` for that ID to
see every stage it went through.

- **No window/tray icon appears at all when launching `wink.py`** — check
  the terminal you launched it from for a Python traceback (a genuine crash
  before logging is set up won't make it into `wink.log`). The most likely
  cause is a missing dependency — re-run `pip install -r requirements.txt`
  — or, on Windows, a missing Tkinter (`No module named 'tkinter'`; see
  INSTALLATION.md step 2).
- **Hotkey doesn't do anything** — the `keyboard` library uses low-level
  Windows keyboard hooks; if it's unresponsive, try running your terminal
  **as Administrator**. Also double check nothing else on your system
  already claims that combo — change the hotkey in Settings if so; Save
  re-arms all four hotkeys immediately, no restart needed.
- **Video/Everything captures a black clip** — hardware acceleration is
  still on in Chrome (INSTALLATION.md step 1), or the window/content you're
  trying to capture isn't actually on screen (an exclusive-fullscreen app
  can also block Desktop Duplication capture on some systems).
- **"Incorrect padding" or similar from AnkiConnect** — shouldn't happen here
  since Wink sends the final file by local path, not by re-encoding it as
  base64 — if you do see an encoding-related AnkiConnect error, please
  report the exact message.
- **"PyAudioWPatch isn't installed"** — run `pip install PyAudioWPatch`
  (also included in `requirements.txt`). This is a Windows-only package;
  if you're trying to run Wink on anything other than Windows, that's not
  supported (see README.md's Prerequisites).
- **"Could not start WASAPI loopback audio capture" / "Could not find a
  WASAPI loopback device matching the default output device"** — Video,
  Audio, and Everything all start WASAPI loopback capture (even Video,
  since it always records alongside the screen capture), so this blocks
  all three. Run `python -m pyaudiowpatch` from a terminal to list the
  audio devices Windows currently sees, and confirm your default playback
  device shows up with a matching "[Loopback]" entry. Switching your
  default playback device in Windows' sound settings and relaunching Wink
  is the most common fix if the device list looks empty or wrong.
- **"Could not start screen capture"** — the log line right after this
  includes ffmpeg's own error. A common cause on some GPU/driver
  combinations is Desktop Duplication being unavailable over Remote
  Desktop, or while an exclusive-fullscreen app has claimed the display.
- **"ffmpeg not found on PATH"** — this shouldn't normally happen, since a
  pinned ffmpeg ships committed at `wink/vendor/ffmpeg/` and Wink prefers
  it over `PATH`. If you see this, confirm `wink/vendor/ffmpeg/ffmpeg.exe`
  actually exists (a shallow clone or an archive download that dropped it
  would trigger this) — see `fetch_ffmpeg.py` to refetch it, or install
  ffmpeg system-wide and put it on `PATH` as a fallback.
- **"ffmpeg conversion failed" / "Video encode failed"** — the log includes
  ffmpeg's own error output after this message. The most common cause is an
  ffmpeg build missing `libvpx-vp9` or `libopus` encoder support — run
  `ffmpeg -encoders` (with the vendored `wink/vendor/ffmpeg/ffmpeg.exe`, not
  a different one) and check both are listed. This shouldn't happen with
  the vendored build; it's more likely if you've intentionally swapped in a
  different ffmpeg (see README.md's Prerequisites).
- **"ffmpeg AV mux failed"** — Video/Everything capture video and audio as
  two independent processes (see README.md's "How it works" for why), then
  mux them back together in `stop()`; this error means that muxing step
  itself failed. The log includes ffmpeg's own error output — this is rare
  and usually points to one of the two intermediate files (video.mp4 /
  audio.wav) being missing or empty, which would also have logged its own
  earlier error.
- **"Screen capture produced no video output"** — the log line right
  before this includes ddagrab's full stderr output, which is the most
  useful thing to look at first. If the hold was extremely short (well
  under a second), it's possible the capture was stopped before ddagrab
  produced its first frame; otherwise this usually means Desktop
  Duplication itself failed to start for one of the reasons under "Could
  not start screen capture" above.
- **Poster shows, clicking it loads a player, but nothing actually plays /
  stuck at "0:00" with no duration shown, even though the file plays fine in
  VLC** — this was the original motivation for Wink's output being
  **WebM (VP9/Opus)**. Some Anki installs run a QtWebEngine build without
  licensed H.264/AAC decoder support, which would produce exactly this
  symptom on an MP4/H.264 file even though it's completely valid — because
  Anki's native `[sound:]` audio and image rendering use a different,
  non-webview playback path than the `<video>` element does, so those keep
  working while video playback silently fails. VP9 and Opus are
  royalty-free and bundled in every Chromium/QtWebEngine build without
  exception, which removes this failure mode entirely. If you're still
  seeing this symptom on a clip captured with the current version, please
  report it — at that point the cause is something else.
- **No thumbnail/poster shows up** — the log either shows "Could not
  extract a thumbnail" (an `ffmpeg` issue reading the file — very short
  clips fall back to the first frame automatically, so this usually means
  ffmpeg hit something else), or "has no field called ...VideoPoster" /
  "...Picture", meaning that field doesn't exist yet on your note type —
  see INSTALLATION.md step 3. In both cases the video itself still gets
  attached, just without a poster/picture, and your template's
  `{{^VideoPoster}}` fallback will render a plain full-size player.
- **Thumbnail shows up but without the play-button icon** — the log will
  show "Pillow not installed" if that's the cause; run `pip install -r
  requirements.txt` again to pick it up. The thumbnail and video still
  attach fine either way, just without the icon overlay. Note this only
  affects the VideoPoster field's overlay copy — the Picture field's plain
  frame never has an overlay by design.
- **Video shows up but won't play / stuck at "0:00" with no poster** — this
  almost always means the field's `src` is empty because the card template
  is trying to render HTML you wrote into the field directly, instead of a
  bare filename via `{{text:...}}`. Open the field in Anki's HTML editor
  (the `<>` icon in the field toolbar) and confirm it's just a filename like
  `wink-1234567890.webm` — if it's anything else, your template and
  `anki_field` don't agree on what the field should contain. See
  INSTALLATION.md step 3.
- **"No notes edited in the last N day(s)"** — increase `lookback_days`, or
  make sure you actually have a recently added/edited card in Anki.
- **Field-not-found error** — the message tells you the available field names
  on your note type; update `anki_field` / `anki_poster_field` /
  `anki_picture_field` / `anki_audio_field` in Settings to match one of
  them.
- **Settings dialog won't save / shows "Please check your input"** — Lookback
  (days) and Max record (sec) must be whole numbers, every hotkey needs at
  least one character in its key box, and all four hotkeys (Video, Audio,
  Everything, Screenshot) must be different combos (Wink refuses to save
  two identical ones, since that's ambiguous about which action should
  fire). Fix the highlighted issue and hit Save again — nothing is written
  until it succeeds.
- **Holding Audio does nothing while Video (or Everything) is already
  recording, or vice versa** — this is intentional: Video, Audio, and
  Everything share one recording slot and can't run at the same time
  (release the current one first). The hotkey that's already recording
  keeps going; the other one is ignored (logged, not silently dropped)
  until the first one is released. Screenshot is unaffected by this — it
  works regardless of what else is recording.
- **Screenshot hotkey doesn't seem to do anything** — check `wink.log` for
  "Screenshot capture failed". A common cause is both `anki_poster_field`
  and `anki_picture_field` being blank in Settings — the screenshot has
  nowhere configured to attach to.
- **Screenshot replaced a poster I wanted to keep** — this is by design;
  the Screenshot hotkey always overwrites both `anki_poster_field` and
  `anki_picture_field` on the most recently modified note. If you want the
  auto-picked video-frame poster back, re-capture the video clip (or
  manually re-set the fields in Anki).
- **A screenshot taken mid-recording got overwritten once the recording
  finished** — this shouldn't happen (Wink deliberately skips the
  recording's own auto-poster extraction when a screenshot already landed
  during that same recording — check `wink.log` for "Skipping auto-poster"
  to confirm this logic ran); if you see it anyway, please report it along
  with the relevant `wink.log` section.
- **Changed a setting but old behavior persists** — Save re-arms all four
  hotkeys immediately, so this shouldn't need a restart. If it does, check
  `wink.log` (tray menu → Open Console) for "Settings saved from the
  window -- applying changes." right after clicking Save; if that line is
  missing, the dialog didn't actually save.
- **"Last card modified" panel shows no note found / no image** — same
  causes as the "No notes edited" / connection errors above: Anki isn't
  running, AnkiConnect isn't installed, or nothing matches your
  `lookback_days` window. A blank image area (rather than a full error)
  just means the most recent note doesn't have a poster yet — capture a
  video or take a screenshot to populate one. Click the refresh icon after
  fixing whichever applies.
- **`build.py` fails with "ffmpeg not found on PATH"** — this is a
  build-time requirement even though the resulting `Wink.exe` bundles
  ffmpeg for its own use at runtime; confirm `wink/vendor/ffmpeg/` exists
  (see the "ffmpeg not found on PATH" entry above), or install ffmpeg and
  confirm `ffmpeg -version` works in the terminal you're running
  `build.py` from.
- **`build.py` fails with "PyInstaller not installed"** — run `pip install
  -r requirements-dev.txt` first (this is separate from `requirements.txt`
  on purpose — most people running Wink from source don't need
  PyInstaller at all).
- **Packaged `Wink.exe` doesn't capture audio, or `python wink.py` does but
  the exe doesn't** — `build.py` doesn't yet have dedicated PyInstaller
  hidden-import handling for `PyAudioWPatch` (see INSTALLATION.md step 6);
  running from source is the reliable fallback until that's addressed.
- **Packaged `Wink.exe` can't find `config.json` / starts fresh every time**
  — the packaged exe stores its config and log under
  `%APPDATA%\Wink\` instead of next to the exe (see `paths.py`); look
  there rather than in the `dist/` folder.
- **Commits feel slow after running `install_hooks.py`** — the post-commit
  hook rebuilds `Wink.exe` synchronously after every commit, which can take
  anywhere from several seconds to a minute or so. Delete
  `.git/hooks/post-commit` to turn it off (you can still build manually
  with `python build.py` any time), or just wait it out — it never blocks
  or fails the commit itself, only the `.exe` refresh.
- **Window has no visible title bar buttons / can't be dragged** — Wink
  draws its own title bar (no native OS frame). Minimize (–) and close
  (✕) are the two small buttons at the top right; dragging works by
  clicking and holding anywhere on the title bar itself, not the body of
  the window. If the window seems to have lost its frame entirely (not
  just styled differently), that's a real bug — please report it with
  whatever's in `wink.log` around startup.
- **Window doesn't show up in the taskbar / Alt-Tab** — Wink applies a
  Windows-specific workaround for this at startup (custom-chrome windows
  don't get a taskbar entry by default). If it doesn't seem to have taken
  effect, check `wink.log` for "Could not adjust taskbar visibility" —
  the window will still work fine via the tray icon's **Open Wink**
  either way, just without its own taskbar button.
- **Window won't come back after minimizing/closing it** — use the tray
  icon's **Open Wink** menu item (or double-click the tray icon). If the
  tray icon itself is also missing, Wink has likely crashed — check the
  terminal you launched it from, or `wink.log`'s last lines, for a
  traceback.
- **A second launch of Wink didn't open a second window** — this is
  intentional (see `single_instance.py`): only one Wink instance is allowed
  to run at a time, since two would fight over the same global hotkeys,
  capture devices, and `config.json`. A second launch attempt just brings
  the already-running instance's window to the front and exits.
- **An amber warning badge appeared at the bottom-right of my screen** —
  this means a capture's automatic Anki attachment exhausted its retries
  (see `capture_common._attach_with_retry`) and is now sitting in the
  pending re-insertion queue (`pending_attachments.py`). Click the badge to
  open a dialog listing what's pending, with Retry/Discard buttons per
  entry — Retry re-runs the same processing a live capture would have used,
  starting from the raw file Wink saved when the original attempt failed.
  The badge stays up (even across restarts) until every pending entry is
  either retried successfully or discarded — there's no automatic expiry.
- **Retrying from the pending dialog fails again with "...is missing"** —
  the raw file Wink saved for that capture (under
  `wink/pending_attachments/<corr_id>/`) was moved or deleted by hand
  outside of Wink. There's nothing left to retry with; Discard the entry.
