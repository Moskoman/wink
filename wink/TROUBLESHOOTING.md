# Troubleshooting

See [README.md](README.md) for what Wink does, and
[INSTALLATION.md](INSTALLATION.md) for setup steps.

Wink logs everything to `wink.log` next to `config.json` (rotated at ~1MB,
3 backups kept) rather than a console, since it runs windowed/tray by
default. Use the tray menu's **Open Console (live log)** to tail it live,
or **Open Config Folder** to browse to it directly. Most of the messages
below are things you'll see in that log.

- **No window/tray icon appears at all when launching `wink.py`** — check
  the terminal you launched it from for a Python traceback (a genuine crash
  before logging is set up won't make it into `wink.log`). The most likely
  cause is a missing dependency — re-run `pip install -r requirements.txt`
  — or, on Windows, a missing Tkinter (`No module named 'tkinter'`; see
  INSTALLATION.md step 5).
- **Tray icon is grey / window says "Not connected to OBS"** — make sure
  OBS is open, the WebSocket server toggle is on (INSTALLATION.md step 2),
  and `obs_password` in `config.json` matches exactly, then use **Restart
  OBS Connection** from the tray menu. Wink no longer refuses to start over
  this — it just sits in a disconnected state until you fix it.
- **Hotkey doesn't do anything** — the `keyboard` library uses low-level
  Windows keyboard hooks; if it's unresponsive, try running your terminal
  **as Administrator**. Also double check nothing else on your system already
  claims Ctrl+Shift+X — change the `hotkey` in `config.json` if so, then
  **Restart OBS Connection** (or just relaunch Wink) to pick it up.
- **OBS records a black clip** — hardware acceleration is still on in Chrome
  (INSTALLATION.md step 1), or your capture source isn't actually showing the
  video (check OBS's preview directly).
- **"Incorrect padding" or similar from AnkiConnect** — shouldn't happen here
  since Wink sends the final file by local path, not by re-encoding it as
  base64 — if you do see an encoding-related AnkiConnect error, please
  report the exact message.
- **"ffmpeg not found on PATH"** — install ffmpeg and confirm `ffmpeg
  -version` works in a fresh terminal; on Windows you likely need to add its
  `bin` folder to your PATH environment variable and restart your terminal
  (and Wink) afterward.
- **"ffmpeg conversion failed"** — the log includes ffmpeg's own error
  output after this message. The most common cause is an ffmpeg build
  missing `libvpx-vp9` or `libopus` encoder support — run `ffmpeg -encoders`
  and check both are listed (see INSTALLATION.md step 5). Standard ffmpeg
  downloads include both, so this is rare unless you're on a minimal/custom
  build.
- **"ffmpeg conversion failed" with `EBML header parsing failed` / `Invalid
  data found when processing input`, and the clip never reaches Anki** --
  this is a race condition, not a corrupt recording: OBS's stop-recording
  response can arrive a moment before the `.mkv` file is actually fully
  flushed to disk, so ffmpeg opens it too early and sees a truncated/empty
  file. Fixed as of v0.201 (Wink now waits for the file's size to stabilize
  before touching it, and retries the encode once if it still fails). If
  you're on v0.201+ and still see this, check `wink.log` for "did not
  stabilize within" -- that means the wait itself timed out (very slow
  disk?) and the fix's timeout may need to be increased; please report it.
- **Poster shows, clicking it loads a player, but nothing actually plays /
  stuck at "0:00" with no duration shown, even though the file plays fine in
  VLC** — this was the original motivation for switching Wink's output to
  **WebM (VP9/Opus)**. Earlier versions produced MP4/H.264/AAC, which is
  broadly compatible but not universal: some Anki installs run a
  QtWebEngine build without licensed H.264/AAC decoder support, which
  produces exactly this symptom (poster fine, player loads, playback frozen
  at 0:00) even on a completely valid, faststart-corrected, VLC-verified
  file — because Anki's native `[sound:]` audio and image rendering use a
  different, non-webview playback path than the `<video>` element does, so
  those keep working while video playback silently fails. VP9 and Opus are
  royalty-free and bundled in every Chromium/QtWebEngine build without
  exception, which removes this failure mode entirely. If you're still
  seeing this symptom on a clip captured with the current version (check
  `wink.log` for "Encoding to WebM (VP9/Opus)" to confirm which pipeline
  ran), please report it — at that point the cause is something else. Clips
  captured with an older version may need to be re-captured; re-running an
  old clip through Anki's media folder won't retroactively convert it.
- **No thumbnail/poster shows up** — the log either shows "Could not extract
  a thumbnail" (an `ffmpeg` issue reading the file — very short clips fall
  back to the first frame automatically, so this usually means ffmpeg hit
  something else), or "has no field called ...VideoPoster", meaning that
  field doesn't exist yet on your note type — see INSTALLATION.md step 6.
  In both cases the video itself still gets attached, just without a
  poster, and your template's `{{^VideoPoster}}` fallback will render a
  plain full-size player.
