import importlib.util
import os
import re
import subprocess
import sys
from collections import Counter
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlparse

import numpy as np
import pytest
import yaml
from fontTools.ttLib import TTFont
from PIL import Image, ImageChops, ImageFilter

ROOT = Path(__file__).resolve().parents[1]
DIST = Path(os.environ.get('MONGDOL_DIST', ROOT / 'dist'))
sys.path.insert(0, str(ROOT / 'scripts'))
STYLES = ('Thin', 'ExtraLight', 'Light', 'Regular', 'Medium', 'SemiBold', 'Bold', 'ExtraBold', 'Black')
FONT_NAMES = {'MongdolVariable', *(f'Mongdol-{style}' for style in STYLES)}
INTRO = ('몽돌은 굵기와 둥글기를 자유롭게 조절할 수 있는 폰트입니다.', '몽돌은 Pretendard를 기반으로 만들어졌습니다.')
MAKING_URL = 'https://seosoyoung.eiaserinnys.me/posts/mongdol-rounded-font-making/'
MAKING_LINES = ['몽돌은 Pretendard 한글에서 겹쳐 그려진 획 조각을 먼저 한 덩어리로 합친 다음, 모서리를 둥글게 깎아 만들었습니다.', '자세한 과정은 서소영의 서재에 적어 두었습니다.']
NAV = [('#weights', '굵기'), ('#glyphs', '글자판'), ('#try', '써 보기'), ('#use', '받기')]
COLOR_VALUE = re.compile(r'#[0-9a-fA-F]{3,8}\b|rgba?\(|hsla?\(')
BANNER_SIZES = {'wide': ((2400, 800), (1200, 400)), 'mid': ((2000, 1000), (1000, 500)), 'narrow': ((1200, 900), (600, 450))}
BANNERS = {
    f'banner-{kind}-{theme}-{width}.webp': (width, height)
    for kind, sizes in BANNER_SIZES.items()
    for theme in ('light', 'dark')
    for width, height in sizes
}
BANNER_ALT = '몽돌이라고 크게 쓴 글자 뒤로 소개 글을 여러 굵기와 둥글기로 되풀이해 쓴 그림'
OG_META = {
    'og:title': '몽돌: 뾰족하게, 둥글게',
    'og:description': '둥글기를 움직여 보는 가변 글꼴',
    'description': '뾰족하게도 둥글게도 쓰는 가변 글꼴, 몽돌.',
    'og:image': 'https://mongdol.eiaserinnys.me/og.png',
    'og:image:type': 'image/png',
    'og:image:width': '1200',
    'og:image:height': '630',
    'og:image:alt': BANNER_ALT,
    'og:type': 'website',
    'og:url': 'https://mongdol.eiaserinnys.me/',
    'twitter:card': 'summary_large_image',
}
MATRIX = [(weight, roundness) for weight in range(100, 1000, 100) for roundness in (0, 13, 25, 38, 50, 63, 75, 88, 100)]


def shape(word):
    if word.wght <= 200:
        return '가는'
    if word.wght >= 650:
        return '굵고 각진' if word.rond <= 10 else '굵고 둥근' if word.rond >= 90 else '굵고 사이'
    return '사이'


class Page(HTMLParser):
    def __init__(self):
        super().__init__()
        self.text = []
        self.links = []
        self.picture = []
        self.cells = []
        self.meta = {}
        self.head_scripts = []
        self.ignored = 0
        self.in_head = False
        self.in_picture = False
        self.in_shorts = False
        self.shorts_poster = None
        self.shorts_video = None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == 'a' and 'shorts' in (attrs.get('class') or '').split():
            self.in_shorts = True
        if tag == 'img' and self.in_shorts:
            self.shorts_poster = attrs.get('src')
        if tag == 'video':
            self.shorts_video = attrs
        if tag == 'head':
            self.in_head = True
        if tag == 'script' and self.in_head:
            self.head_scripts.append(attrs)
        if tag in ('script', 'style'):
            self.ignored += 1
        for name in ('placeholder', 'aria-label', 'alt'):
            if name in attrs:
                self.text.append(attrs[name])
        if tag == 'meta' and (attrs.get('property') or attrs.get('name')):
            self.meta[attrs.get('property') or attrs.get('name')] = attrs.get('content')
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
        if tag == 'a' and self.in_shorts:
            self.in_shorts = False
        if tag == 'head':
            self.in_head = False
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


