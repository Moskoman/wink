# Capture overlay GIFs

Real animated GIFs for the capture status overlay (`capture_overlay.py`).
Twelve files: six **identities**, each with two **phases**.

## Identities

- `video`, `audio`, `screenshot` -- shown while that dot is in the
  "capturing" state. Each capture type gets its own distinct icon here
  (unlike the other three states) since this is the one moment where
  which of the three dots is lit actually carries meaning on its own.
- `processing`, `success`, `error` -- shared icons. Whichever dot is
  showing one of these looks the same regardless of which capture type
  triggered it.

## Phases

- `startup` -- plays once, start to finish, the moment the icon first
  appears.
- `idle` -- loops forever immediately after `startup` finishes, until
  the dot's state changes again (or, for `success`/`error`, until the
  2.3 second linger -- `SUCCESS_LINGER_MS`/`ERROR_LINGER_MS` in
  `capture_overlay.py` -- clears it automatically).

## Filenames

    video_startup.gif        video_idle.gif
    audio_startup.gif        audio_idle.gif
    screenshot_startup.gif   screenshot_idle.gif
    processing_startup.gif   processing_idle.gif
    success_startup.gif      success_idle.gif
    error_startup.gif        error_idle.gif

Missing a file? `capture_overlay.py` falls back gracefully: if only one
phase of an identity exists, that one is used for both (an idle-only
identity just loops immediately; a startup-only identity re-loops itself
instead of freezing on its last frame once "idle" would normally take
over). If *neither* phase of an identity exists, that state falls all
the way back to the original placeholder Canvas drawing (pulsing dot /
spinning ring / check / X) -- so the overlay is always fully functional,
and files can be added one at a time.

## Resolution

Source clips were cropped to their circle's exact bounding box and
exported at **128x128px** with Lanczos downscaling (a one-time, offline
resize -- much higher quality than a real-time filter, since these were
built from a much larger source recording rather than authored at target
size directly). `capture_overlay.py` then does its own resize from
128x128 down to the live dot size (`DOT_SIZE`, currently 28x28px) at
*load* time, using bilinear resampling rather than nearest-neighbor --
128x128 gives that downscale enough headroom to stay crisp rather than
looking soft, especially at higher Windows display-scaling percentages.
If you regenerate these, matching 128x128 (or any square size) keeps
that same headroom.

## Background / transparency

Background pixels are keyed out to real alpha transparency, then
quantized to standard single-color GIF transparency (a reserved
transparent palette index) when the final GIF is written -- GIF doesn't
support true per-pixel alpha, so edge pixels get a hard (not gradient)
cutoff. This composites cleanly with the overlay window's own
color-key transparency.

## Duration / looping

Each frame's own GIF-encoded duration is honored (not a fixed frame
rate), matching the source recording's 30fps. `idle` clips are meant to
loop seamlessly back to their own first frame -- if you re-cut these from
a new source recording, cut on a full motion cycle to keep that seamless.

## Packaging

Once you build a real `Wink.exe` (`python build.py`), everything in this
folder ships with it automatically -- no build-script changes needed.
