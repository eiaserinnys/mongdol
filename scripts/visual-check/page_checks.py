from fontTools.ttLib import TTFont

from measurements import Checks, layout_problems, new_page

INTRO = ('몽돌은 굵기와 둥글기를 자유롭게 조절할 수 있는 폰트입니다.', '몽돌은 Pretendard를 기반으로 만들어졌습니다.')
PRETENDARD = 'https://github.com/orioncactus/pretendard'
NAV = [('굵기', '#weights'), ('글자판', '#glyphs'), ('써 보기', '#try'), ('받기', '#use')]
MATRIX_LABEL = '아홉 가지 굵기와 아홉 단계 둥글기로 쓴 돌'
ROUNDNESS = (0, 13, 25, 38, 50, 63, 75, 88, 100)
WEIGHTS = tuple(range(100, 1000, 100))
WEIGHT_NAMES = ('Thin', 'ExtraLight', 'Light', 'Regular', 'Medium', 'SemiBold', 'Bold', 'ExtraBold', 'Black')
START = '매일의 문장에 새로운 표정'
PLACEHOLDER = '여기에 써 보세요'
LONG = '몽돌처럼둥글고뾰족한글자를띄어쓰기없이길게이어쓴문장' * 6 + 'Pretendard' * 10
RARE = '뷁똠쀍햏'