- **Thumbnail shows up but without the play-button icon** — the log will
  show "Pillow not installed" if that's the cause; run `pip install -r
  requirements.txt` again to pick it up. The thumbnail and video still
  attach fine either way, just without the icon overlay.
- **Video shows up but won't play / stuck at "0:00" with no poster** — this
  almost always means the field's `src` is empty because the card template
  is trying to render HTML you wrote into the field directly, instead of a
  bare filename via `{{text:...}}`. Open the field in Anki's HTML editor
  (the `<>` icon in the field toolbar) and confirm it's just a filename like
  `wink-1234567890.webm` — if it's anything else, your template and
  `anki_field` don't agree on what the field should contain. See
  INSTALLATION.md step 6.
- **"No notes edited in the last N day(s)"** — increase `lookback_days`, or
  make sure you actually have a recently added/edited card in Anki.
- **Field-not-found error** — the message tells you the available field names
  on your note type; update `anki_field` (or `anki_poster_field`) in
  `config.json` to match one of them.
- **Settings dialog won't save / shows "Please check your input"** — Port,
  Lookback (days), and Max record (sec) must be whole numbers, every
  hotkey needs at least one character in its key box, and all three
  hotkeys must be different combos (Wink refuses to save two identical
  ones, since that's ambiguous about which action should fire). Fix the
  highlighted issue and hit Save again -- nothing is written until it
  succeeds.
- **"Detect from OBS" says "Not found"** — this reads OBS's own
  `%APPDATA%\obs-studio\plugin_config\obs-websocket\config.json`, which
  OBS only creates once you've opened **Tools -> WebSocket Server
  Settings** at least one time. Open that dialog in OBS (even without
  changing anything), close it, then try Detect again.
- **Holding the Audio hotkey does nothing while Video is already
  recording (or vice versa)** — this is intentional: OBS only has one
  recording output, so Video and Audio can't run at the same time. The
  hotkey that's already recording keeps going; the other one is ignored
  (logged, not silently dropped) until the first one is released.
- **Screenshot hotkey doesn't seem to do anything** — check `wink.log` for
  "Failed to grab screenshot from OBS". A common cause is
  `anki_poster_field` being blank in Settings -- the screenshot has
  nowhere configured to attach to. Also confirm OBS has a current program
  scene set (Studio Mode users: it screenshots the *program* scene, not
  preview).
- **Screenshot replaced a poster I wanted to keep** — this is by design;
  the Screenshot hotkey always overwrites `anki_poster_field` on the most
  recently modified note. If you want the auto-picked video-frame poster
  back, re-capture the video clip (or manually re-set the field in Anki).
- **Changed a setting but old behavior persists** — Save reconnects OBS
  and re-arms all three hotkeys immediately, so this shouldn't need a
  restart. If it does, check `wink.log` (tray menu -> Open Console) for
  "Settings saved from the window -- applying changes." right after
  clicking Save; if that line is missing, the dialog didn't actually save.
- **"Last card modified" panel shows no note found / no image** — same
  causes as the "No notes edited" / connection errors above: Anki isn't
  running, AnkiConnect isn't installed, or nothing matches your
  `lookback_days` window. A blank image area (rather than a full error)
  just means the most recent note doesn't have a poster yet -- capture a
  video or take a screenshot to populate one. Click the refresh icon after
  fixing whichever applies.
- **`build.py` fails with "ffmpeg not found on PATH"** — this is a
  build-time requirement even though the resulting `Wink.exe` bundles
  ffmpeg for its own use at runtime; install ffmpeg and confirm `ffmpeg
  -version` works in the terminal you're running `build.py` from.
- **`build.py` fails with "PyInstaller not installed"** — run `pip install
  -r requirements-dev.txt` first (this is separate from `requirements.txt`
  on purpose -- most people running Wink from source don't need
  PyInstaller at all).
- **Packaged `Wink.exe` can't find `config.json` / starts fresh every time**
  — the packaged exe stores its config and log under
  `%APPDATA%\Wink\` instead of next to the exe (see `paths.py`); look
  there rather than in the `dist/` folder.
- **Commits feel slow after running `install_hooks.py`** — the post-commit
  hook rebuilds `Wink.exe` synchronously after every commit, which can take
  anywhere from several seconds to a minute or so. Delete
  `.git/hooks/post-commit` to turn it off (you can still build manually
  with `python build.py` any time), or just wait it out -- it never blocks
  or fails the commit itself, only the `.exe` refresh.
- **Window has no visible title bar buttons / can't be dragged** — Wink
  draws its own title bar (no native OS frame). Minimize (–) and close
  (✕) are the two small buttons at the top right; dragging works by
  clicking and holding anywhere on the title bar itself, not the body of
  the window. If the window seems to have lost its frame entirely (not
  just styled differently), that's a real bug -- please report it with
  whatever's in `wink.log` around startup.
- **Window doesn't show up in the taskbar / Alt-Tab** — Wink applies a
  Windows-specific workaround for this at startup (custom-chrome windows
  don't get a taskbar entry by default). If it doesn't seem to have taken
  effect, check `wink.log` for "Could not adjust taskbar visibility" --
  the window will still work fine via the tray icon's **Open Wink**
  either way, just without its own taskbar button.
- **Settings dialog won't save / shows "Please check your input"** — Port,
  Lookback (days), and Max record (sec) must be whole numbers, and the
  hotkey needs at least one character in the key box. Fix the highlighted
  value and hit Save again -- nothing is written until it succeeds.
- **Changed a setting but old behavior persists** — Save reconnects OBS and
  re-arms the hotkey immediately, so this shouldn't need a restart. If it
  does, check `wink.log` (tray menu -> Open Console) for "Settings saved
  from the window -- applying changes." right after clicking Save; if
  that line is missing, the dialog didn't actually save.
- **"Last card modified" panel shows "no note found / AnkiConnect
  unreachable"** — same causes as the "No notes edited" / connection
  errors above: Anki isn't running, AnkiConnect isn't installed, or nothing
  matches your `lookback_days` window. Click **Refresh** after fixing
  whichever applies -- it doesn't require a new capture to update.
- **`build.py` fails with "ffmpeg not found on PATH"** — this is a
  build-time requirement even though the resulting `Wink.exe` bundles
  ffmpeg for its own use at runtime; install ffmpeg and confirm `ffmpeg
  -version` works in the terminal you're running `build.py` from.
- **`build.py` fails with "PyInstaller not installed"** — run `pip install
  -r requirements-dev.txt` first (this is separate from `requirements.txt`
  on purpose -- most people running Wink from source don't need
  PyInstaller at all).
- **Packaged `Wink.exe` can't find `config.json` / starts fresh every time**
  — the packaged exe stores its config and log under
  `%APPDATA%\Wink\` instead of next to the exe (see `paths.py`); look
  there rather than in the `dist/` folder.
- **Commits feel slow after running `install_hooks.py`** — the post-commit
  hook rebuilds `Wink.exe` synchronously after every commit, which can take
  anywhere from several seconds to a minute or so. Delete
  `.git/hooks/post-commit` to turn it off (you can still build manually
  with `python build.py` any time), or just wait it out -- it never blocks
  or fails the commit itself, only the `.exe` refresh.
- **Window won't come back after minimizing/closing it** — use the tray
  icon's **Open Wink** menu item (or double-click the tray icon). If the
  tray icon itself is also missing, Wink has likely crashed — check the
  terminal you launched it from, or `wink.log`'s last lines, for a
  traceback.
