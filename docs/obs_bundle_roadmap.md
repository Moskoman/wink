# OBS Optional Bundle -- roadmap

Context: Wink currently requires the user to install and configure OBS
themselves (host/port/password in Settings, "Detect from OBS"). This
roadmap adds a second, optional path -- a portable copy of OBS that Wink
downloads, manages, and runs invisibly on the user's behalf -- so someone
without OBS already installed never has to deal with it directly.

Both paths converge on the same downstream code: `obs_client.py`'s
`Recorder` already just takes a host/port/password and connects. "Use my
own OBS install" and "let Wink manage one for me" are two different
*sources* for those three values, not two different code paths through
the rest of the app. Hotkeys, capture states, and the Recorder class
itself don't change either way.

Decided: users choose between the two modes from Settings (not an
automatic first-run wizard -- that's deferred, see below). WebSocket
host/port/password fields are shown only in "own install" mode; hidden
entirely in "Bundle" mode, where Wink owns those values itself.

## Phases

| Phase | Task | Description | Est. effort |
|---|---|---|---|
| 1 | Detection logic | Extend the existing `_detect_obs_settings()` to also report *whether OBS is installed at all* (not just WebSocket-configured), so the Settings toggle has something sensible to default to | 1 day |
| 2 | Settings UI toggle | Add "Use my own OBS install" vs "Let Wink manage OBS" to Settings. Own-install mode shows the current host/port/password fields + Detect button, unchanged. Bundle mode hides them entirely | 1-2 days |
| 3 | On-demand download + unzip | When Bundle mode is first selected, fetch OBS's official portable Windows zip from their GitHub releases, unzip into a Wink-managed folder, with a "Setting up OBS..." progress indicator during the ~300-500MB download | 2-3 days |
| 4 | Process lifecycle management | Launch `obs64.exe` hidden with `--portable --minimize-to-tray --websocket_port --websocket_password` (Wink-generated password) on startup when Bundle mode is active; poll until the port's live before connecting; clean shutdown on quit; handle a stray already-running instance | 2-3 days |
| 5 | Wire into existing Recorder | Feed the bundle's `localhost` + Wink-generated port/password into `obs_client.py`'s existing connection logic -- no changes needed there, it already just takes host/port/password | ~0.5 day, mostly verification |
| 6 | Testing / polish | Fresh machine with no OBS pre-installed, end to end; switching Bundle <-> own-install mid-use; antivirus/SmartScreen friction check on the downloaded zip; multi-monitor sanity check | 2-3 days |
| -- deferred | First-run detection wizard | Auto-suggest Bundle vs own-install on Wink's very first launch based on detection -- deferred, not in this pass | TBD, later |

Phases 1-6 total: roughly 9-13 days (~2-2.5 weeks).

## Background: why this approach over the alternatives

Considered and ruled out during discussion (see chat history for full
reasoning):

- **Native capture rewrite** (Windows Graphics Capture / DXGI Desktop
  Duplication + WASAPI loopback, dropping OBS entirely): technically
  feasible -- the DRM-bypass capability Wink relies on comes from Windows'
  own capture APIs, not from anything unique to OBS's code -- but a full
  rewrite of the capture/lifecycle/state layer that OBS currently
  provides, estimated at 3-5 weeks for something genuinely
  production-ready, or ~2-3 weeks even with the DRM requirement dropped
  entirely (the complexity is mostly in start/stop lifecycle, audio sync,
  and cross-machine testing, not the capture API call itself).
- **ffmpeg's `ddagrab` filter** as a capture source: real and useful (a
  DXGI Desktop Duplication capture built into ffmpeg, which Wink already
  bundles), and would remove the need to write raw capture bindings --
  but only captures a whole monitor output (not an arbitrary window) and
  doesn't reduce the surrounding lifecycle/state-machine work, so it
  shaves time off a native rewrite without changing its order of
  magnitude.
- **Embedding libobs directly** (as Streamlabs did via `obs-studio-node`):
  real prior art, but even that project runs libobs in its own isolated
  process talked to over custom IPC, not literally in the host app's own
  process -- and it's Node.js/Electron-specific tooling with no Python
  equivalent, so Wink would be writing its own ctypes bindings to
  libobs's C API from scratch. More work than the native rewrite, not
  less.
- **Bundling portable OBS and auto-launching it** (this roadmap): reuses
  100% of Wink's existing, working, tested OBS integration -- zero
  rewrite of capture logic. OBS supports the exact CLI flags needed
  (`--portable`, `--minimize-to-tray`, `--websocket_port`,
  `--websocket_password`) to run invisibly with Wink-generated
  connection details. Two separate, unmodified programs communicating
  only over local IPC is also a meaningfully safer licensing position
  than linking libobs into Wink's own process (GPLv2's "mere
  aggregation" territory rather than a combined work) -- not legal
  advice, just the relevant distinction to be aware of.
