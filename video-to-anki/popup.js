const DEFAULTS = {
  hotkeyKey: "x",
  hotkeyAlt: false,
  hotkeyShift: true,
  hotkeyCtrl: true,
  maxRecordSeconds: 60,
  fieldName: "Back",
  appendMode: true,
  lookbackDays: 2,
  videoClass: "jsm-video",
  thumbWidth: 140,
};

const els = {
  hotkeyKey: document.getElementById("hotkeyKey"),
  modAlt: document.getElementById("modAlt"),
  modShift: document.getElementById("modShift"),
  modCtrl: document.getElementById("modCtrl"),
  maxRecordSeconds: document.getElementById("maxRecordSeconds"),
  fieldName: document.getElementById("fieldName"),
  videoClass: document.getElementById("videoClass"),
  thumbWidth: document.getElementById("thumbWidth"),
  appendMode: document.getElementById("appendMode"),
  lookbackDays: document.getElementById("lookbackDays"),
  save: document.getElementById("save"),
  test: document.getElementById("test"),
  status: document.getElementById("status"),
};

function setStatus(text, kind) {
  els.status.textContent = text;
  els.status.className = kind || "";
}

chrome.storage.sync.get(DEFAULTS, (cfg) => {
  els.hotkeyKey.value = (cfg.hotkeyKey || DEFAULTS.hotkeyKey).toUpperCase();
  els.modAlt.checked = cfg.hotkeyAlt;
  els.modShift.checked = cfg.hotkeyShift;
  els.modCtrl.checked = cfg.hotkeyCtrl;
  els.maxRecordSeconds.value = cfg.maxRecordSeconds;
  els.fieldName.value = cfg.fieldName;
  els.videoClass.value = cfg.videoClass;
  els.thumbWidth.value = cfg.thumbWidth;
  els.appendMode.checked = cfg.appendMode;
  els.lookbackDays.value = cfg.lookbackDays;
});

els.save.addEventListener("click", () => {
  const key = (els.hotkeyKey.value || DEFAULTS.hotkeyKey).trim().slice(0, 1);
  if (!key) {
    setStatus("Please pick a key for the hotkey.", "err");
    return;
  }
  const cfg = {
    hotkeyKey: key,
    hotkeyAlt: els.modAlt.checked,
    hotkeyShift: els.modShift.checked,
    hotkeyCtrl: els.modCtrl.checked,
    maxRecordSeconds: Math.max(5, Math.min(300, Number(els.maxRecordSeconds.value) || DEFAULTS.maxRecordSeconds)),
    fieldName: els.fieldName.value.trim() || DEFAULTS.fieldName,
    videoClass: els.videoClass.value.trim(),
    thumbWidth: Math.max(