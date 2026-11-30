import argparse
import math
import random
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
BANNER_SEED = 1969
BANNER_LINE_HEIGHT = 1.2
BANNER_WORD_GAP = .3
BANNER_LINE_SHIFT = 5
BANNER_TABLE = (40, 24)
THIN, BOLD, MIDDLE_WEIGHT = (60, 200), (800, 930), (250, 750)
SHARP, ROUND, MIDDLE_ROUND = (0, 10), (90, 100), (20, 80)
BANNER_BAG = ((THIN, SHARP), (THIN, ROUND), (BOLD, SHARP), (BOLD, ROUND), (MIDDLE_WEIGHT, MIDDLE_ROUND), (MIDDLE_WEIGHT, MIDDLE_ROUND))


class BannerFrame(NamedTuple):
    width: int
    height: int
    em: int


class BannerWord(NamedTuple):
    text: str
    wght: int
    rond: int
    x: float
    y: float
    width: float


BANNER_FRAMES = {'wide': BannerFrame(2400, 800, 68), 'narrow': BannerFrame(1200, 900, 88)}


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


def banner_styles():
    rng = random.Random(BANNER_SEED)
    lines, words = BANNER_TABLE
    styles = []
    while len(styles) < lines * words:
        for weights, roundness in sorted(BANNER_BAG, key=lambda _: rng.random()):
            styles.append(tuple(round(low + rng.random() * (high - low)) for low, high in (weights, roundness)))
    return [styles[line * words:(line + 1) * words] for line in range(lines)]


def banner_layout(font, frame):
    words = ' '.join(BANNER_TEXT).split()
    side = math.ceil(math.hypot(frame.width, frame.height)) + 2 * frame.em
    placed = []
    for line, row in enumerate(banner_styles()):
        y = frame.em * (1 + line * BANNER_LINE_HEIGHT)
        if y > side + frame.em:
            return side, placed
        x = 0.0
        for index, (wght, rond) in enumerate(row):
            if x > side:
                break
            text = words[(line * BANNER_LINE_SHIFT + index) % len(words)]
            font.set_variation_by_axes([wght, rond])
            width = font.getlength(text)
            placed.append(BannerWord(text, wght, rond, x, y, width))
            x += width + frame.em * BANNER_WORD_GAP
        else:
            raise ValueError(f'배너 무늬 표의 어절 {len(row)}개로 폭 {side}px를 채우지 못했습니다')
    raise ValueError(f'배너 무늬 표의 줄 {BANNER_TABLE[0]}개로 높이 {side}px를 채우지 못했습니다')


def banner_font(font_path, frame):
    return ImageFont.truetype(str(font_path), frame.em, layout_engine=ImageFont.Layout.BASIC)


def banner_crop(side, frame):
    return (side - frame.width) // 2, (side - frame.height) // 2


def banner_mask(font_path, kind):
    frame = BANNER_FRAMES[kind]
    font = banner_font(font_path, frame)
    side, placed = banner_layout(font, frame)
    canvas = Image.new('L', (side, side), 0)
    draw = ImageDraw.Draw(canvas)
    for word in placed:
        font.set_variation_by_axes([word.wght, word.rond])
        draw.text((word.x, word.y), word.text, font=font, fill=255, anchor='ls')
    left, top = banner_crop(side, frame)
    rotated = canvas.rotate(BANNER_ANGLE, resample=Image.Resampling.BICUBIC)
    return rotated.crop((left, top, left + frame.width, top + frame.height))


def banner_words(font_path, kind):
    frame = BANNER_FRAMES[kind]
    side, placed = banner_layout(banner_font(font_path, frame), frame)
    left, top = banner_crop(side, frame)
    center = side / 2
    cos, sin = math.cos(math.radians(BANNER_ANGLE)), math.sin(math.radians(BANNER_ANGLE))
    visible = []
    for word in placed:
        dx = word.x + word.width / 2 - center
        dy = word.y - frame.em * .35 - center
        x = center + dx * cos + dy * sin - left
        y = center - dx * sin + dy * cos - top
        if 0 <= x < frame.width and 0 <= y < frame.height:
            visible.append(word)
    return visible


def ink_colors(css):
    colors = re.findall(r'--ink:\s*(#[0-9a-fA-F]{6})', css)
    if len(colors) != 2:
        raise ValueError(f'style.css의 --ink는 밝은 테마와 어두운 테마 두 개여야 합니다: {colors}')
    return dict(zip(('light', 'dark'), colors))


def build_banners(font_path, css, images):
    images.mkdir(parents=True, exist_ok=True)
    colors = ink_colors(css)
    for kind, frame in BANNER_FRAMES.items():
        large = banner_mask(font_path, kind)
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
