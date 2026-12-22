#!/usr/bin/env python3
"""
Whiteboard Studio video engine: "write, draw and speak" videos for YouTube.

    python make_video.py script.json -o out.mp4
    python make_video.py script.json -o out.mp4 --no-voice      # silent test

Needs: Python 3.10+, ffmpeg + ffprobe on PATH, `pip install pillow numpy edge-tts`.

script.json (top level, all optional except scenes):
  banner, banner_style ("ribbon"|"tag"|"marker"), theme, aspect ("16:9"|"9:16"|"1:1"),
  quality ("draft"|"720p"|"1080p"), mode ("together"|"then"), hand (bool), hand_image,
  transition ("auto" or a name in TRANSITIONS), transition_secs, draw_speed,
  voice, rate ("+0%"), pitch ("+0Hz"), music, music_volume, duck (bool),
  sfx (bool), sfx_volume, captions (bool), progress_bar (bool), logo, handle, watermark_opacity,
  scenes[]

Scene types and fields:
  title   : {"type":"title", "text":"Big title", "lines":["Subtitle"]}
  lines   : {"lines":["Big line", "*accent underline", "~second colour", "!highlighter", "-bullet", "+check"]}
  story   : {"type":"story", "text":"Paragraph that wraps..."}
  quote   : {"type":"quote", "text":"Quote text", "author":"Someone"}
  compare : {"type":"compare", "lines":["Left header","row"], "right":["Right header","row"]}
  image   : {"type":"image", "image":"photo.jpg", "lines":["Caption"]}
  sketch  : {"type":"sketch", "image":"icon.png", "lines":["Caption"]}
  outro   : {"type":"outro", "lines":["Thanks for watching!"]}
Every scene may also have: title (small banner on the board), say, mode, transition, hold (seconds), align, thumbnail.
Scenes that do not fit are split into several boards automatically; a "Continued 2/3" banner pops in for each.
"""
import argparse
import asyncio
import json
import math
import re
import subprocess
import sys
import tempfile
import wave
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

FPS = 30
SR = 44100
W, H, U = 1280, 720, 1.0

BANNER_IN = 0.8       # main banner entrance (start of video)
HEAD_POP = 0.45       # scene banner pop-in
WRITE_START = 0.25    # delay before writing when there is no scene banner
SCENE_PAD = 0.8       # pause after narration / writing ends
PAGE_TRANS = 0.6      # board-to-board transition inside one long scene
POP_SECS = 0.4
HAND_TIP = (18, 18)   # pen tip inside hand.png (at 460px hand size)
CELL_BASE = 14

TRANSITIONS = ["erase", "ink", "page", "iris", "slide", "zoom", "blinds", "split", "flip", "dissolve", "cut"]
AUTO_ORDER = ["ink", "page", "iris", "erase", "blinds", "zoom", "split", "flip", "dissolve", "slide"]

THEMES = {
    "whiteboard": dict(bg_top=(253, 253, 252), bg_bot=(236, 239, 243), banner_bg=(33, 43, 61), banner_fg=(255, 255, 255),
                       ink=(24, 26, 32), accent=(214, 40, 40), alt=(30, 96, 210), highlight=(255, 226, 70),
                       head_bg=(33, 43, 61), head_fg=(255, 255, 255), card=(255, 255, 255), texture="frame",
                       frame=(186, 192, 201), hand=True),
    "paper": dict(bg_top=(251, 247, 234), bg_bot=(243, 235, 212), banner_bg=(24, 36, 84), banner_fg=(255, 255, 255),
                  ink=(28, 38, 90), accent=(200, 30, 45), alt=(28, 118, 70), highlight=(255, 222, 89),
                  head_bg=(28, 38, 90), head_fg=(255, 255, 255), card=(255, 255, 255), texture="rule", hand=True),
    "chalkboard": dict(bg_top=(42, 66, 54), bg_bot=(28, 46, 38), banner_bg=(236, 232, 220), banner_fg=(32, 48, 40),
                       ink=(240, 240, 232), accent=(255, 196, 92), alt=(140, 210, 255), highlight=(255, 140, 160),
                       head_bg=(236, 232, 220), head_fg=(32, 48, 40), card=(245, 243, 236), texture="chalk", hand=False),
    "blueprint": dict(bg_top=(22, 64, 132), bg_bot=(14, 44, 98), banner_bg=(240, 246, 255), banner_fg=(14, 44, 98),
                      ink=(236, 244, 255), accent=(255, 214, 64), alt=(130, 230, 220), highlight=(255, 120, 120),
                      head_bg=(240, 246, 255), head_fg=(14, 44, 98), card=(240, 246, 255), texture="grid", hand=False),
    "kraft": dict(bg_top=(205, 170, 125), bg_bot=(186, 150, 106), banner_bg=(44, 32, 24), banner_fg=(250, 240, 222),
                  ink=(40, 28, 20), accent=(176, 30, 30), alt=(24, 74, 128), highlight=(255, 250, 230),
                  head_bg=(44, 32, 24), head_fg=(250, 240, 222), card=(250, 244, 232), texture="fiber", hand=True),
    "dark": dict(bg_top=(16, 24, 50), bg_bot=(6, 10, 24), banner_bg=(200, 30, 45), banner_fg=(255, 255, 255),
                 ink=(245, 245, 235), accent=(255, 214, 64), alt=(110, 200, 255), highlight=(200, 60, 120),
                 head_bg=(245, 245, 235), head_fg=(16, 24, 50), card=(250, 250, 250), texture="none", hand=False),
}

HERE = Path(__file__).parent
HAND_FONTS = sorted((HERE / "fonts").glob("*.ttf")) if (HERE / "fonts").exists() else []
SANS_FONTS = ["/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
              "/usr/share/fonts/liberation-sans/LiberationSans-Bold.ttf",
              "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
              "C:/Windows/Fonts/arialbd.ttf", "/System/Library/Fonts/Supplemental/Arial Bold.ttf"]
WARNINGS = []


def warn(msg):
    WARNINGS.append(msg)
    print("WARN " + msg, flush=True)


# ---------- basics ----------
def setup_canvas(aspect, quality):
    global W, H, U
    short = {"draft": 360, "720p": 720, "1080p": 1080}.get(quality, 720)
    long_ = round(short * 16 / 9 / 2) * 2
    if aspect == "9:16":
        W, H = short, long_
    elif aspect == "1:1":
        W, H = short, short
    else:
        W, H = long_, short
    U = short / 720


def px(v):
    return int(round(v * U))


_FONTS = {}


def font(size, kind="hand"):
    size = max(8, int(size))
    key = (size, kind)
    if key in _FONTS:
        return _FONTS[key]
    paths = [*HAND_FONTS, *map(Path, SANS_FONTS)] if kind == "hand" else [*map(Path, SANS_FONTS), *HAND_FONTS]
    f = None
    for p in paths:
        if p.exists():
            f = ImageFont.truetype(str(p), size)
            try:
                if b"Bold" in f.get_variation_names():
                    f.set_variation_by_name("Bold")
            except Exception:  # noqa: BLE001 - not a variable font
                pass
            break
    _FONTS[key] = f or ImageFont.load_default()
    return _FONTS[key]


def clamp(v, lo, hi):
    return max(lo, min(hi, v))


def ease_out(t):
    t = clamp(t, 0.0, 1.0)
    return 1 - (1 - t) ** 3


def ease_in_out(t):
    t = clamp(t, 0.0, 1.0)
    return 4 * t ** 3 if t < 0.5 else 1 - (-2 * t + 2) ** 3 / 2


def ease_back(t):
    t = clamp(t, 0.0, 1.0)
    c1, c3 = 1.70158, 2.70158
    return 1 + c3 * (t - 1) ** 3 + c1 * (t - 1) ** 2


PROBE = ImageDraw.Draw(Image.new("RGBA", (10, 10)))


def text_w(text, f):
    return PROBE.textlength(text, font=f)


# ---------- background & banners ----------
def make_background(th):
    rng = np.random.default_rng(7)
    k = np.linspace(0, 1, H, dtype=np.float32)[:, None, None]
    top, bot = np.array(th["bg_top"], np.float32), np.array(th["bg_bot"], np.float32)
    arr = np.broadcast_to(top + (bot - top) * k, (H, W, 3)).copy()
    yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
    vig = ((xx - W / 2) / (W / 2)) ** 2 + ((yy - H / 2) / (H / 2)) ** 2
    arr *= (1 - 0.05 * vig)[..., None]
    tex = th["texture"]
    if tex in ("chalk", "fiber"):
        small = Image.fromarray((rng.random((9, 16)) * 255).astype(np.uint8)).resize((W, H), Image.BICUBIC)
        arr += (np.asarray(small, np.float32)[..., None] / 255 - 0.5) * (22 if tex == "chalk" else 14)
    grain = 9 if tex == "fiber" else 5 if tex == "chalk" else 2.5
    arr += rng.normal(0, grain, (H, W, 1)).astype(np.float32)
    img = Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8))
    d = ImageDraw.Draw(img)
    if tex == "rule":
        for y in range(px(190), H, px(58)):
            d.line([(0, y), (W, y)], fill=(205, 220, 235), width=max(1, px(2)))
        d.line([(px(70), px(140)), (px(70), H)], fill=(230, 150, 150), width=max(1, px(3)))
    elif tex == "grid":
        step = px(36)
        for i, x in enumerate(range(0, W, step)):
            d.line([(x, 0), (x, H)], fill=(60, 110, 180) if i % 5 else (80, 135, 205), width=1)
        for i, y in enumerate(range(0, H, step)):
            d.line([(0, y), (W, y)], fill=(60, 110, 180) if i % 5 else (80, 135, 205), width=1)
    elif tex == "fiber":
        for _ in range(int(220 * U * U) + 40):
            x, y = rng.integers(0, W), rng.integers(0, H)
            ln = rng.integers(px(6), px(28) + 1)
            c = tuple(int(v * rng.uniform(0.82, 0.95)) for v in th["bg_bot"])
            d.line([(x, y), (x + ln, y + rng.integers(-2, 3))], fill=c, width=1)
    if tex == "frame":
        fw = px(14)
        d.rectangle([0, 0, W - 1, H - 1], outline=th["frame"], width=fw)
        d.rectangle([fw, fw, W - 1 - fw, H - 1 - fw], outline=(214, 218, 224), width=max(1, px(2)))
    elif tex == "chalk":
        fw = px(16)
        d.rectangle([0, 0, W - 1, H - 1], outline=(122, 82, 48), width=fw)
        d.rectangle([fw, fw, W - 1 - fw, H - 1 - fw], outline=(92, 60, 34), width=max(1, px(3)))
    return img


