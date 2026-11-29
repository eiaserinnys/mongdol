import importlib.util
import os
import subprocess
import sys
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlparse

import pytest
import yaml
from fontTools.ttLib import TTFont

ROOT = Path(__file__).resolve().parents[1]
DIST = Path(os.environ.get('MONGDOL_DIST', '/home/eias/workspace/.local/tmp/card1969/card1969-build/dist'))
sys.path.insert(0, str(ROOT / 'scripts'))
from build_full import distribution_files
STYLES = ('Thin', 'ExtraLight', 'Light', 'Regular', 'Medium', 'SemiBold', 'Bold', 'ExtraBold', 'Black')
FONT_NAMES = {'MongdolVariable', *(f'Mongdol-{style}' for style in STYLES)}
DOWNLOADS = {path.name for path in distribution_files(Path(), [(style, 0) for style in STYLES])} | {'Mongdol.zip'}


class Page(HTMLParser):
    def __init__(self):
        super().__init__()
        self.text = []
        self.links = []
        self.ignored = 0

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag in ('script', 'style'):
            self.ignored += 1
        for name in ('placeholder', 'aria-label'):
            if name in attrs:
                self.text.append(attrs[name])
        if tag == 'a' and 'href' in attrs:
            self.links.append(attrs['href'])

    def handle_endtag(self, tag):
        if tag in ('script', 'style'):
            self.ignored -= 1

    def handle_data(self, data):
        if not self.ignored:
            self.text.append(data)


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
    spec = importlib.util.spec_from_file_location('build_site', ROOT / 'scripts/build_site.py')
    builder = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(builder)
    assert workflow_files == set(builder.INPUT_FILES)
    assert workflow_files == {f'{name}.woff2' for name in FONT_NAMES} | {'MongdolVariable.ttf'}
