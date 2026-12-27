"""Short animated explainers for the blog posts, in YouTube (16:9) and TikTok (9:16) formats.

    python make_videos.py                 render every specs/*.json, both formats
    python make_videos.py 2026-07-27      only specs whose name contains this text
    python make_videos.py --stills DIR    one contact sheet per spec and format (layout check)

Needs Pillow, numpy, imageio-ffmpeg and Windows (narration voices). See SPEC.md for the script format.
"""
import json, math, random, subprocess, sys, tempfile, wave, zlib
from concurrent.futures import ProcessPoolExecutor, as_completed
from functools import lru_cache
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont
import imageio_ffmpeg

HERE = Path(__file__).resolve().parent
FPS, SR, S = 24, 44100, 1.5
FORMATS = {"youtube": (1280, 720), "tiktok": (720, 1280)}          # logical size; output is x1.5

BRAND, DARK, LIGHT, TINT = (0, 59, 43), (0, 37, 27), (15, 107, 77), (238, 244, 241)
MUTED, WHITE, INK = (100, 108, 104), (255, 255, 255), (28, 40, 35)
RED, GOLD, BLUE, PURPLE = (196, 52, 62), (240, 180, 45), (62, 122, 194), (124, 90, 176)
PALETTE = [LIGHT, GOLD, BLUE, RED, PURPLE, (40, 160, 160)]


# ---------------------------------------------------------------- drawing basics
@lru_cache(None)
def font(px, style="r"):
    name = {"r": "segoeui.ttf", "b": "segoeuib.ttf", "i": "segoeuii.ttf", "h": "seguibl.ttf"}[style]
    return ImageFont.truetype("C:/Windows/Fonts/" + name, max(6, int(px)))


class Pen:
    def __init__(self, im, s=S):
        self.im, self.s = im, s
        self.d = ImageDraw.Draw(im, "RGBA" if im.mode == "RGB" else None)

    def _p(self, v): return [c * self.s for c in v]

    def ellipse(self, box, fill=None, outline=None, width=1):
        self.d.ellipse(self._p(box), fill=fill, outline=outline, width=int(width * self.s))

    def rect(self, box, fill=None, r=0, outline=None, width=1):
        x0, y0, x1, y1 = self._p(box)
        if x1 - x0 < 1 or y1 - y0 < 1:
            return
        r = max(0, min(r * self.s, (x1 - x0) / 2 - 1, (y1 - y0) / 2 - 1))
        self.d.rounded_rectangle((x0, y0, x1, y1), r, fill=fill, outline=outline, width=int(width * self.s))

    def poly(self, pts, fill):
        self.d.polygon([(x * self.s, y * self.s) for x, y in pts], fill=fill)

    def line(self, pts, fill, width=1):
        self.d.line([(x * self.s, y * self.s) for x, y in pts], fill=fill, width=max(1, int(width * self.s)), joint="curve")

    def arc(self, box, a, b, fill, width=1):
        self.d.arc(self._p(box), a, b, fill=fill, width=int(width * self.s))

    def pie(self, box, a, b, fill):
        self.d.pieslice(self._p(box), a, b, fill=fill)

    def text(self, xy, t, fill, size, style="r", anchor="mm", stroke=0, sfill=DARK):
        self.d.text((xy[0] * self.s, xy[1] * self.s), t, font=font(size * self.s, style), fill=fill,
                    anchor=anchor, stroke_width=int(stroke * self.s), stroke_fill=sfill)

    def fit(self, box, t, fill, size, style="r", align="mm", minimum=11):
        """Word-wrap and shrink text until it fits the box."""
        x0, y0, x1, y1 = box
        lines, size = layout(t, size, style, x1 - x0, y1 - y0, minimum)
        lh = size * 1.22
        top = y0 if align[1] == "a" else (y0 + y1 - lh * len(lines)) / 2
        for i, line in enumerate(lines):
            x = x0 if align[0] == "l" else (x0 + x1) / 2
            self.text((x, top + lh * i + lh / 2), line, fill, size, style, align[0] + "m")


@lru_cache(4096)
def layout(t, size, style, w, h, minimum=11):
    size = int(size)
    while True:
        f, lines = font(size * S, style), [""]
        for word in str(t).split():
            trial = (lines[-1] + " " + word).strip()
            if f.getlength(trial) > w * S and lines[-1]:
                lines.append(word)
            else:
                lines[-1] = trial
        if size <= minimum or (len(lines) * size * 1.22 <= h and max(f.getlength(x) for x in lines) <= w * S):
            return lines, size
        size -= 1


def sprite(w, h, paint):
    im = Image.new("RGBA", (int(w * S * 2), int(h * S * 2)), (0, 0, 0, 0))
    paint(Pen(im, S * 2))
    return im.resize((int(w * S), int(h * S)), Image.LANCZOS)


def put(frame, spr, cx, cy, scale=1.0):
    if scale <= .03:
        return
    if abs(scale - 1) > .001:
        spr = spr.resize((max(1, int(spr.width * scale)), max(1, int(spr.height * scale))), Image.BILINEAR)
    frame.paste(spr, (int(cx * S - spr.width / 2), int(cy * S - spr.height / 2)), spr)


def ease(x):
    x = min(1, max(0, x))
    return x * x * (3 - 2 * x)


def pop(x):
    x = min(1, max(0, x))
    return 1 + 2.7 * (x - 1) ** 3 + 1.7 * (x - 1) ** 2


# ---------------------------------------------------------------- characters and icons
LOOKS = {   # name: skin, hair, style, shirt, glasses, moustache, voice, pitch
    "nick": ((240, 196, 160), (95, 60, 40), "short", (120, 95, 80), True, True, "Microsoft David Desktop", 1.05),
    "maria": ((232, 182, 145), (60, 35, 30), "bun", (188, 74, 96), False, False, "Microsoft Zira Desktop", .93),
    "sam": ((168, 112, 80), (30, 22, 20), "curly", (62, 122, 194), False, False, "Microsoft David Desktop", 1.12),
    "eleni": ((244, 205, 172), (170, 90, 40), "long", (124, 90, 176), True, False, "Microsoft Zira Desktop", .96),
    "george": ((226, 176, 138), (150, 150, 155), "bald", (70, 100, 90), False, True, "Microsoft David Desktop", .92),
}


