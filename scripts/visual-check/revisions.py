import os
import runpy

from PIL import Image, ImageChops

from measurements import ROOT, Checks, new_page

FETCH_STUB = """(() => {
  const original = window.fetch;
  window.fetch = (url, ...args) => {
    if (!String(url).includes('MongdolVariable.woff2')) return original(url, ...args);
    const stream = new ReadableStream({start(controller) { controller.enqueue(new Uint8Array(COUNT)); }});
    return Promise.resolve(new Response(stream, {headers: HEADERS}));
  };
})()"""


def fetch_stub(count, length):
    return FETCH_STUB.replace('COUNT', str(count)).replace('HEADERS', "{'Content-Length': '100'}" if length else '{}')


def page_box(page, selector):
    return page.locator(selector).evaluate('el => { const r = el.getBoundingClientRect(); return {x: r.left + scrollX, y: r.top + scrollY, width: r.width, height: r.height}; }')


def run(browser, url, out):
    first = Checks('1차')
    second = Checks('2차')

    def font_status():
        for width in (1440, 360):
            for theme in ('light', 'dark'):
                page = new_page(browser, viewport={'width': width, 'height': 900}, color_scheme=theme)
                held = []
                page.route('**/fonts/MongdolVariable.woff2', lambda route: held.append(route))
                page.goto(url, wait_until='networkidle')
                page.locator('#try-text').focus()
                page.locator('#font-loading').wait_for(state='visible')
                assert page.get_by_role('progressbar').is_visible(), '진행 막대 없음'
                bounds = page_box(page, '#try-text')
                status = page_box(page, '#font-loading')
                assert status['y'] >= bounds['y'] + bounds['height'] + 10, '안내가 초점 고리와 겹침'
                for route in held:
                    route.abort()
                page.locator('#font-error').wait_for(state='visible')
                retry = page_box(page, '#retry-font')
                assert retry['y'] >= bounds['y'] + bounds['height'] + 10, '재시도가 초점 고리와 겹침'
                page.close()

    def progress_amount():
        for length in (True, False):
            page = new_page(browser, viewport={'width': 360, 'height': 900})
            page.add_init_script(fetch_stub(50, length))
            page.goto(url, wait_until='networkidle')
            page.locator('#try-text').focus()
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

    def letter_spacing():
        for width in (1440, 360):
            page = new_page(browser, viewport={'width': width, 'height': 900})
            page.goto(url, wait_until='networkidle')
            spacing = page.locator('#try-text').evaluate('el => getComputedStyle(el).letterSpacing')
            assert spacing in ('0px', 'normal'), f'{width}px 자간 {spacing}'
            page.close()

    def copy_text():
        page = new_page(browser, viewport={'width': 1440, 'height': 900})
        page.goto(url, wait_until='networkidle')
        body = page.locator('body').inner_text()
        for obsolete in ('MONGDOL TYPEFACE / 01', '01 / WEIGHT', '02 / GLYPHS', '03 / USE', '한 글꼴, 여러 표정.', '가늘게, 또렷하게.', '웹에 바로 불러오거나 파일을 받아 쓰세요.'):
            assert obsolete not in body, f'남은 문구: {obsolete}'
        assert 'CSS / VARIABLE' not in body
        assert '뾰족하게' in body and '둥글게' in body and '글자를 누르면 둥근 글자는 각지게, 각진 글자는 둥글게 바뀝니다.' in body
        assert page.locator('.header-link').count() == 0
        page.close()

    def copy_button():
        for width in (1440, 360):
            page = new_page(browser, viewport={'width': width, 'height': 900})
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
        page = new_page(browser, viewport={'width': 360, 'height': 900})
        page.goto(url, wait_until='networkidle')
        css = page.locator('#css-code').inner_text()
        readme = (ROOT / 'README.md').read_text(encoding='utf-8')
        for source in (css, readme):
            assert "font-weight: 650" in source and "font-variation-settings: 'ROND' 50" in source
        page.locator('.code-panel').screenshot(path=str(out / 'code-360.png'))
        page.close()

    def wording():
        page = new_page(browser)
        page.goto(url, wait_until='networkidle')
        assert page.title() == '몽돌: 뾰족하게, 둥글게'
        assert page.locator('meta[property="og:title"]').get_attribute('content') == '몽돌: 뾰족하게, 둥글게'
        assert page.locator('meta[name="description"]').get_attribute('content') == '뾰족하게도 둥글게도 쓰는 가변 글꼴, 몽돌.'
        assert page.locator('h1').inner_text() == '뾰족하게, 둥글게'
        text = page.locator('body').inner_text() + (ROOT / 'README.md').read_text(encoding='utf-8')
        assert '둥글음' not in text and '—' not in text and '―' not in text and '·' not in text
        page.close()

    def specimen():
        source = (ROOT / 'scripts/specimen.py').read_text(encoding='utf-8')
        assert source.count("'몽돌'") >= 2 and "'뾰족'" not in source and "'둥글'" not in source
        image = Image.open(ROOT / 'docs/specimen.png')
        image.save(out / 'specimen.png')
        image.resize((324, round(image.height * 324 / image.width)), Image.Resampling.LANCZOS).save(out / 'specimen-390.png')

    def section_headings():
        for width in (1920, 1440, 1024, 768):
            page = new_page(browser, viewport={'width': width, 'height': 900})
            page.goto(url, wait_until='networkidle')
            heads = page.locator('.matrix-head').evaluate_all('els => els.map(el => el.getBoundingClientRect().left)')
            assert len(heads) == 9, f'줄 머리 {len(heads)}개'
            for selector in ('#weights h2', '#glyphs h2', '#try h2', '#use h2'):
                left = page.locator(selector).bounding_box()['x']
                delta = max(abs(left - head) for head in heads)
                assert delta <= 1, f'{width}px {selector} 차이 {delta:.1f}px'
            page.close()

    def dist_default():
        saved = os.environ.pop('MONGDOL_DIST', None)
        try:
            module = runpy.run_path(str(ROOT / 'tests/test_site.py'))
            assert module['DIST'] == ROOT / 'dist', f"기본 경로 {module['DIST']}"
        finally:
            if saved is not None:
                os.environ['MONGDOL_DIST'] = saved

    def ignore_dist():
        assert 'dist/' in (ROOT / '.gitignore').read_text().splitlines()

    def hint_and_status():
        for width in (1440, 768, 360):
            page = new_page(browser, viewport={'width': width, 'height': 900})
            held = []
            page.route('**/fonts/MongdolVariable.woff2', lambda route: held.append(route))
            page.goto(url, wait_until='networkidle')
            hint = page.locator('#font-hint')
            assert hint.count() == 1, '글 칸 아래 단서 없음'
            text = page_box(page, '#try-text')
            hint_box = page_box(page, '#font-hint')
            assert 10 <= hint_box['y'] - text['y'] - text['height'] <= 24, f'{width}px 단서 간격'
            assert abs(hint_box['x'] - text['x']) <= 1
            controls_before = page_box(page, '#roundness')['y']
            status_height = page_box(page, '.font-status')['height']
            assert hint_box['y'] < controls_before
            page.locator('#try-text').focus()
            page.locator('#font-loading').wait_for(state='visible')
            assert not hint.is_visible()
            assert page_box(page, '.font-status')['height'] == status_height
            assert page_box(page, '#roundness')['y'] == controls_before
            for route in held:
                route.abort()
            page.locator('#font-error').wait_for(state='visible')
            assert not hint.is_visible()
            assert page_box(page, '.font-status')['height'] == status_height
            assert page_box(page, '#roundness')['y'] == controls_before
            page.close()

    def progress_rows():
        for width in (360, 375, 390, 768, 1440):
            for percent in (0, 37, 100, None):
                page = new_page(browser, viewport={'width': width, 'height': 900})
                page.add_init_script(fetch_stub(percent if percent is not None else 10, percent is not None))
                page.goto(url, wait_until='networkidle')
                before = page_box(page, '#roundness')['y']
                page.locator('#try-text').focus()
                page.locator('#font-loading').wait_for(state='visible')
                if percent is not None:
                    page.wait_for_function(f"document.querySelector('#font-percent').textContent === '{percent}%'")
                text = page.locator('#font-loading > span').first.bounding_box()
                bar = page.locator('#font-progress').bounding_box()
                pct = page.locator('#font-percent').bounding_box()
                assert abs(text['y'] + text['height'] / 2 - bar['y'] - bar['height'] / 2) <= 1, f'{width}px 글과 막대 줄바꿈'
                assert abs(text['y'] + text['height'] / 2 - pct['y'] - pct['height'] / 2) <= 1, f'{width}px 퍼센트 줄바꿈'
                assert pct['x'] >= bar['x'] + bar['width'] and pct['x'] - bar['x'] - bar['width'] <= 12
                assert page_box(page, '#roundness')['y'] == before, f'{width}px 아래 막대 이동'
                page.close()

    def failed_copy():
        for width in (360, 1440):
            for theme in ('light', 'dark'):
                page = new_page(browser, viewport={'width': width, 'height': 900}, color_scheme=theme)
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

    def specimen_position():
        image = Image.open(ROOT / 'docs/specimen.png').convert('RGB')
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

    for name, operation in (
        ('1 안내 줄과 진행 막대', font_status), ('1 진행률과 알 수 없는 크기', progress_amount),
        ('3 터치와 키보드 글자판', glyph_toggle), ('4 글 칸 자간 0', letter_spacing),
        ('5 화면 글 줄이기', copy_text), ('6 복사 단추', copy_button), ('7 CSS 사용 예', copy_example),
        ('8 문구', wording), ('9 견본 그림', specimen), ('10 제목과 표 시작선', section_headings),
        ('11 글꼴 시험 기본 경로', dist_default), ('12 dist 무시', ignore_dist),
    ):
        first.run(name, operation)
    for name, operation in (('1 단서와 상태 높이', hint_and_status), ('2 한 줄 진행률', progress_rows),
                            ('3 복사 실패 줄바꿈', failed_copy), ('5 견본 그림 중심', specimen_position)):
        second.run(name, operation)
    return first, second
