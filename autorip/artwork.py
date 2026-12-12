# SPDX-License-Identifier: GPL-3.0-or-later
"""Bildbearbeitung: Cover laden, quadratisch machen, CD-Schild zeichnen."""
import base64
import io
import os
import re
import threading

import requests
from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps

from .common import UA

FONTS = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/liberation2/LiberationSans-Bold.ttf",
    "/usr/share/fonts/truetype/freefont/FreeSansBold.ttf",
]
# Eine Farbe pro CD-Nummer – Kinder, die noch nicht lesen, erkennen die Farbe
BADGE_COLORS = [(214, 40, 40), (30, 100, 220), (30, 150, 60), (235, 150, 0),
                (140, 60, 190), (0, 145, 160), (220, 80, 150), (110, 80, 50)]


_img_cache = {}
_img_lock = threading.Lock()


def fetch_image_bytes(src):
    if src.startswith("data:"):
        return base64.b64decode(src.split(",", 1)[1])
    r = requests.get(src, headers=UA, timeout=30)
    if r.status_code == 404 and re.search(r"/front-\d+$", src):
        r = requests.get(re.sub(r"-\d+$", "", src), headers=UA, timeout=60)
    r.raise_for_status()
    return r.content


def open_image(data):
    img = Image.open(io.BytesIO(data))
    img.load()
    return img


def load_remote_image(src):
    with _img_lock:
        if src in _img_cache:
            return _img_cache[src].copy()
    img = open_image(fetch_image_bytes(src))
    with _img_lock:
        if len(_img_cache) > 200:
            _img_cache.clear()
        _img_cache[src] = img
    return img.copy()


def squarify(img, size):
    img = ImageOps.exif_transpose(img).convert("RGB")
    w, h = img.size
    if abs(w - h) / max(w, h) <= 0.04:
        return ImageOps.fit(img, (size, size), Image.LANCZOS)
    # nicht quadratisch: unscharfer Hintergrund statt Beschneiden
    bg = ImageOps.fit(img, (size, size), Image.LANCZOS).filter(ImageFilter.GaussianBlur(size // 25))
    fg = ImageOps.contain(img, (size, size), Image.LANCZOS)
    bg.paste(fg, ((size - fg.width) // 2, (size - fg.height) // 2))
    return bg


def load_font(px):
    for f in FONTS:
        if os.path.exists(f):
            return ImageFont.truetype(f, px)
    return ImageFont.load_default()


def add_disc_badge(img, n):
    """Großes farbiges 'CD n'-Schild unten rechts."""
    S = img.width
    img = img.convert("RGBA")
    color = BADGE_COLORS[(n - 1) % len(BADGE_COLORS)]
    text = f"CD {n}"
    font = load_font(int(S * 0.17))
    bb = ImageDraw.Draw(img).textbbox((0, 0), text, font=font)
    tw, th = bb[2] - bb[0], bb[3] - bb[1]
    padx, pady, m = int(S * 0.045), int(S * 0.035), int(S * 0.03)
    w, h = tw + 2 * padx, th + 2 * pady
    x0, y0 = S - w - m, S - h - m
    rad = int(h * 0.3)
    shadow = Image.new("RGBA", img.size, (0, 0, 0, 0))
    off = max(3, S // 100)
    ImageDraw.Draw(shadow).rounded_rectangle((x0 + off, y0 + off, x0 + w + off, y0 + h + off),
                                             radius=rad, fill=(0, 0, 0, 120))
    img = Image.alpha_composite(img, shadow.filter(ImageFilter.GaussianBlur(off * 2)))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((x0, y0, x0 + w, y0 + h), radius=rad, fill=color + (255,),
                        outline=(255, 255, 255, 255), width=max(3, S // 110))
    d.text((x0 + padx - bb[0], y0 + pady - bb[1]), text, font=font, fill=(255, 255, 255),
           stroke_width=max(1, S // 220), stroke_fill=(0, 0, 0))
    return img.convert("RGB")


def final_cover(base, disc, discs):
    return add_disc_badge(base, disc) if discs > 1 else base


def jpeg_bytes(img, q=90):
    b = io.BytesIO()
    img.convert("RGB").save(b, "JPEG", quality=q, optimize=True)
    return b.getvalue()