@lru_cache(None)
def owner(look, mood, mouth=0, blink=False):
    skin, hair, style, shirt, glasses, tache = LOOKS[look][:6]

    def paint(p):
        if style == "long":
            p.rect((45, 45, 205, 215), hair, 60)
        p.rect((58, 165, 192, 300), shirt, 45)
        p.rect((88, 205, 162, 300), (245, 240, 228), 10)           # apron
        p.line([(95, 208), (80, 170)], (245, 240, 228), 8); p.line([(155, 208), (170, 170)], (245, 240, 228), 8)
        for side in (-1, 1):
            sx = 125 + side * 55
            if mood == "happy":
                ex, ey = 125 + side * 103, 130
            elif mood == "think" and side == 1:
                ex, ey = 160, 188
            else:
                ex, ey = 125 + side * 84, 268
            p.line([(sx, 195), (ex, ey)], shirt, 30)
            p.ellipse((ex - 17, ey - 17, ex + 17, ey + 17), skin)
        if style == "bun":
            p.ellipse((100, 5, 150, 55), hair)
        p.ellipse((55, 40, 195, 180), skin)
        p.ellipse((45, 100, 68, 130), skin); p.ellipse((182, 100, 205, 130), skin)
        if style == "curly":
            for x, y in ((70, 70), (85, 48), (110, 36), (138, 36), (163, 48), (180, 70), (124, 44), (62, 95), (188, 95)):
                p.ellipse((x - 23, y - 23, x + 23, y + 23), hair)
        elif style == "bald":
            p.ellipse((52, 75, 76, 125), hair); p.ellipse((174, 75, 198, 125), hair)
        else:
            p.pie((55, 32, 195, 130), 180, 360, hair)
            p.ellipse((55, 55, 80, 112), hair); p.ellipse((170, 55, 195, 112), hair)
        for x in (98, 152):
            if glasses:
                p.ellipse((x - 22, 82, x + 22, 126), WHITE, (50, 40, 40), 4)
            else:
                p.ellipse((x - 14, 90, x + 14, 120), WHITE)
            if blink:
                p.line([(x - 9, 105), (x + 9, 105)], (30, 30, 30), 4)
            else:
                r = 10 if mood == "shock" else 7
                p.ellipse((x - r, 105 - r, x + r, 105 + r), (30, 30, 30))
                p.ellipse((x - 1, 100, x + 4, 105), WHITE)
        if glasses:
            p.line([(118, 102), (132, 102)], (50, 40, 40), 4)
        tilt = {"sad": -10, "shock": 0, "happy": 0, "think": 7}[mood]
        lift = -6 if mood == "shock" else 0
        p.line([(80, 79 + lift - tilt / 2), (112, 76 + lift + tilt / 2)], hair, 6)
        p.line([(138, 76 + lift - tilt / 2 * (-1 if mood == "sad" else 1)), (170, 79 + lift + tilt / 2 * (-1 if mood == "sad" else 1))], hair, 6)
        p.ellipse((115, 114, 135, 138), tuple(int(c * .9) for c in skin))
        if tache:
            p.ellipse((84, 132, 128, 150), hair); p.ellipse((122, 132, 166, 150), hair)
        lip = (120, 45, 50)
        if mouth:
            p.ellipse((110, 147, 140, 147 + 7 + 9 * mouth), lip)
        elif mood == "happy":
            p.pie((100, 120, 150, 172), 25, 155, lip)
        elif mood == "shock":
            p.ellipse((113, 148, 137, 170), lip)
        elif mood == "sad":
            p.arc((105, 153, 145, 180), 205, 335, lip, 5)
        else:
            p.line([(110, 158), (140, 155)], lip, 5)
    return sprite(250, 310, paint)


@lru_cache(None)
def kedri(mouth=0, blink=False, wave_=0):
    """The guide: a little cedar tree with a face."""
    def paint(p):
        p.rect((108, 252, 142, 292), (130, 84, 52), 6)
        for i in range(4):
            y, hw = 8 + i * 52, 46 + i * 22
            pts = [(125, y)]
            for k in range(1, 5):
                pts.append((125 + hw * k / 4, y + 100 * k / 4 + (7 if k % 2 else -5)))
            pts.append((125, y + 84))
            for k in range(4, 0, -1):
                pts.append((125 - hw * k / 4, y + 100 * k / 4 + (7 if k % 2 else -5)))
            p.poly(pts, LIGHT if i % 2 == 0 else (22, 122, 88))
        p.line([(42, 196), (8, 170 - wave_ * 16)], (130, 84, 52), 11)
        p.line([(208, 196), (242, 200 + wave_ * 8)], (130, 84, 52), 11)
        for x in (102, 148):
            p.ellipse((x - 19, 102, x + 19, 142), WHITE)
            if blink:
                p.line([(x - 11, 123), (x + 11, 123)], DARK, 5)
            else:
                p.ellipse((x - 9, 112, x + 9, 132), DARK); p.ellipse((x, 115, x + 6, 121), WHITE)
        for x in (78, 172):
            p.ellipse((x - 13, 144, x + 13, 158), (240, 140, 150, 190))
        if mouth:
            p.ellipse((110, 150, 140, 158 + 11 * mouth), DARK)
        else:
            p.pie((103, 130, 147, 174), 25, 155, DARK)
    return sprite(250, 300, paint)


