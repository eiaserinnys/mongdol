import importlib.util
import os
import re
import subprocess
import sys
from collections import Counter
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlparse

import pytest
import yaml
from fontTools.ttLib import TTFont
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
DIST = Path(os.environ.get('MONGDOL_DIST', ROOT / 'dist'))
sys.path.insert(0, str(ROOT / 'scripts'))
from build_full import distribution_files
STYLES = ('Thin', 'ExtraLight', 'Light', 'Regular', 'Medium', 'SemiBold', 'Bold', 'ExtraBold', 'Black')
FONT_NAMES = {'MongdolVariable', *(f'Mongdol-{style}' for style in STYLES)}
DOWNLOADS = {path.name for path in distribution_files(Path(), [(style, 0) for style in STYLES])} | {'Mongdol.zip'}
INTRO = ('몽돌은 굵기와 둥글기를 자유롭게 조절할 수 있는 폰트입니다.', '몽돌은 Pretendard를 기반으로 만들어졌습니다.')
BANNERS = {
    f'banner-{kind}-{theme}-{width}.webp': (width, height)
    for kind, sizes in (('wide', ((2400, 800), (1200, 400))), ('narrow', ((1200, 900), (600, 450))))
    for theme in ('light', 'dark')
    for width, height in sizes
}
MATRIX = [(weight, roundness) for weight in range(100, 1000, 100) for roundness in (0, 13, 25, 38, 50, 63, 75, 88, 100)]
CORNERS = {
    '얇고 각진': lambda word: word.wght <= 200 and word.rond <= 10,
    '얇고 둥근': lambda word: word.wght <= 200 and word.rond >= 90,
    '굵고 각진': lambda word: word.wght >= 800 and word.rond <= 10,
    '굵고 둥근': lambda word: word.wght >= 800 and word.rond >= 90,
}


class Page(HTMLParser):
    def __init__(self):
        super().__init__()
        self.text = []
        self.links = []
        self.picture = []
        self.cells = []
        self.ignored = 0
        self.in_picture = False

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag in ('script', 'style'):
            self.ignored += 1
        for name in ('placeholder', 'aria-label', 'alt'):
            if name in attrs:
                self.text.append(attrs[name])
        if tag == 'a' and 'href' in attrs:
            self.links.append(attrs['href'])
        if tag == 'picture':
            self.in_picture = True
        if self.in_picture and tag in ('source', 'img'):
            for candidate in (attrs.get('srcset') or '').split(','):
                if candidate.strip():
                    self.picture.append(candidate.split()[0])
            if attrs.get('src'):
                self.picture.append(attrs['src'])
        if 'matrix-cell' in (attrs.get('class') or '').split():
            style = attrs.get('style') or ''
            weight = re.search(r'font-weight:\s*(\d+)', style)
            roundness = re.search(r"'ROND'\s+(\d+)", style)
            self.cells.append((weight and int(weight[1]), roundness and int(roundness[1])))

    def handle_endtag(self, tag):
        if tag in ('script', 'style'):
            self.ignored -= 1
        if tag == 'picture':
            self.in_picture = False

    def handle_data(self, data):
        if not self.ignored:
            self.text.append(data)


def load_builder():
    spec = importlib.util.spec_from_file_location('build_site', ROOT / 'scripts/build_site.py')
    builder = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(builder)
    return builder


@pytest.fixture(scope='module')
def built(tmp_path_factory):
    out = tmp_path_factory.mktemp('site')
    subprocess.run([sys.executable, str(ROOT / 'scripts/build_site.py'), '--dist', str(DIST), '--out', str(out)], check=True)
    page = Page()
    page.feed((out / 'index.html').read_text(encoding='utf-8'))
    return out, page


def test_page_characters_and_variable_axes(built):
    out, page = built
    with TTFont(out / 'fonts/Mongdol-subset.woff2') as font:
        cmap = font.getBestCmap()
        missing = {char for char in ''.join(page.text) if not char.isspace() and ord(char) not in cmap}
        assert not missing, f'조각에 없는 글자: {missing}'
        axes = {axis.axisTag: (axis.minValue, axis.maxValue) for axis in font['fvar'].axes}
        assert axes == {'wght': (45, 930), 'ROND': (0, 100)}


def test_all_release_downloads(built):
    _, page = built
    prefix = 'https://github.com/eiaserinnys/mongdol/releases/latest/download/'
    downloads = [Path(urlparse(link).path).name for link in page.links if link.startswith(prefix)]
    assert len(downloads) == 21
    assert set(downloads) == DOWNLOADS


def test_workflow_and_builder_read_same_files():
    workflow = yaml.safe_load((ROOT / '.github/workflows/pages.yml').read_text(encoding='utf-8'))
    workflow_files = set(workflow['jobs']['build']['env']['FONT_FILES'].split())
    builder = load_builder()
    assert workflow_files == set(builder.INPUT_FILES)
    assert workflow_files == {f'{name}.woff2' for name in FONT_NAMES} | {'MongdolVariable.ttf'}


def test_banner_images_and_picture(built):
    out, page = built
    for name, size in BANNERS.items():
        path = out / 'images' / name
        assert path.stat().st_size <= 500 * 1024, f'{name}: {path.stat().st_size} bytes'
        with Image.open(path) as image:
            assert (image.format, image.mode, image.size) == ('WEBP', 'RGBA', size), name
    assert {Path(src).name for src in page.picture} == set(BANNERS)


def test_banner_drawn_values():
    builder = load_builder()
    assert 5 <= builder.BANNER_ANGLE <= 10
    words = set(' '.join(INTRO).split())
    for kind in ('wide', 'narrow'):
        drawn = builder.banner_words(DIST / 'MongdolVariable.ttf', kind)
        assert drawn == builder.banner_words(DIST / 'MongdolVariable.ttf', kind), f'{kind}: 두 번 만든 값이 다름'
        assert {word.text for word in drawn} <= words, f'{kind}: 소개 글 밖 어절'
        counts = Counter(next((name for name, test in CORNERS.items() if test(word)), '사이') for word in drawn)
        for name in (*CORNERS, '사이'):
            assert counts[name] >= 3, f'{kind}: {name} {counts[name]}번'


def test_weight_matrix_cells(built):
    _, page = built
    assert page.cells == MATRIX
