"""Pillow preview of the intro frames (no Qt needed).

Mirrors IntroSequence.paintEvent geometry EXACTLY, reading the F_*
fraction constants straight from wink/ui/onboarding/intro.py so the
preview can never drift from the real values. Uses the bundled
Inter-Light TTF for the text. Font rasterization differs slightly from
Qt, but positions/sizes are faithful -- good enough to check layout
against the mockups without launching the app.

    python scripts/preview_intro.py 7 out.png [W H]
"""
import os
import re
import sys

from PIL import Image, ImageDraw, ImageFont

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, "..")
INTRO = os.path.join(ROOT, "wink", "ui", "onboarding", "intro.py")
FONT_LIGHT = os.path.join(ROOT, "wink", "ui", "assets", "fonts", "Inter-Light.ttf")

# colors from design_tokens (kept literal here to avoid importing Qt-side code)
BG_APP = "#121212"
BORDER = "#2d2d2d"
WHITE = "#fafafa"
TEXT_PRIMARY = "#f5f5f5"
TEXT_TERTIARY = "#6e6e6e"
RADII_LG = 16


def load_fracs():
    src = open(INTRO, encoding="utf-8").read()
    keys = ["F_CY", "F_CORE", "F_ARM", "F_THICK", "F_GAP_X", "F_GAP_Y",
            "F_TITLE", "F_SUB", "F_SUB_DY"]
    f = {}
    for k in keys:
        m = re.search(rf"^{k}\s*=\s*([0-9.]+)", src, re.M)
        f[k] = float(m.group(1))
    return f


def rrect(draw, box, r, fill):
    draw.rounded_rectangle(box, radius=r, fill=fill)


def text_centered(draw, cx, cy, text, px, color):
    font = ImageFont.truetype(FONT_LIGHT, px)
    bb = draw.textbbox((0, 0), text, font=font)
    tw, th = bb[2] - bb[0], bb[3] - bb[1]
    draw.text((cx - tw / 2 - bb[0], cy - th / 2 - bb[1]), text, font=font, fill=color)


def render(sub, path, W, H):
    F = load_fracs()
    scale = 3  # supersample for crisp AA, downscale at the end
    w, h = W * scale, H * scale
    img = Image.new("RGB", (w, h), BG_APP)
    d = ImageDraw.Draw(img)
    # card border
    d.rounded_rectangle([1, 1, w - 2, h - 2], radius=RADII_LG * scale, outline=BORDER, width=scale)

    cx, cy = w / 2.0, h * F["F_CY"]

    # frame content -- substate 7: Wink + brackets + subtitle
    title = {5: ";)", 6: "Wink", 7: "Wink", 8: "Wink"}.get(sub, "")
    subtitle = "click to continue" if sub in (7, 8) else ""
    show_brk = sub in (3, 4, 5, 6, 7, 8)
    spread = {3: 0.4, 8: 0.25}.get(sub, 1.0)

    if title:
        text_centered(d, cx, cy, title, round(F["F_TITLE"] * w), TEXT_PRIMARY)
    if subtitle:
        text_centered(d, cx, cy + h * F["F_SUB_DY"], subtitle,
                      round(F["F_SUB"] * w), TEXT_TERTIARY)

    if show_brk:
        arm = F["F_ARM"] * w * spread
        thick = arm * F["F_THICK"]
        r = thick / 2.0
        gx = F["F_GAP_X"] * w * spread
        gy = F["F_GAP_Y"] * w * spread
        tlx, tly = cx - gx, cy - gy
        rrect(d, [tlx, tly, tlx + arm, tly + thick], r, WHITE)
        rrect(d, [tlx, tly, tlx + thick, tly + arm], r, WHITE)
        brx, bry = cx + gx, cy + gy
        rrect(d, [brx - arm, bry - thick, brx, bry], r, WHITE)
        rrect(d, [brx - thick, bry - arm, brx, bry], r, WHITE)

    img = img.resize((W, H), Image.LANCZOS)
    img.save(path)
    print(f"substate {sub} -> {path} ({W}x{H})  fracs={F}")


if __name__ == "__main__":
    sub = int(sys.argv[1]) if len(sys.argv) > 1 else 7
    path = sys.argv[2] if len(sys.argv) > 2 else "intro_preview.png"
    W = int(sys.argv[3]) if len(sys.argv) > 3 else 683
    H = int(sys.argv[4]) if len(sys.argv) > 4 else 723
    render(sub, path, W, H)
