"""
design_tokens.py

Single source of truth for every color, type size, spacing value, corner
radius, shadow, and animation duration used anywhere under wink/ui/.
Nothing else in this package should write a raw hex color or a bare
pixel number directly -- it should reference a constant from here, so
that changing a surface tone or the card corner radius is a one-line
edit instead of a grep-and-replace across a dozen widget files. This is
the concrete deliverable for the UI overhaul's Phase 0.

Deliberately has ZERO dependency on PySide6 (or anything else) -- it's
plain Python constants and frozen dataclasses, importable and testable
before PySide6 is even installed. Qt-specific conversions (e.g. a hex
string into a QColor, a Shadow into a QGraphicsDropShadowEffect, an
easing-curve name into a QEasingCurve) belong in a later theme.py that
imports from here, not the other way around.

DESIGN DIRECTION (v2, from the second mockup + brand sheet): fully
MONOCHROME. No teal, no colored status dots -- the entire palette is a
neutral grayscale ramp with pure white as the single accent (the Save
button, the checkmark badge, the logo, the active-state dot). State is
communicated through text, layout, and motion rather than hue. The two
deliberate chromatic exceptions below (pending amber, error red) are
flagged inline -- confirm or strip them.

Brand: the corner-bracket logo lives at wink/ui/assets/logo.svg (see
LOGO_SVG below); typeface is Inter (Regular/Medium/SemiBold/Bold per
the brand sheet), with Segoe UI as the fallback until Inter is bundled
-- see the note on _Typography.family.

Values are read off the mockup by eye, not color-picked from a design
file -- treat any individual hex as correctable, the structure as
stable.
"""

from dataclasses import dataclass


# ---------------------------------------------------------------------------
# Colors -- a single neutral ramp, darkest to lightest, plus white accent
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class _Colors:
    # -- surfaces (darkest to lightest) --
    bg_app: str = "#121212"            # window/HUD background -- near-black, not pure #000
                                         # (the logo tile is pure black; the app sits a step
                                         # above it so the brand mark still reads darkest)
    bg_surface: str = "#1c1c1c"        # cards, list rows, HUD pills, settings content pane
    bg_surface_raised: str = "#242424"  # hover/active state of a surface; active nav item
    bg_input: str = "#1e1e1e"          # text entries, hotkey chips, buttons at rest
    bg_titlebar: str = "#121212"       # same as bg_app in this design -- the title bar is
                                         # separated by its bottom border, not by tone

    # -- borders / separators --
    border: str = "#2d2d2d"            # hairline dividers/card borders -- matches the
                                         # stroke on the logo tile in logo.svg exactly
    border_strong: str = "#3d3d3d"     # focus rings, input focus state

    # -- text --
    text_primary: str = "#f5f5f5"
    text_secondary: str = "#a1a1a1"    # "Listening for shortcuts", nav labels, subtitles
    text_tertiary: str = "#6e6e6e"     # timestamps ("10s ago"), disabled, placeholders

    # -- accent: just-off-white (#fafafa, ~2% down from pure white, per
    # "tune down that white a tiny bit" -- easier on the eyes against
    # near-black without reading as gray). The single "loudest" color in
    # the UI -- solid fills (Save button, checkmark circle, active
    # status dot) with near-black content on top. Interactive fades step
    # DOWN the ramp since there's nowhere brighter to go.
    accent: str = "#fafafa"
    accent_hover: str = "#e8e8e8"
    accent_pressed: str = "#d4d4d4"
    accent_text_on: str = "#121212"    # text/icons drawn ON a white fill

    # -- status: monochrome, per the v2 direction. Ready and Recording
    # are both white dots in the mockup -- differentiated by the label
    # text and (in Phase 4) a pulse animation on the recording dot,
    # not by hue.
    status_ready: str = "#fafafa"
    status_recording: str = "#fafafa"
    # CHROMATIC EXCEPTIONS. Error red confirmed as a real decision
    # ("Error color will be red" -- placeholder value, may be polished
    # later); pending amber still awaiting its Phase 1 design.
    status_pending: str = "#d4b46a"    # pending re-insertion indicator (placement TBD)
    status_error: str = "#641111"      # failures, destructive actions

    # -- overlay scrim (e.g. a modal backdrop, if we add one later) --
    scrim: str = "#00000099"           # ~60% black


