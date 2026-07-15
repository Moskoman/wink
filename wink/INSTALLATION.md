# Installation

See [README.md](README.md) for what Wink does and why it exists.

### 1. Turn off hardware acceleration in Chrome (for DRM sites)

`chrome://settings/system` → turn off **"Use hardware acceleration when
available"** → relaunch Chrome. Without this, OBS will likely capture a black
rectangle for DRM-protected video, same as the browser would.

### 2. Enable OBS's WebSocket server

In OBS: **Tools → WebSocket Server Settings** → check **Enable WebSocket
server** → click **Show Connect Info** (or **Generate Password**) and note
the **port** (default `4455`) and **password**.

### 3. Leave OBS's recording format as-is

No change needed here — record in whatever format you already use (MKV is
fine, including if other tooling depends on it). Wink makes a throwaway
WebM (VP9/Opus) copy for Anki via `ffmpeg` and never modifies or moves your
original recording.

### 4. Set up a capture source

Create a Scene in OBS with a **Window Capture** (or **Display Capture**)
source pointed at your browser window. Play a video and confirm OBS's preview
shows real frames, not black — this is the same thing you already verified
works with hardware acceleration off.

### 5. Install Python dependencies

```
pip install -r requirements.txt
```

Also make sure `ffmpeg` is installed and on your `PATH` (test with `ffmpeg
-version` in a terminal), and that it has `libvpx-vp9`/`libopus` support —
run `ffmpeg -encoders | findstr vpx` and `ffmpeg -encoders | findstr opus`
(or `grep` instead of `findstr` on macOS/Linux) to confirm both are listed.
Standard ffmpeg downloads from ffmpeg.org include both already.

Tkinter (Wink's window) ships with the standard python.org Windows
installer by default, so there's usually nothing extra to install there —
if `python wink.py` errors with `No module named 'tkinter'`, re-run the
Python installer and make sure "tcl/tk and IDLE" is checked.

### 6. Set up your note type's fields and card template

Wink writes plain filenames into Video/Poster (your card's **Back
Template** is what turns those into a real, playable, clickable video) and
a `[sound:...]` tag directly into Audio (which Anki renders natively --
no template work needed for that one). You need:

1. **A `Video` field** (or whatever name you put in `anki_field`) — holds
   the clip's filename. You very likely already have this if a video has
   shown up on your cards before.
2. **A `VideoPoster` field** (or whatever name you put in
   `anki_poster_field`) — holds the poster's filename (from either the
   auto-picked video frame or the Screenshot hotkey). Add it via
   **Anki → Notetype → Fields... → Add** if it doesn't exist yet. If you'd
   rather skip the poster entirely, set `anki_poster_field` to `""` in
   Settings and skip the field — the video will just always show at full
   size with no click-to-zoom, and the Screenshot hotkey won't have
   anywhere to attach its capture.
3. **(Optional) An `Audio` field** (or whatever name you put in
   `anki_audio_field`) — no template changes needed here at all; Anki
   renders `[sound:...]` tags natively as soon as the field exists. Leave
   `anki_audio_field` blank in Settings if you don't want this.
4. **Your Back Template updated** to build the small clickable thumbnail
   from those two fields. Open **Anki → Notetype → Cards...**, find the
   block that currently renders your video (something like
   `<video ... src="{{text:Video}}"></video>`), and replace it with:

   ```html
   {{#Video}}
   <div class="jsm-section">
   {{#VideoPoster}}
   <span style="display:inline-block">
   <img src="{{text:VideoPoster}}" style="width:140px;height:auto;border-radius:8px;cursor:zoom-in;display:block" onclick="this.style.display='none';var v=this.nextElementSibling;v.style.display='block';v.play()">
   <video class="jsm-video" style="display:none" controls preload="metadata" src="{{text:Video}}"></video>
   </span>
   {{/VideoPoster}}
   {{^VideoPoster}}
   <video class="jsm-video" controls preload="metadata" src="{{text:Video}}"></video>
   {{/VideoPoster}}
   </div>
   {{/Video}}
   ```

   This shows a small 140px clickable poster when a thumbnail was captured
   (click it to expand to full `jsm-video` size and start playing), and
   falls back to a plain full-size player for any card that doesn't have a
   poster yet (e.g. older cards, or clips where thumbnail extraction
   failed). Change the `140px` in the `style` attribute if you want a
   different thumbnail size — that's the only place it's configured, since
   the field itself just holds a filename.

