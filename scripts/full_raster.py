from ctypes import string_at

import freetype
import numpy as np
from fontTools.ttLib import TTFont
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


def sheet(path, title, rows, line_height=54):
    pad = 20
    labels = sample_font(PRET_VF, 18)
    label_width = int(max(labels.getlength(label) for label, _, _ in rows)) + 24
    text_width = int(max(font.getlength(content) for _, content, font in rows)) + 35
    image = Image.new("L", (text_width + label_width + 2 * pad, 60 + line_height * len(rows) + pad), 255)
    draw = ImageDraw.Draw(image)
    draw.text((pad, 13), title, fill=20, font=sample_font(PRET_VF, 26))
    for i, (label, content, font) in enumerate(rows):
        y = 60 + line_height * i
        draw.line((pad, y, image.width - pad, y), fill=221)
        draw.text((pad, y + line_height - 10), label, fill=75, font=labels, anchor="ls")
        draw.text((pad + label_width, y + line_height - 10), content, fill=12, font=font, anchor="ls")
    image.save(path)


def comparison_sheet(variable, path, title, chunks, weights, size):
    pairs = [(sample_font(PRET_VF, size, [w]), sample_font(variable, size, [w, 100])) for w in weights]
    pad, gutter = 22, 35
    column = int(max(font.getlength(row) for pair in pairs for font in pair for row in chunks)) + 12
    line_height = size + 10
    block_height = 58 + line_height * len(chunks)
    image = Image.new("L", (2 * (pad + column) + gutter, 63 + block_height * len(weights)), 255)
    draw = ImageDraw.Draw(image)
    draw.text((pad, 13), title, fill=20, font=sample_font(PRET_VF, 26))
    labels = sample_font(PRET_VF, 19)
    for i, (weight, pair) in enumerate(zip(weights, pairs, strict=True)):
        top = 63 + block_height * i
        for j, (label, font) in enumerate(zip(("Pretendard", "Mongdol"), pair, strict=True)):
            x = pad + j * (column + gutter)
            draw.text((x, top), f"{label} {weight}", fill=75, font=labels)
            draw.line((x, top + 32, x + column, top + 32), fill=221)
            for k, chunk in enumerate(chunks):
                draw.text((x, top + 34 + (k + 1) * line_height), chunk, fill=12, font=font, anchor="ls")
    image.save(path)


def specimens(dist, out, instances, fallback, ks):
    variable = dist / VARIABLE
    heavy = sample_font(variable, 34, [930, 100])
    page_size = 480
    for i, start in enumerate(range(0, len(ks), page_size), 1):
        page = ks[start:start + page_size]
        grid(out / f"ks2350-{i}.png", f"KS X 1001 한글  ·  {start + 1}–{start + len(page)} / 2350", page, heavy)

    latin = "".join(chr(cp) for cp in range(0x21, 0x7F))
    comparison_sheet(variable, out / "latin.png", "기본 라틴 · 숫자 · 기호",
                     [latin[i:i + 32] for i in range(0, len(latin), 32)], (400, 930), 30)

    sheet(out / "axes.png", "굵기 × 둥글기", [
        (f"{style} {weight:g} · {rond}", MIXED, sample_font(variable, 32, [weight, rond]))
        for style, weight in instances for rond in RONDS
    ])
    chunks = [fallback[i:i + 20] for i in range(0, len(fallback), 20)] or ["원본 모양 윤곽이 남은 한글 없음"]
    sheet(out / "fallback.png", "안전망에서 원본 모양을 유지한 한글", [
        (f"930 · {rond}", chars, sample_font(variable, 32, [930, rond]))
        for chars in chunks for rond in (0, 100)
    ])
    previous_fallback = "꾹꾼꿀꿈꿇꿉꿋꿍꿎끎끌끓꿏꿓뀽뀾끃쭎쭠쭡쯀쯅쯐"
    comparison_sheet(variable, out / "fixed23.png", "첫 빌드에서 원본 모양이던 한글 23자",
                     [previous_fallback[:12], previous_fallback[12:]], (930, 400, 45), 46)

    apex = "웃 굿 꿋 긋 듯 숫 스 수 소 쓰 사 시 서 것 맛 있 었 했 갔".split()
    sheet(out / "apex.png", "겹친 획의 꼭대기", [
        (label, " ".join(apex[start:start + 7]), sample_font(path, 122, axes))
        for label, path, axes in (("Pretendard 930", PRET_VF, [930]), *(
            (f"Mongdol {w}", variable, [w, 100]) for w in (930, 700, 400)))
        for start in range(0, len(apex), 7)
    ], line_height=150)

    sheet(out / "statics.png", "고정 굵기 아홉 벌", [
        (f"{style} {weight:g}", MIXED, sample_font(dist / f"Mongdol-{style}.ttf", 32))
        for style, weight in instances
    ])