def icon(p, name, cx, cy, r, col=LIGHT):
    """Simple vector icons inside a circle of radius r."""
    u = r / 50
    def P(pts): return [(cx + x * u, cy + y * u) for x, y in pts]
    def B(x0, y0, x1, y1): return (cx + x0 * u, cy + y0 * u, cx + x1 * u, cy + y1 * u)
    p.ellipse(B(-50, -50, 50, 50), col)
    w, W_ = 6 * u, WHITE
    if name == "money":
        p.text((cx, cy - 3 * u), "€", W_, 62 * u, "b")
    elif name == "box":
        p.poly(P([(-26, -12), (0, -26), (26, -12), (0, 2)]), W_)
        p.poly(P([(-26, -7), (-3, 6), (-3, 30), (-26, 17)]), W_); p.poly(P([(26, -7), (3, 6), (3, 30), (26, 17)]), W_)
    elif name == "clock":
        p.ellipse(B(-28, -28, 28, 28), None, W_, w); p.line(P([(0, -16), (0, 0), (13, 8)]), W_, w)
    elif name == "chart":
        for i, h in enumerate((20, 34, 50)):
            p.rect(B(-27 + i * 20, 25 - h, -13 + i * 20, 25), W_)
    elif name == "people":
        for x, y, k in ((-12, -8, 1.0), (16, -2, .8)):
            p.ellipse(B(x - 10 * k, y - 20 * k, x + 10 * k, y), W_); p.pie(B(x - 18 * k, y + 3, x + 18 * k, y + 3 + 40 * k), 180, 360, W_)
    elif name == "truck":
        p.rect(B(-31, -16, 8, 14), W_, 3 * u); p.poly(P([(11, -6), (24, -6), (32, 5), (32, 14), (11, 14)]), W_)
        for x in (-17, 19):
            p.ellipse(B(x - 9, 8, x + 9, 26), W_, col, 3 * u)
    elif name == "warning":
        p.poly(P([(0, -30), (31, 24), (-31, 24)]), W_); p.line(P([(0, -10), (0, 7)]), col, w); p.ellipse(B(-4, 12, 4, 20), col)
    elif name == "bulb":
        p.ellipse(B(-21, -31, 21, 11), W_); p.rect(B(-11, 5, 11, 20), W_); p.rect(B(-9, 23, 9, 30), W_, 3 * u)
    elif name == "check":
        p.line(P([(-24, 2), (-7, 19), (26, -16)]), W_, 10 * u)
    elif name == "cart":
        p.line(P([(-32, -24), (-20, -22), (-12, 10), (22, 10), (30, -12), (-17, -12)]), W_, w)
        for x in (-8, 18):
            p.ellipse(B(x - 6, 16, x + 6, 28), W_)
    elif name == "gear":
        for i in range(8):
            a = i * math.pi / 4
            p.line(P([(0, 0), (31 * math.cos(a), 31 * math.sin(a))]), W_, 11 * u)
        p.ellipse(B(-22, -22, 22, 22), W_); p.ellipse(B(-9, -9, 9, 9), col)
    elif name == "target":
        for k, c in ((31, W_), (21, col), (13, W_), (5, col)):
            p.ellipse(B(-k, -k, k, k), c)
    elif name == "calendar":
        p.rect(B(-28, -23, 28, 28), W_, 5 * u); p.line(P([(-28, -9), (28, -9)]), col, 4 * u)
        for x in (-14, 14):
            p.line(P([(x, -31), (x, -17)]), W_, w)
        for x in (-14, 0, 14):
            for y in (2, 16):
                p.rect(B(x - 4, y - 4, x + 4, y + 4), col)
    elif name == "tag":
        p.poly(P([(-28, -26), (4, -26), (31, 3), (3, 31), (-28, 1)]), W_); p.ellipse(B(-19, -18, -8, -7), col)
    elif name == "scale":
        p.line(P([(0, -26), (0, 26)]), W_, w); p.line(P([(-24, -18), (24, -18)]), W_, w); p.line(P([(-14, 27), (14, 27)]), W_, w)
        for x in (-23, 23):
            p.pie(B(x - 14, -8, x + 14, 18), 0, 180, W_); p.line(P([(x - 12, 4), (x, -18), (x + 12, 4)]), W_, 2.5 * u)
    elif name == "search":
        p.ellipse(B(-27, -27, 13, 13), None, W_, 8 * u); p.line(P([(9, 9), (27, 27)]), W_, 10 * u)
    elif name == "factory":
        p.poly(P([(-29, 27), (-29, -20), (-17, -20), (-15, 0), (2, -11), (2, 0), (20, -11), (20, 0), (30, -6), (30, 27)]), W_)
        for x in (-16, 0, 16):
            p.rect(B(x - 4, 10, x + 4, 19), col)
    elif name == "phone":
        p.rect(B(-17, -30, 17, 30), W_, 7 * u); p.rect(B(-12, -22, 12, 19), col); p.ellipse(B(-3, 22, 3, 28), col)
    elif name == "star":
        p.poly(P([((31 if i % 2 == 0 else 13) * math.sin(i * math.pi / 5), -(31 if i % 2 == 0 else 13) * math.cos(i * math.pi / 5))
                  for i in range(10)]), W_)
    elif name == "doc":
        p.poly(P([(-21, -30), (9, -30), (23, -16), (23, 30), (-21, 30)]), W_)
        for y in (-10, 2, 14):
            p.line(P([(-11, y), (13, y)]), col, 4 * u)
    else:
        p.text((cx, cy), "?", W_, 56 * u, "b")


# ---------------------------------------------------------------- background and frame furniture
@lru_cache(8)
def background(fmt, kind):
    lw, lh = FORMATS[fmt]
    w, h = int(lw * S), int(lh * S)
    top, bottom = ((0, 40, 29), (14, 96, 71)) if kind == "dark" else ((246, 249, 247), (212, 229, 220))
    k = np.linspace(0, 1, h)[:, None]
    col = (np.array(top) * (1 - k) + np.array(bottom) * k).astype(np.uint8)
    im = Image.fromarray(np.repeat(col[:, None, :], w, 1), "RGB")
    p, rnd = Pen(im), random.Random(5)
    tree = (255, 255, 255, 16) if kind == "dark" else (0, 59, 43, 16)
    for _ in range(14):                                            # faint cedar forest along the bottom
        x, s = rnd.uniform(0, lw), rnd.uniform(.6, 1.5)
        for i in range(3):
            y = lh - (190 - i * 45) * s
            p.poly([(x, y), (x - (30 + i * 17) * s, y + 75 * s), (x + (30 + i * 17) * s, y + 75 * s)], tree)
        p.rect((x - 7 * s, lh - 30 * s, x + 7 * s, lh), tree)
    return im


def bubbles_bg(p, t, fmt):
    lw, lh = FORMATS[fmt]
    rnd = random.Random(2)
    for _ in range(18):
        x, y, r, sp = rnd.uniform(0, lw), rnd.uniform(0, lh), rnd.uniform(3, 9), rnd.uniform(8, 26)
        y = (y - t * sp) % lh
        p.ellipse((x - r, y - r, x + r, y + r), (240, 180, 45, 70))


def card(p, box, fill=WHITE, r=22):
    x0, y0, x1, y1 = box
    p.rect((x0 + 5, y0 + 9, x1 + 5, y1 + 9), (0, 30, 20, 38), r)
    p.rect(box, fill, r)


def callout(p, box, text, t, at):
    k = pop((t - at) * 2.2) if t > at else 0
    if k <= .05:
        return
    x0, y0, x1, y1 = box
    g = (1 - k) * 20
    p.rect((x0 + g, y0 + g / 3, x1 - g, y1 - g / 3), BRAND, (y1 - y0) / 2)
    p.fit((x0 + 24, y0 + 4, x1 - 24, y1 - 4), text, WHITE, 27, "b")