### 7. Configure Wink

Run it once:

```
python wink.py
```

Since there's no `config.json` yet, Wink creates one with defaults, opens
its window showing **"Not connected to OBS"**, and shows a grey tray icon.
Click **Settings...** in the window and fill in:

| Field | Meaning | Default |
|---|---|---|
| Host / Port | Where OBS's WebSocket server is listening | `localhost` / `4455` |
| Password | From OBS's WebSocket Server Settings (step 2) | *(required)* |
| **Detect from OBS** | Reads Port + Password straight from OBS's own config file (`%APPDATA%\obs-studio\plugin_config\obs-websocket\config.json`) instead of copying them by hand. Only works if you've opened WebSocket Server Settings in OBS at least once (that's what creates the file) -- Wink only reads this file, never writes to it. | -- |
| Video / Audio / Screenshot hotkeys | Ctrl/Alt/Shift checkboxes + a single key, one row per hotkey. Video and Audio must be held; Screenshot is a single press. All three must be different combos. | Ctrl+Shift+X / Ctrl+Shift+A / Ctrl+Shift+S |
| Video field / Poster field / Audio field | Which Anki fields get the clip filename / poster filename / `[sound:...]` tag. Leave Poster or Audio blank to disable that attachment entirely. | `Video` / `VideoPoster` / `Audio` |
| Lookback (days) | How far back to search for the "most recent" note | `2` |
| AnkiConnect URL | AnkiConnect endpoint | `http://127.0.0.1:8765` |
| Max record (sec) | Safety cap in case a release is somehow missed | `60` |

Click **Save** — Wink reconnects to OBS and re-arms all three hotkeys
immediately, no restart needed. (Under the hood this is still just
`config.json` next to the app; the Settings screen is the supported way to
edit it now, but hand-editing the file still works fine too if you ever
need to.)

Video/Poster/Audio fields are always **replaced**, not appended — a field
consumed as a single `src="..."` or `[sound:...]` value can only sensibly
hold one thing at a time.

### 8. Run it

```
python wink.py
```

The window shows current status and the last card modified (poster image,
Word / Deck / Type / ID); minimize or close it (via the title bar's own
buttons -- there's no native window frame) and Wink keeps running from the
tray.

- **Hold Video**, release to capture and send video + poster (+ audio, if
  configured) — the tray icon goes red while recording, amber while
  converting/uploading, then back to teal.
- **Hold Audio**, release to capture and send just the audio track.
- **Press Screenshot** once to instantly grab OBS's current view and set
  it as the new poster.

The "last card" panel refreshes automatically after each of these.

Nothing prints to a console by default. If you want to watch it happen live
(e.g. while setting things up), either run `python wink.py` from a terminal
(output mirrors there automatically) or use the tray menu's **Open Console
(live log)** at any time, which tails `wink.log` in a new window — this
works even if Wink was launched without a terminal at all (e.g. via a
shortcut).

### 9. (Optional) Build a standalone Wink.exe

Wink can also run as a single `Wink.exe` with ffmpeg bundled inside it —
nothing to install on the machine that runs it beyond OBS and Anki
themselves.

```
pip install -r requirements-dev.txt
python build.py
```

`build.py` looks up your already-installed `ffmpeg` (and `ffprobe`, if
present) on `PATH` and bundles them into the build, so you need ffmpeg on
`PATH` at **build** time even though the resulting `.exe` won't need it on
`PATH` at **run** time. Output lands at `wink/dist/Wink.exe`. The packaged
exe stores `config.json` and `wink.log` under `%APPDATA%\Wink` instead of
next to the script (see `paths.py`), since a single-file exe doesn't have
a stable "next to the script" location to write into.

To have `Wink.exe` rebuild itself automatically after every local commit,
run once from the repo root (`D:\Repos\Wink`):

```
python install_hooks.py
```

This installs `scripts/post-commit` into `.git/hooks/`. From then on, every
`git commit` triggers `python build.py` right after — the commit itself is
never blocked or failed by a build problem, it just logs a warning if the
build didn't succeed. Delete `.git/hooks/post-commit` any time to turn it
back off.
