import argparse
import math
import re
import shutil
from html.parser import HTMLParser
from pathlib import Path
from typing import NamedTuple

from fontTools import subset
from fontTools.ttLib import TTFont
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
STYLES = ('Thin', 'ExtraLight', 'Light', 'Regular', 'Medium', 'SemiBold', 'Bold', 'ExtraBold', 'Black')
INPUT_FILES = ('MongdolVariable.ttf', 'MongdolVariable.woff2', *(f'Mongdol-{style}.woff2' for style in STYLES))
BANNER_TEXT = ('몽돌은 굵기와 둥글기를 자유롭게 조절할 수 있는 폰트입니다.', '몽돌은 Pretendard를 기반으로 만들어졌습니다.')
BANNER_ANGLE = 7
BANNER_LINE_HEIGHT = 1.2
BANNER_WORD_GAP = .3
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


BANNER_FRAMES = {
    'wide': BannerFrame(2400, 800, 130, 8),
    'mid': BannerFrame(2000, 1000, 156, 6),
    'narrow': BannerFrame(1200, 900, 176, 1),
}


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
    frame = BANNER_FRAMES[kind]
    font = banner_font(font_path, frame)
    side = banner_side(frame)
    texts = ' '.join(BANNER_TEXT).split()
    placed = []
    line = 0
    while (y := frame.em * (1 + line * BANNER_LINE_HEIGHT)) <= side + frame.em:
        x, index = 0.0, 0
        while x <= side:
            text = texts[(frame.start + line * BANNER_LINE_SHIFT + index) % len(texts)]
            wght, rond = BANNER_STYLES[(frame.start + line * BANNER_STYLE_SHIFT + index) % len(BANNER_STYLES)]
            font.set_variation_by_axes([wght, rond])
            box = rotated_box(font.getbbox(text, anchor='ls'), x, y, side, frame)
            visible = 0 <= (box[0] + box[2]) / 2 < frame.width and 0 <= (box[1] + box[3]) / 2 < frame.height
            placed.append(BannerWord(text, wght, rond, line, index, x, y, box, visible))
            x += font.getlength(text) + frame.em * BANNER_WORD_GAP
            index += 1
        line += 1
    return placed


def banner_mask(font_path, kind, words):
    frame = BANNER_FRAMES[kind]
    font = banner_font(font_path, frame)
    side = banner_side(frame)
    canvas = Image.new('L', (side, side), 0)
    draw = ImageDraw.Draw(canvas)
    for word in words:
        font.set_variation_by_axes([word.wght, word.rond])
        draw.text((word.x, word.y), word.text, font=font, fill=255, anchor='ls')
    left, top = banner_crop(side, frame)
    return canvas.rotate(BANNER_ANGLE, resample=Image.Resampling.BICUBIC).crop((left, top, left + frame.width, top + frame.height))


def ink_colors(css):
    colors = re.findall(r'--ink:\s*(#[0-9a-fA-F]{6})', css)
    if len(colors) != 2:
        raise ValueError(f'style.css의 --ink는 밝은 테마와 어두운 테마 두 개여야 합니다: {colors}')
    return dict(zip(('light', 'dark'), colors))


def build_banners(font_path, css, images):
    images.mkdir(parents=True, exist_ok=True)
    colors = ink_colors(css)
    for kind, frame in BANNER_FRAMES.items():
        large = banner_mask(font_path, kind, banner_words(font_path, kind))
        small = large.resize((frame.width // 2, frame.height // 2), Image.Resampling.LANCZOS)
        for theme, color in colors.items():
            for mask in (large, small):
                image = Image.new('RGBA', mask.size, color)
                image.putalpha(mask)
                image.save(images / f'banner-{kind}-{theme}-{mask.width}.webp', lossless=True, method=6)


def build(dist, out):
    for name in INPUT_FILES:
        if not (dist / name).is_file():
            raise FileNotFoundError(f'필요한 글꼴 파일이 없습니다: {dist / name}')
    shutil.copytree(ROOT / 'site', out, dirs_exist_ok=True)
    fonts = out / 'fonts'
    fonts.mkdir(parents=True, exist_ok=True)
    for name in INPUT_FILES:
        if name.endswith('.woff2'):
            shutil.copy2(dist / name, fonts / name)
    build_banners(dist / 'MongdolVariable.ttf', (out / 'style.css').read_text(encoding='utf-8'), out / 'images')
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
