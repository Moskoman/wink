"""
theme.py

Qt-side consumer of design_tokens.py -- the place where plain token
data becomes Qt objects. design_tokens stays import-clean (no PySide6);
this module is where PySide6 is allowed in.

For now it only handles font loading. The full QSS builder (replacing
the per-widget f-string stylesheets the skeleton prototypes) lands here
in Phase 1.

Font loading: Inter is the brand typeface but is NOT installed on
Windows by default, so we bundle its TTFs in wink/ui/assets/fonts/ and
register them with Qt at startup via QFontDatabase -- no system install
needed, works the same in a PyInstaller build. Drop these four static
files in (from the Inter release zip -- rsms.me/inter, OFL license,
bundling is explicitly fine):

    Inter-Regular.ttf
    Inter-Medium.ttf
    Inter-SemiBold.ttf
    Inter-Bold.ttf

(InterVariable.ttf also works -- QFontDatabase understands variable
fonts -- but the four statics map 1:1 onto the brand sheet's weights
and avoid any weight-axis surprises in QSS.)

If the folder is empty or loading fails, everything falls back to
Segoe UI (TYPE.family_fallback) and the app still runs -- worst case is
wrong-but-close typography, never a crash.
"""

from pathlib import Path

from PySide6.QtGui import QFontDatabase

try:
    from ui.design_tokens import TYPE
except ImportError:  # imported as a bare module from some other cwd
    import os
    import sys

    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from ui.design_tokens import TYPE

FONTS_DIR = Path(__file__).resolve().parent / "assets" / "fonts"


def load_fonts() -> str:
    """Register bundled font files with Qt and return the family name
    the UI should use: TYPE.family ("Inter") if it actually loaded,
    TYPE.family_fallback ("Segoe UI") otherwise.

    Must be called AFTER QApplication exists (QFontDatabase needs a
    live application object) and BEFORE any stylesheet referencing the
    family is applied.
    """
    # Idempotent: every window calls this on construction, but the TTFs
    # only need registering once per process -- re-adding them creates
    # duplicate family entries in Qt's font database for no benefit.
    if TYPE.family in QFontDatabase.families():
        return TYPE.family

    loaded_families: set[str] = set()
    if FONTS_DIR.is_dir():
        for font_file in sorted(FONTS_DIR.glob("*.ttf")) + sorted(FONTS_DIR.glob("*.otf")):
            font_id = QFontDatabase.addApplicationFont(str(font_file))
            if font_id != -1:
                loaded_families.update(QFontDatabase.applicationFontFamilies(font_id))

    # Variable-font builds register as e.g. "Inter" too, so a simple
    # exact-name check covers both the static and variable cases.
    if TYPE.family in loaded_families:
        return TYPE.family
    return TYPE.family_fallback
