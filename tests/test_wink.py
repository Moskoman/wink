"""
test_wink.py

Covers wink.py's register_hotkeys() -- the function this whole module was
refactored to pull out of main() for (see its docstring). Exercises it
against the FakeKeyboardModule installed by conftest.py: checks exactly
what gets registered (combo strings, suppress=True, press vs. release),
and that firing a registered combo actually starts/stops the right
Recorder mode.

Importing wink.py transitively imports window.py, which needs a real
tkinter (see conftest.py's docstring for why tkinter isn't stubbed) --
every test here starts with pytest.importorskip("tkinter") so the whole
file is quietly skipped wherever tkinter isn't available (this sandbox,
most headless CI), and runs for real on a developer's Windows machine.
"""

import logging

import pytest


class _SyncThread:
    """Stand-in for threading.Thread that runs its target immediately and
    synchronously instead of on a background thread. register_hotkeys'
    callbacks all do `threading.Thread(target=..., kwargs=..., daemon=True
    ).start()` specifically so a slow capture doesn't block the hotkey
    hook thread (see its docstring) -- fine for the real app, but it would
    make these tests racy (asserting on recorder calls before the
    background thread has necessarily run). Patching threading.Thread
    itself keeps register_hotkeys' actual code under test unchanged while
    making the callback's side effect happen deterministically, in-line,
    before .fire() returns."""

    def __init__(self, target=None, kwargs=None, daemon=None):
        self._target = target
        self._kwargs = kwargs or {}

    def start(self):
        self._target(**self._kwargs)


class FakeRecorder:
    def __init__(self):
        self.calls = []

    def start(self, mode=None):
        self.calls.append(("start", mode))

    def stop(self, mode=None):
        self.calls.append(("stop", mode))

    def capture_screenshot(self):
        self.calls.append(("screenshot",))


class FakeFfmpegCapture:
    """Stands in for ffmpeg_capture.FfmpegAvCapture -- unlike FakeRecorder,
    start()/stop() take no `mode` argument (there's only one capture mode
    on this experimental path)."""

    def __init__(self):
        self.calls = []

    def start(self):
        self.calls.append(("start",))

    def stop(self):
        self.calls.append(("stop",))


def _make_cfg():
    return {
        "hotkey_video": {"ctrl": True, "shift": True, "alt": False, "key": "x"},
        "hotkey_audio": {"ctrl": True, "shift": True, "alt": False, "key": "a"},
        "hotkey_everything": {"ctrl": True, "shift": True, "alt": False, "key": "e"},
        "hotkey_screenshot": {"ctrl": True, "shift": True, "alt": False, "key": "s"},
        "hotkey_test_ffmpeg": {"ctrl": True, "shift": True, "alt": False, "key": "f"},
    }


@pytest.fixture
def wink_module(monkeypatch):
    pytest.importorskip("tkinter")
    import wink
    monkeypatch.setattr(wink.threading, "Thread", _SyncThread)
    wink.keyboard.reset()
    return wink


def test_register_hotkeys_registers_press_and_release_for_all_four_combos(wink_module):
    cfg = _make_cfg()
    recorder = FakeRecorder()
    logger = logging.getLogger("test_wink")

    wink_module.register_hotkeys(cfg, recorder, logger)

    kb = wink_module.keyboard
    combos_seen = {(hotkey, tor) for hotkey, callback, suppress, tor in kb.add_hotkey_calls}
    expected_combos = {
        wink_module._hotkey_combo_string(cfg["hotkey_video"]),
        wink_module._hotkey_combo_string(cfg["hotkey_audio"]),
        wink_module._hotkey_combo_string(cfg["hotkey_everything"]),
        wink_module._hotkey_combo_string(cfg["hotkey_screenshot"]),
    }
    # Every configured combo gets both a press (trigger_on_release=False)
    # and a release (trigger_on_release=True) registration.
    for combo in expected_combos:
        assert (combo, False) in combos_seen
        assert (combo, True) in combos_seen
    # 4 hotkeys x 2 (press + release) = 8 registrations.
    assert len(kb.add_hotkey_calls) == 8


