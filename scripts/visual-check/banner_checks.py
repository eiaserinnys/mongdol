import shutil
from collections import Counter
from pathlib import Path
from urllib.parse import urlparse

import numpy as np
from PIL import Image, ImageChops, ImageDraw, ImageFilter

from measurements import Checks, ink_grid, load_builder, neighbor_pairs, new_page, word_shape

BANNER_SIZES = {'wide': ((2400, 800), (1200, 400)), 'mid': ((2000, 1000), (1000, 500)), 'narrow': ((1200, 900), (600, 450))}
BANNERS = {
    f'banner-{kind}-{theme}-{width}.webp': (width, height)
    for kind, sizes in BANNER_SIZES.items()
    for theme in ('light', 'dark')
    for width, height in sizes
}
BANNER_ALT = '몽돌이라고 크게 쓴 글자 뒤로 소개 글을 여러 굵기와 둥글기로 되풀이해 쓴 그림'
SWEEP = sorted({*range(360, 1921, 20), 700, 701, 1199, 1200})
VISIBLE_EM = (44, 100)
WIDE_EM = 64
PAIR_SHOT = 'banner-pair-wide-light.png'
IMAGE_JS = '''el => {
  const wrap = el.closest('.wrap'), style = getComputedStyle(wrap);
  return {src: el.currentSrc, loaded: el.complete && el.naturalWidth > 0, box: el.getBoundingClientRect().toJSON(),
          inner: wrap.clientWidth - parseFloat(style.paddingLeft) - parseFloat(style.paddingRight),
          ink: getComputedStyle(document.documentElement).getPropertyValue('--ink').trim()};
}'''


def banner_kind(width):
    return 'narrow' if width <= 700 else 'mid' if width < 1200 else 'wide'


def hex_rgb(value):
    return tuple(int(value[index:index + 2], 16) for index in (1, 3, 5))


def shown_image(page, url, width, theme):
    page.set_viewport_size({'width': width, 'height': 900})
    page.goto(url, wait_until='load')
    values = page.locator('picture.banner img').evaluate(IMAGE_JS)
    values['name'] = Path(urlparse(values['src']).path).name
    values['right'] = values['name'].startswith(f'banner-{banner_kind(width)}-{theme}-')
    assert values['loaded'], f'{width}px {theme}: 그림을 못 읽음'
    return values


