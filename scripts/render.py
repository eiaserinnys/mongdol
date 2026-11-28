"""FreeType rendering helpers and sample sheets."""
from io import BytesIO

import freetype
import numpy as np
from PIL import Image, ImageDraw, ImageFont
from fontTools.fontBuilder import FontBuilder
from fontTools.ttLib.tables._g_l_y_f import Glyph
from fontTools.ttLib.tables.TupleVariation import TupleVariation

from common import AXIS_LIMITS

RASTER_FLAGS = freetype.FT_LOAD_RENDER | freetype.FT_LOAD_NO_HINTING | freetype.FT_LOAD_TARGET_LIGHT


def label_font(size=28):
    from common import PRET_VF
    return ImageFont.truetype(PRET_VF, size)


def instance_face(path, px, wght, rond=None):
    face = freetype.Face(path)
    face.set_char_size(int(px * 64))
    face.set_var_design_coords((wght,) if rond is None else (wght, rond))
    return face


def render_text(path, text, px, wght, rond=None, pad=10):
    return render_with_face(instance_face(path, px, wght, rond), text, px, pad)


def render_with_face(face, text, px, pad=10):
    asc = int(px * 1.0)
    desc = int(px * 0.3)
    glyphs = []
    x = 0
    for ch in text:
        face.load_char(ch, RASTER_FLAGS)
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


def sharp_face(masters, advances, upem):
    font = FontBuilder(upem, isTTF=True)
    font.setupGlyphOrder([".notdef", "sample"])
    font.setupCharacterMap({32: "sample"})
    font.setupGlyf({".notdef": Glyph(), "sample": masters[400]})
    font.setupHorizontalMetrics({".notdef": (0, 0), "sample": (advances[400], masters[400].xMin)})
    font.setupHorizontalHeader()
    font.setupNameTable({"familyName": "Mongdol Outline", "styleName": "Regular"})
    font.setupPost()
    font.setupFvar([("wght", *AXIS_LIMITS["wght"], "Weight")], [])
    ends = masters[400].endPtsOfContours
    default = masters[400].coordinates.copy()
    default.extend([(0, 0), (advances[400], 0), (0, 0), (0, 0)])
    variations = []
    for w, region in ((45, (-1, -1, 0)), (930, (0, 1, 1))):
        coords = masters[w].coordinates.copy()
        coords.extend([(0, 0), (advances[w], 0), (0, 0), (0, 0)])
        variation = TupleVariation({"wght": region}, coords - default)
        variation.optimize(default, ends)
        variations.append(variation)
    font.setupGvar({"sample": variations})
    with BytesIO() as data:
        font.save(data)
        face = freetype.Face.from_bytes(data.getvalue())
    face.set_char_size(160 * 64)
    return face


def glyph_bitmap(face, index, weight):
    face.set_var_design_coords((weight,))
    face.load_glyph(index, RASTER_FLAGS)
    slot = face.glyph
    bitmap = slot.bitmap
    pixels = np.array(bitmap.buffer, dtype=np.int16).reshape(bitmap.rows, bitmap.width)
    return slot.bitmap_left, slot.bitmap_top, pixels


def bitmap_matches(first, second):
    x0 = min(first[0], second[0])
    y0 = max(first[1], second[1])
    width = max(x + a.shape[1] for x, _, a in (first, second)) - x0
    height = y0 - min(y - a.shape[0] for _, y, a in (first, second))
    canvas = np.zeros((height, width), dtype=np.int16)
    for sign, (x, y, pixels) in ((1, first), (-1, second)):
        row, col = y0 - y, x - x0
        canvas[row:row + pixels.shape[0], col:col + pixels.shape[1]] += sign * pixels
    return not np.any(np.abs(canvas) > 128)


class SharpRaster:
    def __init__(self, source):
        self.face = freetype.Face(source)
        self.face.set_char_size(160 * 64)

    def glyph_check(self, glyph, advances, upem, weights):
        index = self.face.get_name_index(glyph.encode("ascii"))
        source = {}

        def matches(masters):
            candidate = sharp_face(masters, advances, upem)
            for w in weights:
                if w not in source:
                    source[w] = glyph_bitmap(self.face, index, w)
                if not bitmap_matches(source[w], glyph_bitmap(candidate, 1, w)):
                    return False
            return True

        return matches
