# Installation

See [README.md](README.md) for what Wink does and why it exists.

### 1. Turn off hardware acceleration in Chrome (for DRM sites)

`chrome://settings/system` → turn off **"Use hardware acceleration when
available"** → relaunch Chrome. Without this, Wink's screen capture (ddagrab,
built on the same DXGI Desktop Duplication API OBS's own Display Capture
used) will likely capture a black rectangle for DRM-protected video, same as
any screen recorder would.

### 2. Install Python dependencies

```
pip install -r requirements.txt
```

This installs `keyboard` (global hotkeys), `requests` (AnkiConnect), `Pillow`
(thumbnail/play-icon rendering), `pystray` (the tray icon), and
`PyAudioWPatch` (WASAPI loopback audio capture). ffmpeg itself doesn't need
installing — a pinned, known-good build ships committed in
`wink/vendor/ffmpeg/` and Wink prefers it over anything on `PATH` (see
README.md's Prerequisites). Note: `PyAudioWPatch` is Windows-only, so `pip
install` (and Wink itself) only fully works on Windows; the project's own
dev/test sandbox runs on Linux, but only to exercise the parts of the
codebase that don't touch real capture hardware.

Tkinter (Wink's window) ships with the standard python.org Windows
installer by default, so there's usually nothing extra to install there —
if `python wink.py` errors with `No module named 'tkinter'`, re-run the
Python installer and make sure "tcl/tk and IDLE" is checked.

### 3. Set up your note type's fields and card template

Wink writes plain filenames into Video/VideoPoster (your card's **Back
Template** is what turns those into a real, playable, clickable video),
real `<img>` HTML directly into Picture, and a `[sound:...]` tag directly
into Audio (which Anki renders natively — no template work needed for that
one). You need:

1. **A `Video` field** (or whatever name you put in `anki_field`) — holds
   the clip's filename. You very likely already have this if a video has
   shown up on your cards before.
2. **A `VideoPoster` field** (or whatever name you put in
   `anki_poster_field`) — holds the poster's filename (from either the
   auto-picked video frame, or the Screenshot hotkey), with a play-icon
   overlay baked in. Add it via **Anki → Notetype → Fields... → Add** if it
   doesn't exist yet. Leave `anki_poster_field` blank in Settings to skip
   it — the video will just always show at full size with no
   click-to-zoom.
3. **(Optional) A `Picture` field** (or whatever name you put in
   `anki_picture_field`) — holds the same source frame as VideoPoster, but
   as a plain image (no play-icon overlay) written as real `<img
   src="...">` HTML, so `{{Picture}}` alone renders it with zero template
   work — handy if you want a plain image field independent of the
   video/poster pair. Leave `anki_picture_field` blank in Settings if you
   don't want this.
4. **(Optional) An `Audio` field** (or whatever name you put in
   `anki_audio_field`) — no template changes needed here at all; Anki
   renders `[sound:...]` tags natively as soon as the field exists. Leave
   `anki_audio_field` blank in Settings if you don't want this.
5. **Your Back Template updated** to build the small clickable thumbnail
   from the Video/VideoPoster fields. Open **Anki → Notetype → Cards...**,
   find the block that currently renders your video (something like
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

### 4. Configure Wink

Run it once:

```
python wink.py
```

Since there's no `config.json` yet, Wink creates one with defaults and
opens its window showing **"Idle -- ready to record"**, with a teal tray
icon. Click **Settings...** in the window and fill in:

| Field | Meaning | Default |
|---|---|---|
| Video / Audio / Screenshot / Everything hotkeys | Ctrl/Alt/Shift checkboxes + a single key, one row per hotkey. Video, Audio, and Everything must be held; Screenshot is a single press. All four must be different combos. | Ctrl+Shift+X / Ctrl+Shift+A / Ctrl+Shift+S / Ctrl+Shift+E |
| Video field / Poster field / Picture field / Audio field | Which Anki fields get the clip filename / poster filename / picture `<img>` HTML / `[sound:...]` tag. Leave any of the last three blank to disable that attachment entirely. | `Video` / `VideoPoster` / `Picture` / `Audio` |
| Lookback (days) | How far back to search for the "most recent" note | `2` |
| AnkiConnect URL | AnkiConnect endpoint | `http://127.0.0.1:8765` |
| Max record (sec) | Safety cap in case a release is somehow missed | `60` |

Click **Save** — Wink re-arms all four hotkeys immediately, no restart
needed. (Under the hood this is still just `config.json` next to the app;
the Settings screen is the supported way to edit it now, but hand-editing
the file still works fine too if you ever need to.)

Video/VideoPoster/Picture/Audio fields are always **replaced**, not
appended — a field consumed as a single `src="..."`, `<img>`, or
`[sound:...]` value can only sensibly hold one thing at a time.

### 5. Run it

```
python wink.py
```

The window shows current status and the last card modified (poster image,
Word / Deck / Type / ID); minimize or close it (via the title bar's own
buttons — there's no native window frame) and Wink keeps running from the
tray.

- **Hold Video**, release to capture and send video + poster/picture (+
  audio, if configured) — the tray icon goes red while recording, amber
  while converting/uploading, then back to teal.
- **Hold Audio**, release to capture and send just the audio track — no
  screen capture happens at all for this one.
- **Hold Everything**, release to capture and send the same as Video, but
  with the poster/picture taken from later in the clip (the 17th frame
  instead of the 10th).
- **Press Screenshot** once to instantly grab a frame and set it as the new
  poster/picture — works even mid-recording.

The "last card" panel refreshes automatically after each of these.

Nothing prints to a console by default. If you want to watch it happen live
(e.g. while setting things up), either run `python wink.py` from a terminal
(output mirrors there automatically) or use the tray menu's **Open Console
(live log)** at any time, which tails `wink.log` in a new window — this
works even if Wink was launched without a terminal at all (e.g. via a
shortcut).

### 6. (Optional) Build a standalone Wink.exe

Wink can also run as a single `Wink.exe` with ffmpeg bundled inside it —
nothing to install on the machine that runs it beyond Anki itself.

```
pip install -r requirements-dev.txt
python build.py
```

`build.py` bundles ffmpeg from `wink/vendor/ffmpeg/`, which ships
committed in the repo (see README.md's Prerequisites) — nothing to fetch
before building. Falls back to whatever `ffmpeg`/`ffprobe` it finds on
`PATH` at **build** time only if that folder is ever missing. Either way,
the resulting `.exe` won't need ffmpeg on `PATH` at **run** time. Output
lands at `wink/dist/Wink.exe`. The packaged
exe stores `config.json` and `wink.log` under `%APPDATA%\Wink` instead of
next to the script (see `paths.py`), since a single-file exe doesn't have
a stable "next to the script" location to write into.

Note: `PyAudioWPatch` doesn't yet have dedicated PyInstaller hidden-import
handling in `build.py` — running from source (`python wink.py`) has been
verified to capture audio correctly, but a frozen `Wink.exe`'s audio
capture hasn't been separately confirmed yet. If audio capture doesn't
work from a packaged build, running from source is the reliable fallback
in the meantime.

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