def test_register_hotkeys_registers_everything_with_suppress_true(wink_module):
    cfg = _make_cfg()
    recorder = FakeRecorder()
    logger = logging.getLogger("test_wink")

    wink_module.register_hotkeys(cfg, recorder, logger)

    kb = wink_module.keyboard
    assert kb.add_hotkey_calls  # sanity: something got registered
    assert all(suppress is True for _, _, suppress, _ in kb.add_hotkey_calls)


def test_register_hotkeys_unhooks_before_reregistering(wink_module):
    cfg = _make_cfg()
    recorder = FakeRecorder()
    logger = logging.getLogger("test_wink")

    wink_module.register_hotkeys(cfg, recorder, logger)
    wink_module.register_hotkeys(cfg, recorder, logger)

    kb = wink_module.keyboard
    assert kb.unhook_all_call_count == 2
    # Second call's unhook cleared the first call's registrations, so only
    # the second registration's 8 entries remain.
    assert len(kb.add_hotkey_calls) == 8


def test_pressing_video_combo_starts_recorder_in_video_mode(wink_module):
    cfg = _make_cfg()
    recorder = FakeRecorder()
    logger = logging.getLogger("test_wink")

    wink_module.register_hotkeys(cfg, recorder, logger)
    combo = wink_module._hotkey_combo_string(cfg["hotkey_video"])
    wink_module.keyboard.fire(combo, trigger_on_release=False)

    assert recorder.calls == [("start", "video")]


def test_releasing_video_combo_stops_recorder_in_video_mode(wink_module):
    cfg = _make_cfg()
    recorder = FakeRecorder()
    logger = logging.getLogger("test_wink")

    wink_module.register_hotkeys(cfg, recorder, logger)
    combo = wink_module._hotkey_combo_string(cfg["hotkey_video"])
    wink_module.keyboard.fire(combo, trigger_on_release=False)
    wink_module.keyboard.fire(combo, trigger_on_release=True)

    assert recorder.calls == [("start", "video"), ("stop", "video")]


def test_pressing_audio_and_everything_combos_use_their_own_modes(wink_module):
    cfg = _make_cfg()
    recorder = FakeRecorder()
    logger = logging.getLogger("test_wink")

    wink_module.register_hotkeys(cfg, recorder, logger)
    wink_module.keyboard.fire(wink_module._hotkey_combo_string(cfg["hotkey_audio"]), trigger_on_release=False)
    wink_module.keyboard.fire(wink_module._hotkey_combo_string(cfg["hotkey_everything"]), trigger_on_release=False)

    assert ("start", "audio") in recorder.calls
    assert ("start", "everything") in recorder.calls


def test_screenshot_combo_press_triggers_capture_and_is_debounced(wink_module):
    cfg = _make_cfg()
    recorder = FakeRecorder()
    logger = logging.getLogger("test_wink")

    wink_module.register_hotkeys(cfg, recorder, logger)
    combo = wink_module._hotkey_combo_string(cfg["hotkey_screenshot"])

    # Simulate OS key-repeat firing the press callback again before the
    # matching release -- must only capture once (see register_hotkeys'
    # docstring: screenshot_state["down"] guard).
    wink_module.keyboard.fire(combo, trigger_on_release=False)
    wink_module.keyboard.fire(combo, trigger_on_release=False)

    assert recorder.calls == [("screenshot",)]


def test_screenshot_combo_release_resets_debounce_for_next_press(wink_module):
    cfg = _make_cfg()
    recorder = FakeRecorder()
    logger = logging.getLogger("test_wink")

    wink_module.register_hotkeys(cfg, recorder, logger)
    combo = wink_module._hotkey_combo_string(cfg["hotkey_screenshot"])

    wink_module.keyboard.fire(combo, trigger_on_release=False)
    wink_module.keyboard.fire(combo, trigger_on_release=True)
    wink_module.keyboard.fire(combo, trigger_on_release=False)

    assert recorder.calls == [("screenshot",), ("screenshot",)]