def test_umami_script_in_built_head(built):
    _, page = built
    scripts = [script for script in page.head_scripts
               if script.get('src', '').startswith('https://') and script['src'].endswith('/script.js')]
    assert len(scripts) == 1
    script = scripts[0]
    assert 'defer' in script
    assert re.fullmatch(r'[0-9a-fA-F]{8}-(?:[0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}', script.get('data-website-id', ''))
    assert script.get('data-domains') == (ROOT / 'site/CNAME').read_text(encoding='utf-8').strip()


def test_shorts_assets_in_built_site(built):
    out, page = built
    assert page.shorts_poster, '숏츠 카드 포스터 없음'
    assert page.shorts_video, '숏츠 영상 없음'
    assert page.shorts_video['poster'] == page.shorts_poster
    poster = out / page.shorts_poster
    video = out / page.shorts_video['src']
    assert poster.is_file() and video.is_file()
    assert video.stat().st_size <= 8_000_000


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
    expected = {f'Mongdol-{style}.ttf' if rond == 100 else f'Mongdol-R{rond}-{style}.ttf'
                for style in STYLES for rond in (0, 13, 25, 38, 50, 63, 75, 88, 100)}
    expected |= {'MongdolVariable.ttf', 'MongdolVariable.woff2', 'Mongdol.zip', 'Mongdol-All.zip'}
    assert set(downloads) == expected
    assert all((DIST / name).is_file() for name in expected - {'Mongdol.zip'})


def test_new_copy_and_download_cells(built):
    out, _ = built
    html = (out / 'index.html').read_text(encoding='utf-8')
    assert '아홉 가지 굵기와 둥글기' in html
    assert '몽돌은 굵기뿐만 아니라 모서리의 둥근 정도도 자유롭게 조절할 수 있는 폰트입니다.' in html
    assert '글자를 누르면 둥근 글자는 각지게, 각진 글자는 둥글게 바뀝니다.' in html
    assert '글자를 누르면 둥근 글자는 각지게, 각진 글자는 둥글게 바뀌어요.' not in html
    assert '<p>아래 CSS를 사용해서 몽돌을 손쉽게 사용하실 수 있습니다.</p>' in html
    assert '<span id="font-hint">위의 텍스트 창을 클릭해서 직접 원하는 문장을 써 보세요.</span>' in html
    assert '눌러서 직접 써 보세요' not in html
    assert '가변 글꼴과 고정 81가지 모두' in html
    cells = re.findall(r'<span class="download-sample" style="font-weight:(\d+);font-variation-settings:\'ROND\' (\d+)">몽돌</span>', html)
    assert [(int(w), int(r)) for w, r in cells] == [(w, r) for r in (0, 13, 25, 38, 50, 63, 75, 88, 100) for w in range(100, 1000, 100)]
    downloads = html.split('<div class="downloads">', 1)[1].split('</table>', 1)[0]
    before_table, table = downloads.split('<table ', 1)
    assert 'MongdolVariable' not in table
    assert len(re.findall(r'<td><a ', table)) == 81
    assert 'MongdolVariable.ttf' in before_table and 'MongdolVariable.woff2' in before_table
    assert 'font-weight' in before_table and 'ROND' in before_table
    assert 'variable-sample' not in html and '열아홉' not in html


def test_banner_foreground_values():
    builder = load_builder()
    assert builder.BANNER_FOREGROUND == (('몽', 930, 100), ('돌', 930, 0))
    assert .2 <= builder.BANNER_OPACITY <= .4
    css = (ROOT / 'site/style.css').read_text(encoding='utf-8')
    assert builder.banner_colors(css) == {'light': ('#143049', '#0b78c2'), 'dark': ('#f4f9fd', '#8fd0ff')}
    for kind, frame in builder.BANNER_FRAMES.items():
        layout = builder.banner_foreground(DIST / 'MongdolVariable.ttf', kind)
        assert layout == builder.banner_foreground(DIST / 'MongdolVariable.ttf', kind)
        left, top, right, bottom = layout.box
        assert abs((left + right) / 2 - frame.width / 3) <= frame.width * .02
        assert abs((top + bottom) / 2 - frame.height / 2) <= frame.height * .03
        assert left >= frame.width * .05 and top >= frame.height * .1 and bottom <= frame.height * .9
        assert bottom - top <= frame.height * .62 + 1
        assert .03 <= layout.halo / layout.em <= .05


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
    assert builder.BANNER_ANGLE == 7
    intro = set(' '.join(INTRO).split())
    for kind in BANNER_SIZES:
        drawn = builder.banner_words(DIST / 'MongdolVariable.ttf', kind)
        assert drawn == builder.banner_words(DIST / 'MongdolVariable.ttf', kind), f'{kind}: 두 번 만든 값이 다름'
        assert {word.text for word in drawn} <= intro, f'{kind}: 소개 글 밖 어절'
        assert not [word for word in drawn if shape(word) == '굵고 사이'], f'{kind}: 굵은 어절에 둥글기 끝값이 아닌 값'
        shapes = {(word.line, word.index): shape(word) for word in drawn if word.visible}
        counts = Counter(shapes.values())
        assert counts['굵고 각진'] >= 3 and counts['굵고 둥근'] >= 3 and counts['가는'] >= 2, f'{kind}: 보이는 어절 {dict(counts)}'
        pairs = [place for place, name in shapes.items() if {name, shapes.get((place[0], place[1] + 1))} == {'굵고 각진', '굵고 둥근'}]
        assert len(pairs) >= 2, f'{kind}: 굵고 각진 어절과 굵고 둥근 어절의 이웃 쌍 {len(pairs)}'