def fit_font(text, start, minimum, maxw, kind="hand"):
    size = start
    f = font(size, kind)
    while text_w(text, f) > maxw and size > minimum:
        size -= 2
        f = font(size, kind)
    return f, size


def wrap_banner(text, f, max_width):
    lines, line = [], ""
    for word in text.split():
        if text_w(word, f) > max_width:
            if line:
                lines.append(line)
                line = ""
            fragment = ""
            for char in word:
                if fragment and text_w(fragment + char, f) > max_width:
                    lines.append(fragment)
                    fragment = char
                else:
                    fragment += char
            line = fragment
        elif line and text_w(f"{line} {word}", f) > max_width:
            lines.append(line)
            line = word
        else:
            line = f"{line} {word}".strip()
    if line:
        lines.append(line)
    return lines or [""]


def make_banner(text, th, style):
    max_width = W - px(120)
    size = px(58)
    f = font(size)
    lines = wrap_banner(text, f, max_width)
    while (len(lines) > 2 or max(text_w(line, f) for line in lines) > max_width) and size > px(24):
        size -= 2
        f = font(size)
        lines = wrap_banner(text, f, max_width)
    if len(lines) > 1:
        warn(f"Main banner wrapped onto {len(lines)} lines to keep it readable.")
    text_block = "\n".join(lines)
    tw = int(max(text_w(line, f) for line in lines))
    bh = px(92 + max(0, len(lines) - 1) * 30)
    img = Image.new("RGBA", (W, bh + px(12)), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    def draw_text(fill, x=W / 2):
        d.multiline_text((x, bh / 2), text_block, font=f, fill=fill, anchor="mm", align="center", spacing=px(2))

    if style == "tag":
        pw = min(W - px(40), tw + px(90))
        x0 = (W - pw) // 2
        shadow = Image.new("RGBA", img.size, (0, 0, 0, 0))
        ImageDraw.Draw(shadow).rounded_rectangle([x0, px(8), x0 + pw, bh + px(6)], radius=bh // 2, fill=(0, 0, 0, 70))
        img.alpha_composite(shadow.filter(ImageFilter.GaussianBlur(px(6))))
        d.rounded_rectangle([x0, 0, x0 + pw, bh], radius=bh // 2, fill=th["banner_bg"])
        d.ellipse([x0 + px(26), bh // 2 - px(7), x0 + px(40), bh // 2 + px(7)], fill=th["accent"])
        draw_text(th["banner_fg"], W / 2 + px(10))
    elif style == "marker":
        pw = min(W - px(30), tw + px(110))
        x0 = (W - pw) // 2
        c = th["highlight"]
        pts = [(x0 + px(10), px(14)), (x0 + pw, px(6)), (x0 + pw - px(16), bh - px(4)), (x0, bh + px(2))]
        d.polygon(pts, fill=(*c, 235))
        d.line([(x0 + px(30), bh - px(2)), (x0 + pw - px(40), bh - px(10))], fill=(*th["accent"], 255), width=px(6))
        draw_text(th["ink"] if th["texture"] not in ("chalk", "grid") else (30, 30, 30))
    else:  # ribbon
        d.rectangle([0, 0, W, bh], fill=th["banner_bg"])
        d.rectangle([0, bh - px(7), W, bh], fill=th["accent"])
        draw_text(th["banner_fg"])
    return img


def paste_banner(frame, banner, style, p, y):
    """Banner entrance animation, p in 0..1."""
    if p >= 1:
        frame.paste(banner, (0, y), banner)
        return
    if style == "tag":
        e = ease_back(p)
        frame.paste(banner, (0, int(y - (banner.height + y) * (1 - e))), banner)
    elif style == "marker":
        rx = max(1, int(W * ease_out(p)))
        part = banner.crop((0, 0, rx, banner.height))
        frame.paste(part, (0, y), part)
    else:
        e = ease_out(p)
        frame.paste(banner, (int(-W * (1 - e)), y), banner)


def make_heading(title, chip, th):
    pad = px(18)
    cf = font(px(26), "sans")
    cw = int(text_w(chip, cf)) + px(22) if chip else 0
    max_title_width = max(px(120), W - cw - pad * 4 - px(40))
    f, _ = fit_font(title, px(36), px(22), max_title_width) if title else (font(px(36)), px(36))
    tw = int(text_w(title, f)) if title else 0
    h = px(54)
    w = (tw + pad * 2 if title else 0) + (cw + (px(10) if title else 0) if chip else 0)
    w = max(w, px(40))
    img = Image.new("RGBA", (w + px(8), h + px(8)), (0, 0, 0, 0))
    sh = Image.new("RGBA", img.size, (0, 0, 0, 0))
    ImageDraw.Draw(sh).rounded_rectangle([px(3), px(6), w + px(3), h + px(5)], radius=px(14), fill=(0, 0, 0, 60))
    img.alpha_composite(sh.filter(ImageFilter.GaussianBlur(px(4))))
    d = ImageDraw.Draw(img)
    x = 0
    if title:
        d.rounded_rectangle([0, 0, tw + pad * 2, h], radius=px(14), fill=th["head_bg"])
        d.text((pad, (h - px(36) * 1.25) / 2), title, font=f, fill=th["head_fg"])
        x = tw + pad * 2 + px(10)
    if chip:
        d.rounded_rectangle([x, px(8), x + cw, h - px(8)], radius=px(12), fill=th["accent"])
        d.text((x + px(11), (h - px(26) * 1.2) / 2), chip, font=cf, fill=(255, 255, 255))
    return img


# ---------- text items ----------
def parse_markup(text):
    flags = set()
    while text and text[0] in "*~!-+":
        flags.add(text[0])
        text = text[1:]
    return flags, text.strip()


def make_line(raw, th, size, maxw, markup=True, color=None, minimum=None):
    flags, text = parse_markup(raw) if markup else (set(), raw.strip())
    minimum = minimum or px(24)
    bullet = "-" in flags or "+" in flags
    f = font(size)
    bw = int(size * 0.75) if bullet else 0
    while text_w(text, f) + bw > maxw and size > minimum:
        size -= 2
        f = font(size)
        bw = int(size * 0.75) if bullet else 0
    tw = int(text_w(text, f)) + px(20) + bw
    hh = int(size * 1.45)
    img = Image.new("RGBA", (max(tw, 4), hh), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    col = color or (th["accent"] if "*" in flags else th["alt"] if "~" in flags else th["ink"])
    if "!" in flags:
        hl = Image.new("RGBA", img.size, (0, 0, 0, 0))
        ImageDraw.Draw(hl).polygon([(bw, size * 0.42), (tw - px(4), size * 0.36), (tw, size * 1.18), (bw + px(4), size * 1.24)],
                                   fill=(*th["highlight"], 150))
        img.alpha_composite(hl)
    if "-" in flags:
        r = size * 0.12
        cy = size * 0.78
        d.ellipse([size * 0.25 - r, cy - r, size * 0.25 + r, cy + r], fill=col)
    if "+" in flags:
        s = size
        d.line([(s * 0.08, s * 0.72), (s * 0.26, s * 0.92), (s * 0.58, s * 0.42)], fill=th["alt"], width=max(2, int(s * 0.09)),
               joint="curve")
    d.text((bw + px(6), 0), text, font=f, fill=col)
    if "*" in flags:
        y = int(size * 1.25)
        d.line([(bw + px(4), y), (bw + (tw - bw) * 0.5, y + px(4)), (tw - px(6), y)], fill=col, width=max(2, px(5)))
    return img, text


def wrap(text, size, maxw):
    f = font(size)
    out = []
    for para in text.split("\n"):
        cur = ""
        for word in para.split():
            trial = (cur + " " + word).strip()
            if text_w(trial, f) <= maxw:
                cur = trial
            else:
                if cur:
                    out.append(cur)
                cur = word
        if cur:
            out.append(cur)
    return out


def write_item(img, x, y, direction="h", text=""):
    return dict(kind="write", img=img, x=int(x), y=int(y), dir=direction, text=text)


def pop_item(img, cx, cy, img2=None):
    return dict(kind="pop", img=img, cx=int(cx), cy=int(cy), img2=img2)


def pack(rows, avail, gap):
    pages, cur, h = [], [], 0
    for r in rows:
        add = r[0].height + (gap if cur else 0)
        if cur and h + add > avail:
            pages.append(cur)
            cur, h, add = [], 0, r[0].height
        cur.append(r)
        h += add
    if cur:
        pages.append(cur)
    if len(pages) > 1:
        n = len(pages)
        per = math.ceil(len(rows) / n)
        balanced = [rows[k:k + per] for k in range(0, len(rows), per)]
        if len(balanced) == n and all(block_h(pg, gap) <= avail for pg in balanced):
            return balanced
    return pages


def block_h(rows, gap):
    return sum(r[0].height for r in rows) + gap * max(0, len(rows) - 1)


def flow_pages(rows, area, gap, align, valign="center"):
    L, T, R, B = area
    pages = []
    for pg in pack(rows, B - T, gap):
        bh = block_h(pg, gap)
        y = T + (max(px(6), (B - T - bh) // 2) if valign == "center" else px(10))
        items = []
        for im, txt in pg:
            x = (W - im.width) // 2 if align == "center" else L + px(20)
            items.append(write_item(im, x, y, text=txt))
            y += im.height + gap
        pages.append(dict(items=items, text=" ".join(t for _, t in pg)))
    return pages


def shrink_rows(make, sizes, area, gap_k):
    """Try font sizes until the rows fit; return rows at the last size tried."""
    L, T, R, B = area
    rows, gap = [], 0
    for s in sizes:
        rows = make(px(s))
        gap = px(s * gap_k)
        if block_h(rows, gap) <= B - T:
            break
    return rows, gap


# ---------- scene layouts ----------
def layout_scene(sc, th, area, base_dir, scene_no):
    kind = sc.get("type", "lines")
    L, T, R, B = area
    maxw = R - L - px(30)
    lines = sc.get("lines") or []
    align = sc.get("align") or ("center" if kind in ("title", "outro") else "left")

    if kind == "story":
        text = sc.get("text", "")
        rows, gap = shrink_rows(lambda s: [make_line(t, th, s, maxw, markup=False) for t in wrap(text, s, maxw - px(20))],
                                range(62, 35, -2), area, 0.08)
        return flow_pages(rows, area, gap, align, valign="top")

    if kind == "lines":
        rows, gap = shrink_rows(lambda s: [make_line(t, th, s, maxw, minimum=px(40)) for t in lines],
                                range(78, 45, -4), area, 0.3)
        return flow_pages(rows, area, gap, align)

    if kind == "title":
        title = (sc.get("text") or (lines[0] if lines else "")).strip()
        subs = lines if sc.get("text") else lines[1:]
        size, rows = 120, []
        while size >= 56:
            rows = [make_line(t, th, px(size), maxw, markup=False, color=th["ink"]) for t in wrap(title, px(size), maxw - px(20))]
            if len(rows) <= 3 and block_h(rows, 0) <= (B - T) * 0.6:
                break
            size -= 8
        sub_rows = [make_line(t if t[:1] in "*~!-+" else "~" + t, th, px(52), maxw) for t in subs]
        widest = max((r[0].width for r in rows), default=px(200))
        sw = int(widest * 0.75)
        swoosh = Image.new("RGBA", (max(sw, 10), px(34)), (0, 0, 0, 0))
        pts = [(px(6) + i * (sw - px(12)) / 20, px(20) - math.sin(i / 20 * math.pi) * px(12) + (i / 20) * px(6)) for i in range(21)]
        ImageDraw.Draw(swoosh).line(pts, fill=th["accent"], width=max(3, px(9)), joint="curve")
        total = block_h(rows, 0) + swoosh.height + px(20) + block_h(sub_rows, px(10)) + (px(20) if sub_rows else 0)
        y = T + max(px(6), (B - T - total) // 2)
        items = []
        for im, txt in rows:
            items.append(write_item(im, (W - im.width) // 2, y, text=txt))
            y += im.height
        items.append(write_item(swoosh, (W - swoosh.width) // 2, y + px(4)))
        y += swoosh.height + px(30)
        for im, txt in sub_rows:
            items.append(write_item(im, (W - im.width) // 2, y, text=txt))
            y += im.height + px(10)
        return [dict(items=items, text=" ".join([title, *subs]))]

    if kind == "quote":
        text = sc.get("text", "")
        author = (sc.get("author") or "").strip()
        qf = font(px(190))
        qimg = Image.new("RGBA", (px(120), px(150)), (0, 0, 0, 0))
        ImageDraw.Draw(qimg).text((0, -px(30)), "\u201c", font=qf, fill=th["accent"])
        qw = maxw - px(110)
        rows, gap = shrink_rows(lambda s: [make_line(t, th, s, qw, markup=False) for t in wrap(text, s, qw - px(20))],
                                range(60, 35, -2), (L, T, R, B - px(80)), 0.06)
        pages = []
        packs = pack(rows, B - T - px(80), gap)
        for pi, pg in enumerate(packs):
            bh = block_h(pg, gap) + (px(80) if author and pi == len(packs) - 1 else 0)
            y = T + max(px(6), (B - T - bh) // 2)
            items = [pop_item(qimg, L + px(60), y + px(60))] if pi == 0 else []
            for im, txt in pg:
                items.append(write_item(im, L + px(110), y, text=txt))
                y += im.height + gap
            if author and pi == len(packs) - 1:
                aim, _ = make_line("\u2014 " + author, th, px(44), qw, markup=False, color=th["alt"])
                items.append(write_item(aim, R - aim.width - px(10), y + px(10), text=author))
            pages.append(dict(items=items, text=" ".join(t for _, t in pg)))
        return pages

    if kind == "compare":
        left, right = lines, sc.get("right") or []
        mid = (L + R) // 2
        colw = (R - L) // 2 - px(60)
        lh = make_line("*" + (left[0] if left else "Left"), th, px(60), colw)
        rh = make_line("~" + (right[0] if right else "Right"), th, px(60), colw)
        lrows, rrows = left[1:], right[1:]
        n = max(len(lrows), len(rrows))
        head_h = max(lh[0].height, rh[0].height) + px(24)
        avail = B - T - head_h
        size = 46
        while size > 30:
            rowh = int(px(size) * 1.45) + px(10)
            if rowh * n <= avail:
                break
            size -= 2
        rowh = int(px(size) * 1.45) + px(10)
        per = max(1, avail // rowh)
        divider = Image.new("RGBA", (px(10), max(px(20), B - T - head_h + px(10))), (0, 0, 0, 0))
        dd = ImageDraw.Draw(divider)
        pts = [(px(5) + math.sin(i * 0.9) * px(2), i * (divider.height - 1) / 12) for i in range(13)]
        dd.line(pts, fill=th["ink"], width=max(2, px(4)))
        vs = Image.new("RGBA", (px(96), px(96)), (0, 0, 0, 0))
        vd = ImageDraw.Draw(vs)
        vd.ellipse([0, 0, px(95), px(95)], fill=th["accent"])
        vf = font(px(44))
        vd.text(((px(96) - text_w("VS", vf)) / 2, px(14)), "VS", font=vf, fill=(255, 255, 255))
        pages = []
        chunks = [list(range(i, min(n, i + per))) for i in range(0, max(n, 1), per)] or [[]]
        for chunk in chunks:
            items = [write_item(lh[0], L + px(10), T), pop_item(vs, mid, T + lh[0].height // 2),
                     write_item(rh[0], mid + px(60), T), write_item(divider, mid - px(5), T + head_h - px(14), "v")]
            y = T + head_h
            txt = [lh[1], rh[1]]
            for r in chunk:
                for col, x in ((lrows, L + px(10)), (rrows, mid + px(60))):
                    if r < len(col):
                        im, t = make_line(col[r], th, px(size), colw)
                        items.append(write_item(im, x, y, text=t))
                        txt.append(t)
                y += rowh
            pages.append(dict(items=items, text=" ".join(txt)))
        return pages

    if kind == "outro":
        rows_src = lines or ["Thanks for watching!", "~See you in the next one"]
        rows, gap = shrink_rows(lambda s: [make_line(t, th, s, maxw) for t in rows_src], range(84, 47, -4),
                                (L, T, R, B - px(130)), 0.2)
        bw, bh = px(330), px(86)
        bf = font(px(38), "sans")

        def button(label, fill):
            im = Image.new("RGBA", (bw, bh), (0, 0, 0, 0))
            d = ImageDraw.Draw(im)
            d.rounded_rectangle([0, 0, bw - 1, bh - 1], radius=px(16), fill=fill)
            d.text(((bw - text_w(label, bf)) / 2, (bh - px(38) * 1.2) / 2), label, font=bf, fill=(255, 255, 255))
            return im

        bell = Image.new("RGBA", (px(80), px(80)), (0, 0, 0, 0))
        bd = ImageDraw.Draw(bell)
        c = th["ink"]
        bd.pieslice([px(14), px(8), px(66), px(70)], 180, 360, fill=c)
        bd.rectangle([px(14), px(38), px(66), px(58)], fill=c)
        bd.polygon([(px(6), px(62)), (px(74), px(62)), (px(66), px(52)), (px(14), px(52))], fill=c)
        bd.ellipse([px(32), px(60), px(48), px(76)], fill=c)
        bd.ellipse([px(35), 0, px(45), px(12)], fill=c)
        bh_total = block_h(rows, gap) + px(40) + bh
        y = T + max(px(6), (B - T - bh_total) // 2)
        items = []
        for im, txt in rows:
            items.append(write_item(im, (W - im.width) // 2, y, text=txt))
            y += im.height + gap
        by = y + px(40) + bh // 2
        items.append(pop_item(button("SUBSCRIBE", (204, 0, 0)), W // 2 - px(40), by, button("SUBSCRIBED", (110, 110, 110))))
        items.append(pop_item(bell, W // 2 - px(40) + bw // 2 + px(60), by))
        return [dict(items=items, text=" ".join(t for _, t in rows), outro=True)]

    # image / sketch: picture plus optional captions at the bottom
    img_path = base_dir / sc["image"]
    cap_maxw = W - px(160)
    white = (255, 255, 255)
    caps = [make_line(t, th, px(52), cap_maxw, color=None if kind == "sketch" else (
        th["highlight"] if t.startswith("*") else white)) for t in lines]
    cap_h = block_h(caps, px(8))
    page = dict(items=[], text=" ".join(t for _, t in caps))
    y0 = B - cap_h
    if kind == "image":
        page["photo"] = dict(path=img_path, top=T - px(10), zoom_in=sc.get("zoom", "in" if scene_no % 2 == 0 else "out") != "out")
        if caps:
            page["strip_y"] = y0 - px(30)
    else:
        bottom = (y0 - px(16)) if caps else B
        region = (L + px(70), T + px(20), R - px(70), bottom - px(14))
        if region[3] - region[1] < px(120):
            warn(f"Scene {scene_no}: caption is long, the sketch picture had very little room.")
            region = (region[0], region[1], region[2], region[1] + px(120))
        page["items"].append(dict(kind="sketch", prep=prep_sketch(img_path, region)))
    for im, txt in caps:
        page["items"].append(write_item(im, (W - im.width) // 2, y0, text=txt))
        y0 += im.height + px(8)
    return [page]


def load_photo(path, rw, rh):
    im = Image.open(path).convert("RGB")
    s = max(rw * 1.18 / im.width, rh * 1.18 / im.height)
    return im.resize((int(im.width * s) + 1, int(im.height * s) + 1), Image.LANCZOS)


# ---------- hand ----------
def make_hand(custom=None):
    if custom and Path(custom).exists():
        im = Image.open(custom).convert("RGBA")
        k = px(460) / max(im.width, im.height)
        return im.resize((max(1, int(im.width * k)), max(1, int(im.height * k))), Image.LANCZOS), k * 460 / 460
    S, N = 3, 560
    im = Image.new("RGBA", (N * S, N * S), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    skin, edge = (244, 200, 165, 255), (176, 124, 96, 255)

    def P(*v):
        return [c * S for c in v]

    def seg(a, b, w, fill):
        (ax, ay), (bx, by) = a, b
        dx, dy = bx - ax, by - ay
        ln = (dx * dx + dy * dy) ** 0.5
        nx, ny = -dy / ln * w, dx / ln * w
        d.polygon(P(ax + nx, ay + ny, bx + nx, by + ny, bx - nx, by - ny, ax - nx, ay - ny), fill=fill)
        for cx, cy in (a, b):
            d.ellipse(P(cx - w, cy - w, cx + w, cy + w), fill=fill)

    seg((290, 290), (640, 640), 62, (52, 73, 128, 255))
    seg((22, 22), (58, 58), 5, (35, 35, 45, 255))
    seg((58, 58), (250, 250), 13, (40, 110, 220, 255))
    seg((250, 250), (290, 290), 11, (30, 30, 40, 255))
    for grow, col in ((5, edge), (0, skin)):
        d.ellipse(P(205 - grow, 215 - grow, 385 + grow, 395 + grow), fill=col)
        seg((250, 235), (150, 160), 17 + grow, col)
        seg((235, 275), (165, 205), 16 + grow, col)
        seg((265, 215), (190, 125), 16 + grow, col)
    seg((22, 22), (58, 58), 5, (35, 35, 45, 255))
    seg((58, 58), (125, 125), 13, (40, 110, 220, 255))
    size = px(460)
    return im.resize((size, size), Image.LANCZOS), 1.0


# ---------- sketch ----------
def prep_sketch(path, region):
    im = Image.open(path).convert("RGBA")
    white = Image.new("RGBA", im.size, (255, 255, 255, 255))
    white.alpha_composite(im)
    im = white.convert("RGB")
    rw, rh = region[2] - region[0], region[3] - region[1]
    s = min(rw / im.width, rh / im.height)
    im = im.resize((max(1, int(im.width * s)), max(1, int(im.height * s))), Image.LANCZOS)
    w, h = im.size
    cell = max(6, px(CELL_BASE))
    g = im.convert("L")
    gn = np.asarray(g, dtype=np.float32)
    bl = np.asarray(g.filter(ImageFilter.GaussianBlur(2.5 * U)), dtype=np.float32)
    sk = np.clip(gn * 255 / (bl + 1), 0, 255)
    alpha = np.clip((255 - sk) * 3.0, 0, 255)
    alpha = np.maximum(alpha, np.clip((80 - gn) * 3.0, 0, 255)).astype(np.uint8)
    ink = Image.new("RGB", (w, h), (35, 35, 45))
    line = Image.composite(ink, Image.new("RGB", (w, h), (255, 255, 255)), Image.fromarray(alpha))
    cells = [(cx, cy) for cy in range(0, h, cell) for cx in range(0, w, cell)
             if (alpha[cy:cy + cell, cx:cx + cell] > 60).sum() >= 4] or [(0, 0)]
    if len(cells) > 0.7 * (w // cell + 1) * (h // cell + 1):
        warn("A sketch picture looks like a busy photo. Sketch works best on icons, clip art and cartoons.")
    pts = np.array([(x + cell / 2, y + cell / 2) for x, y in cells], dtype=np.float32)
    left = np.ones(len(cells), bool)
    cur = int(np.argmin(pts[:, 0] + pts[:, 1]))
    order = []
    for _ in range(len(cells)):
        order.append(cur)
        left[cur] = False
        if not left.any():
            break
        dist = ((pts - pts[cur]) ** 2).sum(1)
        dist[~left] = np.inf
        cur = int(dist.argmin())
    x0 = region[0] + (rw - w) // 2
    y0 = region[1] + (rh - h) // 2
    return dict(color=im, line=line, cells=cells, order=order, pos=(x0, y0), size=(w, h), cell=cell)


# ---------- transitions ----------
class Fx:
    def __init__(self, th):
        rng = np.random.default_rng(11)
        yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
        self.gx, self.gy = xx / W, yy / H
        small = Image.fromarray((rng.random((12, 20)) * 255).astype(np.uint8)).resize((W, H), Image.BICUBIC)
        self.noise = np.asarray(small, np.float32) / 255
        self.fine = rng.random((H, W)).astype(np.float32)
        ar = W / H
        self.dist = np.sqrt(((self.gx - 0.5) * ar) ** 2 + (self.gy - 0.5) ** 2) / math.sqrt((ar / 2) ** 2 + 0.25)
        self.accent = np.array(th["accent"], np.float32)
        self.ink = np.array(th["ink"], np.float32)
        self.dark = np.array(th["bg_bot"], np.float32) * 0.45
        er = Image.new("RGBA", (px(170), px(72)), (0, 0, 0, 0))
        d = ImageDraw.Draw(er)
        d.rounded_rectangle([0, 0, px(169), px(52)], radius=px(12), fill=(48, 64, 112))
        d.rounded_rectangle([px(6), px(44), px(163), px(71)], radius=px(8), fill=(226, 224, 216))
        d.line([(px(20), px(16)), (px(150), px(16))], fill=(90, 110, 160), width=max(1, px(4)))
        self.eraser = er.rotate(-10, expand=True, resample=Image.BICUBIC)

    @staticmethod
    def sm(e0, e1, x):
        t = np.clip((x - e0) / (e1 - e0), 0, 1)
        return t * t * (3 - 2 * t)

    def mix(self, a, b, m):
        return a + (b - a) * m[..., None]

    def frame(self, style, A, B, p):
        """A, B: float32 HxWx3 arrays. Returns PIL image."""
        extra = None
        if style == "cut":
            out = B
        elif style == "erase":
            e = p * 1.3 - 0.15
            wob = 0.025 * np.sin(self.gy * 22 + p * 9) + 0.03 * (self.noise - 0.5)
            m = self.sm(-0.02, 0.02, e + wob - self.gx)
            out = self.mix(A, B, m)
            ex = e * W
            ey = H * (0.5 + 0.34 * math.sin(p * math.pi * 7))
            extra = ("eraser", ex, ey)
        elif style == "ink":
            s = (self.gx * W + self.gy * H * 0.7) / (W + H * 0.7)
            e = p * 1.5 - 0.25
            edge = e - s + 0.06 * (self.noise - 0.5) + 0.012 * (self.fine - 0.5)
            band = self.sm(0.0, 0.01, edge)
            reveal = self.sm(0.09, 0.11, edge)
            out = self.mix(self.mix(A, self.accent, band), B, reveal)
        elif style == "iris":
            r = ease_in_out(p) * 1.08
            ring = self.sm(0.0, 0.004, r - self.dist) * (1 - self.sm(0.016, 0.022, r - self.dist))
            reveal = self.sm(0.016, 0.024, r - self.dist)
            out = self.mix(self.mix(A, self.accent, ring), B, reveal)
        elif style == "blinds":
            n = 8
            k = np.floor(self.gy * n)
            local = np.clip(p * 1.7 - k / n * 0.7, 0, 1)
            local = local * local * (3 - 2 * local)
            m = self.sm(-0.02, 0.02, local - (self.gy * n - k))
            out = self.mix(A, B, m)
        elif style == "dissolve":
            v = 0.65 * self.noise + 0.35 * self.fine
            t = p * 1.2 - 0.1
            m = self.sm(-0.04, 0.0, t - v)
            glow = self.sm(-0.07, -0.04, t - v) * (1 - m)
            out = self.mix(self.mix(A, self.accent, glow * 0.85), B, m)
        else:
            out = self.geo(style, A, B, p)
        img = Image.fromarray(np.clip(out, 0, 255).astype(np.uint8))
        if extra and extra[0] == "eraser" and -px(100) < extra[1] < W + px(100):
            e = self.eraser
            img.paste(e, (int(extra[1] - e.width / 2), int(extra[2] - e.height / 2)), e)
        return img

    def geo(self, style, A, B, p):
        e = ease_in_out(p)
        if style == "slide":
            off = int(e * W)
            out = np.empty_like(A)
            out[:, :W - off] = A[:, off:]
            out[:, W - off:] = B[:, :off]
            if 0 < off < W:
                sw = min(px(40), W - off)
                shade = np.linspace(0.65, 1, sw, dtype=np.float32)[None, :, None]
                out[:, W - off:W - off + sw] *= shade
            return out
        if style == "page":
            off = int((1 - e) * W)
            out = A * (1 - 0.35 * e)
            out[:, off:] = B[:, :W - off]
            if off > 0:
                sw = min(px(60), off)
                shade = np.linspace(1, 0.55, sw, dtype=np.float32)[None, :, None]
                out[:, off - sw:off] *= shade
                hw = min(px(14), W - off)
                if hw > 0:
                    out[:, off:off + hw] = out[:, off:off + hw] * 0.7 + 255 * 0.3
            return out
        if style == "split":
            half = H // 2
            off = int(e * half)
            out = B.copy()
            if off < half:
                out[:half - off] = A[off:half]
                out[half + off:] = A[half:H - off]
                edge = min(px(24), half - off)
                if edge > 0:
                    out[half - off - edge:half - off] *= np.linspace(1, 0.6, edge, dtype=np.float32)[:, None, None]
                    out[half + off:half + off + edge] *= np.linspace(0.6, 1, edge, dtype=np.float32)[:, None, None]
            return out
        if style == "zoom":
            a = Image.fromarray(A.astype(np.uint8))
            b = Image.fromarray(B.astype(np.uint8))
            ka = 1 + 0.18 * e
            kb = 0.88 + 0.12 * e
            za = np.asarray(zoom_img(a, ka), np.float32)
            zb = np.asarray(zoom_img(b, kb, fill=tuple(int(v) for v in self.dark)), np.float32)
            return za + (zb - za) * self.sm(0.15, 0.85, np.full((1, 1), p))[0, 0]
        if style == "flip":
            out = np.broadcast_to(self.dark, A.shape).copy()
            src, k = (A, math.cos(p * math.pi)) if p < 0.5 else (B, -math.cos(p * math.pi))
            w = max(1, int(W * k))
            im = Image.fromarray(src.astype(np.uint8)).resize((w, H), Image.BILINEAR)
            arr = np.asarray(im, np.float32) * (0.55 + 0.45 * k)
            x0 = (W - w) // 2
            out[:, x0:x0 + w] = arr
            return out
        return B


def zoom_img(img, k, fill=None):
    if k >= 1:
        cw, ch = W / k, H / k
        box = (int((W - cw) / 2), int((H - ch) / 2), int((W + cw) / 2), int((H + ch) / 2))
        return img.crop(box).resize((W, H), Image.BILINEAR)
    out = Image.new("RGB", (W, H), fill or (0, 0, 0))
    sm = img.resize((max(1, int(W * k)), max(1, int(H * k))), Image.BILINEAR)
    out.paste(sm, ((W - sm.width) // 2, (H - sm.height) // 2))
    return out


# ---------- audio ----------
def duration(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
                         capture_output=True, text=True, check=True)
    return float(out.stdout.strip())


def run(cmd):
    subprocess.run(cmd, check=True)


async def tts_all(jobs, voice, rate, pitch):
    import edge_tts
    sem = asyncio.Semaphore(3)

    async def one(text, path):
        async with sem:
            for attempt in range(3):
                try:
                    await edge_tts.Communicate(text, voice, rate=rate, pitch=pitch).save(str(path))
                    return
                except Exception:  # noqa: BLE001
                    if attempt == 2:
                        raise
                    await asyncio.sleep(1.5 * (attempt + 1))

    await asyncio.gather(*(one(t, p) for t, p in jobs))


def split_say(say, weights):
    n = len(weights)
    if n == 1:
        return [say]
    sents = [s for s in re.split(r"(?<=[.!?])\s+", say.strip()) if s]
    units = sents if len(sents) >= n else say.split()
    if len(units) < n:
        return [say] + [""] * (n - 1)
    total = sum(len(u) for u in units)
    wsum = sum(weights) or 1
    out, idx, cum = [], 0, 0
    for k in range(n):
        target = total * sum(weights[:k + 1]) / wsum
        part = []
        while idx < len(units) and (cum < target or not part) and len(units) - idx > n - k - 1:
            part.append(units[idx])
            cum += len(units[idx])
            idx += 1
        out.append(part)
    out[-1].extend(units[idx:])
    return [" ".join(p) for p in out]


def caption_chunks(say, start, speech):
    words = say.split()
    chunks, cur = [], []
    for w_ in words:
        cur.append(w_)
        if len(cur) >= 7 or len(" ".join(cur)) > 40 or w_[-1:] in ".!?":
            chunks.append(" ".join(cur))
            cur = []
    if cur:
        chunks.append(" ".join(cur))
    total = sum(len(c) for c in chunks) or 1
    out, t = [], start
    for c in chunks:
        d = speech * len(c) / total
        out.append((t, t + d, c))
        t += d
    return out


def synth_sfx(total, events, path, vol):
    n = int(total * SR) + 1
    out = np.zeros(n, np.float32)
    rng = np.random.default_rng(3)
    for kind, t0, dur in events:
        i0 = int(t0 * SR)
        m = int(dur * SR)
        if m <= 0 or i0 >= n:
            continue
        tt = np.arange(m, dtype=np.float32) / SR
        if kind == "scribble":
            hp = np.diff(rng.standard_normal(m + 1).astype(np.float32))
            bp = np.convolve(hp, np.ones(4, np.float32) / 4, mode="same")
            rate = rng.uniform(4.5, 7.5)
            env = np.abs(np.sin(np.pi * rate * tt)) ** 0.7 * 0.8 + 0.2
            env *= np.clip(tt / 0.03, 0, 1) * np.clip((dur - tt) / 0.06, 0, 1)
            sig = bp * env * 0.09
        elif kind == "whoosh":
            nz = np.convolve(rng.standard_normal(m).astype(np.float32), np.ones(24, np.float32) / 24, mode="same")
            env = np.sin(np.pi * np.clip(tt / dur, 0, 1)) ** 2
            sig = nz * env * 1.6
        elif kind == "pop":
            f = 900 * np.exp(-tt * 18) + 320
            sig = np.sin(2 * np.pi * np.cumsum(f) / SR) * np.exp(-tt * 28) * 0.28
        else:  # click
            sig = (rng.standard_normal(m).astype(np.float32) * np.exp(-tt * 260) * 0.5
                   + np.sin(2 * np.pi * 1600 * tt) * np.exp(-tt * 90) * 0.3)
        end = min(n, i0 + m)
        out[i0:end] += sig[:end - i0]
    out = np.clip(out * vol, -1, 1)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(SR)
        wf.writeframes((out * 32767).astype(np.int16).tobytes())


# ---------- planning ----------
def clean_text(t):
    return parse_markup(t)[1] if t else ""


def scene_label(sc, i):
    if sc.get("title"):
        return sc["title"]
    if sc.get("type") == "title":
        return clean_text(sc.get("text") or (sc.get("lines") or [""])[0]) or "Intro"
    if sc.get("type") == "outro":
        return "Outro"
    first = clean_text((sc.get("lines") or [""])[0]) if sc.get("lines") else ""
    if first:
        return first[:50]
    return (sc.get("text") or f"Scene {i + 1}")[:50].strip()


def make_story_background(scene_index, visual_cue=""):
    cue = str(visual_cue or "").lower()
    is_night = any(word in cue for word in ("night", "moon", "star", "dark", "midnight"))
    is_water = any(word in cue for word in ("sea", "ocean", "river", "lake", "boat", "water", "wave"))
    is_forest = any(word in cue for word in ("forest", "woods", "garden", "tree", "jungle"))
    is_city = any(word in cue for word in ("city", "town", "street", "market", "building"))
    if is_night:
        sky, mid, ground = (28, 45, 82), (92, 104, 132), (57, 76, 94)
    elif is_water:
        sky, mid, ground = (91, 166, 197), (196, 222, 213), (58, 137, 164)
    elif is_forest:
        sky, mid, ground = (105, 170, 197), (188, 213, 166), (65, 119, 86)
    elif is_city:
        sky, mid, ground = (115, 177, 201), (224, 216, 184), (112, 128, 137)
    else:
        palette = [
            ((107, 175, 205), (210, 226, 196), (91, 148, 101)),
            ((118, 169, 201), (226, 217, 184), (122, 148, 108)),
            ((102, 166, 196), (205, 224, 209), (89, 139, 120)),
        ]
        sky, mid, ground = palette[scene_index % len(palette)]

    bw, bh = W + px(80), H + px(40)
    split = int(bh * 0.64)
    arr = np.empty((bh, bw, 3), dtype=np.uint8)
    top = np.asarray(sky, dtype=np.float32)
    middle = np.asarray(mid, dtype=np.float32)
    bottom = np.asarray(ground, dtype=np.float32)
    for y in range(split):
        t = y / max(1, split - 1)
        arr[y] = (top * (1 - t) + middle * t).astype(np.uint8)
    for y in range(split, bh):
        t = (y - split) / max(1, bh - split - 1)
        arr[y] = (middle * (1 - t) + bottom * t).astype(np.uint8)
    image = Image.fromarray(arr, "RGB")
    draw = ImageDraw.Draw(image)
    horizon = int(bh * 0.67)
    if not is_night:
        sun_x = int(bw * (0.72 if scene_index % 2 else 0.25))
        draw.ellipse([sun_x - px(42), px(55), sun_x + px(42), px(139)], fill=(248, 222, 153))
        for cloud_x, cloud_y in ((bw * 0.28, bh * 0.22), (bw * 0.72, bh * 0.3)):
            r = px(27)
            draw.ellipse([int(cloud_x - r * 2), int(cloud_y - r), int(cloud_x + r * 2), int(cloud_y + r)], fill=(238, 244, 235))
            draw.ellipse([int(cloud_x - r), int(cloud_y - r * 1.6), int(cloud_x + r), int(cloud_y + r * 0.6)], fill=(238, 244, 235))
    if is_water:
        water_y = int(bh * 0.62)
        draw.rectangle([0, water_y, bw, bh], fill=ground)
        for row in range(6):
            y = water_y + px(24 + row * 42)
            points = [(x, y + int(math.sin(x / max(1, px(100)) + row) * px(4))) for x in range(0, bw + px(20), max(1, px(20)))]
            draw.line(points, fill=(142, 195, 196), width=max(1, px(2)))
    elif is_city:
        for index in range(8):
            building_w = px(92 + (index % 3) * 18)
            x = index * bw // 8 - px(8)
            height = px(120 + (index * 47 % 110))
            y = horizon - height
            color = (101, 120, 135) if index % 2 else (123, 137, 145)
            draw.rectangle([x, y, x + building_w, horizon + px(25)], fill=color)
            for wy in range(y + px(22), horizon, px(34)):
                for wx in range(x + px(14), x + building_w - px(8), px(28)):
                    draw.rectangle([wx, wy, wx + px(9), wy + px(13)], fill=(231, 219, 171))
    elif is_forest:
        draw.polygon([(0, horizon), (bw * 0.18, horizon - px(80)), (bw * 0.45, horizon + px(10)),
                      (bw * 0.7, horizon - px(95)), (bw, horizon - px(12)), (bw, bh), (0, bh)], fill=ground)
        for index in range(7):
            x = int((index + 0.5) * bw / 7)
            trunk_top = horizon - px(80 + (index * 31 % 95))
            draw.rectangle([x - px(8), trunk_top, x + px(8), bh], fill=(82, 91, 70))
            draw.ellipse([x - px(54), trunk_top - px(52), x + px(54), trunk_top + px(36)], fill=(74, 126, 88))
    else:
        draw.polygon([(0, horizon + px(30)), (bw * 0.22, horizon - px(60)), (bw * 0.46, horizon + px(16)),
                      (bw * 0.74, horizon - px(75)), (bw, horizon + px(5)), (bw, bh), (0, bh)], fill=ground)
        draw.polygon([(0, horizon + px(95)), (bw * 0.3, horizon + px(24)), (bw * 0.56, horizon + px(104)),
                      (bw * 0.84, horizon + px(31)), (bw, horizon + px(88)), (bw, bh), (0, bh)], fill=tuple(max(0, c - 18) for c in ground))
    if is_night:
        for index in range(22):
            x = (index * px(173) + px(51)) % bw
            y = (index * px(79) + px(33)) % max(1, int(bh * 0.55))
            r = max(1, px(2 if index % 3 else 3))
            draw.ellipse([x - r, y - r, x + r, y + r], fill=(242, 229, 181))
        draw.ellipse([bw - px(240), px(70), bw - px(160), px(150)], fill=(237, 227, 192))
    return image


def prepare_story_sprites(staging, base_dir):
    prepared = []
    count = max(1, len(staging))
    max_width = W * (0.46 if count == 1 else 0.34)
    max_height = H * 0.64
    for cue in staging:
        path = base_dir / str(cue.get("image") or "")
        if not path.is_file():
            continue
        try:
            sprite = Image.open(path).convert("RGBA")
        except Exception as e:  # noqa: BLE001
            warn(f"A character image could not be opened: {e}")
            continue
        scale = clamp(float(cue.get("scale", 1.0)), 0.55, 1.25)
        fit = min(max_width / max(1, sprite.width), max_height / max(1, sprite.height)) * scale
        sprite = sprite.resize((max(1, int(sprite.width * fit)), max(1, int(sprite.height * fit))), Image.LANCZOS)
        prepared.append((cue, sprite))
    return prepared


def draw_story_sprites(frame, sprites, ts, total, scene_index):
    for index, (cue, source) in enumerate(sprites):
        enter = ease_out(ts / 0.7)
        exit_style = cue.get("exit", "fade")
        exit_progress = clamp((total - ts) / 0.65, 0, 1)
        opacity = enter
        if exit_style == "fade":
            opacity = min(opacity, exit_progress)
        if opacity <= 0.01:
            continue
        sprite = source
        if cue.get("entrance") == "pop" and ts < 0.4:
            pop_scale = 0.72 + 0.28 * ease_out(ts / 0.4)
            sprite = source.resize((max(1, int(source.width * pop_scale)), max(1, int(source.height * pop_scale))), Image.BILINEAR)
        position = cue.get("position", "center")
        x_ratio = {"left": 0.25, "center": 0.5, "right": 0.75}.get(position, 0.5)
        x = int(W * x_ratio - sprite.width / 2)
        y = H - px(42) - sprite.height
        action = str(cue.get("action") or "").lower()
        progress = clamp(ts / max(total, 0.1), 0, 1)
        phase = ts * 1.3 + index * 1.7 + scene_index * 0.3
        if any(word in action for word in ("jump", "leap", "hop")):
            y -= int(abs(math.sin(progress * math.pi * 2)) * px(24))
        elif any(word in action for word in ("fly", "float", "soar", "hover")):
            y -= int(math.sin(phase * 1.4) * px(13))
        else:
            y -= int(math.sin(phase) * px(5))
        if any(word in action for word in ("walk", "run", "move", "travel", "approach")):
            x += int(math.sin(phase * 0.8) * px(16))
        entrance = cue.get("entrance", "fade")
        entrance_offset = int((1 - enter) * W * 0.22)
        if entrance == "slide-left":
            x -= entrance_offset
        elif entrance == "slide-right":
            x += entrance_offset
        if exit_style in ("slide-left", "slide-right") and total - ts < 0.65:
            exit_offset = int((1 - exit_progress) * W * 0.2)
            x += -exit_offset if exit_style == "slide-left" else exit_offset
        alpha = sprite.getchannel("A").point(lambda value: int(value * opacity))
        frame.paste(sprite, (x, y), alpha)


def build_segments(data, th, top, reserve, base_dir):
    segs = []
    default_trans = data.get("transition", "auto")
    auto_i = 0
    story_mode = bool(data.get("story_mode"))
    for i, sc in enumerate(data["scenes"]):
        title = (sc.get("title") or "").strip()[:60]
        area_head = (px(70), top + px(70), W - px(70), H - px(36) - reserve)
        area_plain = (px(70), top + px(10), W - px(70), H - px(36) - reserve)
        if story_mode:
            narration = (sc.get("say") or sc.get("text") or "").strip()
            pages = [dict(items=[], text=narration)]
        else:
            pages = layout_scene(sc, th, area_head if title else area_plain, base_dir, i + 1)
            if len(pages) > 1 and not title:
                pages = layout_scene(sc, th, area_head, base_dir, i + 1)
            if len(pages) > 1:
                warn(f"Scene {i + 1} is long, it was split into {len(pages)} boards.")
        trans = sc.get("transition") or default_trans
        if trans == "auto":
            trans = AUTO_ORDER[auto_i % len(AUTO_ORDER)]
            auto_i += 1
        if trans not in TRANSITIONS:
            trans = "ink"
        say = (sc.get("say") or "").strip()
        if not say:
            texts = [p["text"] for p in pages]
        else:
            texts = split_say(say, [max(1, len(p["text"])) for p in pages])
        for k, pg in enumerate(pages):
            chip = f"PART {k + 1}/{len(pages)}" if len(pages) > 1 else ""
            head_title = title or ("Continued" if k > 0 else "")
            pg.update(scene=sc, scene_index=i, page=k, pages=len(pages), say=texts[k].strip(),
                      heading=None if story_mode else ((head_title, chip) if (head_title or chip) else None),
                      transition=trans if k == 0 else "scroll", label=scene_label(sc, i))
            segs.append(pg)
    return segs


def schedule(items, t0, write_total):
    pops = [it for it in items if it["kind"] == "pop"]
    sk = [it for it in items if it["kind"] == "sketch"]
    writes = [it for it in items if it["kind"] == "write"]
    pop_time = POP_SECS * len(pops)
    rest = max(0.4, write_total - pop_time)
    sk_time = rest * (0.65 if writes else 1.0) if sk else 0.0
    wr_time = rest - sk_time
    wsum = sum(max(1, it["img"].width if it["dir"] == "h" else it["img"].height) for it in writes) or 1
    t = t0
    for it in items:
        if it["kind"] == "pop":
            d = POP_SECS
        elif it["kind"] == "sketch":
            d = sk_time
        else:
            d = wr_time * max(1, it["img"].width if it["dir"] == "h" else it["img"].height) / wsum
        it["t"] = (t, t + max(d, 0.05))
        t += max(d, 0.05)
    return t


def plan(segs, data, tmp, no_voice):
    default_mode = data.get("mode", "then")
    speed = clamp(float(data.get("draw_speed", 1.0)), 0.3, 3.0)
    trans_secs = clamp(float(data.get("transition_secs", 1.0)), 0.3, 2.5)
    rate = data.get("rate", "+0%")
    rate_k = 1 + int(re.sub(r"[^0-9-]", "", rate) or 0) / 100
    jobs = []
    for i, sg in enumerate(segs):
        sg["mp3"] = tmp / f"s{i}.mp3" if sg["say"] and not no_voice else None
        if sg["mp3"]:
            jobs.append((sg["say"], sg["mp3"]))
    if jobs:
        print(f"STAGE audio 1/{len(jobs)}", flush=True)
        asyncio.run(tts_all(jobs, data.get("voice", "en-US-GuyNeural"), rate, data.get("pitch", "+0Hz")))
        print(f"STAGE audio {len(jobs)}/{len(jobs)}", flush=True)
    t_global = 0.0
    wavs, captions, sfx = [], [], []
    for i, sg in enumerate(segs):
        sc = sg["scene"]
        if i == 0:
            lead = BANNER_IN * 0.7 if data.get("banner") else 0.3
        else:
            lead = PAGE_TRANS if sg["transition"] == "scroll" else (0.15 if sg["transition"] == "cut" else trans_secs)
        sg["lead"] = lead if i > 0 else 0.0
        t_write0 = lead + (HEAD_POP if sg["heading"] else WRITE_START)
        sg["t_head"] = lead
        chars = sum(len(it.get("text", "")) for it in sg["items"]) + 12 * sum(it["kind"] == "write" and not it.get("text")
                                                                              for it in sg["items"])
        if any(it["kind"] == "sketch" for it in sg["items"]):
            chars += 100
        mode = sc.get("mode") or default_mode
        speech = 0.0
        if sg["say"]:
            speech = duration(sg["mp3"]) if sg["mp3"] else max(1.5, len(sg["say"].split()) / 2.6 / max(0.5, rate_k))
        if mode == "then":
            write_total = clamp(chars * 0.055, 1.2, 14.0) / speed
            speech_start = t_write0 + write_total + 0.3
        else:
            write_total = max(clamp(chars * 0.04, 1.0, 14.0) / speed, speech * 0.85)
            speech_start = t_write0
        write_total = max(write_total, POP_SECS * sum(it["kind"] == "pop" for it in sg["items"]) + 0.5)
        end_all = schedule(sg["items"], t_write0, write_total)
        extra = 1.6 if sg.get("outro") else 0.0
        hold = clamp(float(sc.get("hold", 0) or 0), 0, 20) if sg["page"] == sg["pages"] - 1 else 0
        total = max(speech_start + speech + SCENE_PAD, end_all + SCENE_PAD + extra) + hold
        sg.update(total=total, end_all=end_all, start=t_global, speech_start=speech_start, speech=speech)
        if sg.get("outro"):
            sg["click_t"] = end_all + 0.9
            sfx.append(("click", t_global + sg["click_t"], 0.08))
        if sg["say"]:
            captions += [(t_global + a, t_global + b, c) for a, b, c in caption_chunks(sg["say"], speech_start, speech)]
        if i > 0 and sg["transition"] != "cut":
            sfx.append(("whoosh", t_global + 0.02, min(0.7, lead)))
        if sg["heading"]:
            sfx.append(("pop", t_global + lead, 0.14))
        for it in sg["items"]:
            a, b = it["t"]
            if it["kind"] == "pop":
                sfx.append(("pop", t_global + a + 0.05, 0.14))
            else:
                sfx.append(("scribble", t_global + a, b - a))
        wav = tmp / f"s{i}.wav"
        if not sg["mp3"]:
            run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", f"anullsrc=r={SR}:cl=mono",
                 "-t", f"{total:.3f}", str(wav)])
        else:
            run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(sg["mp3"]), "-af",
                 f"adelay={int(speech_start * 1000)}:all=1,apad=whole_dur={total:.3f}",
                 "-ar", str(SR), "-ac", "1", "-t", f"{total:.3f}", str(wav)])
        wavs.append(wav)
        t_global += total
    lst = tmp / "list.txt"
    lst.write_text("".join(f"file '{w.as_posix()}'\n" for w in wavs))
    narr = tmp / "narration.wav"
    run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(lst), "-c", "copy", str(narr)])
    return narr, t_global, captions, sfx


def mix_audio(narr, total, sfx_events, data, tmp, base_dir):
    inputs = ["-i", str(narr)]
    chains = []
    labels = ["[nar]"]
    music = data.get("music")
    music_path = base_dir / music if music else None
    idx = 1
    if music_path and music_path.exists():
        inputs += ["-stream_loop", "-1", "-i", str(music_path)]
        mv = clamp(float(data.get("music_volume", 0.15)), 0, 1)
        chains.append(f"[{idx}:a]aresample={SR},aformat=channel_layouts=mono,volume={mv:.3f},atrim=0:{total:.3f},"
                      f"afade=t=in:d=1.5,afade=t=out:st={max(0, total - 2.5):.3f}:d=2.5[mus]")
        idx += 1
        if data.get("duck", True):
            chains.insert(0, "[0:a]asplit=2[nar][key]")
            chains.append("[mus][key]sidechaincompress=threshold=0.02:ratio=8:attack=15:release=350[mus2]")
            labels.append("[mus2]")
        else:
            labels.append("[mus]")
    if not any(c.startswith("[0:a]asplit") for c in chains):
        chains.insert(0, "[0:a]anull[nar]")
    if data.get("sfx"):
        sp = tmp / "sfx.wav"
        synth_sfx(total, sfx_events, sp, clamp(float(data.get("sfx_volume", 0.5)), 0, 1.5))
        inputs += ["-i", str(sp)]
        chains.append(f"[{idx}:a]anull[sfx]")
        labels.append("[sfx]")
    if len(labels) == 1:
        return narr
    chains.append("".join(labels) + f"amix=inputs={len(labels)}:duration=first:normalize=0[out]")
    out = tmp / "mixed.wav"
    run(["ffmpeg", "-y", "-loglevel", "error", *inputs, "-filter_complex", ";".join(chains), "-map", "[out]",
         "-ar", str(SR), "-ac", "1", str(out)])
    return out


# ---------- rendering ----------
def srt_time(t):
    ms = int(round(t * 1000))
    return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"


def caption_image(text):
    f = font(px(30), "sans")
    lines = wrap_sans(text, f, int(W * 0.8))
    lh = int(px(30) * 1.3)
    w = int(max(text_w(t, f) for t in lines)) + px(36)
    h = lh * len(lines) + px(18)
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([0, 0, w - 1, h - 1], radius=px(12), fill=(12, 14, 20, 190))
    for k, t in enumerate(lines):
        d.text(((w - text_w(t, f)) / 2, px(8) + k * lh), t, font=f, fill=(255, 255, 255))
    return img


def wrap_sans(text, f, maxw):
    out, cur = [], ""
    for word in text.split():
        trial = (cur + " " + word).strip()
        if text_w(trial, f) <= maxw or not cur:
            cur = trial
        else:
            out.append(cur)
            cur = word
    return out + ([cur] if cur else [])


def make_watermark(data, base_dir, th):
    logo, handle = data.get("logo"), (data.get("handle") or "").strip()[:40]
    if not logo and not handle:
        return None
    op = clamp(float(data.get("watermark_opacity", 0.8)), 0.1, 1)
    parts = []
    if logo and (base_dir / logo).exists():
        im = Image.open(base_dir / logo).convert("RGBA")
        k = px(52) / im.height
        parts.append(im.resize((max(1, int(im.width * k)), px(52)), Image.LANCZOS))
    if handle:
        f = font(px(24), "sans")
        tw = int(text_w(handle, f)) + px(20)
        t = Image.new("RGBA", (tw, px(52)), (0, 0, 0, 0))
        d = ImageDraw.Draw(t)
        d.rounded_rectangle([0, px(8), tw - 1, px(44)], radius=px(18), fill=(0, 0, 0, 110))
        d.text((px(10), px(12)), handle, font=f, fill=(255, 255, 255))
        parts.append(t)
    w = sum(p.width for p in parts) + px(8) * (len(parts) - 1)
    out = Image.new("RGBA", (w, px(52)), (0, 0, 0, 0))
    x = 0
    for p in parts:
        out.alpha_composite(p, (x, 0))
        x += p.width + px(8)
    a = out.getchannel("A").point(lambda v: int(v * op))
    out.putalpha(a)
    return out


def render(segs, total_all, data, th, audio, out, base_dir, captions):
    bg = make_background(th)
    story_mode = bool(data.get("story_mode"))
    style = data.get("banner_style", "ribbon")
    banner_text = "" if story_mode else (data.get("banner") or "").strip()
    banner = make_banner(banner_text, th, style) if banner_text else None
    by = px(22)
    band = by + banner.height if banner else 0
    static = bg.copy()
    if banner:
        static.paste(banner, (0, by), banner)
    use_hand = data.get("hand", th["hand"])
    hand, _ = make_hand(data.get("hand_image") and str(base_dir / data["hand_image"])) if use_hand else (None, 1)
    tip = (HAND_TIP[0] * U, HAND_TIP[1] * U)
    off = (W + px(80), H + px(80))
    fx = Fx(th)
    cap_imgs = {}
    wm = make_watermark(data, base_dir, th)
    show_progress = bool(data.get("progress_bar"))
    show_caps = bool(data.get("captions"))
    cmd = ["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}",
           "-r", str(FPS), "-i", "-", "-i", str(audio), "-c:v", "libx264", "-pix_fmt", "yuv420p",
           "-preset", "veryfast", "-crf", "20", "-c:a", "aac", "-b:a", "160k", "-ac", "2",
           "-movflags", "+faststart", "-shortest", str(out)]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    total_frames = sum(round(s["total"] * FPS) for s in segs)
    frames_done = 0
    prev_last = None
    thumb = None
    thumb_seg = next((k for k, s in enumerate(segs) if s["scene"].get("thumbnail")), None)
    cap_i = 0
    for si, sg in enumerate(segs):
        print(f"PROGRESS {si + 1}/{len(segs)}", flush=True)
        items = sg["items"]
        heading = make_heading(*sg["heading"], th) if sg["heading"] else None
        hx, hy = px(70), (band + px(14)) if banner else px(24)
        story_background = make_story_background(si, sg["scene"].get("visual_cue", "")) if story_mode else None
        story_sprites = prepare_story_sprites(sg["scene"].get("staging", []), base_dir) if story_mode else []
        photo = None
        if sg.get("photo"):
            ph = sg["photo"]
            ptop = max(band, ph["top"])
            photo = (load_photo(ph["path"], W, H - ptop), ptop, ph["zoom_in"])
        strip = None
        if sg.get("strip_y") is not None:
            sh = H - sg["strip_y"]
            a = (np.clip(np.linspace(0, 1.6, sh), 0, 1) * 190).astype(np.uint8)
            strip = Image.new("RGBA", (W, sh), (8, 10, 16, 0))
            strip.putalpha(Image.fromarray(np.repeat(a[:, None], W, axis=1)))
        sk = next((it for it in items if it["kind"] == "sketch"), None)
        canvas = Image.new("RGB", sk["prep"]["size"], (255, 255, 255)) if sk else None
        revealed = 0
        total = sg["total"]
        n_frames = round(total * FPS)
        A = np.asarray(prev_last, np.float32) if prev_last is not None else None
        hp = None
        first_t = min((it["t"][0] for it in items), default=sg["end_all"])
        hand_until = sg["end_all"] + (1.2 if sg.get("outro") else 0)
        outro_btn = next((it for it in items if it["kind"] == "pop" and it.get("img2") is not None), None)

        def backdrop(ts):
            if story_background is not None:
                max_x = max(0, story_background.width - W)
                max_y = max(0, story_background.height - H)
                progress = clamp(ts / max(total, 0.1), 0, 1)
                x = int(max_x * (progress if si % 2 == 0 else 1 - progress))
                y = int(max_y * (0.35 + 0.3 * math.sin(progress * math.pi)))
                return story_background.crop((x, y, x + W, y + H))
            if photo:
                big, ptop, zin = photo
                rw, rh = W, H - ptop
                k = (1.0 + 0.15 * ts / total) if zin else (1.15 - 0.15 * ts / total)
                cw, ch = min(big.width, rw * 1.18 / k), min(big.height, rh * 1.18 / k)
                cx, cy = big.width / 2, big.height / 2
                box = (int(cx - cw / 2), int(cy - ch / 2), int(cx + cw / 2), int(cy + ch / 2))
                fr = bg.copy()
                fr.paste(big.crop(box).resize((rw, rh), Image.BILINEAR), (0, ptop))
                if strip:
                    fr.paste(strip, (0, sg["strip_y"]), strip)
                if banner:
                    fr.paste(banner, (0, by), banner)
                return fr
            return static.copy()

        for fi in range(n_frames):
            ts = fi / FPS
            tg = sg["start"] + ts
            if si == 0 and banner and tg < BANNER_IN:
                frame = bg.copy()
                paste_banner(frame, banner, style, tg / BANNER_IN, by)
            else:
                frame = backdrop(ts)
            if story_mode:
                draw_story_sprites(frame, story_sprites, ts, total, si)
            if heading is not None and ts >= sg["t_head"]:
                p = (ts - sg["t_head"]) / HEAD_POP
                e = ease_back(p)
                x = int(hx - (heading.width + hx + px(20)) * (1 - e)) if p < 1 else hx
                frame.paste(heading, (x, hy), heading)
            pen = None
            if sk:
                prep = sk["prep"]
                a, b = sk["t"]
                x0, y0 = prep["pos"]
                pw, phh = prep["size"]
                d = ImageDraw.Draw(frame)
                d.rounded_rectangle([x0 - px(14), y0 - px(14), x0 + pw + px(14), y0 + phh + px(14)], radius=px(18),
                                    fill=th["card"], outline=(190, 195, 200), width=max(1, px(3)))
                n = len(prep["order"])
                p = clamp((ts - a) / (b - a), 0, 1)
                kcount = int(p * n)
                c = prep["cell"]
                while revealed < kcount:
                    cx_, cy_ = prep["cells"][prep["order"][revealed]]
                    canvas.paste(prep["line"].crop((cx_, cy_, cx_ + c, cy_ + c)), (cx_, cy_))
                    revealed += 1
                col = clamp((ts - b) / 0.8, 0, 1)
                frame.paste(canvas if col == 0 else Image.blend(canvas, prep["color"], col), (x0, y0))
                if a <= ts <= b:
                    cx_, cy_ = prep["cells"][prep["order"][min(max(revealed - 1, 0), n - 1)]]
                    pen = (x0 + cx_ + c / 2, y0 + cy_ + c / 2)
            for it in items:
                if it["kind"] == "sketch":
                    continue
                a, b = it["t"]
                if ts < a:
                    continue
                p = min(1.0, (ts - a) / (b - a))
                im = it["img"]
                if it["kind"] == "pop":
                    if outro_btn is it and ts >= sg.get("click_t", 1e9):
                        im = it["img2"]
                    s = ease_back(p)
                    if s > 0.03:
                        sim = im if p >= 1 else im.resize((max(1, int(im.width * s)), max(1, int(im.height * s))),
                                                          Image.BILINEAR)
                        frame.paste(sim, (it["cx"] - sim.width // 2, it["cy"] - sim.height // 2), sim)
                    if p < 1:
                        pen = (it["cx"], it["cy"])
                elif it["dir"] == "v":
                    ry = max(1, int(im.height * p))
                    part = im.crop((0, 0, im.width, ry))
                    frame.paste(part, (it["x"], it["y"]), part)
                    if p < 1:
                        pen = (it["x"] + im.width / 2, it["y"] + ry)
                else:
                    rx = max(1, int(im.width * p))
                    part = im.crop((0, 0, rx, im.height))
                    frame.paste(part, (it["x"], it["y"]), part)
                    if p < 1:
                        pen = (it["x"] + rx, it["y"] + im.height * (0.6 + 0.12 * math.sin(ts * 38)))
            if outro_btn is not None and sg["end_all"] <= ts <= hand_until:
                pen = (outro_btn["cx"] + px(30), outro_btn["cy"] + px(10))
            content = frame
            if si > 0 and ts < sg["lead"] and A is not None:
                B = np.asarray(frame, np.float32)
                style_t = sg["transition"]
                p = ts / sg["lead"]
                if style_t == "scroll":
                    e = ease_in_out(p)
                    offy = int(e * (H - band))
                    outa = B.copy()
                    outa[band:H - offy] = A[band + offy:H]
                    outa[H - offy:H] = B[band:band + offy]
                    seam = min(px(26), H - offy - band)
                    if 0 < offy < H - band and seam > 0:
                        outa[H - offy - seam:H - offy] *= np.linspace(1, 0.7, seam, dtype=np.float32)[:, None, None]
                    frame = Image.fromarray(np.clip(outa, 0, 255).astype(np.uint8))
                else:
                    frame = fx.frame(style_t, A, B, p)
                    if band:
                        frame.paste(content.crop((0, 0, W, band)), (0, 0))
                content = frame
            if fi == n_frames - 1:
                prev_last = content.copy()
                if thumb is None and (thumb_seg == si or (thumb_seg is None and si == 0)):
                    thumb = content.copy()
            if hand is not None and ts >= first_t and (si == 0 or ts >= sg["lead"]):
                target = pen
                if ts <= hand_until and target is not None:
                    hp = target if hp is None else (hp[0] + (target[0] - hp[0]) * 0.45, hp[1] + (target[1] - hp[1]) * 0.45)
                    e = ease_out((ts - first_t) / 0.35)
                    pos = (off[0] + (hp[0] - off[0]) * e, off[1] + (hp[1] - off[1]) * e)
                elif hp is not None:
                    e = ease_out((ts - hand_until) / 0.5)
                    pos = (hp[0] + (off[0] - hp[0]) * e, hp[1] + (off[1] - hp[1]) * e) if e < 1 else None
                else:
                    pos = None
                if pos:
                    if frame is content:
                        frame = frame.copy()
                    frame.paste(hand, (int(pos[0] - tip[0]), int(pos[1] - tip[1])), hand)
            elif hand is None and pen is not None:
                if frame is content:
                    frame = frame.copy()
                r = px(7)
                ImageDraw.Draw(frame).ellipse([pen[0] - r, pen[1] - r, pen[0] + r, pen[1] + r], fill=th["accent"])
            if show_caps:
                while cap_i < len(captions) and captions[cap_i][1] < tg:
                    cap_i += 1
                if cap_i < len(captions) and captions[cap_i][0] <= tg:
                    ci = cap_imgs.get(cap_i)
                    if ci is None:
                        ci = cap_imgs[cap_i] = caption_image(captions[cap_i][2])
                        if len(cap_imgs) > 8:
                            cap_imgs.pop(min(cap_imgs))
                    if frame is content:
                        frame = frame.copy()
                    frame.paste(ci, ((W - ci.width) // 2, H - ci.height - px(22)), ci)
            if wm is not None:
                if frame is content:
                    frame = frame.copy()
                frame.paste(wm, (W - wm.width - px(26), H - wm.height - px(22) - (px(70) if show_caps else 0)), wm)
            if show_progress:
                if frame is content:
                    frame = frame.copy()
                d = ImageDraw.Draw(frame)
                d.rectangle([0, H - px(6), int(W * tg / total_all), H], fill=th["accent"])
            if si == 0 and ts < 0.4:
                fade_start = backdrop(0) if story_mode else bg
                frame = Image.blend(fade_start, frame, ts / 0.4)
            if tg > total_all - 0.6:
                fade_target = backdrop(ts) if story_mode else bg
                frame = Image.blend(frame, fade_target, clamp((tg - (total_all - 0.6)) / 0.6, 0, 1))
            proc.stdin.write(frame.tobytes())
            frames_done += 1
            if frames_done % 15 == 0:
                print(f"FRAME {frames_done}/{total_frames}", flush=True)
    proc.stdin.close()
    proc.wait()
    if proc.returncode != 0:
        raise RuntimeError("ffmpeg failed while encoding the video")
    return thumb


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("script")
    ap.add_argument("-o", "--out", default="out.mp4")
    ap.add_argument("--voice")
    ap.add_argument("--no-voice", action="store_true")
    ap.add_argument("--music")
    a = ap.parse_args()
    sp = Path(a.script)
    data = json.loads(sp.read_text(encoding="utf-8"))
    if a.voice:
        data["voice"] = a.voice
    if a.music:
        data["music"] = str(Path(a.music).resolve())
    base_dir = sp.parent.resolve()
    setup_canvas(data.get("aspect", "16:9"), data.get("quality", "720p"))
    th = THEMES.get(data.get("theme", "whiteboard"), THEMES["whiteboard"])
    if not HAND_FONTS:
        warn("No handwriting font found in ./fonts, using a plain font.")
    banner_text = (data.get("banner") or "").strip()
    top = (px(22) + px(104)) if banner_text else 0
    reserve = px(72) if data.get("captions") else 0
    out = Path(a.out)
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        print("STAGE layout", flush=True)
        segs = build_segments(data, th, top, reserve, base_dir)
        narr, total, captions, sfx = plan(segs, data, tmp, a.no_voice)
        audio = mix_audio(narr, total, sfx, data, tmp, base_dir)
        thumb = render(segs, total, data, th, audio, out, base_dir, captions)
    stem = out.with_suffix("")
    if captions:
        Path(f"{stem}.srt").write_text("".join(f"{i + 1}\n{srt_time(s)} --> {srt_time(e)}\n{t}\n\n"
                                               for i, (s, e, t) in enumerate(captions)), encoding="utf-8")
    if thumb is not None:
        tw = 1280 if W >= H else 720
        thumb.convert("RGB").resize((tw, int(tw * H / W)), Image.LANCZOS).save(f"{stem}_thumb.jpg", quality=92)
    chapters, seen = [], set()
    for sg in segs:
        if sg["scene_index"] in seen:
            continue
        seen.add(sg["scene_index"])
        t = int(sg["start"])
        chapters.append(dict(t=t, label=sg["label"], stamp=f"{t // 60}:{t % 60:02d}" if t < 3600 else
                             f"{t // 3600}:{t // 60 % 60:02d}:{t % 60:02d}"))
    if len(chapters) < 3:
        warn("YouTube needs at least 3 chapters for timestamps to show. Add more scenes or titles.")
    elif any(chapters[k + 1]["t"] - chapters[k]["t"] < 10 for k in range(len(chapters) - 1)) or total - chapters[-1]["t"] < 10:
        warn("Some chapters are shorter than 10 seconds; YouTube may ignore the timestamps.")
    report = dict(duration=round(total, 2), warnings=WARNINGS, chapters=chapters, boards=len(segs),
                  width=W, height=H)
    Path(f"{stem}_report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print("Done:", out, flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
