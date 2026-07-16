#!/usr/bin/env python3
"""
fetch_ffmpeg.py

OPTIONAL upgrade helper, not a required setup step. wink/vendor/ffmpeg/
ffmpeg.exe and ffprobe.exe are committed directly into the repo -- clone
and go, nothing to fetch. This script exists only for deliberately
replacing that committed binary with a different pinned version later.

Why the binary is committed rather than downloaded on demand: Wink used
to rely entirely on whatever ffmpeg happened to be on the developer's
system PATH (see media.get_ffmpeg_exe()'s old fallback, and build.py's
find_ffmpeg_pair(), which bundled whatever it found there into the
shipped .exe too). That's fragile in a way that bit us directly:
testing ffmpeg_capture.py's ddagrab-based capture path failed with an
opaque "ffmpeg AV mux failed: ... No such file or directory" several
stages downstream of the real problem, and the actual cause turned out
to be a stale, years-old ffmpeg 4.2.3 sitting on PATH that silently
lacked the ddagrab filter entirely (it was only added in ffmpeg 6.0,
which requires Windows 8's Desktop Duplication API) -- nothing about
that failure said "your ffmpeg is too old" until the raw ffmpeg stderr
was captured and read by hand.

A first fix attempt had this script download a pinned gyan.dev package
URL on demand instead -- rejected once that exact URL 404'd (gyan.dev
prunes old package archives, so a hardcoded version there isn't
actually stable), and again once the natural fallback (a dated BtbN
"autobuild" GitHub release) was rejected too, on the reasonable grounds
that an automated CI build with no formal release process is exactly
the kind of unvetted dependency this whole exercise was trying to get
away from. Committing the actual binary sidesteps both problems: no
download step that can silently break, no build we didn't choose
by hand, full control over exactly what ships. The tradeoff, accepted
deliberately: ~400MB added to the repo, and future ffmpeg upgrades are
a manual "replace the file, review the diff, commit" act rather than
an automatic one -- which is the point, not a downside, per the
FFMPEG_VERSION pinning philosophy below.

Usage (only if you want to swap the vendored version for a different
one -- from the wink/ folder):
    pip install -r requirements-dev.txt   # brings in py7zr
    python fetch_ffmpeg.py
    # then inspect + git add the replaced wink/vendor/ffmpeg/ files
    # yourself -- this script never touches git.

Whatever FFMPEG_URL points to below is NOT guaranteed to still be live
(see the gyan.dev pruning issue above) -- verify it resolves before
relying on this script; if it 404s, get a working download link by
hand (gyan.dev's current numbered release build, not an autobuild) and
either update FFMPEG_URL/FFMPEG_VERSION below or skip this script
entirely and copy the files into wink/vendor/ffmpeg/ yourself.
"""

import pathlib
import shutil
import subprocess
import sys
import tempfile
import urllib.request

HERE = pathlib.Path(__file__).resolve().parent
VENDOR_DIR = HERE / "vendor" / "ffmpeg"

# Pinned deliberately -- see this module's docstring for why. gyan.dev's
# "full" GPL build includes libx264 (needed for ffmpeg_capture.py's
# ddagrab intermediate encode), plus libvpx-vp9/libopus/libmp3lame
# (needed by media.py's existing Anki-encode pipeline) -- and any
# version >= 6.0 has the ddagrab filter this was specifically fetched
# to get. Bump this (and re-run) to move to a newer pinned version;
# check https://www.gyan.dev/ffmpeg/builds/ for what's current.
FFMPEG_VERSION = "7.1.1"
FFMPEG_URL = f"https://www.gyan.dev/ffmpeg/builds/packages/ffmpeg-{FFMPEG_VERSION}-full_build.7z"


def _download(url, dest_path):
    print(f"Downloading {url} ...")
    try:
        with urllib.request.urlopen(url) as response, open(dest_path, "wb") as out:
            shutil.copyfileobj(response, out)
    except Exception as e:
        print(f"ERROR: download failed: {e}")
        print(
            f"  If this URL is gone, gyan.dev may have removed the v{FFMPEG_VERSION} package -- check "
            "https://www.gyan.dev/ffmpeg/builds/ for a current version and update FFMPEG_VERSION above."
        )
        sys.exit(1)
    size_mb = dest_path.stat().st_size / 1_000_000
    print(f"  -> {dest_path} ({size_mb:.1f} MB)")
    if size_mb < 10:
        print(
            "ERROR: downloaded file is suspiciously small for a full ffmpeg build -- "
            "likely an error page rather than the actual archive. Aborting."
        )
        sys.exit(1)


