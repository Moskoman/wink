# Wink Onboarding — Deliverable Roadmap

First-run setup that walks a new user from "just installed Wink" to
"captured my first card," inside the **same window** as the main app,
with an **absolutely seamless** hand-off to the main tab.

Branch: `feature/onboarding` (off `develop`).

---

## Design principles (the non-negotiables)

- **Same window, always.** Onboarding is *not* a separate window. It's a
  set of pages inside the existing app shell (frame, title bar, drop
  shadow, tray). Same dimensions, same colors, same position.
- **Seamless Done → Main.** The frame and title bar never move; only the
  content region crossfades from the last onboarding step to the main
  tab. No window swap, no flash, no reposition.
- **Reuse everything.** Design tokens, `animations.py`, `theme.py`,
  `icons.py`, the `HotkeyButton`, and the monitor picker are all reused —
  onboarding must look like it was always part of Wink.
- **Lightweight state machine.** An explicit step enum + a controller
  (the pattern `main_window._on_state` already uses), not `QStateMachine`,
  unless branching gets genuinely hierarchical.
- **Trust-first for system actions.** Detect silently; auto-create the
  Anki note type / deck / sample card silently (safe, via AnkiConnect);
  but keep installing Anki and installing AnkiConnect as *consented*,
  one-click steps rather than silent injections (AV / SmartScreen /
  licensing reasons — see the earlier discussion).

---

## The flow (top level, in order)

1. **Welcome**
2. **Anki** — detect install → (help install) → detect AnkiConnect →
   (help install) → connection check
3. **Monitor Check** — *only if the user has more than one monitor*
   (reuses the picker)
4. **Note Type setup** — create the Wink note type (or adopt an existing
   one)
5. **Fields** — confirm / remap which Anki fields Wink writes to
6. **Shortcuts** — set the capture hotkeys
7. **Done** — celebratory beat, then the seamless transition into Main

Substates (e.g. the Anki step's checking / not-installed / closed /
ready) are deliberately deferred — mapped per step in Phase 3.

---

## Phases

### Phase 0 — Shell refactor (foundations, invisible)
Make the app shell host a switchable root, so onboarding and main are
peers inside one window.

- Extract the frame / title bar / tray / drop shadow into a container
  that owns a **root `QStackedWidget`**.
- Make the current main content **one page** of that root stack.
- Add a `config` flag `onboarding_complete` (default `False`) and
  first-run detection.
- Dev switch to force onboarding on/off (env var) for iterating.
- **Exit check:** app looks and behaves *identically* to today. Pure
  refactor, zero visible change.

### Phase 1 — Onboarding framework (no real steps yet)
The reusable skeleton the seven steps plug into.

- `OnboardingFlow` widget = inner `QStackedWidget` of step pages.
- `OnboardingStep` base class (title, body slot, Back/Next contract,
  `on_enter` / `can_advance`).
- Shared chrome: progress indicator + Back / Next (or Continue), styled
  from tokens; title bar stays the app title bar.
- **Transitions:** crossfade (or slide) between steps, and the
  **seamless Done → Main crossfade** on the root stack.
- Two or three placeholder steps to validate flow + transitions end to
  end.
- **Exit check:** you can click through dummy steps and land on the real
  main tab with no visual seam.

### Phase 2 — Anki integration backend (logic only, no UI)
A testable `anki_setup` module the steps call — no widgets here.

- **Detect Anki:** AnkiConnect ping → data dir (`%APPDATA%\Anki2`) →
  registry / exe path.
- **Detect AnkiConnect:** version ping on `127.0.0.1:8765`.
- **Create note type** (`createModel`: fields + card templates + CSS),
  **create deck**, **add a sample note**.
- **Read field names** (`modelFieldNames`) for the Fields step.
- **AnkiConnect install helper:** clipboard the add-on code `2055492159`
  (+ the vendored-inject option, flagged as a decision).
- **Anki install (optional):** download the official installer, silent
  flags — **research-gated** (verify current installer type/flags before
  building; per-user install to avoid UAC).
- Unit tests with AnkiConnect stubbed, same style as the existing suite.

### Phase 3 — The step screens (one per flow item)
Each screen = a real page wired to the Phase 2 backend, with its own
substates.

- **Welcome** — brand, one-line pitch, Continue.
- **Anki** — the heavy one: checking / not installed (install helper) /
  installed-but-closed / running-without-AnkiConnect (install helper) /
  ready. Live re-check.
- **Monitor Check** — shown only if `>1` screen; reuse the picker,
  writes `capture_monitor`.
- **Note Type setup** — create the Wink note type, or pick an existing
  model.
- **Fields** — dropdowns populated from `modelFieldNames`; confirm or
  remap; writes the `anki_*_field` config.
- **Shortcuts** — reuse `HotkeyButton`; set the four hotkeys.
- **Done** — checkmark / wink beat, then trigger the seamless transition.

### Phase 4 — Wiring, persistence & gating
- Set `onboarding_complete = True` at Done; skip onboarding on later
  launches.
- Launch logic in `wink.py`: first run → onboarding page; otherwise →
  main page.
- "Re-run setup" entry point (Settings or Help).
- Edge cases: user quits mid-onboarding (resume where left off?); Anki
  goes offline after setup; user has no monitors-plural (skip step 3).
- Decide whether the main app is usable before onboarding completes, or
  gated until Anki is ready.

### Phase 5 — Polish & QA
- Transition timing / easing, copy pass, empty/again states.
- **First-run QA matrix:** no Anki / Anki closed / Anki without
  AnkiConnect / fully ready × single vs multi monitor.
- Verify the Done → Main hand-off is truly seamless (record it).
- Docs: README / INSTALLATION first-run section.
- Merge `feature/onboarding` → `develop` → `main`.

---

## Open decisions (resolve as we reach them)

- **AnkiConnect install:** silent inject into `addons21\` vs one-click
  (clipboard code + restart). *Leaning one-click* for trust/licensing.
- **Anki auto-install:** offer silent download+install, or just link and
  guide? *Leaning guided*, pending installer-flag research.
- **Note Type vs Fields:** if we auto-create the Wink note type, Fields
  becomes confirm-or-remap, not a blank form. Decide the default path
  (Wink note type) vs "use my own model."
- **Gating:** can the user reach the main tab before Anki is ready, or is
  it locked until setup completes?
- **Resume:** does a half-finished onboarding resume, or restart?

---

## Dependencies & reuse

- Shell refactor (Phase 0) blocks everything else.
- Phase 2 backend blocks the Anki / Note Type / Fields steps (Phase 3).
- Reuses: `design_tokens`, `animations` (Typing, Pulse, glow, transitions),
  `theme`, `icons`, `HotkeyButton` (settings), `MonitorPicker`,
  `anki_client` (existing AnkiConnect calls).

## Suggested build order

Phase 0 → Phase 1 → Phase 2 (backend, in parallel-friendly) → Phase 3
(step by step, easiest first: Welcome, Done, Shortcuts, Monitor, then
Anki / Note Type / Fields) → Phase 4 → Phase 5.
