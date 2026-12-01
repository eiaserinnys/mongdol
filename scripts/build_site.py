import argparse
import math
import re
import shutil
from html.parser import HTMLParser
from pathlib import Path
from typing import NamedTuple

from fontTools import subset
from fontTools.ttLib import TTFont
from PIL import Image, ImageChops, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
STYLES = ('Thin', 'ExtraLight', 'Light', 'Regular', 'Medium', 'SemiBold', 'Bold', 'ExtraBold', 'Black')
INPUT_FILES = ('MongdolVariable.ttf', 'MongdolVariable.woff2', *(f'Mongdol-{style}.woff2' for style in STYLES))
BANNER_TEXT = ('몽돌은 굵기와 둥글기를 자유롭게 조절할 수 있는 폰트입니다.', '몽돌은 Pretendard를 기반으로 만들어졌습니다.')
BANNER_ANGLE = 7
BANNER_FOREGROUND = (('몽', 930, 100), ('돌', 930, 0))
BANNER_OPACITY = .32
BANNER_LINE_HEIGHT = 1.05
BANNER_WORD_GAP = .15
BANNER_LINE_SHIFT = 5
BANNER_STYLE_SHIFT = 4
BANNER_STYLES = (
    (900, 0), (900, 100), (90, 30),
    (740, 100), (740, 0), (160, 100),
    (820, 0), (820, 100), (60, 0),
    (680, 100), (680, 0), (130, 70),
)


class BannerFrame(NamedTuple):
    width: int
    height: int
    em: int
    start: int
    across: float = 1 / 3
    line_shift: int = BANNER_LINE_SHIFT


class BannerWord(NamedTuple):
    text: str
    wght: int
    rond: int
    line: int
    index: int
    x: float
    y: float
    box: tuple
    visible: bool


class BannerForeground(NamedTuple):
    em: int
    halo: int
    box: tuple
    positions: tuple


BANNER_FRAMES = {
    'wide': BannerFrame(2400, 800, 130, 0),
    'mid': BannerFrame(2000, 1000, 156, 0),
    'narrow': BannerFrame(1200, 900, 176, 9, line_shift=6),
}
OG_FRAME = BannerFrame(1200, 630, 94, 0, across=1 / 2)
FRAMES = {**BANNER_FRAMES, 'og': OG_FRAME}


class PageText(HTMLParser):
    def __init__(self):
        super().__init__()
        self.characters = set(chr(n) for n in range(32, 127))
        self.ignored = 0

    def handle_starttag(self, tag, attrs):
        if tag in ('script', 'style'):
            self.ignored += 1
        for name, value in attrs:
            if name in ('placeholder', 'aria-label', 'alt') and value:
                self.characters.update(value)

    def handle_endtag(self, tag):
        if tag in ('script', 'style'):
            self.ignored -= 1

    def handle_data(self, data):
        if not self.ignored:
            self.characters.update(data)


def banner_side(frame):
    return math.ceil(math.hypot(frame.width, frame.height)) + 2 * frame.em


def banner_crop(side, frame):
    return (side - frame.width) // 2, (side - frame.height) // 2


def banner_font(font_path, frame):
    return ImageFont.truetype(str(font_path), frame.em, layout_engine=ImageFont.Layout.BASIC)


def rotated_box(ink, x, y, side, frame):
    left, top = banner_crop(side, frame)
    center = side / 2
    cos, sin = math.cos(math.radians(BANNER_ANGLE)), math.sin(math.radians(BANNER_ANGLE))
    corners = [(x + dx - center, y + dy - center) for dx in (ink[0], ink[2]) for dy in (ink[1], ink[3])]
    xs = [center + dx * cos + dy * sin - left for dx, dy in corners]
    ys = [center - dx * sin + dy * cos - top for dx, dy in corners]
    return min(xs), min(ys), max(xs), max(ys)