def test_hotkey_combo_string_matches_expected_format():
    pytest.importorskip("tkinter")
    import wink
    hk = {"ctrl": True, "shift": True, "alt": False, "key": "x"}
    assert wink._hotkey_combo_string(hk) == "ctrl+shift+x"


def test_hotkey_combo_string_omits_unheld_modifiers():
    pytest.importorskip("tkinter")
    import wink
    hk = {"ctrl": False, "shift": False, "alt": True, "key": "f9"}
    assert wink._hotkey_combo_string(hk) == "alt+f9"


# ---------------------------------------------------------------------------
# ffmpeg_test_capture -- the experimental 5th hotkey (see wink.py's
# register_hotkeys and ffmpeg_capture.FfmpegAvCapture). Kept separate from
# recorder/OBS-driven modes above: it's an optional keyword-only parameter
# that defaults to None, so passing nothing must leave the other four
# hotkeys' behavior completely unchanged (backward compatibility).
# ---------------------------------------------------------------------------

def test_register_hotkeys_omits_ffmpeg_test_combo_when_capture_is_none(wink_module):
    cfg = _make_cfg()
    recorder = FakeRecorder()
    logger = logging.getLogger("test_wink")

    wink_module.register_hotkeys(cfg, recorder, logger)  # ffmpeg_test_capture defaults to None

    kb = wink_module.keyboard
    ffmpeg_combo = wink_module._hotkey_combo_string(cfg["hotkey_test_ffmpeg"])
    combos_seen = {hotkey for hotkey, callback, suppress, tor in kb.add_hotkey_calls}
    assert ffmpeg_combo not in combos_seen
    # Still just the original 4 hotkeys x 2 (press + release) = 8.
    assert len(kb.add_hotkey_calls) == 8


def test_register_hotkeys_registers_ffmpeg_test_combo_when_capture_given(wink_module):
    cfg = _make_cfg()
    recorder = FakeRecorder()
    logger = logging.getLogger("test_wink")
    ffmpeg_capture = FakeFfmpegCapture()

    wink_module.register_hotkeys(cfg, recorder, logger, ffmpeg_test_capture=ffmpeg_capture)

    kb = wink_module.keyboard
    ffmpeg_combo = wink_module._hotkey_combo_string(cfg["hotkey_test_ffmpeg"])
    combos_seen = {(hotkey, suppress, tor) for hotkey, callback, suppress, tor in kb.add_hotkey_calls}
    assert (ffmpeg_combo, True, False) in combos_seen  # press, suppress=True
    assert (ffmpeg_combo, True, True) in combos_seen   # release, suppress=True
    # Original 4 hotkeys' 8 registrations, plus 2 more for this one.
    assert len(kb.add_hotkey_calls) == 10


def test_pressing_and_releasing_ffmpeg_test_combo_starts_and_stops_capture(wink_module):
    cfg = _make_cfg()
    recorder = FakeRecorder()
    logger = logging.getLogger("test_wink")
    ffmpeg_capture = FakeFfmpegCapture()

    wink_module.register_hotkeys(cfg, recorder, logger, ffmpeg_test_capture=ffmpeg_capture)
    combo = wink_module._hotkey_combo_string(cfg["hotkey_test_ffmpeg"])
    wink_module.keyboard.fire(combo, trigger_on_release=False)
    wink_module.keyboard.fire(combo, trigger_on_release=True)

    assert ffmpeg_capture.calls == [("start",), ("stop",)]
    # This hotkey is fully independent of the recorder -- pressing it must
    # never touch the OBS-based Recorder.
    assert recorder.calls == []