def test_weight_matrix_cells(built):
    _, page = built
    assert page.cells == MATRIX


def test_color_tokens_and_specimen():
    css = (ROOT / 'site/style.css').read_text()
    expected = [dict(zip(('bg', 'surface', 'ink', 'muted', 'accent', 'accent-ink', 'line', 'focus', 'sun', 'sun-ink'), values.split())) for values in (
        '#fafdff #e1f1fc #143049 #4b6479 #0b78c2 #ffffff #bcd6ea #0b78c2 #ffd23f #143049',
        '#0f2236 #183a58 #f4f9fd #b0c8dc #8fd0ff #0f2236 #3a5a78 #ffd84d #ffd84d #0f2236')]
    for key in expected[0]:
        assert re.findall(r'--' + key + r':\s*(#[0-9a-fA-F]{6})', css) == [theme[key] for theme in expected]
    def luminance(value):
        channels = [int(value[i:i+2], 16) / 255 for i in (1, 3, 5)]
        channels = [v / 12.92 if v <= .04045 else ((v + .055) / 1.055) ** 2.4 for v in channels]
        return sum(a*b for a, b in zip(channels, (.2126, .7152, .0722)))
    for theme in expected:
        for a, b, minimum in [('ink', 'bg', 4.5), ('ink', 'surface', 4.5), ('muted', 'bg', 4.5), ('muted', 'surface', 4.5), ('accent', 'bg', 4.5), ('sun-ink', 'sun', 4.5), ('accent-ink', 'accent', 4.5), ('focus', 'bg', 3), ('focus', 'surface', 3)]:
            x, y = sorted((luminance(theme[a]), luminance(theme[b])))
            assert (y + .05) / (x + .05) >= minimum
    import specimen
    colors = specimen.light_colors()
    assert all(colors[k] == expected[0][k] for k in ('bg', 'muted', 'accent', 'ink'))
    image = Image.open(ROOT / 'docs/specimen.png').convert('RGB')
    def rgb(value): return tuple(bytes.fromhex(value[1:]))
    assert all(image.getpixel(p) == rgb(colors['bg']) for p in ((0, 0), (image.width-1, 0), (0, image.height-1), (image.width-1, image.height-1)))
    pixels = set(image.get_flattened_data())
    assert rgb(colors['accent']) in pixels and rgb(colors['ink']) in pixels


def rgb(value):
    return np.array(tuple(bytes.fromhex(value[1:])), dtype=int)


def test_og_meta(built):
    _, page = built
    assert {key: page.meta.get(key) for key in OG_META} == OG_META


