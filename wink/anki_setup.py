"""
anki_setup.py

First-run setup helpers for Anki -- detection + the silent, supported
"inject via AnkiConnect" actions (create the Wink note type, a deck, and
a sample card; read field names). Logic only, no UI -- the onboarding
step screens call into this.

What's SAFE and silent here (all via AnkiConnect while Anki runs):
creating a note type, a deck, notes, and reading model info. What's
deliberately NOT here (kept as consented, one-click user actions, see
ONBOARDING_ROADMAP.md): installing Anki itself, and installing the
AnkiConnect add-on. For AnkiConnect we expose its add-on code so the UI
can copy it to the clipboard and guide the paste-and-restart.
"""

import logging
import os

import anki_client

logger = logging.getLogger("wink")

# AnkiConnect's add-on code (Tools > Add-ons > Get Add-ons > paste).
ANKICONNECT_ADDON_CODE = "2055492159"

# Wink's own note type + deck, created for users who don't already have a
# suitable one. Field names line up with config.py's anki_*_field defaults.
WINK_MODEL_NAME = "Wink"
WINK_DECK_NAME = "Wink"
WINK_FIELDS = ["Word", "Video", "VideoPoster", "Picture", "Audio"]

_CARD_FRONT = "{{Word}}"
_CARD_BACK = (
    "{{FrontSide}}\n<hr id=answer>\n"
    "{{Picture}}\n{{Video}}\n{{Audio}}"
)
_CARD_CSS = (
    ".card { font-family: 'Segoe UI', Arial, sans-serif; font-size: 20px;"
    " text-align: center; color: #f0f2f4; background: #1c1c1c; }"
)


# ---------------------------------------------------------------------------
# Detection
# ---------------------------------------------------------------------------

def ping_ankiconnect(url: str, timeout: float = 2.0):
    """Return (ok, version) -- ok=True and the AnkiConnect protocol version
    if it answers, else (False, None). Never raises."""
    try:
        version = anki_client.anki_connect(url, "version")
        return True, version
    except Exception as e:
        logger.debug("AnkiConnect ping failed: %s", e)
        return False, None


def anki_data_dir() -> str:
    """The Anki2 profile directory (exists once Anki has been run at least
    once). Windows: %APPDATA%\\Anki2. Falls back to ~ elsewhere."""
    base = os.environ.get("APPDATA") or os.path.expanduser("~")
    return os.path.join(base, "Anki2")


def anki_data_present() -> bool:
    return os.path.isdir(anki_data_dir())


def find_anki_executable():
    """Best-effort path to anki.exe (Windows). Checks the common install
    locations and the registry uninstall key; returns None if not found."""
    candidates = [
        os.path.join(os.environ.get("PROGRAMFILES", r"C:\Program Files"), "Anki", "anki.exe"),
        os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs", "Anki", "anki.exe"),
    ]
    for path in candidates:
        if path and os.path.isfile(path):
            return path
    try:
        import winreg  # Windows-only

        for root in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
            try:
                with winreg.OpenKey(root, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\Anki") as k:
                    loc, _ = winreg.QueryValueEx(k, "InstallLocation")
                    exe = os.path.join(loc, "anki.exe")
                    if os.path.isfile(exe):
                        return exe
            except OSError:
                continue
    except Exception:
        pass
    return None


def detect(url: str) -> dict:
    """A snapshot of the Anki situation for the onboarding Anki step.

    Returns keys:
      ankiconnect  -- bool, AnkiConnect answered
      version      -- int|None, its protocol version
      data_present -- bool, %APPDATA%\\Anki2 exists (installed & run)
      exe          -- str|None, path to anki.exe if found
      installed    -- bool, data_present or exe found
      state        -- one of: "ready" | "no_ankiconnect" | "closed" |
                      "not_installed"
    """
    ok, version = ping_ankiconnect(url)
    data = anki_data_present()
    exe = find_anki_executable()
    installed = data or bool(exe)
    if ok:
        state = "ready"
    elif installed:
        # Installed but AnkiConnect didn't answer: either Anki is closed
        # or the add-on isn't installed. We can't tell those apart without
        # launching Anki, so the UI treats both as "get AnkiConnect
        # running" with a re-check.
        state = "no_ankiconnect"
    else:
        state = "not_installed"
    return {
        "ankiconnect": ok, "version": version, "data_present": data,
        "exe": exe, "installed": installed, "state": state,
    }


# ---------------------------------------------------------------------------
# Injection (silent, via AnkiConnect) -- note type, deck, sample note
# ---------------------------------------------------------------------------

def model_names(url: str) -> list:
    return anki_client.anki_connect(url, "modelNames") or []


def deck_names(url: str) -> list:
    return anki_client.anki_connect(url, "deckNames") or []


def model_field_names(url: str, model: str) -> list:
    return anki_client.anki_connect(url, "modelFieldNames", modelName=model) or []


def ensure_wink_model(url: str) -> bool:
    """Create the Wink note type if it isn't there. Returns True if it was
    created, False if it already existed."""
    if WINK_MODEL_NAME in model_names(url):
        return False
    anki_client.anki_connect(
        url, "createModel",
        modelName=WINK_MODEL_NAME,
        inOrderFields=WINK_FIELDS,
        css=_CARD_CSS,
        cardTemplates=[{"Name": "Card 1", "Front": _CARD_FRONT, "Back": _CARD_BACK}],
    )
    logger.info("Created Anki note type %r.", WINK_MODEL_NAME)
    return True


def ensure_wink_deck(url: str) -> bool:
    if WINK_DECK_NAME in deck_names(url):
        return False
    anki_client.anki_connect(url, "createDeck", deck=WINK_DECK_NAME)
    logger.info("Created Anki deck %r.", WINK_DECK_NAME)
    return True


def add_sample_note(url: str) -> bool:
    """Add one sample note so the user immediately has a working Wink card
    to capture into. Best-effort: a duplicate is fine to skip."""
    try:
        anki_client.anki_connect(
            url, "addNote",
            note={
                "deckName": WINK_DECK_NAME,
                "modelName": WINK_MODEL_NAME,
                "fields": {"Word": " 食べる ", "Video": "", "VideoPoster": "",
                           "Picture": "", "Audio": ""},
                "options": {"allowDuplicate": False},
                "tags": ["wink", "wink-sample"],
            },
        )
        return True
    except Exception as e:
        logger.info("Sample note not added (probably already present): %s", e)
        return False


def ensure_wink_setup(url: str) -> dict:
    """Idempotent: make sure the Wink deck + note type exist and there's a
    sample card. Returns a small summary of what happened."""
    model_created = ensure_wink_model(url)
    deck_created = ensure_wink_deck(url)
    sample_added = add_sample_note(url)
    return {"model_created": model_created, "deck_created": deck_created,
            "sample_added": sample_added, "model": WINK_MODEL_NAME,
            "deck": WINK_DECK_NAME, "fields": list(WINK_FIELDS)}
