"""Pillow preview of the intro -- static poses AND the animated timeline.

Parses the F_* fractions, the KEY pose table and SEG_MS/HOLD_MS straight
out of wink/ui/onboarding/intro.py (no Qt needed) and reimplements the
same interpolation, so the preview can't drift from the real code.

    python scripts/preview_intro.py 7 out.png [W H]      # a single pose
    python scripts/preview_intro.py gif out.gif [W H]    # the whole timeline
"""
import ast
import os
import re
import subprocess
import sys
import tempfile

from PIL import Image, ImageChops, ImageDraw, ImageFont

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, "..")
INTRO = os.path.join(ROOT, "wink", "ui", "onboarding", "intro.py")
FONT_LIGHT = os.path.join(ROOT, "wink", "ui", "assets", "fonts", "Inter-Light.ttf")

BG_APP = "#121212"
BORDER = "#2d2d2d"
WHITE = "#fafafa"
TEXT_PRIMARY = "#f5f5f5"
TEXT_TERTIARY = "#6e6e6e"
RADII_LG = 16

SRC = open(INTRO, encoding="utf-8").read()


def frac(name):
    return float(re.search(rf"^{name}\s*=\s*([0-9.]+)", SRC, re.M).group(1))


def literal(name):
    for node in ast.parse(SRC).body:
        if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", None) == name:
            return eval(compile(ast.Expression(node.value), "<k>", "eval"),
                        {"__builtins__": {"dict": dict}})
    raise KeyError(name)


F = {k: frac(k) for k in ["F_CY", "F_CORE", "F_ARM", "F_THICK", "F_GAP_X",
                          "F_GAP_Y", "F_TITLE", "F_SUB", "F_SUB_DY"]}
PULSE_MAX = frac("PULSE_MAX_SCALE")
FUSE_KNEE = frac("FUSE_KNEE")
KEY = literal("KEY")
SEG_MS = literal("SEG_MS")
HOLD_MS = literal("HOLD_MS")
ORDER = literal("ORDER")


def ease(t):  # InOutCubic
    return 4 * t ** 3 if t < 0.5 else 1 - (-2 * t + 2) ** 3 / 2


def lerp(a, b, t):
    return a + (b - a) * t


def text_reveal(a, b, t):
    if a == b:
        return a, False
    if a == "":
        return b[:round(t * len(b))], 0.0 < t < 1.0
    if b == "":
        return a[:round((1 - t) * len(a))], 0.0 < t < 1.0
    if t < 0.5:
        return a[:round((1 - 2 * t) * len(a))], True
    return b[:round((2 * t - 1) * len(b))], True


def pose(src, dst, t):
    """Interpolated numeric pose + revealed text between two KEY dicts."""
    p = {k: lerp(src[k], dst[k], t) for k in
         ("ball_op", "ball_scale", "brk_op", "spread", "sub_op")}
    p["pulse"] = src["pulse"] or dst["pulse"]
    p["mask"] = 1.0 if (src.get("mask") or dst.get("mask")) else 0.0
    p["title"], p["tcaret"] = text_reveal(src["title"], dst["title"], t)
    p["sub"], p["scaret"] = text_reveal(src["sub"], dst["sub"], t)
    return p


def draw_text(d, cx, cy, text, caret, px, color, op, scale):
    if op <= 0.01 or (not text and not caret):
        return
    s = text + ("|" if caret else "")
    font = ImageFont.truetype(FONT_LIGHT, px)
    bb = d.textbbox((0, 0), s, font=font)
    tw, th = bb[2] - bb[0], bb[3] - bb[1]
    col = tuple(round(int(color[i:i + 2], 16)) for i in (1, 3, 5))
    d.text((cx - tw / 2 - bb[0], cy - th / 2 - bb[1]), s, font=font,
           fill=col + (round(op * 255),))


