from collections import Counter

from PIL import Image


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
      const edges = [...document.querySelectorAll('.header, .hero, #weights, #glyphs .wrap, #use, .footer')].map(el => el.getBoundingClientRect());
      if (edges.length !== 6 || edges.some(r => Math.abs(r.left - edges[0].left) > 1 || Math.abs(r.right - edges[0].right) > 1)) problems.push('화면 가장자리 정렬');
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
