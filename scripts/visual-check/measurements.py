import importlib.util
from collections import Counter
from pathlib import Path

import numpy
from PIL import Image

ROOT = Path(__file__).resolve().parents[2]
TIMEOUT_MS = 10000


class Checks:
    def __init__(self, label):
        self.label = label
        self.failures = []
        self.notes = []

    def run(self, name, operation):
        try:
            operation()
            print(f'{self.label} 통과: {name}', flush=True)
        except Exception as exc:
            reason = ' '.join(str(exc).split())[:400] or type(exc).__name__
            self.failures.append(f'{self.label} {name}: {reason}')
            print(f'{self.label} 실패: {name}: {reason}', flush=True)


def new_page(browser, **options):
    options.setdefault('reduced_motion', 'reduce')
    page = browser.new_page(**options)
    page.set_default_timeout(TIMEOUT_MS)
    return page


def load_builder():
    spec = importlib.util.spec_from_file_location('build_site', ROOT / 'scripts/build_site.py')
    builder = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(builder)
    return builder


def ink_grid(image, cells):
    alpha = image.getchannel('A')
    ratios = []
    for row in range(cells):
        for column in range(cells):
            box = (image.width * column // cells, image.height * row // cells, image.width * (column + 1) // cells, image.height * (row + 1) // cells)
            values = alpha.crop(box).get_flattened_data()
            ratios.append(sum(value >= 128 for value in values) / len(values))
    return ratios


def line_pitch(image, angle):
    alpha = image.getchannel('A').rotate(-angle, resample=Image.Resampling.BICUBIC)
    width, height = alpha.size
    rows = numpy.asarray(alpha.crop((width // 4, height // 8, width * 3 // 4, height * 7 // 8)), dtype=float).sum(axis=1)
    rows = numpy.convolve(rows - rows.mean(), numpy.ones(len(rows) // 20) / (len(rows) // 20), mode='same')
    lags = range(8, len(rows) // 2)
    scores = [float(numpy.dot(rows[:-lag], rows[lag:])) / (len(rows) - lag) for lag in lags]
    floor = max(scores) / 2
    peak = next(index for index in range(1, len(scores) - 1)
                if scores[index] >= floor and scores[index] >= scores[index - 1] and scores[index] >= scores[index + 1])
    before, top, after = scores[peak - 1:peak + 2]
    return lags[peak] + (before - after) / (2 * (before - 2 * top + after))


def word_shape(word):
    if word.wght <= 200:
        return '가는'
    if word.wght >= 650 and word.rond <= 10:
        return '굵고 각진'
    if word.wght >= 650 and word.rond >= 90:
        return '굵고 둥근'
    return '사이'


def neighbor_pairs(words):
    shapes = {(word.line, word.index): word for word in words if word.visible}
    return [(word, shapes[(line, index + 1)]) for (line, index), word in shapes.items()
            if (line, index + 1) in shapes and {word_shape(word), word_shape(shapes[(line, index + 1)])} == {'굵고 각진', '굵고 둥근'}]


def roundness_change(builder, font_path, kind, display_width):
    frame = builder.BANNER_FRAMES[kind]
    words = builder.banner_words(font_path, kind)
    size = (display_width, round(display_width * frame.height / frame.width))
    sharp, rounded = (builder.banner_mask(font_path, kind, [word._replace(rond=value) for word in words]).resize(size, Image.Resampling.LANCZOS)
                      for value in (0, 100))
    sharp, rounded = (numpy.asarray(mask, dtype=int) for mask in (sharp, rounded))
    ink = numpy.maximum(sharp, rounded) >= 128
    return float((numpy.abs(sharp - rounded) >= 64).sum() / ink.sum())


def contrast(image_path, box):
    image = Image.open(image_path).convert('RGB')
    x, y, width, height = (round(box[key]) for key in ('x', 'y', 'width', 'height'))
    pixels = Counter(image.crop((x, y, x + width, y + height)).get_flattened_data())
    background = pixels.most_common(1)[0][0]

    def luminance(rgb):
        channels = [v / 255 for v in rgb]
        channels = [v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4 for v in channels]
        return sum(a * b for a, b in zip(channels, (0.2126, 0.7152, 0.0722)))

    bg = luminance(background)
    ratios = [(max(bg, luminance(color)) + .05) / (min(bg, luminance(color)) + .05)
              for color, count in pixels.items() if count >= 2]
    return max(ratios, default=1)


def layout_problems(page):
    return page.evaluate('''() => {
      const problems = [];
      if (document.documentElement.scrollWidth > innerWidth) problems.push('가로 넘침');
      const edges = [...document.querySelectorAll('.header, .hero, #weights, #glyphs .wrap, #try, #use, .footer')].map(el => el.getBoundingClientRect());
      if (edges.length !== 7 || edges.some(r => Math.abs(r.left - edges[0].left) > 1 || Math.abs(r.right - edges[0].right) > 1)) problems.push('화면 가장자리 정렬');
      for (const el of document.querySelectorAll('body *')) {
        const style = getComputedStyle(el), rect = el.getBoundingClientRect();
        if (style.display === 'none' || style.visibility === 'hidden' || !rect.width || !rect.height) continue;
        if (el.childNodes.length && [...el.childNodes].some(n => n.nodeType === Node.TEXT_NODE && n.textContent.trim())) {
          if (parseFloat(style.fontSize) < 13) problems.push(`작은 글자: ${el.tagName}`);
          if (rect.width < 8) problems.push(`좁아진 글자 칸: ${el.tagName}`);
          const range = document.createRange(); range.selectNodeContents(el);
          for (const r of range.getClientRects()) {
            if (r.width > 0 && (r.left < -1 || r.right > innerWidth + 1)) problems.push(`화면 밖 글자: ${el.tagName}`);
            for (let parent = el.parentElement; parent && parent !== document.body; parent = parent.parentElement) {
              const parentStyle = getComputedStyle(parent), bounds = parent.getBoundingClientRect();
              if (['hidden', 'clip'].includes(parentStyle.overflowX) && (r.left < bounds.left - 1 || r.right > bounds.right + 1)) problems.push(`잘린 글자: ${el.tagName}`);
            }
          }
        }
        if (el.matches('button, .button')) {
          if (el.scrollWidth > el.clientWidth + 1 || el.scrollHeight > el.clientHeight + 1) problems.push(`잘린 단추: ${el.textContent}`);
          const range = document.createRange(); range.selectNodeContents(el);
          if (range.getClientRects().length > 1) problems.push(`단추 줄바꿈: ${el.textContent}`);
        }
      }
      return problems;
    }''')
