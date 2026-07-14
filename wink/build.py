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

HERE = pathlib.Path(__file__).resolve().parent


def find_required_tool(name):
    path = shutil.which(name)
    if path is None:
        print(f"ERROR: '{name}' not found on PATH. Install it and make sure it's on PATH before building.")
        sys.exit(1)
    return path


def check_pyinstaller():
    try:
        subprocess.run(
            [sys.executable, "-m", "PyInstaller", "--version"],
            capture_output=True, check=True, text=True,
        )
    except (subprocess.CalledProcessError, FileNotFoundError):
        print("ERROR: PyInstaller not installed. Run: pip install -r requirements-dev.txt")
        sys.exit(1)


def build_icon():
    """Renders Wink's tray mark as a multi-resolution .ico for the exe.
    Best-effort -- a missing icon isn't worth failing the whole build over."""
    try:
        sys.path.insert(0, str(HERE))
        from tray import build_icon_image
    except Exception as e:
        print(f"Could not generate an icon (continuing without one): {e}")
        return None

    icon_path = HERE / "build_assets" / "wink.ico"
    icon_path.parent.mkdir(parents=True, exist_ok=True)
    img = build_icon_image("idle")
    img.save(icon_path, format="ICO", sizes=[(16, 16), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    return icon_path


def main():
    print("Locating ffmpeg on PATH to bundle...")
    ffmpeg_path = find_required_tool("ffmpeg")
    ffprobe_path = shutil.which("ffprobe")  # not required at runtime, bundled too if present
    print(f"  ffmpeg:  {ffmpeg_path}")
    print(f"  ffprobe: {ffprobe_path or '(not found on PATH -- skipping; not required at runtime)'}")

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
