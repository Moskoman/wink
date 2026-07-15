# Wink

Video, audio, and screenshot capture into Anki, driven by OBS. Runs windowed
(dark themed, fully custom title bar) with a system tray icon (status + quick
access when minimized), an in-app settings screen (including one-click OBS
auto-detect), and a "last card modified" panel with a live thumbnail. See
[wink/README.md](wink/README.md) for what it does and how it works,
[wink/INSTALLATION.md](wink/INSTALLATION.md) to set it up (including
building a standalone `Wink.exe`), and
[wink/TROUBLESHOOTING.md](wink/TROUBLESHOOTING.md) if something's not working.

Current version: **Wink 0.204** -- adds separate Video/Audio/Screenshot
hotkeys (video capture also extracts and attaches audio automatically), a
screenshot hotkey that becomes the card's new poster image, OBS
host/port/password auto-detection, a redesigned last-card panel with a
thumbnail preview, and a fully custom (non-native) window frame.

Want `Wink.exe` to rebuild itself after every commit? Run `python
install_hooks.py` once (see wink/INSTALLATION.md step 9).

`archive/` holds an earlier browser-extension prototype (capture via
`captureStream()`, no OBS required) that isn't under active development —
it's excluded from version control for now while the project focuses on the
OBS-based capture path and growing the windowed/tray app.
