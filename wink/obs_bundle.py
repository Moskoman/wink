"""
obs_bundle.py

Manages a Wink-launched, bundled copy of portable OBS Studio -- the
"Bundle" path from Settings' OBS connection mode toggle (the alternative
being a user's own OBS install, which keeps using obs_client.py's
existing host/port/password fields directly, completely unchanged). See
docs/obs_bundle_roadmap.md for the full plan this is one phase of.

Scope of this module: process lifecycle only -- launch, readiness,
clean shutdown. Downloading/unpacking the portable OBS build itself is a
separate, not-yet-built piece (roadmap Phase 3); this module just needs
BUNDLE_DIR to already contain an unpacked portable OBS build to work
with, so the two pieces can be built and tested independently.
find_bundled_obs_exe() returning None is exactly that "not downloaded
yet" state, and callers should treat it the same as "Bundle mode isn't
available yet" rather than as an error.

Lifecycle model: one bundled OBS process per Wink run, fully owned by
Wink. start() always launches a fresh instance (after cleaning up any
stale one left behind by an unclean previous exit, e.g. Wink crashing)
rather than trying to find and reuse a still-running instance across
separate Wink sessions -- simpler and far more predictable than the
alternative, at the cost of a few extra seconds on every Wink startup
while OBS itself boots.

Known limitation: OBS's own window briefly appears before
--minimize-to-tray takes effect, and --minimize-to-tray minimizes to
OBS's *own* tray icon, not Wink's -- so this isn't fully invisible yet,
just far less setup than asking the user to install/configure OBS
themselves. Making OBS's own presence disappear entirely (hide its
window/tray icon outright, the way window.py's _fix_taskbar_visibility
and _force_foreground already do raw win32 window manipulation for
Wink's own window) is a reasonable follow-up, not attempted here.
"""

import ctypes
import json
import logging
import secrets
import socket
import subprocess
import sys
import time

from paths import get_app_dir

logger = logging.getLogger("wink")

BUNDLE_DIR = get_app_dir() / "obs_bundle"
STATE_PATH = get_app_dir() / "obs_bundle_state.json"

READY_TIMEOUT_SECONDS = 20
POLL_INTERVAL_SECONDS = 0.5
STOP_GRACE_SECONDS = 5


def find_bundled_obs_exe():
    """Locates obs64.exe inside BUNDLE_DIR. Searches a few plausible
    depths rather than assuming one exact fixed path, since the official
    portable zip's precise top-level layout (unpacks flat, or inside one
    wrapping folder) is decided by however Phase 3's download/unzip step
    ends up placing files -- not pinned down yet. Returns None if
    BUNDLE_DIR doesn't exist yet or no obs64.exe is found under it."""
    if not BUNDLE_DIR.exists():
        return None
    for pattern in ("bin/64bit/obs64.exe", "*/bin/64bit/obs64.exe", "obs64.exe", "*/obs64.exe"):
        matches = list(BUNDLE_DIR.glob(pattern))
        if matches:
            return matches[0]
    return None


def _generate_password():
    return secrets.token_urlsafe(16)


