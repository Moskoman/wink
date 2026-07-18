"""Offscreen renderer for the onboarding intro substates.

Renders any IntroSequence substate to a PNG without launching the app,
so we can iterate on frame layouts headlessly.

    QT_QPA_PLATFORM=offscreen python scripts/render_intro.py 7 out.png [W H]
"""
import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

HERE = os.path.dirname(os.path.abspath(__file__))
UI = os.path.join(HERE, "..", "wink", "ui")
sys.path.insert(0, os.path.join(HERE, "..", "wink"))
sys.path.insert(0, os.path.join(HERE, ".."))

from PySide6.QtCore import QSize  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

app = QApplication(sys.argv)

from ui.theme import load_fonts  # noqa: E402
family = load_fonts()

from ui.onboarding.intro import IntroSequence  # noqa: E402


def render(sub, path, w, h):
    seq = IntroSequence(font=family)
    seq.resize(QSize(w, h))
    seq.set_substate(sub)
    # force pulse rings to a representative phase for static frames
    seq._pulse_t = 0.25
    pix = seq.grab()
    pix.save(path, "PNG")
    print(f"substate {sub} -> {path} ({w}x{h}), font={family}")


if __name__ == "__main__":
    sub = int(sys.argv[1]) if len(sys.argv) > 1 else 7
    path = sys.argv[2] if len(sys.argv) > 2 else "intro.png"
    w = int(sys.argv[3]) if len(sys.argv) > 3 else 683
    h = int(sys.argv[4]) if len(sys.argv) > 4 else 723
    render(sub, path, w, h)
