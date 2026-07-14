// content.js
// Push-to-talk style capture: press the hotkey to start recording the active
// <video> on the page, keep it held to keep recording, release to stop and
// send the clip to Anki.

// Alt+Shift is deliberately avoided as a default: Windows reserves it as the
// keyboard-layout-switch shortcut, so it's swallowed by the OS before Chrome
// (or this extension) ever sees it. Ctrl+Shift+X isn't a default Chrome or OS
// shortcut, so it's a safer out-of-the-box choice; change it in the popup if
// it conflicts with something on your system.
const DEFAULT_HOTKEY = { key: "x", modAlt: false, modShift: true, modCtrl: true };
const DEFAULT_MAX_RECORD_SECONDS = 60;

let hotkeyCfg = { ...DEFAULT_HOTKEY };
let maxRecordSeconds = DEFAULT_MAX_RECORD_SECONDS;

let isRecording = false;
let activeRecorder = null;
let activeChunks = [];
let recordStartTs = 0;
let safetyTimer = null;
let toastEl = null;
let thumbnailPromise = null;

chrome.storage.sync.get(
  {
    hotkeyKey: DEFAULT_HOTKEY.key,
    hotkeyAlt: DEFAULT_HOTKEY.modAlt,
    hotkeyShift: DEFAULT_HOTKEY.modShift,
    hotkeyCtrl: DEFAULT_HOTKEY.modCtrl,
    maxRecordSeconds: DEFAULT_MAX_RECORD_SECONDS,
  },
  (cfg) => {
    hotkeyCfg = {
      key: cfg.hotkeyKey,
      modAlt: cfg.hotkeyAlt,
      modShift: cfg.hotkeyShift,
      modCtrl: cfg.hotkeyCtrl,
    };
    maxRecordSeconds = cfg.maxRecordSeconds;
    console.log("[VideoToAnki] content script loaded on this page. Hotkey:", hotkeyCfg);
  }
);

chrome.storage.onChanged.addListener((changes) => {
  if (changes.hotkeyKey) hotkeyCfg.key = changes.hotkeyKey.newValue;
  if (changes.hotkeyAlt) hotkeyCfg.modAlt = changes.hotkeyAlt.newValue;
  if (changes.hotkeyShift) hotkeyCfg.modShift = changes.hotkeyShift.newValue;
  if (changes.hotkeyCtrl) hotkeyCfg.modCtrl = changes.hotkeyCtrl.newValue;
  if (changes.maxRecordSeconds) maxRecordSeconds = changes.maxRecordSeconds.newValue;
});

function isEditableTarget(el) {
  if (!el) return false;
  const tag = el.tagName;
  return tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || el.isContentEditable;
}

function matchesHotkey(e) {
  return (
    e.key &&
    e.key.toLowerCase() === hotkeyCfg.key.toLowerCase() &&
    e.altKey === !!hotkeyCfg.modAlt &&
    e.shiftKey === !!hotkeyCfg.modShift &&
    e.ctrlKey === !!hotkeyCfg.modCtrl
  );
}

function pickBestVideo() {
  const videos = Array.from(document.querySelectorAll("video"));
  if (!videos.length) return null;
  const scored = videos
    .map((v) => {
      const rect = v.getBoundingClientRect();
      const visible = rect.width > 0 && rect.height > 0;
      const area = rect.width * rect.height;
      const playing = !v.paused && !v.ended && v.readyState > 2;
      return { v, score: (visible ? area : 0) + (playing ? 1e9 : 0) };
    })
    .sort((a, b) => b.score - a.score);
  return scored[0]?.v || null;
}

function showToast(message, isError, sticky) {
  if (!toastEl) {
    toastEl = document.createElement("div");
    toastEl.style.cssText = [
      "position:fixed",
      "bottom:24px",
      "right:24px",
      "z-index:2147483647",
      "padding:10px 16px",
      "border-radius:8px",
      "font:14px/1.4 -apple-system,BlinkMacSystemFont,Segoe UI,Roboto,sans-serif",
      "color:#fff",
      "box-shadow:0 2px 10px rgba(0,0,0,.3)",
      "transition:opacity .2s ease",
      "pointer-events:none",
    ].join(";");
    document.documentElement.appendChild(toastEl);
  }
  toastEl.style.background = isError ? "#c0392b" : "#2c3e50";
  toastEl.textContent = message;
  toastEl.style.opacity = "1";
  toastEl.style.display = "block";
  clearTimeout(toastEl._hideTimer);
  if (!sticky) {
    toastEl._hideTimer = setTimeout(() => {
      if (toastEl) toastEl.style.opacity = "0";
    }, 2500);
  }
}

// Grabs a JPEG data URL of roughly the 10th frame after this is called,
// using requestVideoFrameCallback (Chrome-supported) to count real decoded
// frames rather than guessing a timestamp. Falls back to "whatever's on
// screen right now" on browsers without that API, or if drawing fails (e.g.
// canvas tainting on some cross-origin video without CORS headers -- in that
// case we just skip the poster rather than fail the whole capture).
function grabFrameNow(video) {
  try {
    const canvas = document.createElement("canvas");
    canvas.width = video.videoWidth || 320;
    canvas.height = video.videoHeight || 180;
    const ctx = canvas.getContext("2d");
    ctx.drawImage(video, 0, 0, canvas.width, canvas.height);
    return canvas.toDataURL("image/jpeg", 0.85);
  } catch (e) {
    console.warn("[VideoToAnki] thumbnail capture failed (continuing without a poster):", e);
    return null;
  }
}

function captureTenthFrame(video) {
  return new Promise((resolve) => {
    if (!video.requestVideoFrameCallback) {
      resolve(grabFrameNow(video));
      return;
    }
    let count = 0;
    const onFrame = () => {
      count++;
      if (count >= 10) {
        resolve(grabFrameNow(video));
      } else {
        video.requestVideoFrameCallback(onFrame);
      }
    };
    video.requestVideoFrameCallback(onFrame);
  });
}

function startRecording() {
  const video = pickBestVideo();
  if (!video) {
    showToast("Video to Anki: no video found on this page", true);
    return;
  }

  // We always attempt captureStream(), even on video that looks
  // DRM-protected (EME). The browser/OS enforces content protection on its
  // own by blanking the decoded