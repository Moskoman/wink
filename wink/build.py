#!/usr/bin/env python3
"""
build.py

Builds a standalone Windows Wink.exe via PyInstaller, with ffmpeg bundled
in (no separate ffmpeg-on-PATH requirement for the packaged app -- dev
mode via `python wink.py` still uses PATH, unaffected). Run from the
wink/ folder:

    pip install -r requirements-dev.txt
    python build.py

Output: dist/Wink.exe -- a single file, no console window. Slower to
start than an --onedir build (PyInstaller unpacks itself to a temp folder
on every launch), but much simpler to hand around; switch --onefile to
--onedir below if startup time ever becomes annoying.

Runs automatically after every commit once you've run install_hooks.py
once -- see ../scripts/post-commit.
"""

import os
import pathlib
import shutil
import subprocess
import sys

from PIL import Image

HERE = pathlib.Path(__file__).resolve().parent

try:
    _LANCZOS = Image.Resampling.LANCZOS
except AttributeError:  # Pillow < 9.1
    _LANCZOS = Image.LANCZOS


def find_ffmpeg_pair():
    """Locates ffmpeg.exe (and ffprobe.exe) to bundle.

    Checks wink/vendor/ffmpeg/ first (see fetch_ffmpeg.py) -- the exact
    same pinned build media.get_ffmpeg_exe() prefers in dev mode. This
    matters: before this check existed, a frozen build always bundled
    whatever ffmpeg happened to be on the machine's PATH at build time,
    with no guarantee it was the same version (or even a working one --
    see fetch_ffmpeg.py's docstring for the ffmpeg-4.2.3-lacks-ddagrab
    incident this was written in response to) that dev mode was actually
    tested against. Running fetch_ffmpeg.py once before building means
    the shipped .exe gets the exact same tested ffmpeg every time,
    regardless of what's globally installed on whichever machine runs
    build.py.

    Falls back to scanning PATH (unchanged from before) if the vendor
    directory hasn't been populated yet -- prefers a PATH directory that
    has BOTH ffmpeg.exe and ffprobe.exe together -- the layout of an
    official ffmpeg.org build -- over just taking whichever ffmpeg.exe
    happens to be first on PATH. Some other tools install their own
    unrelated ffmpeg.exe (e.g. ImageMagick ships a delegate shim under
    that exact name); grabbing one of those instead of the real thing
    would silently bundle an ffmpeg that likely lacks libvpx-vp9/libopus
    support, without any error until the very first capture fails."""
    sys.path.insert(0, str(HERE))
    from paths import get_vendor_ffmpeg_dir

    vendor_dir = get_vendor_ffmpeg_dir()
    vendored_ffmpeg = vendor_dir / "ffmpeg.exe"
    vendored_ffprobe = vendor_dir / "ffprobe.exe"
    if vendored_ffmpeg.exists():
        return str(vendored_ffmpeg), (str(vendored_ffprobe) if vendored_ffprobe.exists() else None)

    for d in os.environ.get("PATH", "").split(os.pathsep):
        d = d.strip('"')
        if not d:
            continue
        ffmpeg_candidate = pathlib.Path(d) / "ffmpeg.exe"
        ffprobe_candidate = pathlib.Path(d) / "ffprobe.exe"
        if ffmpeg_candidate.exists() and ffprobe_candidate.exists():
            return str(ffmpeg_candidate), str(ffprobe_candidate)

    # No directory has both -- fall back to whatever's first on PATH for
    # each individually, same as a plain `where`/`which` would find.
    return shutil.which("ffmpeg"), shutil.which("ffprobe")


def verify_ffmpeg_codecs(ffmpeg_path):
    """Best-effort sanity check that the ffmpeg we're about to bundle
    actually has the encoders Wink needs -- warns rather than fails, since
    this is a heuristic, not a guarantee of the reverse."""
    try:
        result = subprocess.run([ffmpeg_path, "-encoders"], capture_output=True, text=True, timeout=15)
        output = result.stdout + result.stderr
        missing = [enc for enc in ("libvpx-vp9", "libopus") if enc not in output]
        if missing:
            print(f"WARNING: {ffmpeg_path} doesn't list {', '.join(missing)} in its encoders --")
            print("  this ffmpeg build likely can't produce the WebM/VP9/Opus output Wink needs.")
            print("  Bundling it anyway, but recordings may fail to convert. If you have more than")
            print("  one ffmpeg installed, check which directory comes first on PATH.")
    except Exception as e:
        print(f"Could not verify ffmpeg's encoder support (continuing anyway): {e}")