def fmt_value(v, sc):
    s = f"{v:,.0f}" if abs(v) >= 1000 or float(v).is_integer() else f"{v:,.2f}".rstrip("0").rstrip(".")
    return f"{sc.get('prefix', '')}{s}{sc.get('suffix', '')}"


# ---------------------------------------------------------------- visuals
# Each takes (pen, scene, box, t) and draws inside box. Items appear one after another.
def v_bars(p, sc, box, t):
    x0, y0, x1, y1 = box
    card(p, box)
    bars = sc["bars"]
    hi = max(abs(b["value"]) for b in bars) or 1
    n = len(bars)
    slot = (x1 - x0 - 40) / n
    zero = y1 - 90
    for i, b in enumerate(bars):
        k = ease((t - .4 - i * .35) / .9)
        cx = x0 + 20 + slot * (i + .5)
        h = (y1 - y0 - 160) * abs(b["value"]) / hi * k
        col = RED if b["value"] < 0 or b.get("bad") else GOLD if b.get("highlight") else LIGHT
        bw = min(slot * .66, 130)
        p.rect((cx - bw / 2, zero - max(h, 3), cx + bw / 2, zero), col, 8)
        if k > .05:
            p.fit((cx - slot / 2 + 2, zero - h - 42, cx + slot / 2 - 2, zero - h - 6), fmt_value(b["value"] * k if k < 1 else b["value"], sc), col if col != GOLD else (170, 115, 0), 27, "b")
        p.fit((cx - slot / 2 + 3, zero + 10, cx + slot / 2 - 3, y1 - 8), b["label"], INK, 22, "b")


def v_line(p, sc, box, t):
    x0, y0, x1, y1 = box
    card(p, box)
    vals = sc["values"]
    fc = sc.get("forecast", 0)
    limits = sc.get("limits") or []
    lo = min(list(vals) + limits)
    hi = max(list(vals) + limits)
    pad = (hi - lo) * .12 or 1
    lo, hi = lo - pad, hi + pad
    L, R, T, B = x0 + 40, x1 - 40, y0 + 62, y1 - 66
    X = lambda i: L + (R - L) * i / (len(vals) - 1)
    Y = lambda v: B - (B - T) * (v - lo) / (hi - lo)
    p.line([(L, B), (R, B)], MUTED, 2); p.line([(L, T), (L, B)], MUTED, 2)
    for v in limits:
        for i in range(0, 30, 2):
            p.line([(L + (R - L) * i / 30, Y(v)), (L + (R - L) * (i + 1) / 30, Y(v))], RED, 3)
    shown = ease((t - .3) / 3.2) * (len(vals) - 1)
    split = len(vals) - 1 - fc
    for i in range(len(vals) - 1):
        if shown <= i:
            break
        k = min(1, shown - i)
        a, b = (X(i), Y(vals[i])), (X(i + 1), Y(vals[i + 1]))
        e = (a[0] + (b[0] - a[0]) * k, a[1] + (b[1] - a[1]) * k)
        if i >= split:
            for j in range(3):
                s0, s1 = j / 3, j / 3 + .2
                if s0 < k:
                    p.line([(a[0] + (b[0] - a[0]) * s0, a[1] + (b[1] - a[1]) * s0),
                            (a[0] + (b[0] - a[0]) * min(k, s1), a[1] + (b[1] - a[1]) * min(k, s1))], GOLD, 7)
        else:
            p.line([a, e], LIGHT, 7)
    for i, v in enumerate(vals):
        if i <= shown:
            out = bool(limits) and (v > max(limits) or v < min(limits))
            c, r = (RED, 11) if out else (GOLD if i > split else LIGHT, 7)
            p.ellipse((X(i) - r, Y(v) - r, X(i) + r, Y(v) + r), c, WHITE, 2)
    labels = sc.get("labels", [])
    if labels:
        for i, s in enumerate(labels):
            x = L + (R - L) * i / max(1, len(labels) - 1)
            p.text((x, B + 24), s, MUTED, 18, anchor="lm" if i == 0 else "rm" if i == len(labels) - 1 else "mm")
    p.fit((x0 + 30, y0 + 12, x1 - 30, y0 + 52), sc.get("caption", ""), INK, 24, "b")
    if fc:
        p.text((R, B + 48), "- - forecast", (170, 115, 0), 18, "b", "rm")


def v_donut(p, sc, box, t):
    x0, y0, x1, y1 = box
    card(p, box)
    slices = sc["slices"]
    total = sum(s["value"] for s in slices)
    wide = (x1 - x0) > (y1 - y0) * 1.25
    if wide:
        r = min((y1 - y0) / 2 - 30, (x1 - x0) * .24)
        cx, cy = x0 + r + 40, (y0 + y1) / 2
        lx0, ly0, lx1, ly1 = cx + r + 35, y0 + 40, x1 - 25, y1 - 40
    else:
        r = min((x1 - x0) / 2 - 80, (y1 - y0) * .28)
        cx, cy = (x0 + x1) / 2, y0 + r + 28
        lx0, ly0, lx1, ly1 = x0 + 40, cy + r + 18, x1 - 30, y1 - 14
    sweep = ease((t - .3) / 1.8) * 360
    a = -90
    for i, s in enumerate(slices):
        span = s["value"] / total * 360
        end = min(a + span, -90 + sweep)
        if end > a:
            p.pie((cx - r, cy - r, cx + r, cy + r), a, end, PALETTE[i % 6])
        a += span
    p.ellipse((cx - r * .55, cy - r * .55, cx + r * .55, cy + r * .55), WHITE)
    if sc.get("center"):
        p.fit((cx - r * .5, cy - r * .4, cx + r * .5, cy + r * .4), sc["center"], BRAND, r * .34, "h")
    row = (ly1 - ly0) / len(slices)
    for i, s in enumerate(slices):
        if t > .6 + i * .35:
            y = ly0 + row * (i + .5)
            p.rect((lx0, y - 13, lx0 + 26, y + 13), PALETTE[i % 6], 6)
            p.fit((lx0 + 40, y - row / 2 + 2, lx1, y + row / 2 - 2), s["label"], INK, 27, "b", "lm")