def banner_words(font_path, kind):
    frame = FRAMES[kind]
    foreground = banner_foreground(font_path, kind)
    left, top, right, bottom = foreground.box
    blocked = (left - foreground.halo, top - foreground.halo, right + foreground.halo, bottom + foreground.halo)
    font = banner_font(font_path, frame)
    side = banner_side(frame)
    texts = ' '.join(BANNER_TEXT).split()
    placed = []
    line = 0
    while (y := frame.em * (1 + line * BANNER_LINE_HEIGHT)) <= side + frame.em:
        x, index = 0.0, 0
        while x <= side:
            text = texts[(frame.start + line * frame.line_shift + index) % len(texts)]
            wght, rond = BANNER_STYLES[(frame.start + line * BANNER_STYLE_SHIFT + index) % len(BANNER_STYLES)]
            font.set_variation_by_axes([wght, rond])
            box = rotated_box(font.getbbox(text, anchor='ls'), x, y, side, frame)
            visible = 0 <= (box[0] + box[2]) / 2 < frame.width and 0 <= (box[1] + box[3]) / 2 < frame.height
            placed.append(BannerWord(text, wght, rond, line, index, x, y, box, visible))
            x += font.getlength(text) + frame.em * BANNER_WORD_GAP
            index += 1
        line += 1
    _, _, halo = foreground_masks(font_path, kind)
    for i, word in enumerate(placed):
        box = word.box
        overlaps = not (box[2] < blocked[0] or box[0] > blocked[2] or box[3] < blocked[1] or box[1] > blocked[3])
        if word.visible and overlaps and ImageChops.multiply(banner_mask(font_path, kind, [word]), halo).getbbox():
            placed[i] = word._replace(visible=False)
    return placed


def banner_mask(font_path, kind, words):
    frame = FRAMES[kind]
    font = banner_font(font_path, frame)
    side = banner_side(frame)
    canvas = Image.new('L', (side, side), 0)
    draw = ImageDraw.Draw(canvas)
    for word in words:
        font.set_variation_by_axes([word.wght, word.rond])
        draw.text((word.x, word.y), word.text, font=font, fill=255, anchor='ls')
    left, top = banner_crop(side, frame)
    return canvas.rotate(BANNER_ANGLE, resample=Image.Resampling.BICUBIC).crop((left, top, left + frame.width, top + frame.height))


def theme_colors(css, token):
    colors = re.findall(rf'--{token}:\s*(#[0-9a-fA-F]{{6}})', css)
    if len(colors) != 2:
        raise ValueError(f'style.css의 --{token}는 밝은 테마와 어두운 테마 두 개여야 합니다: {colors}')
    return dict(zip(('light', 'dark'), colors))


def banner_colors(css):
    inks, accents = theme_colors(css, 'ink'), theme_colors(css, 'accent')
    return {theme: (inks[theme], accents[theme]) for theme in inks}


def banner_foreground(font_path, kind):
    frame = FRAMES[kind]

    def dimensions(em):
        font = ImageFont.truetype(str(font_path), em, layout_engine=ImageFont.Layout.BASIC)
        boxes, origins = [], []
        x = 0
        for text, weight, rond in BANNER_FOREGROUND:
            font.set_variation_by_axes([weight, rond])
            bounds = font.getbbox(text, anchor='ls')
            ink = font.getmask(text).getbbox()
            box = (bounds[0] + ink[0], bounds[1] + ink[1], bounds[0] + ink[2], bounds[1] + ink[3])
            origins.append(x)
            boxes.append((x + box[0], box[1], x + box[2], box[3]))
            x += font.getlength(text)
        return (min(b[0] for b in boxes), min(b[1] for b in boxes),
                max(b[2] for b in boxes), max(b[3] for b in boxes)), origins

    low, high = 1, frame.height * 2
    while low < high:
        em = (low + high + 1) // 2
        box, _ = dimensions(em)
        width, height = box[2] - box[0], box[3] - box[1]
        if width <= frame.width * (2 / 3 - .1) and height <= frame.height * .62:
            low = em
        else:
            high = em - 1
    box, origins = dimensions(low)
    x = round(frame.width * frame.across - (box[0] + box[2]) / 2)
    y = round(frame.height / 2 - (box[1] + box[3]) / 2)
    box = (round(x + box[0]), round(y + box[1]), round(x + box[2]), round(y + box[3]))
    return BannerForeground(low, round(low * .04), box, tuple((round(x + origin), y) for origin in origins))


def foreground_masks(font_path, kind):
    frame = FRAMES[kind]
    layout = banner_foreground(font_path, kind)
    font = ImageFont.truetype(str(font_path), layout.em, layout_engine=ImageFont.Layout.BASIC)
    masks = []
    for (text, weight, rond), position in zip(BANNER_FOREGROUND, layout.positions):
        font.set_variation_by_axes([weight, rond])
        mask = Image.new('L', (frame.width, frame.height))
        ImageDraw.Draw(mask).text(position, text, font=font, fill=255, anchor='ls')
        masks.append(mask)
    filled = ImageChops.lighter(*masks).point(lambda value: 255 if value >= 128 else 0)
    ImageDraw.floodfill(filled, (0, 0), 255)
    halo = ImageChops.invert(filled)
    for (text, weight, rond), position in zip(BANNER_FOREGROUND, layout.positions):
        font.set_variation_by_axes([weight, rond])
        ImageDraw.Draw(halo).text(position, text, font=font, fill=255, anchor='ls', stroke_width=layout.halo, stroke_fill=255)
    return layout, masks, halo