def render_pose(p, W, H, scale=3):
    w, h = W * scale, H * scale
    img = Image.new("RGBA", (w, h), BG_APP)
    d = ImageDraw.Draw(img, "RGBA")
    d.rounded_rectangle([1, 1, w - 2, h - 2], radius=RADII_LG * scale, outline=BORDER, width=scale)
    cx, cy = w / 2.0, h * F["F_CY"]
    core = F["F_CORE"] * w

    if p["ball_op"] > 0.01:
        if p["pulse"]:
            base = core * p["ball_scale"]
            for i in range(2):
                phase = (0.25 + i / 2.0) % 1.0
                eased = 1.0 - (1.0 - phase) ** 2
                rr = base * (1.0 + eased * (PULSE_MAX - 1.0))
                a = 0.55 * (1.0 - phase) * p["ball_op"]
                ov = Image.new("RGBA", (w, h), (0, 0, 0, 0))
                od = ImageDraw.Draw(ov)
                od.ellipse([cx - rr, cy - rr, cx + rr, cy + rr], fill=(250, 250, 250, round(a * 255)))
                img.alpha_composite(ov)
                d = ImageDraw.Draw(img, "RGBA")
        r = core * p["ball_scale"]
        d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=(250, 250, 250, round(p["ball_op"] * 255)))

    txt = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    td = ImageDraw.Draw(txt, "RGBA")
    draw_text(td, cx, cy, p["title"], p["tcaret"], round(F["F_TITLE"] * w), TEXT_PRIMARY, 1.0, scale)
    draw_text(td, cx, cy + h * F["F_SUB_DY"], p["sub"], p["scaret"], round(F["F_SUB"] * w), TEXT_TERTIARY, p["sub_op"], scale)
    if p.get("mask", 0) > 0.5:
        gx = F["F_GAP_X"] * w * p["spread"]
        gy = F["F_GAP_Y"] * w * p["spread"]
        mimg = Image.new("L", (w, h), 0)
        ImageDraw.Draw(mimg).rectangle([cx - gx, cy - gy, cx + gx, cy + gy], fill=255)
        txt.putalpha(ImageChops.multiply(txt.getchannel("A"), mimg))
    img.alpha_composite(txt)

    if p["brk_op"] > 0.01:
        arm_full = F["F_ARM"] * w
        thick = arm_full * F["F_THICK"]
        r = thick / 2.0
        fuse = 1.0 - min(1.0, p["spread"] / FUSE_KNEE)
        arm = max(thick, arm_full * (1.0 - fuse))
        off = fuse * thick / 2.0
        gx = F["F_GAP_X"] * w * p["spread"]
        gy = F["F_GAP_Y"] * w * p["spread"]
        col = (250, 250, 250, round(p["brk_op"] * 255))
        tlx, tly = cx - gx - off, cy - gy - off
        d.rounded_rectangle([tlx, tly, tlx + arm, tly + thick], r, fill=col)
        d.rounded_rectangle([tlx, tly, tlx + thick, tly + arm], r, fill=col)
        brx, bry = cx + gx + off, cy + gy + off
        d.rounded_rectangle([brx - arm, bry - thick, brx, bry], r, fill=col)
        d.rounded_rectangle([brx - thick, bry - arm, brx, bry], r, fill=col)

    return img.convert("RGB").resize((W, H), Image.LANCZOS)


def timeline():
    """(src_pose, dst_pose, dur_ms) segments + holds, walking ORDER 1->9."""
    segs = []
    for a, b in zip(ORDER, ORDER[1:]):
        segs.append((KEY[a], KEY[a], HOLD_MS.get(a, 0)))         # hold at a
        segs.append((KEY[a], KEY[b], SEG_MS.get(min(a, b), 500)))  # a -> b
    segs.append((KEY[ORDER[-1]], KEY[ORDER[-1]], 400))
    return segs


def render_gif(path, W, H, dt=40):
    frames = []
    for src, dst, dur in timeline():
        steps = max(1, round(dur / dt))
        for i in range(steps):
            t = ease((i + 1) / steps) if src is not dst else 1.0
            frames.append(render_pose(pose(src, dst, t), W, H))
    tmp = tempfile.mkdtemp()
    paths = []
    for i, fr in enumerate(frames):
        fp = os.path.join(tmp, f"{i:04d}.png")
        fr.save(fp)
        paths.append(fp)
    subprocess.run(["convert", "-delay", str(dt // 10), "-loop", "0"] + paths + [path], check=True)
    print(f"gif -> {path} ({W}x{H}, {len(frames)} frames)")


if __name__ == "__main__":
    arg = sys.argv[1] if len(sys.argv) > 1 else "7"
    out = sys.argv[2] if len(sys.argv) > 2 else "intro_preview.png"
    W = int(sys.argv[3]) if len(sys.argv) > 3 else 683
    H = int(sys.argv[4]) if len(sys.argv) > 4 else 723
    if arg == "gif":
        render_gif(out, W, H)
    else:
        render_pose(pose(KEY[int(arg)], KEY[int(arg)], 1.0), W, H).save(out)
        print(f"pose {arg} -> {out} ({W}x{H})")
