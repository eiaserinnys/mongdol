import shutil
from collections import Counter
from pathlib import Path
from urllib.parse import urlparse

from PIL import Image

from measurements import Checks, ink_grid, line_pitch, load_builder, neighbor_pairs, new_page, roundness_change, word_shape

BANNER_SIZES = {'wide': ((2400, 800), (1200, 400)), 'mid': ((2000, 1000), (1000, 500)), 'narrow': ((1200, 900), (600, 450))}
BANNERS = {
    f'banner-{kind}-{theme}-{width}.webp': (width, height)
    for kind, sizes in BANNER_SIZES.items()
    for theme in ('light', 'dark')
    for width, height in sizes
}
BANNER_ALT = '몽돌 소개 글을 여러 굵기와 둥글기로 되풀이해 쓴 그림'
SWEEP = sorted({*range(360, 1921, 20), 700, 701, 1199, 1200})
VISIBLE_EM = (44, 100)
WIDE_EM = 64
ROUNDNESS_WIDTHS = (('narrow', 360), ('mid', 701), ('wide', 1200), ('wide', 1440))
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
    file_em = {}
    shown = {}

    def em_per_pixel(name):
        if name not in file_em:
            with Image.open(site / 'images' / name) as picture:
                file_em[name] = line_pitch(picture, builder.BANNER_ANGLE) / builder.BANNER_LINE_HEIGHT / picture.width
        return file_em[name]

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
                with Image.open(site / 'images' / values['name']) as picture:
                    opaque = {color[:3] for _, color in picture.getcolors(1 << 24) if color[3] == 255}
                assert opaque == {hex_rgb(values['ink'])}, f'{values["name"]} 글자 색 {sorted(opaque)[:4]} 토큰 {values["ink"]}'
                page.close()

    def sizes():
        page = new_page(browser, viewport={'width': SWEEP[0], 'height': 900})
        wrong = []
        for width in SWEEP:
            values = shown_image(page, url, width, 'light')
            shown[width] = (em_per_pixel(values['name']) * values['box']['width'], values['box']['width'])
            if not values['right']:
                wrong.append(f'{width} {values["name"]}')
        page.close()
        for kind in BANNER_SIZES:
            widths = [width for width in SWEEP if banner_kind(width) == kind]
            low, high = min(widths, key=lambda width: shown[width][0]), max(widths, key=lambda width: shown[width][0])
            checks.notes.append(f'{kind} 판 보이는 글자 크기: 가장 작은 {shown[low][0]:.1f}px({low}), 가장 큰 {shown[high][0]:.1f}px({high})')
        checks.notes.append(f'1440 넓은 판 보이는 글자 크기 {shown[1440][0]:.1f}px. 그림 파일에서 잰 줄 간격 ÷ 1.2 × 표시 배율, {len(SWEEP)}폭(360~1920 20px 간격과 700, 701, 1199, 1200)')
        outside = {width: round(em, 1) for width, (em, _) in shown.items() if not VISIBLE_EM[0] <= em <= VISIBLE_EM[1]}
        problems = [f'{VISIBLE_EM[0]}~{VISIBLE_EM[1]}px 밖 {outside}'] if outside else []
        if shown[1440][0] < WIDE_EM:
            problems.append(f'1440 넓은 판 글자 {shown[1440][0]:.1f}px')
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

    def roundness():
        values = []
        for kind, width in ROUNDNESS_WIDTHS:
            change = roundness_change(builder, font, kind, round(shown[width][1]))
            values.append(f'{kind} {width}px {change * 100:.1f}%')
        checks.notes.append(f'둥글기만 0과 100으로 바꿔 같은 배치를 화면 크기로 그렸을 때 달라지는 잉크 화소 비율: {", ".join(values)}')

    for name, operation in (
        ('열두 장', files), ('판과 테마', in_page), ('폭별 글자 크기', sizes),
        ('보이는 어절 상자', words_in_image), ('이웃 쌍 근접 그림', pair_shot), ('둥글기 차이', roundness),
    ):
        checks.run(name, operation)
    return checks
