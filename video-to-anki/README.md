# Video to Anki Clipper

A Chrome extension for push-to-talk video capture into Anki: hold a hotkey while
watching any HTML5 video in your browser to record, release to stop, and it's
attached to the Anki card you most recently edited — via AnkiConnect.

## How it works

- **Press and hold** the hotkey (default **Ctrl+Shift+X**) to start recording the
  video that looks "active" on the page (largest, currently playing `<video>`
  element), using `video.captureStream()` + `MediaRecorder`.
- **Keep holding** to keep recording — the clip is exactly as long as you hold
  the key, up to a configurable safety cap (default 60s, in case a keyup event
  gets missed, e.g. from alt-tabbing away).
- **Release** to stop recording. The clip is encoded as WebM and sent to the
  background script.
- While recording, the content script also grabs the video's 10th decoded
  frame (via `requestVideoFrameCallback`) as a JPEG, so the card gets a real
  thumbnail instead of a blank box before you press play.
- The background script calls AnkiConnect to:
  1. `storeMediaFile` — save the clip (and the thumbnail, if one was captured)
     into Anki's media folder.
  2. `findNotes` + `notesInfo` — find the note with the most recent modification time.
  3. `updateNoteFields` — append (or replace) a small clickable thumbnail in
     your chosen field. On the card, the clip shows as a small poster image
     (**Thumbnail width** setting, default 140px); clicking it swaps in the
     real `<video>` at full size and starts playing — see **Thumbnail
     width** and **CSS class for the expanded video** below.
- You get a small on-page toast (including a persistent "● Recording…" indicator
  while held) plus a system notification when it succeeds or fails.

Because it captures decoded video frames directly (no re-recording your screen),
there's no audio/video sync drift and no need to keep a browser tab visible.

## Setup

### 1. Install AnkiConnect (if you haven't already)

In Anki: **Tools → Add-ons → Get Add-ons…** and install code `2055492159`. Restart Anki.

### 2. Allow this extension to talk to AnkiConnect

AnkiConnect blocks requests from origins it doesn't recognize. In Anki:
**Tools → Add-ons → AnkiConnect → Config**, and add your extension's origin to
`webCorsOriginList`, e.g.:

```json
{
  "apiKey": null,
  "apiLogPath": null,
  "webBindAddress": "127.0.0.1",
  "webBindPort": 8765,
  "webCorsOriginList": [
    "http://localhost",
    "chrome-extension://YOUR_EXTENSION_ID"
  ]
}
```

You'll get `YOUR_EXTENSION_ID` after loading the extension in step 3 (it's shown
on the `chrome://extensions` card). Restart Anki after editing the config.

### 3. Load the extension

1. Open `chrome://extensions`.
2. Enable **Developer mode** (top right).
3. Click **Load unpacked** and select this `video-to-anki` folder.
4. Copy the extension ID shown on its card into the AnkiConnect config from step 2.

### 4. Configure the extension

Click the extension icon to open its popup:

- **Hold-to-record hotkey** — the modifier keys (Ctrl/Alt/Shift) and single
  letter to hold. Default is Ctrl+Shift+X. Pick something the site itself
  doesn't already use (avoid plain Space, arrow keys, etc.).
- **Maximum recording length** — safety cap in seconds (default 60) in case a
  keyup event is missed.
- **Anki field to update** — must match a real field name on the note type of the
  card you're editing (default `Back`). Click **Test AnkiConnect connection** to
  see the field names on your most recently edited note.
- **CSS class for the expanded video** — applied to the `<video>` tag once
  it's expanded (after you click the thumbnail), so it's sized and styled by
  your note type's existing CSS (default `jsm-video`, matching the class
  already used for this note type's other media). Leave it blank to fall
  back to a generic built-in size instead.
- **Thumbnail width on the card** — how wide (in pixels) the clickable
  poster image shows on the card by default (140px). Click it to expand the
  clip to full size and start playing; flipping or moving to the next card
  resets it back to the small thumbnail.
- **Append vs replace** — append keeps existing field content and adds the clip
  after it; replace overwrites the field.
- *