def run(browser, url, site):
    checks = Checks('새')

    def first_screen():
        page = new_page(browser, viewport={'width': 1440, 'height': 900}, reduced_motion='no-preference')
        page.goto(url, wait_until='networkidle')
        lines = [' '.join(line.split()) for line in page.locator('.hero-copy p').all_inner_texts()]
        assert lines == list(INTRO), lines
        assert page.locator('.hero-copy p a').get_attribute('href') == PRETENDARD
        order = page.evaluate('''() => [...document.querySelector('.hero').children].map(el => el.className)''')
        assert order == ['banner', 'hero-copy', 'actions', 'shorts'], order
        bottom = page.locator('.hero .actions').evaluate('el => el.getBoundingClientRect().bottom')
        assert bottom <= 900, f'받기 단추 아래 끝 {bottom:.0f}px'
        assert page.locator('.hero .actions a').all_inner_texts() == ['전체 받기 ↓', 'GitHub ↗']
        assert 'font-pending' not in (page.locator('html').get_attribute('class') or ''), 'font-pending 남음'
        page.wait_for_timeout(600)
        assert page.locator('#roundness').input_value() == '100', '첫 진입 움직임이 남음'
        page.close()

    def shorts_layout():
        for width in (1440, 390):
            page = new_page(browser, viewport={'width': width, 'height': 900})
            page.goto(url, wait_until='networkidle')
            card = page.locator('a.shorts').bounding_box()
            assert card, '숏츠 카드 없음'
            actions = page.locator('.actions').bounding_box()
            if width == 1440:
                title = page.locator('.hero-copy h1').bounding_box()
                copy = page.locator('.hero-copy').bounding_box()
                header = page.locator('.header').bounding_box()
                assert abs(card['y'] - title['y']) <= 1, (card, title)
                assert abs(card['x'] + card['width'] - header['x'] - header['width']) <= 1, (card, header)
                assert card['y'] + card['height'] <= 900, card
                assert abs(actions['y'] - (copy['y'] + copy['height']) - 32) <= 1, (copy, actions)
            else:
                assert card['y'] >= actions['y'] + actions['height'], (card, actions)
                assert page.evaluate('document.documentElement.scrollWidth <= innerWidth'), '가로 넘침'
            page.close()

    def shorts_interaction():
        page = new_page(browser, viewport={'width': 1440, 'height': 900})
        page.goto(url, wait_until='networkidle')
        card = page.locator('a.shorts')
        assert card.count() == 1, '숏츠 카드 없음'
        dialog = page.locator('dialog.shorts-dialog')
        close = dialog.get_by_role('button', name='닫기')
        card.click()
        assert dialog.evaluate('el => el.open'), '대화상자가 열리지 않음'
        page.wait_for_function("!document.querySelector('dialog.shorts-dialog video').paused")
        assert close.evaluate('el => document.activeElement === el'), '닫기 단추에 초점 없음'
        page.keyboard.press('Escape')
        page.wait_for_function("!document.querySelector('dialog.shorts-dialog').open && document.querySelector('dialog.shorts-dialog video').paused")
        assert card.evaluate('el => document.activeElement === el'), '카드로 초점이 돌아오지 않음'
        card.click()
        page.mouse.click(2, 2)
        assert not dialog.evaluate('el => el.open'), '바탕막으로 닫히지 않음'
        card.click()
        close.click()
        assert not dialog.evaluate('el => el.open'), '닫기 단추로 닫히지 않음'
        page.close()

    def shorts_dialog_geometry():
        failures = []
        for width, height in ((1440, 900), (1280, 720), (390, 844), (390, 664), (375, 667), (360, 640), (844, 390)):
            for theme in ('light', 'dark'):
                page = new_page(browser, viewport={'width': width, 'height': height}, color_scheme=theme)
                page.goto(url, wait_until='networkidle')
                page.locator('.shorts').click()
                close = page.locator('.shorts-close').bounding_box()
                frame = page.locator('.shorts-frame')
                box = (frame if frame.count() else page.locator('.shorts-dialog video')).bounding_box()
                overlap = close['x'] < box['x'] + box['width'] and box['x'] < close['x'] + close['width'] and close['y'] < box['y'] + box['height'] and box['y'] < close['y'] + close['height']
                right_diff = abs(close['x'] + close['width'] - box['x'] - box['width'])
                gap = box['y'] - close['y'] - close['height']
                dialog = page.locator('.shorts-dialog').bounding_box()
                content = page.locator('html').bounding_box()
                centered = abs(dialog['x'] + dialog['width'] / 2 - content['x'] - content['width'] / 2) <= 1
                inside = dialog['y'] >= 31 and dialog['y'] + dialog['height'] <= height - 31
                if overlap or right_diff > 1 or abs(gap - 12) > 1 or not centered or not inside or not frame.count():
                    failures.append(f'{width}x{height} {theme}: overlap={overlap}, right_diff={right_diff:.2f}, gap={gap:.2f}, centered={centered}, inside={inside}')
                page.close()
        assert not failures, failures

    def shorts_scroll_lock():
        page = new_page(browser, viewport={'width': 1440, 'height': 900})
        page.goto(url, wait_until='networkidle')
        page.locator('.shorts').click()
        before = page.evaluate('scrollY')
        page.mouse.move(100, 450)
        page.mouse.wheel(0, 600)
        page.wait_for_timeout(500)
        after = page.evaluate('scrollY')
        assert after == before, f'열린 뒤 스크롤 {before} -> {after}'
        page.close()

    def header_line():
        for width in (360, 1440):
            page = new_page(browser, viewport={'width': width, 'height': 900})
            page.goto(url, wait_until='networkidle')
            values = page.evaluate('''() => [...document.querySelectorAll('.header .brand, .header nav a')].map(el => {
              const rect = el.getBoundingClientRect(), range = document.createRange();
              range.selectNodeContents(el.matches('.brand') ? el.lastElementChild : el);
              return {text: el.textContent.trim(), href: el.getAttribute('href'), target: !!document.querySelector(el.getAttribute('href')),
                      middle: rect.top + rect.height / 2, right: rect.right, lines: range.getClientRects().length};
            })''')
            nav = values[1:]
            assert [(item['text'], item['href']) for item in nav] == NAV, nav
            assert all(item['target'] for item in nav)
            assert all(item['lines'] == 1 for item in values), f'{width}px 줄바꿈 {values}'
            middles = [item['middle'] for item in values]
            assert max(middles) - min(middles) <= 1, f'{width}px 머리가 한 줄이 아님 {middles}'
            assert max(item['right'] for item in values) <= width, f'{width}px 메뉴가 화면 밖'
            page.close()

    def matrix():
        for width in (1440, 768, 360):
            page = new_page(browser, viewport={'width': width, 'height': 900})
            page.goto(url, wait_until='networkidle')
            assert page.get_by_role('img', name=MATRIX_LABEL).count() == 1, '표가 그림 하나로 읽히지 않음'
            values = page.locator('.matrix').evaluate('''el => {
              const box = node => node.getBoundingClientRect();
              const cells = [...el.querySelectorAll('.matrix-cell')].map(cell => {
                const style = getComputedStyle(cell), rect = box(cell), range = document.createRange();
                range.selectNodeContents(cell);
                const glyph = range.getBoundingClientRect();
                return {text: cell.textContent, weight: style.fontWeight, variation: style.fontVariationSettings, width: rect.width, height: rect.height,
                        size: parseFloat(style.fontSize), inside: glyph.left >= rect.left - .5 && glyph.right <= rect.right + .5 && glyph.top >= rect.top - .5 && glyph.bottom <= rect.bottom + .5};
              });
              const heads = selector => [...el.querySelectorAll(selector)].map(head => ({text: head.innerText.trim(), size: parseFloat(getComputedStyle(head).fontSize)}));
              const inner = el.querySelector('.matrix-grid');
              return {role: el.getAttribute('role'), hidden: inner && inner.getAttribute('aria-hidden'), cells, columns: heads('.matrix-col'), rows: heads('.matrix-head'),
                      overflow: document.documentElement.scrollWidth - innerWidth};
            }''')
            assert values['role'] == 'img' and values['hidden'] == 'true', values['role']
            cells = values['cells']
            assert len(cells) == 81 and {cell['text'] for cell in cells} == {'돌'}, f'칸 {len(cells)}개'
            expected = [(weight, roundness) for weight in WEIGHTS for roundness in ROUNDNESS]
            for cell, (weight, roundness) in zip(cells, expected):
                assert cell['weight'] == str(weight) and cell['variation'] == f'"ROND" {roundness}', f'{weight}/{roundness}: {cell["weight"]} {cell["variation"]}'
            widths = [cell['width'] for cell in cells]
            assert max(widths) - min(widths) <= 1, f'{width}px 칸 너비 {min(widths):.1f}~{max(widths):.1f}'
            assert all(.9 <= cell['height'] / cell['width'] <= 1.1 for cell in cells), f'{width}px 칸이 정사각이 아님'
            assert all(cell['inside'] for cell in cells), f'{width}px 글자가 칸 밖'
            assert [head['text'] for head in values['columns']] == ['둥글기', *map(str, ROUNDNESS)], values['columns']
            names = list(map(str, WEIGHTS)) if width <= 700 else list(WEIGHT_NAMES)
            assert [head['text'] for head in values['rows']] == names, values['rows']
            assert min(head['size'] for head in values['columns'] + values['rows']) >= 13
            if width == 360:
                assert values['overflow'] <= 0, f'가로 넘침 {values["overflow"]}px'
                assert min(cell['size'] for cell in cells) >= 20, f'돌 {min(cell["size"] for cell in cells)}px'
            page.close()

    def try_section():
        page = new_page(browser, viewport={'width': 1440, 'height': 900})
        page.goto(url, wait_until='networkidle')
        order = page.evaluate('''() => [...document.querySelectorAll('main > section')].map(el => el.id || el.className)''')
        assert order[-4:] == ['glyphs', 'try', 'making', 'use'], order
        assert page.locator('#try h2').inner_text() == '직접 살펴보기'
        text = page.locator('#try-text')
        assert text.evaluate('el => el.tagName') == 'TEXTAREA'
        assert (text.input_value(), text.get_attribute('placeholder'), text.get_attribute('maxlength')) == (START, PLACEHOLDER, '200')
        assert text.evaluate("el => el.nextElementSibling.matches('.font-status')"), '안내 줄이 글 칸 바로 아래가 아님'
        assert page.locator('#font-hint').inner_text() == '위의 텍스트 창을 클릭해서 직접 원하는 문장을 써 보세요.'
        assert page.locator('#try .range-ends span').all_inner_texts() == ['뾰족하게', '둥글게', '가늘게', '굵게']
        settings = text.evaluate('el => getComputedStyle(el).fontVariationSettings')
        assert '"ROND" 100' in settings and '"wght" 650' in settings, settings
        for selector, output, axis, value in (('#roundness', '#round-value', 'ROND', 0), ('#weight', '#weight-value', 'wght', 930),
                                              ('#roundness', '#round-value', 'ROND', 37), ('#weight', '#weight-value', 'wght', 45)):
            page.locator(selector).fill(str(value))
            settings = text.evaluate('el => getComputedStyle(el).fontVariationSettings')
            assert f'"{axis}" {value}' in settings, f'{selector} {value}: {settings}'
            assert page.locator(output).inner_text() == str(value)
        page.close()

    def full_font_on_new_letter():
        with TTFont(site / 'fonts/Mongdol-subset.woff2') as subset, TTFont(site / 'fonts/MongdolVariable.woff2') as full:
            missing, complete = subset.getBestCmap(), full.getBestCmap()
            letter = next(char for char in RARE if ord(char) not in missing and ord(char) in complete)
        page = new_page(browser, viewport={'width': 360, 'height': 900})
        requests = []
        page.on('request', lambda request: requests.append(request.url))
        page.goto(url, wait_until='networkidle')
        assert not any('MongdolVariable.woff2' in item for item in requests), '쓰기 전에 전체 글꼴을 받음'
        text = page.locator('#try-text')
        text.click()
        text.press('Control+End')
        page.keyboard.type(letter)
        page.wait_for_function("document.querySelector('#try-text').dataset.font === 'ready'")
        assert any('MongdolVariable.woff2' in item for item in requests), '전체 글꼴 요청 없음'
        assert text.input_value() == START + letter
        assert page.evaluate("[...document.fonts].some(face => face.family === 'MongdolFull' && face.status === 'loaded')")
        page.close()

    def long_text():
        for width in (1440, 360):
            page = new_page(browser, viewport={'width': width, 'height': 900})
            page.goto(url, wait_until='networkidle')
            text = page.locator('#try-text')
            text.fill(LONG)
            page.wait_for_function("document.querySelector('#try-text').dataset.font === 'ready'")
            assert len(text.input_value()) == 200, len(text.input_value())
            values = text.evaluate('''el => ({scroll: el.scrollHeight - el.clientHeight, wide: el.scrollWidth - el.clientWidth,
                                              page: document.documentElement.scrollWidth - innerWidth, lines: Math.round(el.clientHeight / parseFloat(getComputedStyle(el).lineHeight))})''')
            assert values['scroll'] <= 1, f'{width}px 안쪽 스크롤 {values}'
            assert values['wide'] <= 1 and values['page'] <= 0, f'{width}px 가로 넘침 {values}'
            assert values['lines'] >= 3, f'{width}px 글 칸이 자라지 않음 {values}'
            problems = layout_problems(page)
            assert not problems, problems
            page.close()

    def no_script():
        for width in (360, 1440):
            context = browser.new_context(viewport={'width': width, 'height': 900}, java_script_enabled=False)
            page = context.new_page()
            page.goto(url, wait_until='networkidle')
            image = page.locator('picture.banner img')
            assert image.is_visible() and image.evaluate('el => el.complete && el.naturalWidth > 0'), f'{width}px 배너 없음'
            assert page.locator('.hero-copy p').count() == 2 and all(line.is_visible() for line in page.locator('.hero-copy p').all())
            assert page.locator('.matrix-cell').count() == 81 and page.locator('.matrix').is_visible(), f'{width}px 표 없음'
            assert page.locator('.glyph').count() == 14 and all(glyph.is_visible() for glyph in page.locator('.glyph').all())
            text = page.locator('#try-text')
            assert text.is_visible() and text.input_value() == START
            assert text.evaluate('el => el.scrollHeight <= el.clientHeight + 1'), f'{width}px 시작 글이 잘림'
            context.close()

    for name, operation in (
        ('첫 화면', first_screen), ('숏츠 배치', shorts_layout), ('숏츠 조작', shorts_interaction), ('숏츠 모달 배치', shorts_dialog_geometry), ('숏츠 스크롤 잠금', shorts_scroll_lock), ('머리 한 줄', header_line), ('9×9 표', matrix), ('직접 살펴보기 슬라이더', try_section),
        ('조각에 없는 글자', full_font_on_new_letter), ('200자', long_text), ('스크립트 없는 화면', no_script),
    ):
        checks.run(name, operation)
    return checks

