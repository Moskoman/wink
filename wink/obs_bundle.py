"""
obs_bundle.py

Manages a Wink-launched, bundled copy of portable OBS Studio -- the
"Bundle" path from Settings' OBS connection mode toggle (the alternative
being a user's own OBS install, which keeps using obs_client.py's
existing host/port/password fields directly, completely unchanged). See
docs/obs_bundle_roadmap.md for the full plan this is one phase of.

Two independent pieces live here:

1. Download/unpack (Phase 3) -- fetch_latest_release_info() +
   download_and_unpack() get OBS's official portable Windows zip from
   GitHub (resolved against whatever the *current* latest release is at
   call time, not a hardcoded version, so this doesn't need updating
   every time OBS ships) and unpack it into BUNDLE_DIR.
   start_download_in_background() wraps that for UI callers, tracking
   progress via the shared `download_status` object rather than a
   per-caller callback, so progress is visible correctly even if, say,
   the Settings dialog that started the download gets closed and
   reopened mid-download.

2. Process lifecycle (Phase 4) -- launch, readiness, clean shutdown, all
   on the BundledObs class below. This half only needs BUNDLE_DIR to
   already contain an unpacked build; find_bundled_obs_exe() returning
   None is exactly the "not downloaded yet" state, and callers should
   treat it the same as "Bundle mode isn't available yet" rather than as
   an error -- which is what keeps these two pieces independently
   buildable and testable.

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
import re
import secrets
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.request
import zipfile

from paths import get_app_dir

logger = logging.getLogger("wink")

BUNDLE_DIR = get_app_dir() / "obs_bundle"
STATE_PATH = get_app_dir() / "obs_bundle_state.json"

READY_TIMEOUT_SECONDS = 20
POLL_INTERVAL_SECONDS = 0.5
STOP_GRACE_SECONDS = 5

GITHUB_LATEST_RELEASE_API = "https://api.github.com/repos/obsproject/obs-studio/releases/latest"
# Matches OBS's own portable-zip naming convention, e.g.
# "OBS-Studio-32.1.2-Windows-x64.zip" -- deliberately excludes the
# installer .exe and any other platform's assets that ship in the same
# release.
_WINDOWS_ZIP_ASSET_PATTERN = re.compile(r"^OBS-Studio-.*-Windows-x64\.zip$")
DOWNLOAD_CHUNK_BYTES = 262144  # 256KB


def find_bundled_obs_exe():
    """Locates obs64.exe inside BUNDLE_DIR. Searches a few plausible
    depths rather than assuming one exact fixed path, since OBS's own
    portable zip has changed its top-level layout across releases before
    (flat vs. wrapped in one folder) -- checking a few shapes here is
    cheap insurance against a future release doing that again. Returns
    None if BUNDLE_DIR doesn't exist yet or no obs64.exe is found under
    it -- callers should treat that as "not downloaded yet", not an
    error (see download_and_unpack())."""
    if not BUNDLE_DIR.exists():
        return None
    for pattern in ("bin/64bit/obs64.exe", "*/bin/64bit/obs64.exe", "obs64.exe", "*/obs64.exe"):
        matches = list(BUNDLE_DIR.glob(pattern))
        if matches:
            return matches[0]
    return None


def _find_windows_zip_asset(release_json):
    for asset in release_json.get("assets", []):
        if _WINDOWS_ZIP_ASSET_PATTERN.match(asset.get("name", "")):
            return asset
    return None


def fetch_latest_release_info():
    """Queries GitHub's API for OBS Studio's latest release and returns
    (download_url, size_bytes, version_tag) for the Windows portable zip
    asset. Raises on any failure (network, unexpected API shape, no
    matching asset in the release) -- callers should catch and surface a
    friendly message rather than let this propagate to the UI raw."""
    req = urllib.request.Request(
        GITHUB_LATEST_RELEASE_API,
        headers={"Accept": "application/vnd.github+json", "User-Agent": "Wink"},
    )
    with urllib.request.urlopen(req, timeout=15) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    asset = _find_windows_zip_asset(data)
    if asset is None:
        raise RuntimeError("Could not find a Windows portable zip in OBS's latest GitHub release.")
    return asset["browser_download_url"], asset.get("size", 0), data.get("tag_name", "unknown")


def download_and_unpack(progress_callback=None):
    """Downloads OBS's official portable Windows zip and unpacks it into
    BUNDLE_DIR. progress_callback, if given, is called with
    (bytes_downloaded, total_bytes) periodically while downloading, and
    with (None, None) once unpacking starts (a zip's uncompressed size
    isn't known upfront without a second pass, so that step is reported
    as indeterminate rather than faked). A broken progress_callback
    doesn't abort the download -- exceptions from it are swallowed.

    Safe to call again if BUNDLE_DIR already has something in it (a
    previous partial/failed attempt, or a re-download request) -- wipes
    it and starts fresh rather than trying to verify or resume a partial
    extraction, which would be far more code for a rare case only
    ever hit by a broken prior attempt."""

    def _report(downloaded, total):
        if progress_callback is None:
            return
        try:
            progress_callback(downloaded, total)
        except Exception:
            pass

    url, size_hint, version = fetch_latest_release_info()
    logger.info("Downloading bundled OBS %s from %s (~%s bytes)...", version, url, size_hint)

    BUNDLE_DIR.parent.mkdir(parents=True, exist_ok=True)
    if BUNDLE_DIR.exists():
        shutil.rmtree(BUNDLE_DIR)
    BUNDLE_DIR.mkdir(parents=True)

    tmp_zip = BUNDLE_DIR.parent / "obs_bundle_download.zip.tmp"
    req = urllib.request.Request(url, headers={"User-Agent": "Wink"})
    try:
        with urllib.request.urlopen(req, timeout=30) as resp, open(tmp_zip, "wb") as out:
            total = int(resp.headers.get("Content-Length") or size_hint) or None
            downloaded = 0
            _report(0, total)
            while True:
                chunk = resp.read(DOWNLOAD_CHUNK_BYTES)
                if not chunk:
                    break
                out.write(chunk)
                downloaded += len(chunk)
                _report(downloaded, total)

        _report(None, None)  # "now unpacking" -- indeterminate
        logger.info("Download complete (%s bytes) -- unpacking...", downloaded)
        with zipfile.ZipFile(tmp_zip) as zf:
            zf.extractall(BUNDLE_DIR)
    finally:
        tmp_zip.unlink(missing_ok=True)

    exe = find_bundled_obs_exe()
    if exe is None:
        raise RuntimeError(f"Downloaded and unpacked OBS, but couldn't find obs64.exe anywhere under {BUNDLE_DIR} afterward.")
    logger.info("Bundled OBS ready at %s.", exe)
    return exe


class DownloadStatus:
    """Shared, module-level download state -- deliberately not tied to
    any particular Settings dialog instance, so a download that's
    started, then left running while the dialog that started it is
    closed and possibly reopened, is still reflected correctly rather
    than losing progress the moment that one dialog instance goes away."""

    def __init__(self):
        self.state = "idle"  # idle | downloading | unpacking | done | error
        self.progress = None  # 0.0-1.0, or None while indeterminate
        self.error = None

    def reset(self):
        self.state = "idle"
        self.progress = None
        self.error = None


download_status = DownloadStatus()


def start_download_in_background():
    """Kicks off download_and_unpack() on a daemon thread, updating the
    shared `download_status` as it goes. Safe to call while a download
    is already in progress -- no-ops rather than starting a second
    concurrent download that would race the first one over BUNDLE_DIR."""
    if download_status.state in ("downloading", "unpacking"):
        return
    download_status.reset()
    download_status.state = "downloading"

    def _progress(downloaded, total):
        if downloaded is None:
            download_status.state = "unpacking"
            download_status.progress = None
        else:
            download_status.state = "downloading"
            download_status.progress = (downloaded / total) if total else None

    def _run():
        try:
            download_and_unpack(progress_callback=_progress)
            download_status.state = "done"
            download_status.progress = 1.0
        except Exception as e:
            logger.error("Bundled OBS download failed: %s", e)
            download_status.state = "error"
            download_status.error = str(e)

    threading.Thread(target=_run, daemon=True).start()


def _portable_root_dir(exe):
    """Given the discovered obs64.exe path, returns the portable-mode
    "root" directory its config folder lives next to. OBS's portable
    mode (triggered by --portable, same as its own file-based
    "portable_mode.txt" trigger) stores config at
    "<root>/config/obs-studio/..." where root is the folder containing
    "bin" -- i.e. two levels up from bin/64bit (verified against OBS's
    own portable-mode documentation: obsproject.com/kb/portable-mode).
    Since find_bundled_obs_exe() normally finds obs64.exe at
    bin/64bit/obs64.exe (optionally nested one level deeper inside a
    wrapper folder from the zip), root is exe.parent.parent.parent.
    Falls back to the exe's own directory for the rare flat zip layout
    find_bundled_obs_exe() also tolerates, where there's no bin/64bit
    nesting to walk up from -- better to guess adjacent to the exe than
    to raise here."""
    parts_lower = [p.lower() for p in exe.parts]
    if len(parts_lower) >= 3 and parts_lower[-2] == "64bit" and parts_lower[-3] == "bin":
        return exe.parent.parent.parent
    return exe.parent


def _ensure_websocket_server_enabled(exe):
    """Pre-seeds/patches obs-websocket's own plugin config so its
    WebSocket server actually starts, before OBS is ever launched.

    This is the fix for a real bug hit in manual testing: a bundled OBS
    launched fine, but Wink's readiness poll always timed out -- nothing
    was ever listening on the WebSocket port at all. Root cause,
    confirmed against obs-websocket's own source: ServerEnabled defaults
    to **false** on a completely fresh profile (src/Config.h), and
    neither --websocket_port nor --websocket_password override that --
    they only override the port/password values themselves once the
    server is already enabled (src/Config.cpp's Load(), the
    CMDLINE_WEBSOCKET_* handling). A brand new bundled OBS profile
    launched with just those two flags therefore never opens the port,
    no matter how long start()'s readiness poll waits. The only way to
    actually turn the server on is this "server_enabled" key in
    obs-websocket's own plugin config.json -- the exact file/key
    window.py's _detect_obs_settings() already reads from for a user's
    own non-portable OBS install, just rooted under this portable
    profile's own "config" folder instead of %APPDATA%.

    Called on every start(), not just the first -- cheap, and means a
    user manually flipping this back off in OBS's own WebSocket Server
    Settings dialog doesn't leave Bundle mode broken on the next Wink
    launch. Merges into (rather than replacing) whatever's already in
    the file, so it doesn't clobber a real server_password an earlier
    run may have persisted -- though --websocket_password below always
    overrides that in memory anyway."""
    config_path = (
        _portable_root_dir(exe) / "config" / "obs-studio" / "plugin_config" / "obs-websocket" / "config.json"
    )
    try:
        existing = json.loads(config_path.read_text()) if config_path.exists() else {}
        if not isinstance(existing, dict):
            existing = {}
    except Exception:
        existing = {}
    existing["server_enabled"] = True
    try:
        config_path.parent.mkdir(parents=True, exist_ok=True)
        config_path.write_text(json.dumps(existing))
        logger.info("Ensured bundled OBS's WebSocket server is enabled (%s).", config_path)
    except Exception as e:
        logger.warning(
            "Could not pre-enable bundled OBS's WebSocket server at %s -- it may fail to become ready: %s",
            config_path, e,
        )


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
            logger.warning("Bundled OBS not found under %s -- has it been downloaded yet? (see download_and_unpack())", BUNDLE_DIR)
            return None

        self._cleanup_stale_instance()
        _ensure_websocket_server_enabled(exe)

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