def v_stats(p, sc, box, t):
    x0, y0, x1, y1 = box
    stats = sc["stats"]
    n = len(stats)
    wide = (x1 - x0) > (y1 - y0) * 1.25
    for i, s in enumerate(stats):
        k = pop((t - .3 - i * .7) * 1.8) if t > .3 + i * .7 else 0
        if k <= .05:
            continue
        if wide:
            w = (x1 - x0 - 24 * (n - 1)) / n
            b = (x0 + i * (w + 24), y0 + 40, x0 + i * (w + 24) + w, y1 - 40)
        else:
            h = (y1 - y0 - 22 * (n - 1)) / n
            b = (x0, y0 + i * (h + 22), x1, y0 + i * (h + 22) + h)
        g = (1 - k) * 40
        b = (b[0] + g, b[1] + g, b[2] - g, b[3] - g)
        card(p, b)
        mid = b[1] + (b[3] - b[1]) * .58
        p.fit((b[0] + 16, b[1] + 8, b[2] - 16, mid), s["value"], PALETTE[(0, 2, 3, 4)[i % 4]], 74, "h")
        p.fit((b[0] + 18, mid, b[2] - 18, b[3] - 10), s["label"], INK, 27)


def v_cards(p, sc, box, t):
    x0, y0, x1, y1 = box
    cards = sc["cards"]
    n = len(cards)
    cols = 2 if n == 4 else 1
    rows = math.ceil(n / cols)
    w, h = (x1 - x0 - 20 * (cols - 1)) / cols, (y1 - y0 - 20 * (rows - 1)) / rows
    for i, c in enumerate(cards):
        k = ease((t - .3 - i * .8) / .45)
        if k <= 0:
            continue
        x, y = x0 + (i % cols) * (w + 20) + (1 - k) * 80, y0 + (i // cols) * (h + 20)
        card(p, (x, y, x + w, y + h))
        r = min(42, h * .3, w * .13)
        icon(p, c.get("icon", "bulb"), x + r + 16, y + h / 2, r, PALETTE[(0, 2, 4, 3)[i % 4]])
        tx = x + 2 * r + 30
        p.fit((tx, y + h * .08, x + w - 12, y + h * .46), c["title"], BRAND, 29, "b", "lm")
        p.fit((tx, y + h * .47, x + w - 12, y + h * .94), c.get("text", ""), INK, 23, "r", "lm")


def v_pain(p, sc, box, t):
    x0, y0, x1, y1 = box
    items = sc["items"]
    h = (y1 - y0 - 24 * (len(items) - 1)) / len(items)
    h = min(h, 150)
    top = (y0 + y1 - h * len(items) - 24 * (len(items) - 1)) / 2
    for i, it in enumerate(items):
        k = pop((t - .3 - i * .9) * 1.8) if t > .3 + i * .9 else 0
        if k <= .05:
            continue
        y = top + i * (h + 24) + math.sin(t * 2.4 + i) * 4
        g = (1 - k) * 60
        card(p, (x0 + g, y, x1 - g, y + h), (255, 244, 242))
        r = min(44, h * .34)
        icon(p, it.get("icon", "warning"), x0 + g + r + 22, y + h / 2, r, RED)
        p.fit((x0 + g + 2 * r + 46, y + 10, x1 - g - 18, y + h - 10), it["text"], INK, 34, "b", "lm")


def v_table(p, sc, box, t):
    x0, y0, x1, y1 = box
    cols, rows = sc["columns"], sc["rows"]
    rh = min((y1 - y0 - 30) / (len(rows) + 1), 86)
    top = (y0 + y1 - rh * (len(rows) + 1) - 20) / 2
    card(p, (x0, top, x1, top + rh * (len(rows) + 1) + 20))
    first = .4 if len(cols) == 3 else .55
    widths = [first] + [(1 - first) / (len(cols) - 1)] * (len(cols) - 1)
    edges = [x0 + 14]
    for w in widths:
        edges.append(edges[-1] + (x1 - x0 - 28) * w)
    p.rect((x0 + 10, top + 10, x1 - 10, top + rh + 6), BRAND, 14)
    for j, c in enumerate(cols):
        p.fit((edges[j] + 8, top + 12, edges[j + 1] - 8, top + rh + 4), c, WHITE, 25, "b")
    for i, row in enumerate(rows):
        if t < .5 + i * .5:
            break
        y = top + 12 + rh * (i + 1)
        hl = i == sc.get("highlight", -1) and t > .8 + len(rows) * .5
        if hl or i % 2 == 0:
            p.rect((x0 + 10, y + 2, x1 - 10, y + rh - 2), (255, 226, 140) if hl else TINT, 12)
        for j, cell in enumerate(row):
            p.fit((edges[j] + 8, y + 4, edges[j + 1] - 8, y + rh - 4), cell, INK, 26, "b" if j == 0 or hl else "r")


def v_quadrant(p, sc, box, t):
    x0, y0, x1, y1 = box
    card(p, box)
    L, R, T, B = x0 + 56, x1 - 20, y0 + 20, y1 - 56
    mx, my = (L + R) / 2, (T + B) / 2
    cells = [(L, T, mx, my), (mx, T, R, my), (L, my, mx, B), (mx, my, R, B)]   # TL TR BL BR
    tints = [(226, 236, 250), (222, 243, 230), (240, 240, 240), (253, 240, 210)]
    rnd = random.Random(zlib.crc32(sc["title"].encode()))
    for i, (cell, name) in enumerate(zip(cells, sc["quadrants"])):
        if t < .3 + i * .5:
            continue
        p.rect((cell[0] + 3, cell[1] + 3, cell[2] - 3, cell[3] - 3), tints[i], 12)
        p.fit((cell[0] + 10, cell[1] + 10, cell[2] - 10, cell[1] + 66), name, BRAND, 27, "b")
        for j in range(5):
            x = rnd.uniform(cell[0] + 24, cell[2] - 24)
            y = rnd.uniform(cell[1] + 82, cell[3] - 20)
            if t > 1.8 + (i * 5 + j) * .08:
                p.ellipse((x - 9, y - 9, x + 9, y + 9), PALETTE[(2, 0, 3, 1)[i]], WHITE, 2)
    p.fit((L, B + 8, R, y1 - 8), sc["x_label"] + "  →", INK, 23, "b")
    label = sc["y_label"] + "  →"
    lines, size = layout(label, 23, "b", B - T, 34)
    tmp = Image.new("RGBA", (int((B - T) * S), int(36 * S)), (0, 0, 0, 0))
    Pen(tmp).text(((B - T) / 2, 18), label, INK, size, "b")
    put(p.im, tmp.rotate(90, expand=True), x0 + 30, (T + B) / 2)


def v_route(p, sc, box, t):
    x0, y0, x1, y1 = box
    card(p, box, (232, 240, 228))
    for i in range(1, 5):
        p.line([(x0 + (x1 - x0) * i / 5, y0 + 8), (x0 + (x1 - x0) * i / 5 - 40, y1 - 8)], WHITE, 12)
        p.line([(x0 + 8, y0 + (y1 - y0) * i / 5), (x1 - 8, y0 + (y1 - y0) * i / 5 + 24)], WHITE, 12)
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    n = sc.get("stops", 7)
    rnd = random.Random(4)
    pts = [(cx + (x1 - x0) * .39 * math.cos(2 * math.pi * i / n + .4) * rnd.uniform(.7, 1),
            cy + (y1 - y0) * .37 * math.sin(2 * math.pi * i / n + .4) * rnd.uniform(.7, 1)) for i in range(n)]
    path = [(cx, cy)] + pts + [(cx, cy)]
    lengths = [math.dist(a, b) for a, b in zip(path, path[1:])]
    travelled = ((t - 1) / 5 % 1.15) * sum(lengths) if t > 1 else 0
    van, left = path[0], travelled
    for (a, b), d in zip(zip(path, path[1:]), lengths):
        if left <= 0:
            break
        k = min(1, left / d)
        van = (a[0] + (b[0] - a[0]) * k, a[1] + (b[1] - a[1]) * k)
        p.line([a, van], BLUE, 8)
        left -= d
    for i, (x, y) in enumerate(pts):
        if t > .2 + i * .12:
            p.ellipse((x - 16, y - 16, x + 16, y + 16), RED, WHITE, 4)
    icon(p, "factory", cx, cy, 38, BRAND)
    icon(p, "truck", van[0], van[1], 30, GOLD)


def v_timeline(p, sc, box, t):
    x0, y0, x1, y1 = box
    card(p, box)
    rows = sc["rows"]
    end = max(r["start"] + r["length"] for r in rows)
    L, R = x0 + min(190, (x1 - x0) * .3), x1 - 24
    rh = min((y1 - y0 - 40) / len(rows), 80)
    top = (y0 + y1 - rh * len(rows)) / 2
    for i, r in enumerate(rows):
        y = top + rh * i
        p.fit((x0 + 16, y + 6, L - 10, y + rh - 6), r["label"], INK, 24, "b", "lm")
        k = ease((t - .5 - i * .55) / .6)
        a = L + (R - L) * r["start"] / end
        b = a + (R - L) * r["length"] / end * k
        p.rect((L, y + rh * .2, R, y + rh * .8), TINT, 8)
        p.rect((a, y + rh * .2, b, y + rh * .8), RED if r.get("late") else PALETTE[i % 3], 8)


def v_checklist(p, sc, box, t):
    x0, y0, x1, y1 = box
    items = sc["items"]
    h = min((y1 - y0 - 20 * (len(items) - 1)) / len(items), 140)
    top = (y0 + y1 - h * len(items) - 20 * (len(items) - 1)) / 2
    for i, text in enumerate(items):
        y = top + i * (h + 20)
        card(p, (x0, y, x1, y + h))
        r = min(34, h * .3)
        done = t > 1 + i * 1.2
        if done:
            icon(p, "check", x0 + r + 22, y + h / 2, r * max(.3, pop((t - 1 - i * 1.2) * 2.5)), LIGHT)
        else:
            p.ellipse((x0 + 22, y + h / 2 - r, x0 + 22 + 2 * r, y + h / 2 + r), None, MUTED, 4)
        p.fit((x0 + 2 * r + 46, y + 8, x1 - 18, y + h - 8), text, INK, 32, "b", "lm")


VISUALS = {"bars": v_bars, "line": v_line, "donut": v_donut, "stats": v_stats, "cards": v_cards, "pain": v_pain,
           "table": v_table, "quadrant": v_quadrant, "route": v_route, "timeline": v_timeline,
           "checklist": v_checklist}
MOODS = {"pain": "sad", "cards": "think", "checklist": "happy"}


# ---------------------------------------------------------------- composing a frame
def characters(p, frame, spec, sc, fmt, t, speaker, talking, where):
    """where: list of (who, cx, cy, scale)."""
    mouth = 1 + int(t * 9) % 2 if talking else 0
    blink = (t % 3.6) < .13
    for who, cx, cy, scale in where:
        mine = talking and speaker == who
        bob = math.sin(t * (7 if mine else 2.2) + (0 if who == "owner" else 2)) * (5 if mine else 3)
        if who == "owner":
            spr = owner(spec["owner"], sc.get("mood") or MOODS.get(sc["type"], "think"), mouth if mine else 0, blink)
        else:
            spr = kedri(mouth if mine else 0, blink, int(math.sin(t * 3) > 0))
        enter = pop(t * 2.5) if sc["type"] in ("hook", "outro") else 1
        put(frame, spr, cx, cy + bob, scale * max(.3, enter))


def draw_scene(spec, sc, fmt, t, dur, line, talking):
    lw, lh = FORMATS[fmt]
    tall = fmt == "tiktok"
    kind = sc["type"]
    frame = background(fmt, "dark" if kind in ("hook", "outro") else "light").copy()
    p = Pen(frame)
    bubbles_bg(p, t, fmt)
    speaker = line[0] if line else None

    if kind == "hook":
        if tall:
            p.text((360, 150), "KEDROS ANALYTICS", GOLD, 30, "b")
            p.fit((50, 200, 670, 590), sc["title"], WHITE, 76 * max(.6, pop(t * 1.8)), "h")
            where = [("owner", 215, 760, 1.05), ("guide", 510, 775, .9)]
        else:
            p.text((640, 62), "KEDROS ANALYTICS", GOLD, 26, "b")
            p.fit((300, 105, 980, 515), sc["title"], WHITE, 68 * max(.6, pop(t * 1.8)), "h")
            where = [("owner", 170, 400, 1.05), ("guide", 1110, 405, 1.0)]
    elif kind == "outro":
        if tall:
            put(frame, kedri(1 + int(t * 9) % 2 if talking else 0, (t % 3.6) < .13, int(math.sin(t * 5) > 0)), 360, 265, 1.15 * max(.3, pop(t * 2)))
            p.fit((50, 450, 670, 590), sc["title"], WHITE, 56, "h")
            boxes = ((60, 610, 660, 760), (60, 785, 660, 885))
            where = []
        else:
            p.fit((270, 45, 1010, 210), sc["title"], WHITE, 56, "h")
            boxes = ((300, 235, 980, 400), (300, 425, 980, 530))
            where = [("guide", 145, 380, 1.0), ("owner", 1135, 375, 1.0)]
        card(p, boxes[0], TINT)
        b = boxes[0]
        p.fit((b[0] + 20, b[1] + 12, b[2] - 20, (b[1] + b[3]) / 2 + 8), "Read the full post", BRAND, 40, "h")
        p.fit((b[0] + 20, (b[1] + b[3]) / 2 + 8, b[2] - 20, b[3] - 14), "mattprotopapas.github.io", LIGHT, 34, "b")
        b = boxes[1]
        g = 4 * math.sin(t * 5)
        p.rect((b[0] - g, b[1] - g / 2, b[2] + g, b[3] + g / 2), GOLD, 50)
        p.fit((b[0] + 24, b[1] + 6, b[2] - 24, b[3] - 6), "Book a free call: kedrosanalytics.com", DARK, 33, "b")
    else:
        head = (40, 70, 680, 200) if tall else (60, 14, 1220, 100)
        p.fit(head, sc["title"], BRAND, 52 if tall else 46, "h")
        note = sc.get("note")
        extra = sc.get("callout")
        if tall:
            box = (38, 215, 682, 720 if extra else 768)
            cy, k = (892, .5) if extra else (872, .6)
            where = [("owner", 135, cy, k), ("guide", 590, cy, k * .97)]
        else:
            box = (290, 112, 1240, 490 if extra else 565)
            where = [("owner", 145, 430, .9)] if speaker != "guide" else [("guide", 145, 430, .92)]
        VISUALS[kind](p, sc, box, t)
        if extra:
            callout(p, (box[0] + 6, box[3] + 16, box[2] - 6, box[3] + (92 if tall else 80)), extra, t, min(dur * .55, 4.0))
        if note:
            x, y, a = (360, 830, "mm") if tall else (1240, 588, "rm")
            p.text((x, y), note, MUTED, 17 if tall else 16, "i", a)

    characters(p, frame, spec, sc, fmt, t, speaker, talking, where)

    if line:                                                     # captions in short chunks
        who, text = line[0], line[1]
        box = (60, 968, 660, 1092) if tall else (170, 604, 1110, 708)
        if tall and kind == "outro":
            box = (60, 920, 660, 1060)
        p.rect(box, (0, 30, 22, 235), 22)
        name = "KEDRI" if who == "guide" else spec["owner"].upper()
        p.text(((box[0] + box[2]) / 2, box[1] + 19), name, GOLD if who == "guide" else (255, 170, 155), 18, "b")
        p.fit((box[0] + 20, box[1] + 30, box[2] - 20, box[3] - 6), text, WHITE, 36 if tall else 31, "b")

    k = min(1, t / .25, (dur - t) / .2)
    return frame if k >= 1 else Image.blend(Image.new("RGB", frame.size, DARK), frame, max(0, k))


def chunks(text, limit=62):
    words, out = text.split(), [""]
    for w in words:
        trial = (out[-1] + " " + w).strip()
        if len(trial) > limit and out[-1]:
            out.append(w)
        else:
            out[-1] = trial
        if out[-1].endswith((".", "?", "!")) and len(out[-1]) > 28:
            out.append("")
    out = [c for c in out if c]
    i = 1
    while i < len(out):                                  # no tiny one-word captions
        if len(out[i]) < 14:
            words = (out[i - 1] + " " + out[i]).split()
            out[i - 1:i + 1] = [" ".join(words)] if len(" ".join(words)) <= limit + 14 else \
                [" ".join(words[:-3]), " ".join(words[-3:])]
        i += 1
    return out


# ---------------------------------------------------------------- audio
def speak(spec, tmp):
    jobs = []
    for i, sc in enumerate(spec["scenes"]):
        for j, (who, text) in enumerate(sc["say"]):
            voice = "Microsoft Zira Desktop" if who == "guide" else LOOKS[spec["owner"]][6]
            spoken = text.replace("Kedri", "Kedree").replace("€", " euros ")
            jobs.append({"voice": voice, "rate": 1, "text": spoken, "path": str(tmp / f"{i}_{j}.wav")})
    (tmp / "jobs.json").write_text(json.dumps(jobs), encoding="utf-8")
    ps = tmp / "speak.ps1"
    ps.write_text(
        "param($jobs)\nAdd-Type -AssemblyName System.Speech\n"
        "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer\n"
        "foreach ($j in (Get-Content -Raw -Encoding UTF8 $jobs | ConvertFrom-Json)) {\n"
        "  $s.SelectVoice($j.voice); $s.Rate = $j.rate; $s.SetOutputToWaveFile($j.path); $s.Speak($j.text)\n}\n"
        "$s.Dispose()\n", encoding="utf-8")
    subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(ps), str(tmp / "jobs.json")], check=True)