def _extract(archive_path, extract_dir):
    try:
        import py7zr
    except ImportError:
        print(
            "ERROR: py7zr isn't installed -- run 'pip install py7zr' (or "
            "'pip install -r requirements-dev.txt') and try again."
        )
        sys.exit(1)
    print(f"Extracting {archive_path} ...")
    with py7zr.SevenZipFile(archive_path, mode="r") as archive:
        archive.extractall(path=extract_dir)


def _find_bin_dir(extract_dir):
    """gyan.dev's full_build archives extract to a single top-level
    ffmpeg-<version>-full_build/ folder with the actual executables in
    its bin/ subfolder."""
    candidates = list(extract_dir.glob("*/bin"))
    if not candidates:
        print(
            f"ERROR: couldn't find a bin/ folder inside the extracted archive at {extract_dir} -- "
            "gyan.dev may have changed their archive layout. Check "
            "https://www.gyan.dev/ffmpeg/builds/ by hand and update this script."
        )
        sys.exit(1)
    return candidates[0]


def _verify(ffmpeg_exe):
    """Confirms the vendored binary actually runs and actually has the
    ddagrab filter -- the entire point of this script -- rather than
    silently trusting the download/extraction succeeded."""
    result = subprocess.run([str(ffmpeg_exe), "-version"], capture_output=True, text=True)
    if result.returncode != 0:
        print(f"ERROR: '{ffmpeg_exe} -version' failed:\n{result.stderr}")
        sys.exit(1)
    print("  " + result.stdout.splitlines()[0])

    result = subprocess.run([str(ffmpeg_exe), "-filters"], capture_output=True, text=True)
    if "ddagrab" not in result.stdout:
        print(
            "ERROR: this ffmpeg build doesn't have the ddagrab filter -- it needs to be ffmpeg "
            f"6.0+ built with Desktop Duplication support. This shouldn't happen with the pinned "
            f"gyan.dev full build (v{FFMPEG_VERSION}) -- something's wrong with the download or "
            "extraction, or gyan.dev's 'full' build variant changed what it includes."
        )
        sys.exit(1)
    print("  ddagrab filter confirmed present.")

    missing = [enc for enc in ("libvpx-vp9", "libopus") if enc not in subprocess.run(
        [str(ffmpeg_exe), "-encoders"], capture_output=True, text=True
    ).stdout]
    if missing:
        print(f"WARNING: {', '.join(missing)} not found in -encoders output -- Wink's existing "
              "Anki-encode pipeline (media.prepare_for_anki) needs these. Continuing anyway.")
    else:
        print("  libvpx-vp9/libopus encoders confirmed present.")


def main():
    if VENDOR_DIR.exists():
        print(f"Removing existing {VENDOR_DIR} before re-fetching...")
        shutil.rmtree(VENDOR_DIR)
    VENDOR_DIR.mkdir(parents=True)

    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = pathlib.Path(tmp)
        archive_path = tmp_path / "ffmpeg.7z"
        extract_dir = tmp_path / "extracted"

        _download(FFMPEG_URL, archive_path)
        _extract(archive_path, extract_dir)
        bin_dir = _find_bin_dir(extract_dir)

        for name in ("ffmpeg.exe", "ffprobe.exe"):
            src = bin_dir / name
            if not src.exists():
                print(f"ERROR: expected {src} after extraction but it's missing.")
                sys.exit(1)
            shutil.copy2(src, VENDOR_DIR / name)

    print(f"\nVerifying {VENDOR_DIR / 'ffmpeg.exe'} ...")
    _verify(VENDOR_DIR / "ffmpeg.exe")

    print(f"\nDone -- ffmpeg {FFMPEG_VERSION} vendored to {VENDOR_DIR}")
    print("media.get_ffmpeg_exe() (dev mode) and build.py (frozen .exe) will both prefer this over PATH now.")


if __name__ == "__main__":
    main()