def banner_layers(font_path, kind):
    background = banner_mask(font_path, kind, banner_words(font_path, kind))
    _, masks, halo = foreground_masks(font_path, kind)
    return ImageChops.subtract(background, halo).point(lambda value: round(value * BANNER_OPACITY)), masks


def paint(image, masks, colors):
    for mask, color in zip(masks, colors):
        layer = Image.new('RGBA', mask.size, color)
        layer.putalpha(mask)
        image.alpha_composite(layer)
    return image


def build_banners(font_path, css, images):
    images.mkdir(parents=True, exist_ok=True)
    colors = banner_colors(css)
    for kind, frame in BANNER_FRAMES.items():
        background, masks = banner_layers(font_path, kind)
        for theme, (ink, accent) in colors.items():
            image = Image.new('RGBA', background.size, accent)
            image.putalpha(background)
            paint(image, masks, (accent, ink))
            size = (frame.width // 2, frame.height // 2)
            reduced = Image.new('RGBA', size, accent)
            reduced.putalpha(background.resize(size, Image.Resampling.LANCZOS))
            paint(reduced, [mask.resize(size, Image.Resampling.LANCZOS) for mask in masks], (accent, ink))
            for rendered in (image, reduced):
                rendered.save(images / f'banner-{kind}-{theme}-{rendered.width}.webp', lossless=True, method=6)


def build_og(font_path, css, path):
    background, masks = banner_layers(font_path, 'og')
    ink, accent = banner_colors(css)['light']
    image = Image.new('RGBA', background.size, theme_colors(css, 'bg')['light'])
    paint(image, (background, *masks), (accent, accent, ink)).convert('RGB').save(path, optimize=True)


def build(dist, out):
    for name in INPUT_FILES:
        if not (dist / name).is_file():
            raise FileNotFoundError(f'필요한 글꼴 파일이 없습니다: {dist / name}')
    shutil.copytree(ROOT / 'site', out, dirs_exist_ok=True)
    index = out / 'index.html'
    html = index.read_text(encoding='utf-8')
    archive = dist / 'Mongdol-All.zip'
    size = f', 약 {round(archive.stat().st_size / 1024 / 1024)} MB' if archive.is_file() else ''
    figure = re.sub(r'^<\?xml.*?\?>', '', (ROOT / 'site/making.svg').read_text(encoding='utf-8')).strip()
    index.write_text(html.replace('<!-- ALL_ZIP_SIZE -->', size).replace('<!-- MAKING_FIGURE -->', figure), encoding='utf-8')
    fonts = out / 'fonts'
    fonts.mkdir(parents=True, exist_ok=True)
    for name in INPUT_FILES:
        if name.endswith('.woff2'):
            shutil.copy2(dist / name, fonts / name)
    css = (out / 'style.css').read_text(encoding='utf-8')
    build_banners(dist / 'MongdolVariable.ttf', css, out / 'images')
    build_og(dist / 'MongdolVariable.ttf', css, out / 'og.png')
    page = PageText()
    page.feed((out / 'index.html').read_text(encoding='utf-8'))
    page.characters.update('복사됨 복사 실패 코드를 선택해 복사하세요.')
    options = subset.Options()
    options.flavor = 'woff2'
    options.layout_features = ['*']
    with TTFont(dist / 'MongdolVariable.ttf') as font:
        subsetter = subset.Subsetter(options=options)
        subsetter.populate(unicodes={ord(char) for char in page.characters})
        subsetter.subset(font)
        font.flavor = 'woff2'
        font.save(fonts / 'Mongdol-subset.woff2')
    shutil.copy2(ROOT / 'docs/specimen.png', out / 'specimen.png')
    print(f'페이지 생성: {out}')


def main():
    parser = argparse.ArgumentParser(description='Build the Mongdol static site')
    parser.add_argument('--dist', required=True, type=Path)
    parser.add_argument('--out', required=True, type=Path)
    args = parser.parse_args()
    build(args.dist, args.out)


if __name__ == '__main__':
    main()