def load_voice(path, pitch):
    with wave.open(str(path)) as w:
        sr, ch = w.getframerate(), w.getnchannels()
        a = np.frombuffer(w.readframes(w.getnframes()), np.int16).astype(np.float32)[::ch] / 32768
    loud = np.flatnonzero(np.abs(a) > .01)
    a = a[loud[0]:loud[-1] + 1]
    n = int(len(a) / pitch * SR / sr)
    a = np.interp(np.linspace(0, len(a) - 1, n), np.arange(len(a)), a)
    return a / np.abs(a).max() * .8


def tone(freq, dur, partials, decay):
    t = np.arange(int(dur * SR)) / SR
    y = sum(g * np.sin(2 * np.pi * freq * m * t) for m, g in partials)
    return y * np.exp(-t * decay) * np.minimum(1, t * 300)


def add(track, at, snd, gain=1.0):
    i = int(at * SR)
    if 0 <= i < len(track):
        n = min(len(snd), len(track) - i)
        track[i:i + n] += snd[:n] * gain


def music(total, seed, starts):
    """An original light loop; key, tempo and melody depend on the post."""
    rnd = random.Random(seed)
    root = 220 * 2 ** (rnd.choice([0, 2, 3, 5, 7]) / 12)
    beat = 60 / rnd.choice([100, 108, 116])
    prog = rnd.choice([[0, 7, 9, 5], [0, 5, 7, 5], [0, 9, 5, 7]])
    motif = [rnd.choice([0, 1, 2, 3]) for _ in range(8)]
    F = lambda semi: root * 2 ** (semi / 12)
    track = np.zeros(int(total * SR))
    noise = np.random.default_rng(seed % 2 ** 32)
    marimba = [(1, 1), (4, .18), (9.9, .03)]
    bar = 0
    while bar * beat * 4 < total:
        t0, base = bar * beat * 4, prog[bar % 4]
        chord = [base, base + (3 if base == 9 else 4), base + 7, base + 12]
        for i in range(8):
            add(track, t0 + i * beat / 2, tone(F(chord[motif[(i + (bar // 4) * 3) % 8]] + 12), .5, marimba, 9), .085)
        for b in (0, 2):
            add(track, t0 + b * beat, tone(F(base - 12), .7, [(1, 1), (2, .25)], 4), .11)
            kick_t = np.arange(int(.16 * SR)) / SR
            add(track, t0 + b * beat, np.sin(2 * np.pi * (100 - 280 * kick_t) * kick_t) * np.exp(-kick_t * 24), .1)
        for i in range(4):
            h = np.diff(noise.standard_normal(int(.05 * SR) + 1))
            add(track, t0 + (i + .5) * beat, h * np.exp(-np.arange(len(h)) / SR * 90), .022)
        bar += 1
    for s in starts[1:]:                                          # soft whoosh between scenes
        x = noise.standard_normal(int(.35 * SR))
        x = np.convolve(x, np.ones(18) / 18, "same") * np.sin(np.linspace(0, math.pi, len(x))) ** 2
        add(track, s - .2, x, .16)
    for i, semi in enumerate((12, 16, 19, 24)):                   # ending chime
        add(track, starts[-1] + .1 + i * .09, tone(F(semi), 1.2, [(1, 1), (2, .3)], 4), .09)
    return track


def timeline(spec, tmp, seed):
    speak(spec, tmp)
    plan, voices, start = [], [], 0.0
    for i, sc in enumerate(spec["scenes"]):
        t, lines = .25, []
        for j, (who, text) in enumerate(sc["say"]):
            a = load_voice(tmp / f"{i}_{j}.wav", 1.08 if who == "guide" else LOOKS[spec["owner"]][7])
            d = len(a) / SR
            voices.append((start + t, a))
            parts = chunks(text)
            total_chars = sum(len(c) for c in parts)
            at = t
            for c in parts:
                span = d * len(c) / total_chars
                lines.append((at, at + span, who, c))
                at += span
            t += d + .25
        dur = math.ceil(max(sc.get("seconds", 3.5), t + (1.6 if sc["type"] == "outro" else .5)) * FPS) / FPS
        plan.append((sc, start, dur, lines))
        start += dur
    speech = np.zeros(int(start * SR))
    for at, a in voices:
        add(speech, at, a)
    env = np.convolve((np.abs(speech) > .02).astype(float)[::441], np.ones(40) / 40, "same")
    duck = 1 - .58 * np.clip(np.interp(np.arange(len(speech)), np.arange(len(env)) * 441, env) * 1.6, 0, 1)
    out = speech * .95 + music(start, seed, [p[1] for p in plan]) * duck
    fade = int(SR)
    out[-fade:] *= np.linspace(1, 0, fade)
    out = np.tanh(out * 1.1) / np.tanh(1.1)
    path = tmp / "mix.wav"
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(SR)
        w.writeframes((np.clip(out, -1, 1) * 32000).astype(np.int16).tobytes())
    return plan, path, start


# ---------------------------------------------------------------- render
def frame_at(spec, fmt, entry, t):
    sc, _, dur, lines = entry
    line, talking = None, False
    for a, b, who, text in lines:
        if a <= t < b + .25:
            line, talking = (who, text), t < b
    return draw_scene(spec, sc, fmt, t, dur, line, talking)


def render(path):
    path = Path(path)
    spec = json.loads(path.read_text(encoding="utf-8"))
    with tempfile.TemporaryDirectory() as td:
        plan, audio, total = timeline(spec, Path(td), zlib.crc32(path.stem.encode()))
        for fmt, (lw, lh) in FORMATS.items():
            out = HERE / fmt / f"{path.stem}.mp4"
            out.parent.mkdir(exist_ok=True)
            part = out.with_suffix(".part.mp4")
            cmd = [imageio_ffmpeg.get_ffmpeg_exe(), "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24",
                   "-s", f"{int(lw * S)}x{int(lh * S)}", "-r", str(FPS), "-i", "-", "-i", str(audio),
                   "-c:v", "libx264", "-preset", "veryfast", "-crf", "21", "-threads", "2", "-pix_fmt", "yuv420p",
                   "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart", "-shortest", str(part)]
            proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
            try:
                for entry in plan:
                    for n in range(int(round(entry[2] * FPS))):
                        proc.stdin.write(frame_at(spec, fmt, entry, n / FPS).tobytes())
            finally:
                proc.stdin.close()
                code = proc.wait()
            if code:
                raise RuntimeError("ffmpeg failed")
            part.replace(out)
    return f"{path.stem}: {total:.1f}s"


def stills(path, out):
    """Contact sheet with every scene near its end, without needing audio."""
    spec = json.loads(Path(path).read_text(encoding="utf-8"))
    for fmt, (lw, lh) in FORMATS.items():
        tw, th, cols = (640, 360, 2) if fmt == "youtube" else (360, 640, 4)
        sheet = Image.new("RGB", (tw * cols, th * math.ceil(len(spec["scenes"]) / cols)), (0, 0, 0))
        for i, sc in enumerate(spec["scenes"]):
            who, text = sc["say"][-1]
            im = draw_scene(spec, sc, fmt, 6.0, 8.0, (who, chunks(text)[-1]), False)
            sheet.paste(im.resize((tw, th)), ((i % cols) * tw, (i // cols) * th))
        sheet.save(Path(out) / f"{Path(path).stem}__{fmt}.png")


def main():
    args = sys.argv[1:]
    stills_dir = None
    if "--stills" in args:
        i = args.index("--stills")
        stills_dir = args[i + 1]
        del args[i:i + 2]
    specs = [p for p in sorted((HERE / "specs").glob("*.json")) if not args or any(a in p.name for a in args)]
    if stills_dir:
        Path(stills_dir).mkdir(parents=True, exist_ok=True)
        for p in specs:
            stills(p, stills_dir)
            print(p.stem)
        return
    failed = []
    with ProcessPoolExecutor(max_workers=6) as pool:
        jobs = {pool.submit(render, str(p)): p for p in specs}
        for n, job in enumerate(as_completed(jobs), 1):
            try:
                print(f"[{n}/{len(specs)}] {job.result()}", flush=True)
            except Exception as e:
                failed.append(jobs[job].stem)
                print(f"[{n}/{len(specs)}] FAILED {jobs[job].stem}: {e!r}", flush=True)
    if failed:
        raise SystemExit(f"Failed: {failed}")


if __name__ == "__main__":
    main()
