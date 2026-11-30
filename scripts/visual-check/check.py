import argparse
import functools
import http.server
import threading
from pathlib import Path

from PIL import Image
from playwright.sync_api import sync_playwright

from measurements import contrast, layout_problems

def revision_checks(browser, url, out):
    failures = []
    root = Path(__file__).resolve().parents[2]
    def check(name, operation):
        try:
            operation()
            print(f'검사 통과: {name}', flush=True)
        except Exception as exc:
            failures.append(f'{name}: {exc}')
            print(f'검사 실패: {name}: {exc}', flush=True)

    def font_status():
        for width in (1440, 360):
            for theme in ('light', 'dark'):
                page = browser.new_page(viewport={'width': width, 'height': 900}, color_scheme=theme, reduced_motion='reduce')
                held = []
                page.route('**/fonts/MongdolVariable.woff2', lambda route: held.append(route))
                page.goto(url, wait_until='networkidle')
                page.locator('#hero-text').focus()
                page.locator('#font-loading').wait_for(state='visible')
                assert page.get_by_role('progressbar').is_visible(), '진행 막대 없음'
                bounds = page.locator('#hero-text').bounding_box()
                status = page.locator('#font-loading').bounding_box()
                assert status['y'] >= bounds['y'] + bounds['height'] + 10, '안내가 초점 고리와 겹침'
                for route in held:
                    route.abort()
                page.locator('#font-error').wait_for(state='visible')
                retry = page.locator('#retry-font').bounding_box()
                assert retry['y'] >= bounds['y'] + bounds['height'] + 10, '재시도가 초점 고리와 겹침'
                page.close()

    def delayed_font():
        import base64
        page = browser.new_page(viewport={'width': 1440, 'height': 900}, reduced_motion='no-preference')
        held = []
        page.route('**/fonts/Mongdol-subset.woff2', lambda route: held.append(route))
        page.goto(url, wait_until='domcontentloaded')
        page.wait_for_timeout(1200)
        hero = page.locator('#hero-text')
        before = hero.bounding_box()
        cdp = page.context.new_cdp_session(page)
        shot = cdp.send('Page.captureScreenshot', {'format': 'png'})
        (out / 'subset-wait.png').write_bytes(base64.b64decode(shot['data']))
        cdp.detach()
        hidden = hero.evaluate("el => getComputedStyle(el).visibility === 'hidden' || getComputedStyle(el).opacity === '0'")
        for route in held:
            route.continue_()
        page.wait_for_function("document.fonts.check('650 24px MongdolSubset')")
        page.wait_for_timeout(100)
        first = int(page.locator('#roundness').input_value())
        after = hero.bounding_box()
        page.wait_for_timeout(300)
        held_value = int(page.locator('#roundness').input_value())
        page.wait_for_function("document.querySelector('#roundness').value === '100'", timeout=5000)
        assert hidden, '조각 글꼴을 기다릴 때 큰 글자가 보임'
        assert abs(before['height'] - after['height']) <= 1, '글꼴 전후 높이 변경'
        assert first <= 10 and held_value <= 10, f'처음 뾰족하게 머물지 않음: {first}, {held_value}'
        page.close()

    def font_timeout():
        page = browser.new_page(viewport={'width': 1440, 'height': 900}, reduced_motion='no-preference')
        held = []
        page.route('**/fonts/Mongdol-subset.woff2', lambda route: held.append(route))
        page.goto(url, wait_until='domcontentloaded')
        page.wait_for_timeout(3200)
        assert page.locator('#hero-text').is_visible()
        assert page.locator('#roundness').input_value() == '100'
        for route in held:
            route.abort()
        page.close()

    def progress_amount():
        for length in (True, False):
            page = browser.new_page(viewport={'width': 360, 'height': 900}, reduced_motion='reduce')
            page.add_init_script("""(() => {
              const original = window.fetch;
              window.fetch = (url, ...args) => {
                if (!String(url).includes('MongdolVariable.woff2')) return original(url, ...args);
                const stream = new ReadableStream({start(controller) { controller.enqueue(new Uint8Array(50)); }});
                return Promise.resolve(new Response(stream, {headers: HEADERS}));
              };
            })()""".replace('HEADERS', "{'Content-Length': '100'}" if length else '{}'))
            page.goto(url, wait_until='networkidle')
            page.locator('#hero-text').focus()
            page.locator('#font-loading').wait_for(state='visible')
            bar = page.get_by_role('progressbar')
            if length:
                page.wait_for_function("document.querySelector('#font-percent').textContent === '50%'")
                assert bar.get_attribute('value') == '50' and bar.get_attribute('max') == '100'
            else:
                assert bar.get_attribute('value') is None
            page.close()

    def glyph_toggle():
        context = browser.new_context(viewport={'width': 390, 'height': 844}, has_touch=True, is_mobile=True, reduced_motion='reduce')
        page = context.new_page()
        page.goto(url, wait_until='networkidle')
        glyph = page.locator('.glyph').first
        glyph.scroll_into_view_if_needed()
        box = glyph.bounding_box()
        cdp = context.new_cdp_session(page)
        for pressed in ('true', 'false'):
            cdp.send('Input.synthesizeTapGesture', {'x': box['x'] + box['width'] / 2, 'y': box['y'] + box['height'] / 2, 'gestureSourceType': 'touch'})
            page.wait_for_timeout(100)
            assert glyph.get_attribute('aria-pressed') == pressed, f'터치 상태 {pressed} 아님'
            expected = 0 if pressed == 'true' else 100
            actual = glyph.evaluate("el => getComputedStyle(el).fontVariationSettings")
            assert f'"ROND" {expected}' in actual, actual
        glyph.focus()
        for key, pressed in (('Enter', 'true'), ('Space', 'false')):
            glyph.press(key)
            assert glyph.get_attribute('aria-pressed') == pressed
        context.close()

    def letter_gap():
        for width, minimum in ((1440, 8), (360, 2)):
            page = browser.new_page(viewport={'width': width, 'height': 900}, reduced_motion='reduce', color_scheme='light')
            page.goto(url, wait_until='networkidle')
            hero = page.locator('#hero-text')
            for weight in (45, 650, 930):
                for rounded in (0, 100):
                    for selector, value in (('#weight', weight), ('#roundness', rounded)):
                        page.eval_on_selector(selector, '(el, value) => { el.value = value; el.dispatchEvent(new Event("input")); }', value)
                    box = hero.bounding_box()
                    size = hero.evaluate('el => parseFloat(getComputedStyle(el).fontSize)')
                    image_path = out / f'gap-{width}-{weight}-{rounded}.png'
                    page.screenshot(path=str(image_path), clip={'x': box['x'] + size * .6, 'y': box['y'], 'width': size * .8, 'height': box['height']})
                    image = Image.open(image_path).convert('L')
                    pixels = image.load()
                    empty = [all(pixels[x, y] > 128 for y in range(int(image.height * .2), int(image.height * .85))) for x in range(image.width)]
                    runs, run = [], 0
                    for blank in empty:
                        if blank:
                            run += 1
                        elif run:
                            runs.append(run)
                            run = 0
                    assert runs and max(runs) >= minimum, f'{width}px w{weight} ROND{rounded}: 빈 열 {runs}'
            page.close()

    def copy_button():
        for width in (1440, 360):
            page = browser.new_page(viewport={'width': width, 'height': 900}, reduced_motion='reduce')
            page.context.grant_permissions(['clipboard-read', 'clipboard-write'])
            page.goto(url, wait_until='networkidle')
            button = page.locator('#copy-css')
            size = button.bounding_box()
            minimum = 44 if width == 360 else 24
            assert min(size['width'], size['height']) >= minimum, f'복사 단추 크기: {size}'
            assert float(button.evaluate('el => parseFloat(getComputedStyle(el).fontSize)')) >= 16
            button.click()
            page.wait_for_function("document.querySelector('#copy-css').textContent === '복사됨'")
            padding = page.locator('.code-panel').evaluate('el => { const s = getComputedStyle(el); return [s.paddingTop, s.paddingBottom]; }')
            assert padding[0] == padding[1]
            page.close()

    def copy_example():
        page = browser.new_page(viewport={'width': 360, 'height': 900}, reduced_motion='reduce')
        page.goto(url, wait_until='networkidle')
        css = page.locator('#css-code').inner_text()
        readme = (root / 'README.md').read_text(encoding='utf-8')
        for source in (css, readme):
            assert "font-weight: 650" in source and "font-variation-settings: 'ROND' 50" in source
        page.locator('.code-panel').screenshot(path=str(out / 'code-360.png'))
        page.close()

    def copy_text():
        page = browser.new_page(viewport={'width': 1440, 'height': 900}, reduced_motion='reduce')
        page.goto(url, wait_until='networkidle')
        body = page.locator('body').inner_text()
        for obsolete in ('MONGDOL TYPEFACE / 01', '01 / WEIGHT', '02 / GLYPHS', '03 / USE', '한 글꼴, 여러 표정.', '가늘게, 또렷하게.', '웹에 바로 불러오거나 파일을 받아 쓰세요.'):
            assert obsolete not in body, f'남은 문구: {obsolete}'
        assert 'CSS / VARIABLE' not in body
        assert '뾰족하게' in body and '둥글게' in body and '글자를 누르면 뾰족하게.' in body
        assert page.locator('.header-link').count() == 0
        page.close()

    def wording():
        page = browser.new_page()
        page.goto(url, wait_until='networkidle')
        assert page.title() == '몽돌: 뾰족하게, 둥글게'
        assert page.locator('meta[property="og:title"]').get_attribute('content') == '몽돌: 뾰족하게, 둥글게'
        assert page.locator('meta[name="description"]').get_attribute('content') == '뾰족하게도 둥글게도 쓰는 가변 글꼴, 몽돌.'
        assert page.locator('h1').inner_text() == '뾰족하게, 둥글게'
        text = page.locator('body').inner_text() + (root / 'README.md').read_text(encoding='utf-8')
        assert '둥글음' not in text and '—' not in text and '·' not in text
        page.close()

    def specimen():
        source = (root / 'scripts/specimen.py').read_text(encoding='utf-8')
        assert source.count("'몽돌'") >= 2 and "'뾰족'" not in source and "'둥글'" not in source
        image = Image.open(root / 'docs/specimen.png')
        image.save(out / 'specimen.png')
        image.resize((324, round(image.height * 324 / image.width)), Image.Resampling.LANCZOS).save(out / 'specimen-390.png')

    def alignment():
        for width in (1440, 1024, 768):
            page = browser.new_page(viewport={'width': width, 'height': 900}, reduced_motion='reduce')
            page.goto(url, wait_until='networkidle')
            h = page.locator('#weights h2').bounding_box()
            sample = page.locator('.weight-row span').first.bounding_box()
            assert abs(h['x'] - sample['x']) <= 1, f'{width}px 차이 {abs(h["x"] - sample["x"]):.1f}px'
            page.close()

    def dist_default():
        import os
        import runpy
        saved = os.environ.pop('MONGDOL_DIST', None)
        try:
            module = runpy.run_path(str(root / 'tests/test_site.py'))
            assert module['DIST'] == root / 'dist', f"기본 경로 {module['DIST']}"
        finally:
            if saved is not None:
                os.environ['MONGDOL_DIST'] = saved

    def ignore_dist():
        assert 'dist/' in (root / '.gitignore').read_text().splitlines()

    for name, operation in (
        ('1 안내 줄과 진행 막대', font_status), ('1 진행률과 알 수 없는 크기', progress_amount),
        ('2 늦은 조각 글꼴과 첫 움직임', delayed_font), ('2 글꼴 지연 한계', font_timeout),
        ('3 터치와 키보드 글자판', glyph_toggle), ('4 글자 사이 빈 열', letter_gap),
        ('5 화면 글 줄이기', copy_text), ('6 복사 단추', copy_button), ('7 CSS 사용 예', copy_example),
        ('8 문구', wording), ('9 견본 그림', specimen), ('10 굵기 시작선', alignment),
        ('11 글꼴 시험 기본 경로', dist_default), ('12 dist 무시', ignore_dist),
    ):
        check(name, operation)
    assert not failures, '\n'.join(failures)

