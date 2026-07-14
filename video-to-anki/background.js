// background.js (MV3 service worker)
// Talks to AnkiConnect and updates the most-recently-edited note with the
// captured clip.

const ANKI_URLS = ["http://127.0.0.1:8765", "http://localhost:8765"];

const DEFAULTS = {
  fieldName: "Back",
  appendMode: true,
  lookbackDays: 2,
  videoClass: "jsm-video",
  thumbWidth: 140,
};

function getSettings() {
  return new Promise((resolve) => chrome.storage.sync.get(DEFAULTS, resolve));
}

async function ankiConnect(action, params = {}) {
  let lastErr;
  for (const url of ANKI_URLS) {
    try {
      const res = await fetch(url, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ action, version: 6, params }),
      });
      const data = await res.json();
      if (data.error) throw new Error(data.error);
      return data.result;
    } catch (e) {
      lastErr = e;
    }
  }
  throw new Error(
    `Could not reach AnkiConnect (is Anki running with the AnkiConnect add-on?). ${lastErr?.message || ""}`
  );
}

async function getMostRecentNote(lookbackDays) {
  const noteIds = await ankiConnect("findNotes", { query: `edited:${lookbackDays}` });
  if (!noteIds || !noteIds.length) {
    throw new Error(`No notes edited in the last ${lookbackDays} day(s) found`);
  }
  const infos = await ankiConnect("notesInfo", { notes: noteIds });
  infos.sort((a, b) => b.mod - a.mod);
  return infos[0];
}

function notify(title, message) {
  chrome.notifications.create({
    type: "basic",
    iconUrl: "icon128.png",
    title,
    message,
    priority: 1,
  });
}

// Data URLs from FileReader look like "data:<mimetype>;base64,<payload>".
// Do NOT split on the first comma: our MediaRecorder mimeType is typically
// "video/webm;codecs=vp9,opus" (or a JPEG data URL, which has no comma, but
// we apply the same safe logic to both for consistency) — a comma inside the
// codec list would show up before the real ";base64," marker. The base64
// alphabet itself never contains a comma, so the LAST comma is always the
// real delimiter.
function base64FromDataUrl(dataUrl) {
  return dataUrl.substring(dataUrl.lastIndexOf(",") + 1);
}

// Builds the HTML written into the Anki field. When we have a poster image,
// the card shows a small clickable thumbnail; clicking it swaps itself out
// for the full-size <video> (sized via videoClass) and starts playing. We
// use plain onclick attributes rather than a <script> block because Anki's
// webview doesn't reliably re-run <script> tags every time a card is
// redrawn, but inline event handler attributes are part of the parsed DOM
// and always work. Each card redraw starts back at the small thumbnail,
// since Anki re-renders the field's HTML fresh every time a card is shown.
function buildVideoTag(filename, posterFilename, settings) {
  const classAttr = settings.videoClass ? ` class="${settings.videoClass}"` : "";
  const fallbackStyle = settings.videoClass
    ? ""
    : "max-width:100%;max-height:260px;border-radius:6px;object-fit:cover;";

  if (!posterFilename) {
    // No thumbnail available -- fall back to a plain, always-visible player.
    const styleAttr = fallbackStyle ? ` style="${fallbackStyle}"` : "";
    return `<video src="${filename}"${classAttr}${styleAttr} controls></video>`;
  }

  const thumbWidth = settings.thumbWidth || DEFAULTS.thumbWidth;
  const videoStyle = fallbackStyle ? `display:none;${fallbackStyle}` : "display:none";
  return (
    `<span style="display:inline-block">` +
    `<img src="${posterFilename}" style="width:${thumbWidth}px;height:auto;border-radius:8px;cursor:zoom-in;display:block" ` +
    `onclick="this.style.display='none';var v=this.nextElementSibling;v.style.display='block';v.play()">` +
    `<video${classAttr} style="${videoStyle}" src="${filename}" poster="${posterFilename}" controls></video>` +
    `</span>`
  );
}

async function handleClip(dataUrl, thumbnailDataUrl, durationS, pageTitle, tabId) {
  const settings = await getSettings();
  const fieldName = settings.fieldName || DEFAULTS.fieldName;

  const replyToTab = (payload) => {
    if (tabId != null) {
      chrome.tabs.sendMessage(tabId, payload).catch(