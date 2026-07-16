# Wink

Video, audio, and screenshot capture into Anki. Runs windowed (dark themed,
fully custom title bar) with a system tray icon (status + quick access when
minimized), an in-app settings screen, and a "last card modified" panel with
a live thumbnail. See [wink/README.md](wink/README.md) for what it does and
how it works, [wink/INSTALLATION.md](wink/INSTALLATION.md) to set it up
(including building a standalone `Wink.exe`), and
[wink/TROUBLESHOOTING.md](wink/TROUBLESHOOTING.md) if something's not
working.

Current version: **Wink 0.219** — captures video via **ddagrab** (GPU-based
Desktop Duplication, driven directly by ffmpeg) and audio via
**PyAudioWPatch** (WASAPI loopback), with no external recording application
involved at all. Four independent hotkeys: Video, Audio, Everything (video +
audio + a later-frame poster, in one press), and an instant Screenshot that
works even mid-recording. An earlier version drove OBS Studio as an external
recording engine over its WebSocket API; that dependency has been removed
entirely — see [wink/README.md](wink/README.md) and
`archive/obs-integration/` for what changed and why.

Want `Wink.exe` to rebuild itself after every commit? Run `python
install_hooks.py` once (see wink/INSTALLATION.md step 6).

`archive/` holds retired components that aren't under active development —
an earlier browser-extension prototype (capture via `captureStream()`, no
external recorder required, but DRM sites just come out black) and the
OBS-based capture path this version replaced. Both are excluded from version
control (see `.gitignore`) while the project focuses on the current
ddagrab/PyAudioWPatch-based capture path.