def test_og_image(built):
    out, _ = built
    builder = load_builder()
    path = out / 'og.png'
    assert path.stat().st_size <= 307200, f'og.png {path.stat().st_size} bytes'
    with Image.open(path) as image:
        assert (image.format, image.size) == ('PNG', (1200, 630)) and image.mode in ('RGB', 'P'), (image.format, image.size, image.mode)
        assert 'transparency' not in image.info
        pixels = np.asarray(image.convert('RGB'), dtype=int)
    css = (out / 'style.css').read_text(encoding='utf-8')
    bg = rgb(re.findall(r'--bg:\s*(#[0-9a-fA-F]{6})', css)[0])
    ink, accent = map(rgb, builder.banner_colors(css)['light'])
    colors, counts = np.unique(pixels.reshape(-1, 3), axis=0, return_counts=True)
    assert tuple(colors[counts.argmax()]) == tuple(bg)
    plain = np.all(pixels == bg, axis=2)

    _, masks, halo = builder.foreground_masks(DIST / 'MongdolVariable.ttf', 'og')
    halo = np.asarray(halo)
    near = np.asarray(ImageChops.lighter(*masks).filter(ImageFilter.MaxFilter(5))) > 0
    band = (halo == 255) & ~near
    assert band.any() and plain[band].all(), f'몽돌 띠에 --bg가 아닌 화소 {int((~plain[band]).sum())}개'
    for mask, color in zip(masks, (accent, ink)):
        core = np.asarray(mask.filter(ImageFilter.MinFilter(5))) >= 250
        assert core.any() and np.mean(np.all(pixels[core] == color, axis=1)) >= .99, f'{color} 글자 안쪽 색'

    y, x = np.nonzero(np.all(pixels == accent, axis=2) | np.all(pixels == ink, axis=2))
    left, top, right, bottom = x.min(), y.min(), x.max() + 1, y.max() + 1
    assert abs((left + right) / 2 - 600) <= 1200 * .02 and abs((top + bottom) / 2 - 315) <= 630 * .03, (left, top, right, bottom)
    assert right - left <= 1200 * (2 / 3 - .1) + 1 and bottom - top <= 630 * .62 + 1, (left, top, right, bottom)

    words = pixels[(halo == 0) & ~plain]
    assert len(words), '뒤 글 화소 없음'
    direction = accent - bg
    t = (words - bg) @ direction / (direction @ direction)
    distance = np.max(np.abs(words - (bg + t[:, None] * direction)), axis=1)
    on_line = (distance <= 3) & (t <= builder.BANNER_OPACITY + .02)
    assert np.mean(on_line) >= .99, f'뒤 글 화소 중 선분 위 {np.mean(on_line):.4f}'

    height, width = plain.shape
    for row in range(4):
        for column in range(4):
            cell = plain[height * row // 4:height * (row + 1) // 4, width * column // 4:width * (column + 1) // 4]
            assert 1 - cell.mean() >= .03, f'칸 ({row}, {column}) 잉크 {1 - cell.mean():.3f}'


def plain(fragment):
    return ' '.join(re.sub(r'<[^>]+>', '', fragment).split())


def making_section(html):
    sections = re.findall(r'<section\b[^>]*\bid="making"[^>]*>.*?</section>', html, re.S)
    assert len(sections) == 1, f'section#making {len(sections)}개'
    return sections[0]


def test_making_section_place_and_copy(built):
    out, _ = built
    html = (out / 'index.html').read_text(encoding='utf-8')
    section = making_section(html)
    ids = re.findall(r'<section\b[^>]*\bid="([^"]+)"', html)
    assert ids[-3:] == ['try', 'making', 'use'], ids
    assert [plain(title) for title in re.findall(r'<h2>(.*?)</h2>', section, re.S)] == ['만든 방법']
    assert [plain(line) for line in re.findall(r'<p>(.*?)</p>', section, re.S)] == MAKING_LINES
    nav = re.search(r'<nav\b[^>]*>(.*?)</nav>', html, re.S)[1]
    assert re.findall(r'<a href="([^"]+)">([^<]+)</a>', nav) == NAV


def test_making_article_link(built):
    out, _ = built
    section = making_section((out / 'index.html').read_text(encoding='utf-8'))
    links = re.findall(r'<a\b[^>]*\bhref="([^"]*)"[^>]*>(.*?)</a>', section, re.S)
    assert [(href, plain(text)) for href, text in links] == [(MAKING_URL, '서소영의 서재')]


def test_making_figure_is_inline(built):
    out, _ = built
    html = (out / 'index.html').read_text(encoding='utf-8')
    figures = re.findall(r'<svg\b[^>]*>', making_section(html))
    assert len(figures) == 1, f'svg {len(figures)}개'
    assert 'role="img"' in figures[0] and re.search(r'aria-label="[^"]+"', figures[0]), figures[0]
    assert '<!-- MAKING_FIGURE -->' not in html and '<?xml' not in html


def test_making_figure_colors_come_from_tokens():
    figure = (ROOT / 'site/making.svg').read_text(encoding='utf-8')
    assert not COLOR_VALUE.findall(figure)
    css = (ROOT / 'site/style.css').read_text(encoding='utf-8')
    rules = [body for selector, body in re.findall(r'([^{}]+)\{([^{}]*)\}', css) if '.making-' in selector]
    assert rules, '그림을 칠하는 규칙이 없음'
    assert not [body for body in rules if COLOR_VALUE.search(body)], rules