def run(browser, url, site, out):
    checks = Checks('배너')
    builder = load_builder()
    font = site / 'fonts/MongdolVariable.woff2'
    def em_per_pixel(name):
        frame = builder.BANNER_FRAMES[name.split('-')[1]]
        return frame.em / frame.width

    def files():
        folder = out / 'banner'
        shutil.rmtree(folder, ignore_errors=True)
        folder.mkdir(parents=True)
        for name, size in BANNERS.items():
            path = site / 'images' / name
            assert path.stat().st_size <= 500 * 1024, f'{name} {path.stat().st_size} bytes'
            with Image.open(path) as image:
                assert (image.format, image.mode, image.size) == ('WEBP', 'RGBA', size), f'{name} {image.format} {image.mode} {image.size}'
                cells = ink_grid(image, 4)
            assert min(cells) >= .03, f'{name} 가장 빈 칸 잉크 {min(cells):.3f}'
            shutil.copy2(path, folder / name)

    def in_page():
        for width in (1440, 768, 360):
            for theme in ('light', 'dark'):
                page = new_page(browser, viewport={'width': width, 'height': 900}, color_scheme=theme)
                values = shown_image(page, url, width, theme)
                assert values['right'], f'{width}px {theme}: {values["name"]}'
                assert page.locator('picture.banner img').get_attribute('alt') == BANNER_ALT
                assert abs(values['box']['width'] - values['inner']) <= 1, f'{width}px 그림 {values["box"]["width"]:.1f} 안쪽 {values["inner"]:.1f}'
                page.close()

    def closed_holes():
        for kind, ((width, height), _) in BANNER_SIZES.items():
            _, masks, _ = builder.foreground_masks(font, kind)
            ink = ImageChops.lighter(*masks)
            filled = ink.point(lambda value: 255 if value >= 128 else 0)
            ImageDraw.floodfill(filled, (0, 0), 255)
            holes = ImageChops.invert(filled)
            assert holes.getbbox(), f'{kind}: 닫힌 구멍 없음'
            for scale in (1, 2):
                size = (width // scale, height // scale)
                inside = holes if scale == 1 else holes.resize(size, Image.Resampling.NEAREST)
                glyph = ink if scale == 1 else ink.resize(size, Image.Resampling.LANCZOS)
                clear = (np.asarray(inside) > 0) & (np.asarray(glyph.filter(ImageFilter.MaxFilter(3))) == 0)
                for theme in ('light', 'dark'):
                    path = site / 'images' / f'banner-{kind}-{theme}-{width // scale}.webp'
                    with Image.open(path) as image:
                        count = np.count_nonzero(np.asarray(image.getchannel('A'))[clear])
                    assert count == 0, (path.name, int(count))

    def foreground():
        css = (site / 'style.css').read_text(encoding='utf-8')
        colors = builder.banner_colors(css)
        for kind, ((width, height), _) in BANNER_SIZES.items():
            layout, masks, halo = builder.foreground_masks(font, kind)
            for theme, (ink, accent) in colors.items():
                for scale in (1, 2):
                    image = np.asarray(Image.open(site / 'images' / f'banner-{kind}-{theme}-{width // scale}.webp').convert('RGBA'))
                    halo_scaled = halo if scale == 1 else halo.resize((width // scale, height // scale), Image.Resampling.LANCZOS).filter(ImageFilter.MaxFilter(5))
                    background = (np.asarray(halo_scaled) == 0) & (image[:, :, 3] >= 1) & (image[:, :, 3] < 245)
                    distance = np.abs(image[:, :, :3].astype(int) - hex_rgb(accent))
                    assert np.any(background) and np.mean(np.all(distance[background] <= (0 if scale == 1 else 16), axis=1)) >= .99, (kind, theme, scale, '배경 색')
                    boxes = []
                    for mask, color in zip(masks, (accent, ink)):
                        distance = np.abs(image[:, :, :3].astype(int) - hex_rgb(color))
                        selected = np.all(distance <= (0 if scale == 1 else 16), axis=2) & (image[:, :, 3] >= 245)
                        y, x = np.nonzero(selected)
                        assert len(x), (kind, theme, color)
                        boxes.append((x.min(), y.min(), x.max() + 1, y.max() + 1))
                        core = mask if scale == 1 else mask.resize((width // scale, height // scale), Image.Resampling.LANCZOS).filter(ImageFilter.MinFilter(5))
                        expected = np.asarray(core) >= 250
                        assert np.any(expected), (kind, theme, scale, color, '글자 안쪽 화소 없음')
                        assert np.mean(selected[expected]) >= .99, (kind, theme, scale, color, '글자 모양과 색')
                    box = (min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes))
                    target = tuple(v / scale for v in layout.box)
                    assert max(abs(a - b) for a, b in zip(box, target)) <= 3, (kind, theme, scale, box, target)
                    assert abs((box[0] + box[2]) / 2 - width / scale / 3) <= width / scale * .02
                    assert abs((box[1] + box[3]) / 2 - height / scale / 2) <= height / scale * .03
                    halo_image = halo if scale == 1 else halo.resize((width // scale, height // scale), Image.Resampling.LANCZOS)
                    scaled_masks = [m if scale == 1 else m.resize((width // scale, height // scale), Image.Resampling.LANCZOS) for m in masks]
                    if scale == 2:
                        halo_image = halo_image.filter(ImageFilter.MinFilter(5))
                        scaled_masks = [mask.filter(ImageFilter.MaxFilter(5)) for mask in scaled_masks]
                    ring = (np.asarray(halo_image) == 255) & (np.asarray(scaled_masks[0]) == 0) & (np.asarray(scaled_masks[1]) == 0)
                    assert np.any(ring), (kind, theme, scale, '띠를 측정할 화소 없음')
                    assert np.max(image[:, :, 3][ring]) <= 2, (kind, theme, scale, '띠에 잉크')
        for theme in ('light', 'dark'):
            page = new_page(browser, color_scheme=theme)
            for width in (360, 390, 430, 700, 701, 1199, 1200, 1440):
                values = shown_image(page, url, width, theme)
                assert values['right'], (width, theme, values['name'])
                kind = banner_kind(width)
                layout = builder.banner_foreground(font, kind)
                height = (layout.box[3] - layout.box[1]) * values['box']['width'] / builder.BANNER_FRAMES[kind].width
                assert kind != 'narrow' or height >= 72, (width, theme, height)
                checks.notes.append(f'{width}px {theme}: {values["name"]}, 몽돌 높이 {height:.1f}px')
            page.close()

    def sizes():
        page = new_page(browser, viewport={'width': SWEEP[0], 'height': 900})
        shown, wrong = {}, []
        for width in SWEEP:
            values = shown_image(page, url, width, 'light')
            shown[width] = em_per_pixel(values['name']) * values['box']['width']
            if not values['right']:
                wrong.append(f'{width} {values["name"]}')
        page.close()
        for kind in BANNER_SIZES:
            widths = [width for width in SWEEP if banner_kind(width) == kind]
            low, high = min(widths, key=shown.get), max(widths, key=shown.get)
            checks.notes.append(f'{kind} 판 보이는 글자 크기: 가장 작은 {shown[low]:.1f}px({low}), 가장 큰 {shown[high]:.1f}px({high})')
        checks.notes.append(f'1440 넓은 판 보이는 글자 크기 {shown[1440]:.1f}px. 판의 em × 표시 배율, {len(SWEEP)}폭(360~1920 20px 간격과 700, 701, 1199, 1200)')
        outside = {width: round(em, 1) for width, em in shown.items() if not VISIBLE_EM[0] <= em <= VISIBLE_EM[1]}
        problems = [f'{VISIBLE_EM[0]}~{VISIBLE_EM[1]}px 밖 {outside}'] if outside else []
        if shown[1440] < WIDE_EM:
            problems.append(f'1440 넓은 판 글자 {shown[1440]:.1f}px')
        if wrong:
            problems.append(f'판이 맞지 않음 {wrong}')
        assert not problems, problems

    def words_in_image():
        for kind, ((width, height), _) in BANNER_SIZES.items():
            words = builder.banner_words(font, kind)
            visible = [word for word in words if word.visible]
            whole = 0
            for word in visible:
                left, top, right, bottom = word.box
                ink = builder.banner_mask(font, kind, [word]).getbbox()
                assert ink and ink[0] >= left - 2 and ink[1] >= top - 2 and ink[2] <= right + 2 and ink[3] <= bottom + 2, f'{kind} {word.text}: 잉크 {ink} 상자 {word.box}'
                if 0 <= left and 0 <= top and right <= width and bottom <= height:
                    whole += 1
                    drift = max(abs(ink[0] + ink[2] - left - right), abs(ink[1] + ink[3] - top - bottom)) / 2
                    assert drift <= builder.BANNER_FRAMES[kind].em * .1, f'{kind} {word.text}: 잉크 가운데와 상자 가운데 차이 {drift:.1f}px'
            counts = Counter(map(word_shape, visible))
            checks.notes.append(f'{kind} 판: 2배 em {builder.BANNER_FRAMES[kind].em}, 보이는 어절(잉크 상자 가운데가 틀 안) {len(visible)}개, 그중 다 들어온 {whole}개. '
                                f'굵고 각진 {counts["굵고 각진"]}, 굵고 둥근 {counts["굵고 둥근"]}, 가는 {counts["가는"]}, 사이 {counts["사이"]}, 같은 줄 이웃 쌍 {len(neighbor_pairs(words))}')

    def pair_shot():
        frame = builder.BANNER_FRAMES['wide']
        pairs = neighbor_pairs(builder.banner_words(font, 'wide'))
        assert pairs, '넓은 판에 이웃 쌍이 없음'
        first, second = min(pairs, key=lambda pair: abs(pair[0].box[0] + pair[1].box[2] - frame.width) + abs(pair[0].box[1] + pair[1].box[3] - frame.height))
        page = new_page(browser, viewport={'width': 1440, 'height': 900}, color_scheme='light')
        page.goto(url, wait_until='load')
        background = page.evaluate("getComputedStyle(document.documentElement).getPropertyValue('--bg').trim()")
        page.close()
        pad = frame.em * .4
        box = (round(max(first.box[0] - pad, 0)), round(max(min(first.box[1], second.box[1]) - pad, 0)),
               round(min(second.box[2] + pad, frame.width)), round(min(max(first.box[3], second.box[3]) + pad, frame.height)))
        with Image.open(site / 'images' / f'banner-wide-light-{frame.width}.webp') as picture:
            crop = picture.crop(box)
        shot = Image.new('RGBA', crop.size, background)
        shot.alpha_composite(crop)
        shot.convert('RGB').save(out / PAIR_SHOT)
        checks.notes.append(f'{PAIR_SHOT}: 넓은 판 2배 그림({frame.width}×{frame.height})을 줄이지 않고 자른 이웃 쌍 '
                            f'「{first.text}」(wght {first.wght}, ROND {first.rond})와 「{second.text}」(wght {second.wght}, ROND {second.rond})')

    for name, operation in (
        ('열두 장', files), ('판과 테마', in_page), ('닫힌 구멍', closed_holes), ('몽돌 글자와 띠', foreground), ('폭별 글자 크기', sizes),
        ('보이는 어절 상자', words_in_image), ('이웃 쌍 근접 그림', pair_shot),
    ):
        checks.run(name, operation)
    return checks
