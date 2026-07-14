# Troubleshooting

See [README.md](README.md) for what this tool does, and
[INSTALLATION.md](INSTALLATION.md) for setup steps.

- **"Could not connect to OBS"** — make sure OBS is open, the WebSocket
  server toggle is on (INSTALLATION.md step 2), and `obs_password` in
  `config.json` matches exactly.
- **Hotkey doesn't do anything** — the `keyboard` library uses low-level
  Windows keyboard hooks; if it's unresponsive, try running your terminal
  **as Administrator**. Also double check nothing else on your system already
  claims Ctrl+Shift+X — change the `hotkey` in `config.json` if so.
- **OBS records a black clip** — hardware acceleration is still on in Chrome
  (INSTALLATION.md step 1), or your capture source isn't actually showing the
  video (check OBS's preview directly).
- **"Incorrect padding" or similar from AnkiConnect** — shouldn't happen here
  since this script sends the final file by local path, not by re-encoding it
  as base64 — if you do see an encoding-related AnkiConnect error, please
  report the exact message.
- **"ffmpeg not found on PATH"** — install ffmpeg and confirm `ffmpeg
  -version` works in a fresh terminal; on Windows you likely need to add its
  `bin` folder to your PATH environment variable and restart your terminal
  (and this script) afterward.
- **"ffmpeg conversion failed"** — the script prints ffmpeg's own error
  output after this message. The most common cause is an ffmpeg build
  missing `libvpx-vp9` or `libopus` encoder support — run `ffmpeg -encoders`
  and check both are listed (see INSTALLATION.md step 5). Standard ffmpeg
  downloads include both, so this is rare unless you're on a minimal/custom
  build.
- **Poster shows, clicking it loads a player, but nothing actually plays /
  stuck at "0:00" with no duration shown, even though the file plays fine in
  VLC** — this was the original motivation for switching this script's
  output to **WebM (VP9/Opus)**. Earlier versions produced MP4/H.264/AAC,
  which is broadly compatible but not universal: some Anki installs run a
  QtWebEngine build without licensed H.264/AAC decoder support, which
  produces exactly this symptom (poster fine, player loads, playback frozen
  at 0:00) even on a completely valid, faststart-corrected, VLC-verified
  file — because Anki's native `[sound:]` audio and image rendering use a
  different, non-webview playback path than the `<video>` element does, so
  those keep working while video playback silently fails. VP9 and Opus are
  royalty-free and bundled in every Chromium/QtWebEngine build without
  exception, which removes this failure mode entirely. If you're still
  seeing this symptom on a clip captured with the current version (check the
  console output for "Encoding to WebM (VP9/Opus)" to confirm which pipeline
  ran), please report it — at that point the cause is something else.
  Clips captured with an older version of this script (MP4-based) may need
  to be re-captured; re-running an old clip through Anki's media folder
  won't retroactively convert it.
- **No thumbnail/poster shows up** — either the console printed "Could not
  extract a thumbnail" (an `ffmpeg` issue reading the file — very short
  clips fall back to the first frame automatically, so this usually means
  ffmpeg hit something else), or it printed a "has no field called
  ...VideoPoster" message, meaning that field doesn't exist yet on your note
  type — see INSTALLATION.md step 6. In both cases the video itself still
  gets attached, just without a poster, and your template's
  `{{^VideoPoster}}` fallback will render a plain full-size player.
- **Thumbnail shows up but without the play-button icon** — the console
  will print "Pillow not installed" if that's the cause; run `pip install
  -r requirements.txt` again to pick it up. The thumbnail and video still
  attach fine either way, just without the icon overlay.
- **Video shows up but won't play / stuck at "0:00" with no poster** — this
  almost always means the field's `src` is empty because the card template
  is trying to render HTML you wrote into the field directly, instead of a
  bare filename via `{{text:...}}`. Open the field in Anki's HTML editor
  (the `<>` icon in the field toolbar) and confirm it's just a filename like
  `obs-to-anki-1234567890.webm` — if it's anything else, your template and
  `anki_field` don't agree on what the field should contain. See
  INSTALLATION.md step 6.
- **"No notes edited in the last N day(s)"** — increase `lookback_days`, or
  make sure you actually have a recently added/edited card in Anki.
- **Field-not-found error** — the message tells you the available field names
  on your note type; update `anki_field` (or `anki_poster_field`) in
  `config.json` to match one of them.