def spread(items, count):
    return items if len(items) <= count else [items[i * len(items) // count] for i in range(count)]


def seam_sheet(path, title, reference, variable, cells):
    """Reference and new glyph side by side per weight. cells: (char, heading, {weight: [(x, y) marks]})."""
    px, tile_width, tile_height, header, columns, pad = 150, 170, 190, 34, 2, 20
    weights = (930, 400, 45)
    cell_width, cell_height = tile_width * 2 * len(weights) + pad, header + tile_height
    rows = max(1, (len(cells) + columns - 1) // columns)
    image = Image.new("RGB", (cell_width * columns + pad, 70 + cell_height * rows), "white")
    draw = ImageDraw.Draw(image)
    draw.text((pad, 15), title, fill="black", font=sample_font(PRET_VF, 28))
    if not cells:
        draw.text((pad, 90), "없음", fill="black", font=sample_font(PRET_VF, 48))
    labels, headings = sample_font(PRET_VF, 15), sample_font(PRET_VF, 22)
    fonts = {(w, label): sample_font(font_path, px, [w, 100])
             for w in weights for label, font_path in (("기준", reference), ("새", variable))}
    with TTFont(variable) as font:
        scale = px / font["head"].unitsPerEm
    for i, (ch, heading, marks) in enumerate(cells):
        row, column = divmod(i, columns)
        left, top = pad + column * cell_width, 70 + row * cell_height
        draw.line((left, top, left + cell_width - pad, top), fill=(170, 170, 170))
        draw.text((left, top + 6), f"{ch}  {heading}", fill="black", font=headings)
        for j, (w, label) in enumerate(fonts):
            x, y = left + j * tile_width, top + header
            glyph_font = fonts[w, label]
            origin, baseline = x + (tile_width - glyph_font.getlength(ch)) / 2, y + 152
            draw.text((x + 4, y), f"{label} {w}", fill=(100, 100, 100), font=labels)
            draw.text((origin, baseline), ch, fill="black", font=glyph_font, anchor="ls")
            for mark_x, mark_y in marks.get(w, ()) if label == "새" else ():
                center_x, center_y = origin + mark_x * scale, baseline - mark_y * scale
                draw.ellipse((center_x - 13, center_y - 13, center_x + 13, center_y + 13), outline=(220, 0, 0), width=3)
    image.save(path)


def seam_sheets(dist, out, reference, recovered, worse):
    """recovered: {char: replaced_stage} of Hangul rounded on union corners only."""
    restored = [ch for ch, stage in recovered.items() if stage != "overlap"]
    chosen = spread(restored, 60)
    chosen += spread([ch for ch, stage in recovered.items() if stage == "overlap"], 60 - len(chosen))
    seam_sheet(out / "seam-fix.png", f"합집합 모서리만 깎아 채택한 한글 {len(recovered)}자 가운데 {len(chosen)}자 (ROND 100)",
               reference, dist / VARIABLE, [(ch, f"replaced_stage: {recovered[ch]}", {}) for ch in chosen])
    seam_sheet(out / "seam-new.png", f"홈이 새로 생기거나 6단위 넘게 깊어진 한글 {len(worse)}자 (ROND 100, 빨간 원이 홈)",
               reference, dist / VARIABLE,
               [(ch, f"홈 {row['before']} → {row['after']}" + (f" · replaced_stage: {recovered[ch]}" if ch in recovered else ""),
                 {w: [point for _, point in notches] for w, notches in row["notches"].items()})
                for ch, row in worse.items()])
