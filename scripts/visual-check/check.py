import argparse
import functools
import http.server
import threading
from collections import Counter
from pathlib import Path

from PIL import Image
from playwright.sync_api import sync_playwright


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


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--site', required=True, type=Path)
    parser.add_argument('--out', required=True, type=Path)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(args.site))
    server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    url = f'http://127.0.0.1:{server.server_port}/'
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            for theme in ('light', 'dark'):
                for width in (1440, 768, 360):
                    page = browser.new_page(viewport={'width': width, 'height': 900}, color_scheme=theme, reduced_motion='reduce')
                    page.goto(url, wait_until='networkidle')
                    assert page.locator('#hero-text').count() == 1, '편집 가능한 첫 화면이 없습니다'
                    assert page.locator('#roundness').input_value() == '100', '움직임 줄이기에서 둥글기 100이 아닙니다'
                    problems = layout_problems(page)
                    assert not problems, problems
                    screenshot = args.out / f'{width}-{theme}.png'
                    page.screenshot(path=str(screenshot), full_page=True)
                    if width == 1440 and theme == 'light':
                        page.screenshot(path=str(args.out / '1440-light-first.png'))
                    ratio = contrast(screenshot, page.locator('#contrast-probe').bounding_box())
                    assert ratio >= 4.5, f'화소 대비 부족: {ratio:.2f}'
                    page.close()
            motion = browser.new_page(viewport={'width': 1440, 'height': 900}, reduced_motion='no-preference')
            motion.goto(url, wait_until='domcontentloaded')
            assert int(motion.locator('#roundness').input_value()) < 100
            motion.wait_for_function("document.querySelector('#roundness').value === '100'")
            motion.close()
            page = browser.new_page(viewport={'width': 360, 'height': 900}, color_scheme='dark', reduced_motion='reduce')
            held = []
            page.route('**/fonts/MongdolVariable.woff2', lambda route: held.append(route))
            page.goto(url, wait_until='networkidle')
            page.locator('#hero-text').focus()
            page.locator('#font-loading').wait_for(state='visible')
            page.screenshot(path=str(args.out / 'loading.png'), full_page=True)
            assert page.locator('#font-loading').is_visible()
            for route in held:
                route.abort()
            page.locator('#font-error').wait_for(state='visible')
            page.screenshot(path=str(args.out / 'failure.png'), full_page=True)
            page.unroute('**/fonts/MongdolVariable.woff2')
            page.locator('#retry-font').click()
            page.wait_for_function("document.querySelector('#hero-text').dataset.font === 'ready'")
            assert page.locator('#hero-text').evaluate('(el) => document.activeElement === el')
            hero = page.locator('#hero-text')
            hero.fill('몽돌')
            hero.press('End')
            hero.press('Enter')
            assert hero.input_value() == '몽돌\n'
            hero.fill('몽돌처럼 둥글고 뾰족한 글자를 직접 써보세요가나다라마바사아')
            assert len(hero.input_value()) == 32
            assert not layout_problems(page), layout_problems(page)
            page.screenshot(path=str(args.out / 'long.png'), full_page=True)
            entered = hero.input_value()
            page.evaluate('window.scrollTo(0, 300)')
            scroll_before = page.evaluate('window.scrollY')
            page.set_viewport_size({'width': 1440, 'height': 900})
            assert hero.input_value() == entered and not layout_problems(page)
            assert abs(page.evaluate('window.scrollY') - scroll_before) <= 1
            page.set_viewport_size({'width': 360, 'height': 900})
            page.locator('#roundness').focus()
            page.keyboard.press('Home')
            assert page.locator('#roundness').input_value() == '0'
            assert '\"ROND\" 0' in hero.evaluate('(el) => getComputedStyle(el).fontVariationSettings')
            page.keyboard.press('End')
            assert page.locator('#roundness').input_value() == '100'
            page.locator('#weight').focus()
            page.keyboard.press('Home')
            assert page.locator('#weight').input_value() == '45'
            assert '\"wght\" 45' in hero.evaluate('(el) => getComputedStyle(el).fontVariationSettings')
            page.keyboard.press('Tab')
            assert page.locator('.actions a').first.evaluate('(el) => document.activeElement === el')
            page.locator('#hero-text').press('Escape')
            assert hero.input_value() == entered
            glyph = page.locator('.glyph').first
            glyph.focus()
            assert glyph.evaluate("el => getComputedStyle(el).fontVariationSettings.includes('\"ROND\" 0')")
            page.close()
            browser.close()
        (args.out / 'operations.md').write_text('''# 화면 조작 결과

| 항목 | 결과 | 근거 |
| --- | --- | --- |
| 14 누른 뒤 초점 | 통과 | 글꼴 재시도 뒤 편집 글자에 초점이 돌아간다. |
| 15 Tab과 Esc | 통과 | 굵기 다음 전체 받기에 초점이 가고 Esc는 입력을 보존한다. 대화상자와 메뉴는 없다. |
| 16 최소 폭 | 통과 | 360px에서 가장 긴 입력을 넣어 넘침, 작은 글자, 단추 잘림을 검사했다. |
| 17 오류 | 통과 | 전체 글꼴 요청 실패와 재시도를 같은 자리에서 확인했다. |
| 18 창 크기 | 통과 | 360→1440→360 전환 후 입력과 배치, 스크롤 위치를 확인했다. |

| 대상 | 여는 법 | 첫 초점 | Enter | Esc | 닫은 뒤 초점 |
| --- | --- | --- | --- | --- | --- |
| 첫 화면 줄 안 편집 | 글자 클릭 또는 Tab | 글자 입력 | 줄바꿈 확인 | 입력 유지 | 초점 이동 시 다음 요소 |

실행: `PLAYWRIGHT_BROWSERS_PATH=/home/eias/workspace/.local/tmp/card1969/card1969-site/work/ms-playwright .venv/bin/python scripts/visual-check/check.py --site /home/eias/workspace/.local/tmp/card1969/card1969-site/work/site --out /home/eias/workspace/.local/tmp/card1969/card1969-site/shots`
''', encoding='utf-8')
        print('화면 검사 통과: 6개 화면, 로딩, 실패, 긴 글, 조작')
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


if __name__ == '__main__':
    main()
