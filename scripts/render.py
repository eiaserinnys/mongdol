"""FreeType rendering helpers and sample sheets."""
import sys

import freetype
import numpy as np
from PIL import Image, ImageDraw, ImageFont

LABEL_FONT = None


def label_font(size=28):
    from common import PRET_VF
    return ImageFont.truetype(PRET_VF, size)


def render_text(path, text, px, wght, rond=None, pad=10):
    face = freetype.Face(path)
    face.set_char_size(int(px * 64))
    try:
        if rond is None:
            face.set_var_design_coords((wght,))
        else:
            face.set_var_design_coords((wght, rond))
    except Exception:
        pass
    asc = int(px * 1.0)
    desc = int(px * 0.3)
    glyphs = []
    x = 0
    for ch in text:
        face.load_char(ch, freetype.FT_LOAD_RENDER | freetype.FT_LOAD_NO_HINTING | freetype.FT_LOAD_TARGET_LIGHT)
        g = face.glyph
        bm = g.bitmap
        arr = np.array(bm.buffer, dtype=np.uint8).reshape(bm.rows, bm.width) if bm.rows else None
        glyphs.append((x + g.bitmap_left, g.bitmap_top, arr))
        x += g.advance.x / 64
    W = int(x) + 2 * pad
    H = asc + desc + 2 * pad
    canvas = np.zeros((H, W), dtype=np.uint16)
    for gx, top, arr in glyphs:
        if arr is None:
            continue
        x0 = int(round(gx)) + pad
        y0 = pad + asc - top
        h, w = arr.shape
        ys, xs = max(0, -y0), max(0, -x0)
        canvas[y0 + ys:y0 + h, x0 + xs:x0 + w] += arr[ys:, xs:][: H - y0 - ys if y0 + h > H else None, : W - x0 - xs if x0 + w > W else None]
    return np.clip(canvas, 0, 255).astype(np.uint8)


def to_img(arr):
    return Image.fromarray(255 - arr)


def stack(rows, gap=10, bg=255):
    W = max(r.width for r in rows)
    H = sum(r.height for r in rows) + gap * (len(rows) - 1)
    out = Image.new("L", (W, H), bg)
    y = 0
    for r in rows:
        out.paste(r, (0, y))
        y += r.height + gap
    return out


def labeled(img, text, size=28, width=None):
    lf = label_font(size)
    lab_w = width or 260
    out = Image.new("L", (img.width + lab_w, max(img.height, size + 10)), 255)
    d = ImageDraw.Draw(out)
    d.text((8, 8), text, fill=90, font=lf)
    out.paste(img, (lab_w, 0))
    return out
