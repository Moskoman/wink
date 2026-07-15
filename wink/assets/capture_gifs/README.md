# Capture overlay GIFs

Drop real animated GIFs here to replace the placeholder Canvas graphics
(pulsing dot / spinning ring / checkmark / X) in `capture_overlay.py`.
One file per **state**, not per capture type -- capturing/processing/
success/error look the same regardless of which of the three dots
(video/audio/screenshot) is showing them, only the dot's position
differs:

    capturing.gif
    processing.gif
    success.gif
    error.gif

A file missing? That state just falls back to the placeholder drawing
automatically -- nothing else needs to change, and you can add these one
at a time.

## Resolution

Any square resolution works -- frames are resized down to the live dot
size (`DOT_SIZE` in `capture_overlay.py`, currently 28x28px) using
bilinear resampling at load time, not nearest-neighbor. Recommended:
author at **128x128px**. That's roughly 4.5x the live render size, which
gives the downscale enough headroom to stay crisp rather than looking
soft -- especially at higher Windows display-scaling percentages (125%,
150%, etc.), where the effective on-screen size is larger than the raw
28px.

## Background / transparency

Use standard single-color GIF transparency (an index marked transparent
in the palette) for the background, not real per-pixel alpha -- GIF
doesn't support that, and it isn't needed here. The overlay window itself
is already fully transparent everywhere except the dots (Windows
color-key transparency), so a GIF with a transparent background
composites onto that cleanly.

## Duration / looping

Each frame's own GIF-encoded duration is honored (not a fixed frame
rate) -- so however you time the animation when authoring it is exactly
how it plays back. `capturing.gif`/`processing.gif` loop for as long as
that phase lasts (however many seconds a recording/upload actually
takes). `success.gif`/`error.gif` loop for 2.3 seconds
(`SUCCESS_LINGER_MS`/`ERROR_LINGER_MS` in `capture_overlay.py`) before
the dot clears itself -- a single-frame (static) GIF works fine for
either of those if you don't want them animated.

## Packaging

Once you build a real `Wink.exe` (`python build.py`), anything in this
folder ships with it automatically -- no build-script changes needed.