COLORS = _Colors()


# ---------------------------------------------------------------------------
# Typography -- Inter, per the brand sheet
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class _Typography:
    family: str = "Inter"              # brand typeface (brand sheet: Regular/Medium/
                                         # SemiBold/Bold). NOT installed on Windows by
                                         # default -- theme.py must load bundled TTFs via
                                         # QFontDatabase.addApplicationFont() at startup
                                         # (Inter is OFL-licensed, bundling is fine; put the
                                         # .ttf files in wink/ui/assets/fonts/). Until then,
                                         # family_fallback below is what users actually see.
    family_fallback: str = "Segoe UI"  # Windows-native stand-in if Inter fails to load --
                                         # similar enough metrics that layouts won't break.
    family_mono: str = "Cascadia Mono"  # fallback for the recording timer ONLY if tabular
                                         # figures don't work out: the mockup's timer is
                                         # clearly Inter, which has proper tabular numerals
                                         # -- theme.py should enable them via the "tnum"
                                         # OpenType feature (QFont.setFeatures, Qt >= 6.7)
                                         # so tick-by-tick digit widths don't jitter. Only
                                         # if that path fails does a monospace font make
                                         # sense here.

    # Point sizes -- named by role, not by pixel value, so "make all body
    # text bigger" is one edit instead of chasing every literal number.
    size_display: int = 40             # the big recording timer
    size_title: int = 20               # "Ready when you are" / "Recording video..."
    size_section: int = 12             # eyebrow labels: "CURRENT TARGET", "RECENT ACTIVITY"
                                         # (uppercase + letter-spaced at the widget level)
    size_body: int = 13                # card titles, list item primary text, buttons
    size_caption: int = 11             # timestamps, secondary metadata lines, hints

    # Role mapping per the brand sheet's "Phase 4 -- Typography":
    #   window titles -> SemiBold, section headers -> Medium,
    #   body text -> Regular, recording timer -> Bold.
    weight_regular: int = 400          # body text
    weight_medium: int = 500           # section headers
    weight_semibold: int = 600         # window titles
    weight_bold: int = 700             # recording timer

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
    lg: int = 16      # dialogs, the floating Capture HUD pills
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
    duration_fast: int = 120    # hover/press feedback, micro-interactions
    duration_base: int = 200    # most state transitions (Ready -> Recording, tab switches)
    duration_slow: int = 320    # Capture HUD state changes, panel/dialog entrances

    easing_standard: str = "ease_out_cubic"   # entrances -- fast start, gentle settle
    easing_exit: str = "ease_in_cubic"        # exits -- gentle start, fast finish
    easing_emphasized: str = "ease_out_back"  # the checkmark "pop" on a successful save


MOTION = _Motion()


# ---------------------------------------------------------------------------
# Brand assets
# ---------------------------------------------------------------------------

# Corner-bracket logo mark, white on transparent (the tile version with
# the black rounded square + border lives in the same file). Paths are
# relative to this package (wink/ui/) -- resolve via
# Path(__file__).parent / LOGO_SVG at load time, never via cwd.
LOGO_SVG = "assets/logo.svg"


# ---------------------------------------------------------------------------
# Icons
#
# Not a token category with values of its own -- this just records the
# decision so it isn't re-litigated per-widget: Lucide (lucide.dev),
# ISC-licensed (permissive, no attribution required in-UI), MIT-alike in
# practice. ~1600 outline SVG icons on a consistent 24x24 grid, which
# matches the mockup's icon style (settings gear, refresh arrows, help
# circle, external-link arrow, checkmark circle, info circle, target/
# crosshair, clock) closely enough to use directly rather than
# commissioning custom icons -- and in a monochrome UI they can all be
# tinted with the text colors above, no special handling. `python-lucide`
# (PyPI) serves any icon as an SVG string with no JS involved, which
# QSvgRenderer can rasterize straight into a QIcon/QPixmap at whatever
# size a given widget needs.
# ---------------------------------------------------------------------------

ICON_SET = "lucide"
ICON_LIBRARY_URL = "https://lucide.dev/"
ICON_PACKAGE = "python-lucide"  # PyPI
