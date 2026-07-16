"""
conftest.py

Shared pytest setup for Wink's test suite.

Two things happen here, both deliberate:

1. wink/ is added to sys.path so test files can `import anki_client`,
   `import ffmpeg_capture`, etc. directly, matching how the app itself
   imports these modules (flat, no package prefix -- see wink.py's own
   imports).

2. keyboard is replaced with a lightweight fake BEFORE any test file
   imports wink.py. This is not a sandbox workaround -- it's a
   deliberate design choice so the suite stays runnable in a plain CI
   container without a real keyboard hook available, the same way a
   unit test for a database client shouldn't require a live database.
   Tests that need to verify real interaction with `keyboard`'s actual
   runtime behavior (does add_hotkey's suppression really work) are
   exactly the kind of thing that can't be meaningfully unit-tested
   anyway -- that needs a real Windows machine, which is what manual
   testing after each release is still for. What CAN be verified here is
   Wink's OWN logic: does it call `keyboard` with the right arguments,
   does it react correctly to what fires.

   (obsws_python's fake was removed along with obs_client.py -- see
   archive/obs-integration/ -- once OBS was replaced entirely by
   ffmpeg_capture.py's ddagrab+PyAudioWPatch Recorder.)

   See FakeKeyboardModule below; tests/test_wink.py asserts on exactly
   what gets registered through it.

tkinter is NOT stubbed here. window.py (and, transitively, wink.py,
which imports it) genuinely needs real Tk to do anything meaningful, and
faking enough of Tk's widget API to make window.py importable would be a
lot of fragile surface area for very little confidence gained -- Tk
widget behavior itself can't be meaningfully unit-tested without a real
display anyway. Tests that need to import wink.py/window.py guard
themselves with `pytest.importorskip("tkinter")` and are simply skipped
wherever tkinter isn't available (this sandbox, most headless CI
containers) -- they run for real on a developer's Windows machine, which
has tkinter bundled with the standard Python installer. This is a known,
intentional gap: window.py's actual widget behavior is only ever verified
by hand, same as it always has been.
"""

import sys
import types
from pathlib import Path

WINK_DIR = Path(__file__).resolve().parent.parent / "wink"
if str(WINK_DIR) not in sys.path:
    sys.path.insert(0, str(WINK_DIR))


class FakeKeyboardModule(types.ModuleType):
    """Stand-in for the `keyboard` package, capable enough for
    tests/test_wink.py to assert on exactly what register_hotkeys()
    registers. Records every add_hotkey() call (combo string, the
    callback, suppress, trigger_on_release) so a test can inspect them
    directly, and lets a test manually fire a registered callback (as if
    the hotkey had actually been pressed) via fire(combo,
    trigger_on_release) without needing real OS-level key hooks."""

    def __init__(self):
        super().__init__("keyboard")
        self.add_hotkey_calls = []  # [(combo, callback, suppress, trigger_on_release), ...]
        self.unhook_all_call_count = 0

    def add_hotkey(self, hotkey, callback, args=(), suppress=False, timeout=1, trigger_on_release=False):
        self.add_hotkey_calls.append((hotkey, callback, suppress, trigger_on_release))
        return callback

    def unhook_all(self):
        self.unhook_all_call_count += 1
        self.add_hotkey_calls = []

    def is_pressed(self, key):  # pragma: no cover -- only the old on_press_key path used this
        return False

    def reset(self):
        self.add_hotkey_calls = []
        self.unhook_all_call_count = 0

    def fire(self, combo, trigger_on_release):
        """Test helper (not part of the real keyboard API): invokes every
        registered callback matching this combo + press/release phase,
        as if that physical key combo had just been pressed or released."""
        for hotkey, callback, suppress, tor in self.add_hotkey_calls:
            if hotkey == combo and tor == trigger_on_release:
                callback()


def _install_keyboard_stub():
    sys.modules["keyboard"] = FakeKeyboardModule()


_install_keyboard_stub()