def second_revision_checks(browser, url, out):
    from PIL import ImageChops
    failures = []
    root = Path(__file__).resolve().parents[2]

    def check(name, operation):
        try:
            operation()
            print(f'2차 통과: {name}', flush=True)
        except Exception as exc:
            failures.append(f'{name}: {exc}')
            print(f'2차 실패: {name}: {exc}', flush=True)

    def hint_and_status():
        for width in (1440, 768, 360):
            page = browser.new_page(viewport={'width': width, 'height': 900}, reduced_motion='reduce')
            held = []
            page.route('**/fonts/MongdolVariable.woff2', lambda route: held.append(route))
            page.goto(url, wait_until='networkidle')
            hint = page.locator('#font-hint')
            assert hint.count() == 1, '글자 아래 단서 없음'
            hero = page.locator('#hero-text').bounding_box()
            hint_box = hint.bounding_box()
            assert 10 <= hint_box['y'] - hero['y'] - hero['height'] <= 24
            assert abs(hint_box['x'] - hero['x']) <= 1
            controls_before = page.locator('#roundness').bounding_box()['y']
            status_height = page.locator('.font-status').bounding_box()['height']
            assert hint_box['y'] < controls_before
            page.locator('#hero-text').focus()
            page.locator('#font-loading').wait_for(state='visible')
            assert not hint.is_visible()
            assert page.locator('.font-status').bounding_box()['height'] == status_height
            assert page.locator('#roundness').bounding_box()['y'] == controls_before
            for route in held:
                route.abort()
            page.locator('#font-error').wait_for(state='visible')
            assert not hint.is_visible()
            assert page.locator('.font-status').bounding_box()['height'] == status_height
            assert page.locator('#roundness').bounding_box()['y'] == controls_before
            page.close()

    def progress_rows():
        for width in (360, 375, 390, 768, 1440):
            for percent in (0, 37, 100, None):
                page = browser.new_page(viewport={'width': width, 'height': 900}, reduced_motion='reduce')
                count = percent if percent is not None else 10
                headers = "{'Content-Length': '100'}" if percent is not None else '{}'
                page.add_init_script("""(() => {
                  const original = window.fetch;
                  window.fetch = (url, ...args) => {
                    if (!String(url).includes('MongdolVariable.woff2')) return original(url, ...args);
                    const stream = new ReadableStream({start(c) { c.enqueue(new Uint8Array(COUNT)); }});
                    return Promise.resolve(new Response(stream, {headers: HEADERS}));
                  };
                })()""".replace('COUNT', str(count)).replace('HEADERS', headers))
                page.goto(url, wait_until='networkidle')
                before = page.locator('#roundness').bounding_box()['y']
                page.locator('#hero-text').focus()
                page.locator('#font-loading').wait_for(state='visible')
                if percent is not None:
                    page.wait_for_function(f"document.querySelector('#font-percent').textContent === '{percent}%'")
                text = page.locator('#font-loading > span').first.bounding_box()
                bar = page.locator('#font-progress').bounding_box()
                pct = page.locator('#font-percent').bounding_box()
                assert abs(text['y'] + text['height'] / 2 - bar['y'] - bar['height'] / 2) <= 1, f'{width}px 글과 막대 줄바꿈'
                assert abs(text['y'] + text['height'] / 2 - pct['y'] - pct['height'] / 2) <= 1, f'{width}px 퍼센트 줄바꿈'
                assert pct['x'] >= bar['x'] + bar['width'] and pct['x'] - bar['x'] - bar['width'] <= 12
                assert page.locator('#roundness').bounding_box()['y'] == before, f'{width}px 아래 막대 이동'
                page.close()

    def failed_copy():
        for width in (360, 1440):
            for theme in ('light', 'dark'):
                page = browser.new_page(viewport={'width': width, 'height': 900}, color_scheme=theme, reduced_motion='reduce')
                page.add_init_script("navigator.clipboard.writeText = () => Promise.reject(new Error('denied'));")
                page.goto(url, wait_until='networkidle')
                page.locator('#copy-css').click()
                page.wait_for_function("document.querySelector('#copy-css').textContent === '복사 실패'")
                values = page.evaluate('''() => {
                  const label = document.querySelector('.code-head > span:first-child');
                  const error = document.querySelector('#copy-error');
                  const button = document.querySelector('#copy-css');
                  const rects = el => { const r = document.createRange(); r.selectNodeContents(el); return [...r.getClientRects()].map(x => ({left:x.left,right:x.right,top:x.top})); };
                  const words = error.firstChild; const splits = [];
                  for (const match of words.textContent.matchAll(/\\S+/g)) {
                    const r = document.createRange(); r.setStart(words, match.index); r.setEnd(words, match.index + match[0].length);
                    splits.push(r.getClientRects().length);
                  }
                  const b = button.getBoundingClientRect(), e = error.getBoundingClientRect();
                  return {label:rects(label), button:rects(button), height:b.height, gap:b.left-e.right, splits, align:getComputedStyle(error).textAlign};
                }''')
                assert len(values['label']) == 1 and len(values['button']) == 1, values
                assert abs(values['height'] - 48) <= 1 and all(n == 1 for n in values['splits']), values
                assert 0 <= values['gap'] <= 16 and values['align'] == 'right', values
                page.locator('.code-panel').screenshot(path=str(out / f'copy-failure-{width}-{theme}.png'))
                page.close()

    def section_headings():
        for width in (1920, 1440, 1024, 768):
            page = browser.new_page(viewport={'width': width, 'height': 900}, reduced_motion='reduce')
            page.goto(url, wait_until='networkidle')
            left = page.locator('.weight-row span').first.bounding_box()['x']
            for selector in ('#weights h2', '#glyphs h2', '#use h2'):
                delta = abs(page.locator(selector).bounding_box()['x'] - left)
                assert delta <= 1, f'{width}px {selector} 차이 {delta:.1f}px'
            page.close()

    def specimen_position():
        image = Image.open(root / 'docs/specimen.png').convert('RGB')
        background = Image.new('RGB', image.size, image.getpixel((0, 0)))
        mask = ImageChops.difference(image, background).convert('L')
        box = mask.getbbox()
        assert abs(box[0] - (image.width - box[2])) <= 8, f'좌우 여백 {box}'
        assert abs(box[1] - (image.height - box[3])) <= 8, f'위아래 여백 {box}'
        rows = [mask.crop((0, y, image.width, y + 1)).getbbox() is not None for y in range(image.height)]
        bands = []
        start = None
        for y, has_ink in enumerate(rows + [False]):
            if has_ink and start is None:
                start = y
            elif not has_ink and start is not None:
                bands.append((start, y))
                start = None
        assert len(bands) == 2, f'글자 묶음 {bands}'
        for left, right in ((0, image.width // 2), (image.width // 2, image.width)):
            label = mask.crop((left, bands[0][0], right, bands[0][1])).getbbox()
            glyph = mask.crop((left, bands[1][0], right, bands[1][1])).getbbox()
            assert abs(label[0] - glyph[0]) <= 4, f'이름표 정렬: {label}, {glyph}'
        image.resize((324, round(image.height * 324 / image.width)), Image.Resampling.LANCZOS).save(out / 'specimen-390.png')

    def no_javascript():
        context = browser.new_context(viewport={'width': 360, 'height': 900}, java_script_enabled=False)
        page = context.new_page()
        page.goto(url, wait_until='networkidle')
        assert page.locator('#hero-text').is_visible(), '스크립트 없이 큰 글자가 감춰짐'
        context.close()
        page = browser.new_page(viewport={'width': 360, 'height': 900})
        page.route('**/app.js', lambda route: route.abort())
        page.goto(url, wait_until='networkidle')
        assert page.locator('#hero-text').is_visible(), '스크립트 요청 실패 시 큰 글자가 감춰짐'
        page.close()

    for name, operation in (('1 단서와 상태 높이', hint_and_status), ('2 한 줄 진행률', progress_rows),
                            ('3 복사 실패 줄바꿈', failed_copy), ('4 제목 시작선', section_headings),
                            ('5 견본 그림 중심', specimen_position), ('6 스크립트 없는 화면', no_javascript)):
        check(name, operation)
    assert not failures, '\n'.join(failures)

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
            second_revision_checks(browser, url, args.out)
            revision_checks(browser, url, args.out)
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
            motion.locator('#hero-text').wait_for(state='visible')
            assert int(motion.locator('#roundness').input_value()) <= 10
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
| 14 누른 뒤 초점 | 통과 | 글꼴 재시도 뒤 편집 글자에 초점이 돌아가고 복사 결과가 단추에 표시된다. |
| 15 Tab과 Esc | 통과 | 굵기 다음 전체 받기에 초점이 가고 Esc는 입력을 보존한다. 글자판은 Enter와 Space, 터치 두 번으로 켜고 끈다. |
| 16 최소 폭 | 통과 | 360px에서 가장 긴 입력을 넣어 넘침, 작은 글자, 단추 잘림을 검사했다. |
| 17 오류 | 통과 | 단서, 진행률과 실패 안내가 같은 높이를 지키며 재시도와 복사 실패 안내를 표시한다. |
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
