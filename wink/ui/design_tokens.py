"""
design_tokens.py

Single source of truth for every color, type size, spacing value, corner
radius, shadow, and animation duration used anywhere under wink/ui/.
Nothing else in this package should write a raw hex color or a bare
pixel number directly -- it should reference a constant from here, so
that changing "the app's teal" or "the card corner radius" is a one-line
edit instead of a grep-and-replace across a dozen widget files. This is
the concrete deliverable for the UI overhaul's Phase 0.

Deliberately has ZERO dependency on PySide6 (or anything else) -- it's
plain Python constants and frozen dataclasses, importable and testable
before PySide6 is even installed. Qt-specific conversions (e.g. a hex
string into a QColor, a Shadow into a QGraphicsDropShadowEffect, an
easing-curve name into a QEasingCurve) belong in a later theme.py that
imports from here, not the other way around.

FIRST-PASS DRAFT: every value below is my best read of the mockup
screenshots (main window's 3 states, Settings' Hotkeys panel, and the
Capture HUD), not measured against the real design file. Treat this as
a starting point to correct against exact values (hex codes, exact
point sizes, exact corner radii) once you have them, not as final.
Everything here is named/grouped so a correction is a single constant
change, not a hunt through the file.

Palette notes (see the "What are our possibilities" conversation this
overhaul grew out of): this is a deliberately fresh palette, not a port
of the old Tkinter dark theme's meanings (window.py's STATUS_COLOR had
teal=idle/red=recording/amber=processing -- this mockup reads as
green=ready/cyan=recording instead, confirmed as an intentional break
from the old meanings, not an oversight).
"""

from dataclasses import dataclass


# ---------------------------------------------------------------------------
# Colors
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class _Colors:
    # -- surfaces (darkest to lightest) --
    bg_app: str = "#0b0d10"            # window/HUD background -- near-black, not pure black
                                         # (pure #000000 reads harsh next to a bright teal accent)
    bg_surface: str = "#15181d"        # cards, list rows, the settings content pane
    bg_surface_raised: str = "#1c2027"  # hover/active state of a surface; nested panels
    bg_input: str = "#1a1e24"          # text entries, buttons at rest
    bg_titlebar: str = "#0e1013"       # custom title bar -- a touch darker than bg_app

    # -- borders / separators --
    border: str = "#262b32"            # hairline dividers/card borders -- a whisper, not a line
    border_strong: str = "#343a42"     # focus rings, active tab underline, input focus state

    # -- text --
    text_primary: str = "#f0f2f4"
    text_secondary: str = "#9aa1ab"
    text_tertiary: str = "#666d78"     # timestamps, disabled labels, placeholder text

    # -- brand / interactive accent --
    accent: str = "#2dd4bf"            # primary teal -- buttons, active nav rail, links,
                                         # title bar underline, focused input border
    accent_hover: str = "#4ee2cf"
    accent_pressed: str = "#22b8a5"
    accent_text_on: str = "#062420"    # text/icon color drawn ON TOP of a solid accent fill
                                         # (e.g. the Save button's label) -- needs to be dark
                                         # for contrast against the bright teal, not white

    # -- status (deliberately distinct from the interactive accent above,
    # so "this is clickable" and "this is a status indicator" never look
    # identical even though both use saturated colors) --
    status_ready: str = "#4ade80"      # green dot -- "Ready when you are"
    status_recording: str = "#38bdf8"  # cyan-blue dot + timer -- "Recording video..."
    status_pending: str = "#fbbf24"    # amber -- pending re-insertion indicator (Phase 1 TBD)
    status_error: str = "#f87171"      # red -- failures, destructive actions

    # -- overlay scrim (e.g. a modal backdrop, if we add one later) --
    scrim: str = "#00000099"           # ~60% black


COLORS = _Colors()


# ---------------------------------------------------------------------------
# Typography
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class _Typography:
    family: str = "Segoe UI"           # matches the mockup's look and is Windows-native,
                                         # same reasoning window.py already used
    family_mono: str = "Cascadia Mono"  # for the recording timer ("00:12.4") specifically --
                                         # a proportional font makes tick-by-tick digit widths
                                         # jitter; a monospace digit grid holds steady. Falls
                                         # back to Consolas if Cascadia Mono isn't installed
                                         # (both ship with modern Windows).

    # Point sizes -- named by role, not by pixel value, so "make all body
    # text bigger" is one edit instead of chasing every literal number.
    size_display: int = 40             # the big recording timer
    size_title: int = 20               # "Ready when you are" / "Recording video..."
    size_section: int = 12             # eyebrow labels: "CURRENT TARGET", "RECENT ACTIVITY"
                                         # (uppercase + letter-spaced at the widget level)
    size_body: int = 13                # card titles, list item primary text, buttons
    size_caption: int = 11             # timestamps, secondary metadata lines, hints

    weight_regular: int = 400
    weight_medium: int = 500
    weight_semibold: int = 600
    weight_bold: int = 700

    # Letter-spacing for the uppercase eyebrow labels (size_section) --
    # applied in points, since Qt's QFont.setLetterSpacing takes an
    # absolute value, not an em-relative one like CSS.
    letter_spacing_section: float = 0.8


