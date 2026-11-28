from ctypes import string_at

import freetype
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from build_full import VARIABLE
from common import PRET_VF, RONDS, WEIGHTS
from outline_checks import MIDPOINTS
from render import RASTER_FLAGS
from sample_check import MIXED

PX = 64


def glyph_raster(face, index):
    face.load_glyph(index, RASTER_FLAGS)
    slot = face.glyph
    bitmap = slot.bitmap
    if not bitmap.rows or not bitmap.width:
        return 0, 0, np.empty((0, 0), dtype=np.uint8)
    data = string_at(bitmap._FT_Bitmap.buffer, abs(bitmap.pitch) * bitmap.rows)
    rows = np.frombuffer(data, dtype=np.uint8).reshape(bitmap.rows, abs(bitmap.pitch))
    return slot.bitmap_left, slot.bitmap_top, rows[:, :bitmap.width]


def pixel_difference(first, second):
    if first[:2] == second[:2] and first[2].shape == second[2].shape:
        delta = first[2].astype(np.int16) - second[2]
    else:
        x0 = min(x for x, _, _ in (first, second))
        y0 = max(y for _, y, _ in (first, second))
        width = max(x + a.shape[1] for x, _, a in (first, second)) - x0
        height = y0 - min(y - a.shape[0] for _, y, a in (first, second))
        delta = np.zeros((height, width), np.int16)
        for sign, (x, y, array) in ((1, first), (-1, second)):
            row, col = y0 - y, x - x0
            dest = delta[row:row + array.shape[0], col:col + array.shape[1]]
            if sign == 1:
                dest += array
            else:
                dest -= array
    absolute = np.abs(delta)
    return int(np.count_nonzero(absolute > 128)), int(absolute.max(initial=0))


def open_face(path):
    face = freetype.Face(str(path))
    face.set_char_size(PX * 64)
    return face


def compare_glyphs(a, b, glyphs):
    worst, n_pixels, mismatches = 0, 0, []
    for index in glyphs:
        count, maximum = pixel_difference(glyph_raster(a, index), glyph_raster(b, index))
        n_pixels += count
        worst = max(worst, maximum)
        if count:
            mismatches.append((index, count, maximum))
    return {"pixels": n_pixels, "maximum": worst, "glyphs": mismatches}


def sharp_raster(dist, source, glyph_count):
    original = open_face(source)
    variable = open_face(dist / VARIABLE)
    checks = {}
    for weight in dict.fromkeys([*WEIGHTS, *(w for w, _ in MIDPOINTS)]):
        original.set_var_design_coords((weight,))
        variable.set_var_design_coords((weight, 0))
        checks[weight] = compare_glyphs(original, variable, range(glyph_count))
        print(f"ROND 0 렌더 wght {weight}", flush=True)
    return checks


def sample_font(path, px, axes=None):
    font = ImageFont.truetype(str(path), px)
    if axes:
        font.set_variation_by_axes(axes)
    return font


def grid(path, title, characters, font):
    cols, cell, margin = 24, 45, 18
    rows = (len(characters) + cols - 1) // cols
    image = Image.new("L", (cols * cell + margin * 2, 58 + rows * cell + margin), 255)
    draw = ImageDraw.Draw(image)
    draw.text((margin, 12), title, fill=35, font=sample_font(PRET_VF, 23))
    for i, character in enumerate(characters):
        row, col = divmod(i, cols)
        draw.text((margin + col * cell + cell / 2, 58 + row * cell + cell / 2),
                  character, fill=15, font=font, anchor="mm")
    image.save(path)


def sheet(path, title, rows):
    pad, line_height = 20, 54
    labels = sample_font(PRET_VF, 18)
    label_width = int(max(labels.getlength(label) for label, _, _ in rows)) + 24
    text_width = int(max(font.getlength(content) for _, content, font in rows)) + 35
    image = Image.new("L", (text_width + label_width + 2 * pad, 60 + line_height * len(rows) + pad), 255)
    draw = ImageDraw.Draw(image)
    draw.text((pad, 13), title, fill=20, font=sample_font(PRET_VF, 26))
    for i, (label, content, font) in enumerate(rows):
        y = 60 + line_height * i
        draw.line((pad, y, image.width - pad, y), fill=221)
        draw.text((pad, y + 44), label, fill=75, font=labels, anchor="ls")
        draw.text((pad + label_width, y + 44), content, fill=12, font=font, anchor="ls")
    image.save(path)


def specimens(dist, out, instances, fallback):
    variable = dist / VARIABLE
    ks = [chr(cp) for cp in range(0xAC00, 0xD7A4) if len(chr(cp).encode("euc-kr")) == 2]
    assert len(ks) == 2350
    heavy = sample_font(variable, 34, [930, 100])
    page_size = 480
    for i, start in enumerate(range(0, len(ks), page_size), 1):
        page = ks[start:start + page_size]
        grid(out / f"ks2350-{i}.png", f"KS X 1001 한글  ·  {start + 1}–{start + len(page)} / 2350", page, heavy)

    rows = []
    latin = "".join(chr(cp) for cp in range(0x21, 0x7F))
    for weight in (400, 930):
        for label, font in (("Pretendard", sample_font(PRET_VF, 30, [weight])),
                            ("Mongdol", sample_font(variable, 30, [weight, 100]))):
            rows.extend((f"{label} {weight}", latin[i:i + 32], font) for i in range(0, len(latin), 32))
    sheet(out / "latin.png", "기본 라틴 · 숫자 · 기호", rows)

    sheet(out / "axes.png", "굵기 × 둥글기", [
        (f"{style} {weight:g} · {rond}", MIXED, sample_font(variable, 32, [weight, rond]))
        for style, weight in instances for rond in RONDS
    ])
    chunks = [fallback[i:i + 20] for i in range(0, len(fallback), 20)] or ["원본 모양 윤곽이 남은 한글 없음"]
    sheet(out / "fallback.png", "안전망에서 원본 모양을 유지한 한글", [
        (f"930 · {rond}", chars, sample_font(variable, 32, [930, rond]))
        for chars in chunks for rond in (0, 100)
    ])
    sheet(out / "statics.png", "고정 굵기 아홉 벌", [
        (f"{style} {weight:g}", MIXED, sample_font(dist / f"Mongdol-{style}.ttf", 32))
        for style, weight in instances
    ])
