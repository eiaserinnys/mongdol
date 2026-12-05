import numpy as np
from fontTools.ttLib import TTFont
from PIL import Image, ImageDraw

from common import PRET_VF
from full_raster import sample_font
from seam_notch import NOTCH_DEPTH


def has_double_sios(ch):
    syllable = ord(ch) - 0xAC00
    return syllable // 588 == 10 or syllable % 28 == 20


def zoom_characters(recovered, before, after):
    by_depth = lambda ch: (-before[ch].depth, ch)
    restored = sorted((ch for ch, stage in recovered.items() if stage != "overlap"), key=by_depth)
    smoothed = sorted((ch for ch, stage in recovered.items()
                       if stage == "overlap" and before[ch].depth > NOTCH_DEPTH
                       and after[ch].depth <= NOTCH_DEPTH), key=by_depth)
    groups = [restored[:6], smoothed[:6]]
    if not any(has_double_sios(ch) for group in groups for ch in group):
        for candidates, selected in zip((restored, smoothed), groups):
            match = next((ch for ch in candidates if has_double_sios(ch)), None)
            if match:
                selected[-1] = match
                break
    return groups[0] + groups[1]


def glyph_mask(font, ch, size, origin):
    mask = Image.new("L", size)
    ImageDraw.Draw(mask).text(origin, ch, font=font, fill=255, anchor="ls")
    return mask


def overlay(before, after):
    old, new = np.asarray(before, dtype=np.int16), np.asarray(after, dtype=np.int16)
    common = np.minimum(old, new)
    old_only, new_only = old - common, new - common
    gray = common * 2 // 3
    return Image.fromarray(np.stack((255 - gray - new_only,
                                     255 - gray - old_only - new_only,
                                     255 - gray - old_only), axis=2).astype(np.uint8))


def seam_zoom(path, reference, variable, recovered, before, after, chosen=None):
    if chosen is None:
        chosen = zoom_characters(recovered, before, after)
    em, full_width, full_height, zoom_size = 480, 530, 560, 960
    pad, top, row_height = 20, 72, 1050
    columns = [pad, pad + 540, pad + 1080, pad + 1620, pad + 2590]
    image = Image.new("RGB", (columns[-1] + zoom_size + pad, top + row_height * len(chosen) + pad), "white")
    draw = ImageDraw.Draw(image)
    title, heading, labels = (sample_font(PRET_VF, size) for size in (30, 25, 20))
    draw.text((pad, 15), "이음매 비교 · ROND 100 · 빨강: 기준만 / 파랑: 새 글꼴만 / 회색: 공통", font=title, fill="black")
    with TTFont(variable) as font:
        units = font["head"].unitsPerEm
    full_fonts = {(w, side): sample_font(file, em, [w, 100]) for w in (45, 400, 930)
                  for side, file in (("기준", reference), ("새", variable))}
    zoom_fonts = {(w, side): sample_font(file, units * 4, [w, 100]) for w in (45, 400, 930)
                  for side, file in (("기준", reference), ("새", variable))}
    for i, ch in enumerate(chosen):
        y = top + row_height * i
        old, new = before[ch], after[ch]
        weight = max(old.notches, key=lambda w: max((depth for depth, _ in old.notches[w]), default=0)) if old.depth else 930
        notch = max(old.notches[weight], default=None, key=lambda item: item[0])
        draw.line((pad, y, image.width - pad, y), fill=(170, 170, 170))
        draw.text((pad, y + 6), f"{ch}   {recovered.get(ch, '')}   홈 {old.depth:.1f} → {new.depth:.1f}   wght {weight}",
                  font=heading, fill="black")
        for x, label in zip(columns, ("기준 전체", "새 전체", "차이 겹침", "기준 홈 확대", "새 홈 확대")):
            draw.text((x, y + 39), label, font=labels, fill=(80, 80, 80))
        fonts = [full_fonts[weight, side] for side in ("기준", "새")]
        boxes = [font.getbbox(ch, anchor="ls") for font in fonts]
        left, right = min(box[0] for box in boxes), max(box[2] for box in boxes)
        upper, lower = min(box[1] for box in boxes), max(box[3] for box in boxes)
        origin = ((full_width - (right - left)) / 2 - left, (full_height - (lower - upper)) / 2 - upper)
        masks = [glyph_mask(font, ch, (full_width, full_height), origin) for font in fonts]
        for x, mask in zip(columns[:2], masks):
            image.paste(Image.merge("RGB", (Image.eval(mask, lambda p: 255 - p),) * 3), (x, y + 70))
        image.paste(overlay(*masks), (columns[2], y + 70))
        if notch:
            _, (x, point_y) = notch
        else:
            old_mask, new_mask = [np.asarray(mask, dtype=np.int16) for mask in masks]
            difference = np.abs(old_mask - new_mask)
            if difference.any():
                row, col = np.unravel_index(difference.argmax(), difference.shape)
            else:
                row, col = np.argwhere(new_mask > 0)[0]
            scale = units / em
            x, point_y = (col - origin[0]) * scale, (origin[1] - row) * scale
        zoom_origin = (zoom_size / 2 - x * 4, zoom_size / 2 + point_y * 4)
        for col, side in zip(columns[3:], ("기준", "새")):
            mask = glyph_mask(zoom_fonts[weight, side], ch, (zoom_size, zoom_size), zoom_origin)
            gray = Image.eval(mask, lambda p: 255 - p)
            image.paste(Image.merge("RGB", (gray, gray, gray)), (col, y + 70))
        if notch:
            cx, cy = columns[3] + zoom_size // 2, y + 70 + zoom_size // 2
            radius = max(40, round(notch[0] * 4))
            draw.ellipse((cx - radius, cy - radius, cx + radius, cy + radius), outline=(220, 0, 0), width=4)
    image.save(path)


def seam_stubborn(path, reference, variable, recovered, before, after):
    chosen = list("꾸꾼뙸싊쫆쫈곬뷄돐췘쎏쓴셸턴꽔혤츐")
    seam_zoom(path, reference, variable, recovered, before, after, chosen)
