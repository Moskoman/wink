# Installation

See [README.md](README.md) for what this tool does and why it exists.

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
fine, including if other tooling depends on it). This script makes a
throwaway WebM (VP9/Opus) copy for Anki via `ffmpeg` and never modifies or
moves your original recording.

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

### 6. Set up your note type's fields and card template

This script only ever writes plain filenames into two fields — your card's
**Back Template** is what turns those into a real, playable, clickable video.
You need:

1. **A `Video` field** (or whatever name you put in `anki_field`) — holds
   the clip's filename. You very likely already have this if a video has
   shown up on your cards before.
2. **A `VideoPoster` field** (or whatever name you put in
   `anki_poster_field`) — holds the thumbnail's filename. Add it via
   **Anki → Notetype → Fields... → Add** if it doesn't exist yet. If you'd
   rather skip the thumbnail entirely, set `anki_poster_field` to `""` in
   `config.json` and skip the field — the video will just always show at
   full size with no click-to-zoom.
3. **Your Back Template updated** to build the small clickable thumbnail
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

### 7. Configure the script

Run the script once — it will create `config.json` next to it and exit:

```
python obs_to_anki.py
```

Edit `config.json`:

| Key | Meaning | Default |
|---|---|---|
| `obs_host` / `obs_port` | Where OBS's WebSocket server is listening | `localhost` / `4455` |
| `obs_password` | From OBS's WebSocket Server Settings | *(required)* |
| `hotkey` | `{ctrl, alt, shift, key}` — hold this combo to record | Ctrl+Shift+X |
| `max_record_seconds` | Safety cap in case a release is somehow missed | `60` |
| `anki_field` | Field to write the clip's bare filename into | `Video` |
| `anki_poster_field` | Field to write the thumbnail's bare filename into (`""` to disable posters) | `VideoPoster` |
| `lookback_days` | How far back to search for the "most recent" note | `2` |
| `anki_connect_url` | AnkiConnect endpoint | `http://127.0.0.1:8765` |

Both fields are always **replaced**, not appended — a field consumed as a
single `src="..."` value can only sensibly hold one filename at a time.

### 8. Run it

```
python obs_to_anki.py
```

Leave this running in a terminal. Hold your hotkey while watching video,
release to capture and send. Console output shows each step (recording
started/stopped, Anki upload result, or any errors).

The very first line printed (`Video to Anki (OBS mode) vX.YYY`) is this
script's version — handy to have on hand if you ever report an issue, since
the terminal needs to be restarted after any script update for the new code
to actually take effect.
