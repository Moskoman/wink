"""
single_instance.py

Prevents two Wink processes from running at the same time -- see
wink.py's main(), which checks this before creating any window, tray
icon, or global hotkey. Running two instances was possible before this
existed, and genuinely dangerous: both would register the exact same
global hotkeys (the second registration doesn't fail, it just means
whichever process's hook fires first "wins" unpredictably), both could
try to drive independent ddagrab/WASAPI captures against the same
devices at once, and both would load/save the same config.json out from
under each other. None of that fails loudly -- it just produces
confusing, hard-to-reproduce misbehavior.

Two mechanisms working together:

1. A Windows named mutex (via ctypes -- no new dependency) as the
   actual gate: whichever process creates it first "owns" this Wink
   session. CreateMutexW on an already-existing name doesn't fail, it
   just tells you (via GetLastError() == ERROR_ALREADY_EXISTS) that
   you're not first. The mutex itself is never explicitly locked/
   waited on -- its mere existence is the signal, released
   automatically by Windows when the owning process exits (including a
   crash), so there's no stale-lock-file cleanup problem a PID-file-
   based approach would have.
2. A named pipe (multiprocessing.connection, stdlib only -- also no
   new dependency) as the "second instance, please focus the first
   one" channel. The winning instance runs a Listener on a background
   thread for its whole lifetime; a second instance that loses the
   mutex race connects as a Client, sends one "show" message, and
   exits immediately -- without ever creating a window, tray icon, or
   registering hotkeys, which is the actual chaos this is meant to
   prevent, not just an extra window on screen.

Deliberately session-scoped rather than "Global\\"-prefixed (which
would make the mutex/pipe visible across all users on the machine,
including over Remote Desktop) -- Wink's real use case is one person,
one desktop, and "Global\\" objects can need elevated privileges in
some multi-user/RDP configurations that would otherwise turn this into
a new way for Wink to fail to start.

No-ops everywhere on non-Windows (this project's own dev/test sandbox)
-- already_running is always False there, matching how the rest of
Wink already treats non-Windows as dev-only, never a real target (see
media.py's ffmpeg CREATE_NO_WINDOW handling, ffmpeg_capture.py's
Windows-only PyAudioWPatch import, etc. for the same pattern elsewhere).

Also no-ops when the WINK_DEV environment variable is set, regardless of
platform -- set by .vscode/launch.json's "Wink (dev)" config so pressing
F5 during UI work always launches a fresh instance rather than silently
focusing whatever debug run is still alive from last time (which is easy
to lose track of during fast back-and-forth iteration, and looks
identical to "F5 did nothing"). Deliberately narrow: this only skips
acquiring the mutex, so it can never accidentally suppress the real
protection in a packaged build.py .exe, which has no reason to ever set
WINK_DEV. Running two WINK_DEV instances at once means two sets of
global hotkeys/capture devices/config.json fighting each other -- exactly
what this guard exists to prevent in production -- so quit a stale dev
run before starting a new one if you're testing hotkeys or captures
specifically; it's a non-issue if you're just iterating on window/dialog
visuals.
"""

import ctypes
import logging
import os
import sys
import threading

logger = logging.getLogger("wink")

MUTEX_NAME = "WinkSingleInstanceMutex-f3a1c9e2"
PIPE_ADDRESS = r"\\.\pipe\WinkSingleInstance-f3a1c9e2"
ERROR_ALREADY_EXISTS = 183


class SingleInstanceGuard:
    """Construct exactly once, as early as possible in main() -- before
    config.load_config(), before WinkWindow(), before anything that a
    second, about-to-be-rejected instance shouldn't touch.
    .already_running tells the caller whether to call
    notify_existing_instance() and exit, or proceed normally (and, once
    a window exists, call start_listener())."""

    def __init__(self):
        self._mutex_handle = None
        self.already_running = False

        if os.environ.get("WINK_DEV"):
            logger.info("WINK_DEV is set -- skipping single-instance enforcement for this run.")
            return  # dev run via F5 -- see module docstring

        if sys.platform != "win32":
            return  # dev/test sandbox -- never actually enforced here

        kernel32 = ctypes.windll.kernel32
        self._mutex_handle = kernel32.CreateMutexW(None, False, MUTEX_NAME)
        self.already_running = (kernel32.GetLastError() == ERROR_ALREADY_EXISTS)

    def start_listener(self, on_show_requested):
        """Call once, only when already_running is False -- runs a
        background thread for the rest of the process's life, waiting
        for a second-instance launch to ask this one to come to front.
        on_show_requested is expected to be window.request_show, which
        is already thread-safe (it just pushes onto WinkWindow's own
        queue -- see window.py's _poll_queue) so this can call it
        directly from the listener thread without any extra locking.
        Daemon thread: no explicit shutdown needed, dies with the
        process like every other background thread in this app."""
        if sys.platform != "win32":
            return

        def _serve():
            from multiprocessing.connection import Listener

            while True:
                try:
                    with Listener(PIPE_ADDRESS, family="AF_PIPE") as listener:
                        with listener.accept() as conn:
                            msg = conn.recv()
                            if msg == "show":
                                logger.info("Another Wink launch was blocked -- focusing this window instead.")
                                on_show_requested()
                except Exception as e:
                    logger.warning("Single-instance listener error (continuing): %s", e)

        threading.Thread(target=_serve, daemon=True).start()

    def notify_existing_instance(self):
        """Call once, only when already_running is True -- tells the
        already-running instance to focus its window, then the caller
        should exit without doing anything else (no window, no tray
        icon, no hotkeys -- this process's entire job is done after
        this call). Best-effort: if this fails (e.g. the other process
        is mid-shutdown and its pipe is already gone), there's nothing
        more useful to do than exit anyway, which the caller does
        regardless of whether this succeeds."""
        if sys.platform != "win32":
            return
        try:
            from multiprocessing.connection import Client

            with Client(PIPE_ADDRESS, family="AF_PIPE") as conn:
                conn.send("show")
        except Exception as e:
            logger.warning("Could not notify the already-running Wink instance (exiting anyway): %s", e)

    def release(self):
        """Best-effort cleanup at normal shutdown. Not required for
        correctness -- Windows releases the mutex automatically when
        this process exits for any reason, including a crash -- but
        explicit is cheap and matches how the rest of Wink shuts things
        down (tray_icon.stop(), bundled_obs.stop(), etc. in wink.py's
        main())."""
        if self._mutex_handle:
            ctypes.windll.kernel32.CloseHandle(self._mutex_handle)
            self._mutex_handle = None