TYPE = _Typography()


# ---------------------------------------------------------------------------
# Spacing -- 4px base grid, named by step rather than raw pixel value
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class _Spacing:
    space_1: int = 4    # tightest gaps -- icon-to-label, inline chip padding
    space_2: int = 8    # related-item gaps -- list row internal padding
    space_3: int = 12   # card internal padding, gaps between a label and its control
    space_4: int = 16   # section gaps, standard card/panel padding
    space_5: int = 24   # gaps between major regions (e.g. sidebar and content pane)
    space_6: int = 32   # outermost window/panel padding


SPACING = _Spacing()


# ---------------------------------------------------------------------------
# Corner radii
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class _Radii:
    sm: int = 6      # buttons, hotkey-combo chips, small controls
    md: int = 12      # cards, list rows, the Settings content pane
    lg: int = 16      # dialogs, the floating Capture HUD
    full: int = 999   # status dots, circular thumbnail crops, the checkmark badge


RADII = _Radii()


# ---------------------------------------------------------------------------
# Shadows / elevation
#
# Expressed as plain data (blur/offset/color), not a CSS box-shadow
# string -- PySide6 builds these via QGraphicsDropShadowEffect, which
# takes blur radius, x/y offset, and color as separate properties, so
# there's nothing to gain from a CSS-shaped string here.
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Shadow:
    blur_radius: float
    x_offset: float
    y_offset: float
    color: str  # hex + alpha, e.g. "#00000059" (~35% opacity black)


@dataclass(frozen=True)
class _Shadows:
    card: Shadow = Shadow(blur_radius=20, x_offset=0, y_offset=4, color="#00000059")
    floating: Shadow = Shadow(blur_radius=32, x_offset=0, y_offset=8, color="#00000073")
    # "floating" is the heavier of the two -- for anything that sits on
    # top of the app rather than within its own window, e.g. the Capture
    # HUD and (eventually) the pending-queue indicator from Phase 1.


SHADOWS = _Shadows()


# ---------------------------------------------------------------------------
# Motion
#
# Durations in milliseconds (what QPropertyAnimation.setDuration expects
# directly). Easing is a string identifier, not a QEasingCurve, to keep
# this module PySide6-free -- theme.py maps these names to actual
# QEasingCurve.Type values once that dependency exists.
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class _Motion:
    duration_fast: int = 120    # hover/press feedback, tester-dot-style micro-interactions
    duration_base: int = 200    # most state transitions (Ready -> Recording, tab switches)
    duration_slow: int = 320    # Capture HUD state changes, panel/dialog entrances

    easing_standard: str = "ease_out_cubic"   # entrances -- fast start, gentle settle
    easing_exit: str = "ease_in_cubic"        # exits -- gentle start, fast finish
    easing_emphasized: str = "ease_out_back"  # the checkmark "pop" on a successful save


MOTION = _Motion()


# ---------------------------------------------------------------------------
# Icons
#
# Not a token category with values of its own -- this just records the
# decision so it isn't re-litigated per-widget: Lucide (lucide.dev),
# ISC-licensed (permissive, no attribution required in-UI), MIT-alike in
# practice. ~1600 outline SVG icons on a consistent 24x24 grid, which
# matches the mockup's icon style (settings gear, refresh arrows, help
# circle, external-link arrow, checkmark circle, info circle, chevrons)
# closely enough to use directly rather than commissioning custom icons.
# `python-lucide` (PyPI) serves any icon as an SVG string with no JS
# involved, which QSvgRenderer can rasterize straight into a QIcon/QPixmap
# at whatever size a given widget needs -- see that package for the
# actual loading code once Phase 1 starts building real widgets.
# ---------------------------------------------------------------------------

ICON_SET = "lucide"
ICON_LIBRARY_URL = "https://lucide.dev/"
ICON_PACKAGE = "python-lucide"  # PyPI
