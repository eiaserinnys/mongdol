import argparse
import shutil
from html.parser import HTMLParser
from pathlib import Path

from fontTools import subset
from fontTools.ttLib import TTFont

ROOT = Path(__file__).resolve().parents[1]
STYLES = ('Thin', 'ExtraLight', 'Light', 'Regular', 'Medium', 'SemiBold', 'Bold', 'ExtraBold', 'Black')
INPUT_FILES = ('MongdolVariable.ttf', 'MongdolVariable.woff2', *(f'Mongdol-{style}.woff2' for style in STYLES))


class PageText(HTMLParser):
    def __init__(self):
        super().__init__()
        self.characters = set(chr(n) for n in range(32, 127))
        self.ignored = 0

    def handle_starttag(self, tag, attrs):
        if tag in ('script', 'style'):
            self.ignored += 1
        for name, value in attrs:
            if name in ('placeholder', 'aria-label') and value:
                self.characters.update(value)

    def handle_endtag(self, tag):
        if tag in ('script', 'style'):
            self.ignored -= 1

    def handle_data(self, data):
        if not self.ignored:
            self.characters.update(data)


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
    page = PageText()
    page.feed((out / 'index.html').read_text(encoding='utf-8'))
    page.characters.update('복사했어요. 복사하지 못했어요. 코드를 선택해 복사하세요.')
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