def _find_free_port():
    """Binds to port 0 to let the OS hand back a currently-unused
    ephemeral port, then releases it immediately. There's an inherent
    (tiny) race between releasing the socket here and OBS binding the
    same port a moment later, but it's the same technique every other
    "find a free port" utility uses, and the readiness poll in start()
    would catch it and fail loudly rather than silently misbehaving if
    that race were ever actually lost."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _port_is_open(host, port, timeout=1.0):
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def _is_pid_alive(pid):
    """Windows-only PID liveness check via OpenProcess/GetExitCodeProcess
    -- the same raw ctypes-against-user32/kernel32 style window.py
    already uses for _fix_taskbar_visibility/_force_foreground, kept
    consistent here rather than adding a psutil dependency for one
    function. Always False on non-Windows (this module's subprocess
    launch is Windows-only anyway -- see start())."""
    if sys.platform != "win32":
        return False
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    STILL_ACTIVE = 259
    kernel32 = ctypes.windll.kernel32
    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return False
    try:
        exit_code = ctypes.c_ulong()
        if not kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
            return False
        return exit_code.value == STILL_ACTIVE
    finally:
        kernel32.CloseHandle(handle)


def _kill_pid(pid):
    if sys.platform != "win32":
        return
    PROCESS_TERMINATE = 0x0001
    kernel32 = ctypes.windll.kernel32
    handle = kernel32.OpenProcess(PROCESS_TERMINATE, False, pid)
    if handle:
        try:
            kernel32.TerminateProcess(handle, 0)
        finally:
            kernel32.CloseHandle(handle)


def _read_state():
    try:
        return json.loads(STATE_PATH.read_text())
    except Exception:
        return None


def _write_state(pid, port):
    try:
        STATE_PATH.write_text(json.dumps({"pid": pid, "port": port}))
    except Exception as e:
        logger.warning("Could not write bundled-OBS state file: %s", e)


def _clear_state():
    try:
        STATE_PATH.unlink(missing_ok=True)
    except Exception as e:
        logger.warning("Could not remove bundled-OBS state file: %s", e)


class BundledObs:
    """One instance per Wink run. start() launches a fresh bundled OBS
    and blocks until ready; stop() tears it down. Both are safe to call
    even if Bundle mode was never actually started (start() returning
    None means "didn't start, nothing to stop")."""

    def __init__(self):
        self.process = None

    def _cleanup_stale_instance(self):
        """Cleans up a bundled OBS process left running from a previous
        Wink session that didn't exit cleanly (crash, force-kill, power
        loss). Checked at the start of every start() call rather than at
        import time, since this needs to run right before launching a
        fresh instance -- no point cleaning up early and then racing
        something else that starts a new one in between."""
        state = _read_state()
        if not state:
            return
        pid = state.get("pid")
        if pid and _is_pid_alive(pid):
            logger.info("Found a bundled OBS instance (pid=%s) left over from a previous session -- stopping it.", pid)
            _kill_pid(pid)
            # Give Windows a moment to actually release the port before we
            # try to bind a new one -- TerminateProcess is immediate but
            # the OS reclaiming the socket isn't guaranteed to be instant.
            time.sleep(0.5)
        _clear_state()

    def start(self, timeout=READY_TIMEOUT_SECONDS):
        """Launches a fresh bundled OBS instance and blocks until its
        WebSocket server is accepting connections (or `timeout` elapses).
        Returns (host, port, password) on success -- feed these straight
        into obs_client.py's Recorder exactly like a user's own OBS
        connection details would be, no changes needed on that end.
        Returns None on failure (Bundle not downloaded yet, exe missing,
        launch failure, or timeout) and logs why; always cleans up after
        itself on failure rather than leaving a half-started process or a
        stale state file behind."""
        if sys.platform != "win32":
            logger.warning("Bundled OBS is only supported on Windows.")
            return None

        exe = find_bundled_obs_exe()
        if exe is None:
            logger.warning("Bundled OBS not found under %s -- has it been downloaded yet? (see roadmap Phase 3)", BUNDLE_DIR)
            return None

        self._cleanup_stale_instance()

        port = _find_free_port()
        password = _generate_password()
        cmd = [
            str(exe),
            "--portable",
            "--minimize-to-tray",
            "--websocket_port", str(port),
            "--websocket_password", password,
        ]

        logger.info("Starting bundled OBS (port=%s)...", port)
        try:
            # obs64.exe is a GUI-subsystem exe, not a console one -- no
            # CREATE_NO_WINDOW here, unlike media.py's ffmpeg invocations;
            # that flag only matters for suppressing a console window,
            # and OBS never allocates one to begin with.
            proc = subprocess.Popen(cmd, cwd=str(exe.parent))
        except Exception as e:
            logger.error("Could not launch bundled OBS: %s", e)
            return None

        self.process = proc
        _write_state(proc.pid, port)

        if not self._wait_until_ready(port, timeout):
            logger.error("Bundled OBS did not become ready within %ss -- stopping it.", timeout)
            self.stop()
            return None

        logger.info("Bundled OBS is ready (pid=%s, port=%s).", proc.pid, port)
        return ("localhost", port, password)

    def _wait_until_ready(self, port, timeout):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.process.poll() is not None:
                logger.error("Bundled OBS exited early (code=%s) before becoming ready.", self.process.returncode)
                return False
            if _port_is_open("127.0.0.1", port):
                return True
            time.sleep(POLL_INTERVAL_SECONDS)
        return False

    def stop(self):
        """Terminates the bundled OBS process if we started one, and
        clears the state file. Best-effort: terminate() on Windows is an
        immediate TerminateProcess, not a graceful shutdown request (OBS
        has no CLI-exposed graceful-quit signal to ask for one) -- this
        is meant to be called from wink.py's shutdown sequence, after the
        Recorder's own stop() has already made sure no capture is
        mid-flight, so an abrupt kill here isn't losing anything."""
        proc = self.process
        if proc is not None:
            try:
                if proc.poll() is None:
                    proc.terminate()
                    try:
                        proc.wait(timeout=STOP_GRACE_SECONDS)
                    except subprocess.TimeoutExpired:
                        logger.warning("Bundled OBS did not exit within %ss -- killing it.", STOP_GRACE_SECONDS)
                        proc.kill()
                        proc.wait(timeout=STOP_GRACE_SECONDS)
            except Exception as e:
                logger.warning("Error stopping bundled OBS: %s", e)
            self.process = None
        _clear_state()
