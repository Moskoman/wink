"""
test_single_instance.py

Covers single_instance.SingleInstanceGuard's non-Windows no-op path --
the only part of this module meaningfully testable without a real
Windows machine. A named mutex and a named pipe (multiprocessing's
family="AF_PIPE") are both Windows-only concepts; see this module's own
docstring for the full design. The actual enforcement -- does launching
Wink a second time really get blocked, does the first window really get
focused -- needs manual verification on Windows, same as ddagrab/WASAPI
loopback capture already does (see conftest.py's docstring for the
general philosophy here).
"""

import single_instance


def test_guard_is_a_noop_off_windows(monkeypatch):
    monkeypatch.setattr(single_instance.sys, "platform", "linux")
    guard = single_instance.SingleInstanceGuard()

    assert guard.already_running is False
    assert guard._mutex_handle is None

    # None of these should touch a real mutex/pipe, or raise, off Windows.
    calls = []
    guard.start_listener(lambda: calls.append("shown"))
    guard.notify_existing_instance()
    guard.release()

    assert calls == []


def test_guard_checks_platform_at_construction_time(monkeypatch):
    # Constructing the guard is what decides already_running -- confirms
    # the platform check happens in __init__, not lazily in some other
    # method, so callers can trust already_running immediately after
    # construction (main() branches on it right away).
    monkeypatch.setattr(single_instance.sys, "platform", "win32")

    class _FakeKernel32:
        def CreateMutexW(self, *args):
            return 12345

        def GetLastError(self):
            return single_instance.ERROR_ALREADY_EXISTS

    class _FakeCtypes:
        windll = type("windll", (), {"kernel32": _FakeKernel32()})()

    monkeypatch.setattr(single_instance, "ctypes", _FakeCtypes())
    guard = single_instance.SingleInstanceGuard()

    assert guard.already_running is True
    assert guard._mutex_handle == 12345