def check_pyinstaller():
    result = subprocess.run(
        [sys.executable, "-m", "PyInstaller", "--version"],
        capture_output=True, text=True,
    )
    if result.returncode != 0:
        print("ERROR: 'python -m PyInstaller --version' failed.")
        print(f"  Python: {sys.executable}")
        if result.stdout.strip():
            print("  stdout:", result.stdout.strip())
        if result.stderr.strip():
            print("  stderr:", result.stderr.strip())
        print("  If PyInstaller is installed but this still fails, it's likely installed into a")
        print("  different Python than the one running build.py -- check with:")
        print(f"    {sys.executable} -m pip show pyinstaller")
        sys.exit(1)


def build_icon():
    """Renders Wink's brand mark as a multi-resolution .ico for the exe.
    Uses build_app_icon_image() (the logo at its own natural color) rather
    than the live tray icon's state-recolored build_icon_image() -- the
    exe's file icon represents the app itself, not a momentary
    connection/recording state. Best-effort -- a missing icon isn't worth
    failing the whole build over.

    Each size is resized explicitly with Lanczos resampling ourselves
    rather than handing Pillow's ICO writer a single base image and a
    `sizes` list -- letting it generate the smaller frames internally
    produced visibly jagged edges at the small sizes Windows actually
    displays (taskbar/Alt-Tab/File Explorer). Pre-resizing every frame and
    passing them all in via `append_images` sidesteps whatever resampling
    the ICO writer would've used on its own."""
    try:
        sys.path.insert(0, str(HERE))
        from tray import build_app_icon_image
    except Exception as e:
        print(f"Could not generate an icon (continuing without one): {e}")
        return None

    icon_path = HERE / "build_assets" / "wink.ico"
    icon_path.parent.mkdir(parents=True, exist_ok=True)
    img = build_app_icon_image()
    sizes = [16, 32, 48, 64, 128, 256]
    frames = [img.resize((s, s), _LANCZOS) for s in sizes]
    frames[-1].save(
        icon_path, format="ICO",
        sizes=[(s, s) for s in sizes],
        append_images=frames[:-1],
    )
    return icon_path


def main():
    print("Locating ffmpeg to bundle (wink/vendor/ffmpeg/ if populated, else PATH)...")
    ffmpeg_path, ffprobe_path = find_ffmpeg_pair()
    if ffmpeg_path is None:
        print("ERROR: ffmpeg not found on PATH. Install it and make sure it's on PATH before building.")
        sys.exit(1)
    print(f"  ffmpeg:  {ffmpeg_path}")
    print(f"  ffprobe: {ffprobe_path or '(not found on PATH -- skipping; not required at runtime)'}")
    verify_ffmpeg_codecs(ffmpeg_path)

    check_pyinstaller()
    icon_path = build_icon()

    cmd = [
        sys.executable, "-m", "PyInstaller",
        "--noconfirm",
        "--onefile",
        "--windowed",
        "--name", "Wink",
        "--add-binary", f"{ffmpeg_path}{os.pathsep}ffmpeg",
    ]
    if ffprobe_path:
        cmd += ["--add-binary", f"{ffprobe_path}{os.pathsep}ffmpeg"]
    if icon_path:
        cmd += ["--icon", str(icon_path)]

    # Bundles wink/assets/ (the capture overlay's GIFs and the logo.png
    # brand asset -- see capture_overlay.py's ASSETS_DIR and tray.py's
    # LOGO_PATH) into the exe if it exists. Both resolve their asset paths
    # against sys._MEIPASS at runtime when frozen, which is exactly where
    # PyInstaller extracts --add-data'd files to -- so anything dropped
    # into wink/assets/ before running build.py just works, no further
    # wiring needed.
    assets_dir = HERE / "assets"
    if assets_dir.exists():
        cmd += ["--add-data", f"{assets_dir}{os.pathsep}assets"]

    cmd += [str(HERE / "wink.py")]

    print("Running:", " ".join(cmd))
    result = subprocess.run(cmd, cwd=str(HERE))
    if result.returncode != 0:
        print("Build failed -- see PyInstaller output above.")
        sys.exit(result.returncode)

    exe_path = HERE / "dist" / "Wink.exe"
    print(f"\nBuild complete: {exe_path}")


if __name__ == "__main__":
    main()
