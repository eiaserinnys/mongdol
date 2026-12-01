from pathlib import Path

import numpy as np
from PIL import Image

from measurements import Checks, new_page

ROUNDNESS = (0, 13, 25, 38, 50, 63, 75, 88, 100)
STYLES = ('Thin', 'ExtraLight', 'Light', 'Regular', 'Medium', 'SemiBold', 'Bold', 'ExtraBold', 'Black')


def download_details(browser, url, out, checks):
    for theme in ('light', 'dark'):
        for width in (1440, 701, 360):
            page = new_page(browser, viewport={'width': width, 'height': 900}, color_scheme=theme)
            page.goto(url, wait_until='networkidle')
            page.evaluate('document.fonts.ready')
            metrics = page.evaluate('''() => {
              const root = document.documentElement, heading = document.querySelector('.downloads h3').getBoundingClientRect();
              const row = document.querySelector('.downloads > .download-row'), rowStyle = getComputedStyle(row);
              const label = row.querySelector('span'), labelRect = label.getBoundingClientRect();
              const name = document.createRange(); name.selectNode(label.firstChild);
              const nameRect = name.getBoundingClientRect(), small = label.querySelector('small');
              const smallRect = small.getBoundingClientRect(), smallRange = document.createRange();
              smallRange.selectNodeContents(small);
              const guide = document.querySelector('.variable-guide'), paragraphs = guide.querySelectorAll('p');
              const first = paragraphs[0].getBoundingClientRect(), last = paragraphs[1].getBoundingClientRect();
              const table = document.querySelector('.download-table-wrap').getBoundingClientRect();
              const probe = document.createElement('span'); probe.style.color = 'var(--muted)';
              document.body.append(probe); const muted = getComputedStyle(probe).color; probe.remove();
              const rows = [...document.querySelectorAll('.download-row')].map(el => {
                const rect = el.getBoundingClientRect(), text = el.querySelector('span').getBoundingClientRect();
                const links = [...el.querySelectorAll('a')].map(a => a.getBoundingClientRect());
                return {right: rect.right - links.at(-1).right, overlap: text.right - links[0].left};
              });
              const sizeText = document.querySelector('.download-row:last-child span').firstChild;
              const match = sizeText.textContent.match(/\\d+.MB/);
              const range = document.createRange();
              if (match) { range.setStart(sizeText, match.index); range.setEnd(sizeText, match.index + match[0].length); }
              return {
                headingGap: labelRect.top - heading.bottom, labelGap: first.top - labelRect.bottom,
                tableGap: table.top - last.bottom, border: parseFloat(rowStyle.borderBottomWidth),
                smallSize: parseFloat(getComputedStyle(small).fontSize), tokenSize: parseFloat(getComputedStyle(root).getPropertyValue('--type-meta')),
                smallColor: getComputedStyle(small).color, guideColors: [...paragraphs].map(p => getComputedStyle(p).color), muted,
                smallLines: new Set([...smallRange.getClientRects()].map(r => Math.round(r.top))).size,
                sameLine: smallRect.top < nameRect.bottom && smallRect.bottom > nameRect.top,
                nextLine: smallRect.top >= nameRect.bottom, rows,
                overflow: root.scrollWidth - innerWidth,
                sizeSpace: match && match[0].charCodeAt(match[0].length - 3),
                sizeLines: new Set([...range.getClientRects()].map(r => Math.round(r.top))).size,
              };
            }''')

            def spacing():
                assert 0 <= metrics['headingGap'] <= 24.5, metrics
                assert 0 <= metrics['labelGap'] <= 12.5 and metrics['labelGap'] < metrics['headingGap'] and metrics['border'] == 0, metrics
                assert metrics['tableGap'] >= metrics['headingGap'] + 8, metrics

            def secondary():
                assert metrics['smallSize'] == metrics['tokenSize'] == 13, metrics
                assert metrics['smallColor'] == metrics['muted'] and all(color == metrics['muted'] for color in metrics['guideColors']), metrics
                assert metrics['smallLines'] == 1 and (metrics['nextLine'] if width == 360 else metrics['sameLine']), metrics
                assert metrics['overflow'] <= 0 and all(abs(row['right']) <= .5 and row['overlap'] <= 0 for row in metrics['rows']), metrics

            def size():
                assert metrics['sizeSpace'] == 160 and metrics['sizeLines'] == 1, metrics

            checks.run(f'간격 {width} {theme}', spacing)
            checks.run(f'보조 글 {width} {theme}', secondary)
            checks.run(f'묶음 크기 {width} {theme}', size)
            checks.notes.append(f"{width}px {theme}: 제목→받기 {metrics['headingGap']:.2f}px, 받기→사용법 {metrics['labelGap']:.2f}px, 사용법→표 {metrics['tableGap']:.2f}px")
            page.locator('.header-bar').evaluate("el => el.style.position = 'static'")
            page.locator('.downloads').screenshot(path=str(out / f'{width}-{theme}-downloads-section.png'))
            page.locator('.code-panel').screenshot(path=str(out / f'{width}-{theme}-css-example.png'))
            page.close()

    def interactions():
        for width in (701, 360):
            page = new_page(browser, viewport={'width': width, 'height': 900})
            page.goto(url, wait_until='networkidle')
            wrapper = page.locator('.download-table-wrap')
            heads = page.locator('.download-table thead th:first-child, .download-table tbody th:first-child')
            start = heads.evaluate_all('els => els.map(el => el.getBoundingClientRect().left)')
            for fraction in (.5, 1):
                wrapper.evaluate('(el, fraction) => el.scrollLeft = (el.scrollWidth - el.clientWidth) * fraction', fraction)
                assert wrapper.evaluate('el => el.scrollLeft > 0'), width
                positions = heads.evaluate_all('els => els.map(el => el.getBoundingClientRect().left)')
                assert all(abs(a - b) <= 1 for a, b in zip(start, positions)), (width, fraction, positions)
            targets = [page.locator('#copy-css'), page.locator('.downloads > .download-row').first.locator('a').nth(0),
                       page.locator('.downloads > .download-row').first.locator('a').nth(1), wrapper,
                       page.locator('.download-table tbody td a').first]
            targets[0].focus()
            for target in targets[1:]:
                page.keyboard.press('Tab')
                assert target.evaluate('el => document.activeElement === el'), (width, target)
                result = target.evaluate('''el => {
                  const s = getComputedStyle(el), r = el.getBoundingClientRect(), header = document.querySelector('.header-bar').getBoundingClientRect();
                  return {top: r.top - parseFloat(s.outlineOffset) - parseFloat(s.outlineWidth), header: header.bottom, outline: s.outlineStyle};
                }''')
                assert result['outline'] != 'none' and result['top'] >= result['header'] - .5, (width, result)
            page.close()

    checks.run('표 스크롤과 Tab 초점', interactions)


def run(browser, url, site, out):
    checks = Checks('5차')

    def copy_and_table():
        for width in (360, 390, 430, 700, 701, 767, 768, 1024, 1440, 1920):
            page = new_page(browser, viewport={'width': width, 'height': 900})
            page.goto(url, wait_until='networkidle')
            assert page.locator('#weights h2').inner_text() == '아홉 가지 굵기와 둥글기'
            assert page.locator('#weights .section-head p').inner_text() == '몽돌은 굵기뿐만 아니라 모서리의 둥근 정도도 자유롭게 조절할 수 있는 폰트입니다.'
            assert page.locator('#glyphs .section-head p').inner_text() == '글자를 누르면 둥근 글자는 각지게, 각진 글자는 둥글게 바뀝니다.'
            table = page.get_by_role('table', name='굵기와 둥글기별 글꼴 파일')
            names = list(map(str, range(100, 1000, 100))) if width <= 700 else list(STYLES)
            assert table.locator('thead th[scope="col"]').all_inner_texts() == ['둥글기', *names]
            assert table.locator('tbody th[scope="row"]').all_inner_texts() == list(map(str, ROUNDNESS))
            assert table.locator('th').evaluate_all('els => Math.min(...els.map(el => parseFloat(getComputedStyle(el).fontSize)))') >= 13
            links = table.locator('tbody td a')
            assert links.count() == 81
            for index, link in enumerate(links.all()):
                row, col = divmod(index, 9)
                style, rond = STYLES[col], ROUNDNESS[row]
                family = 'Mongdol' if rond == 100 else f'Mongdol R{rond}'
                filename = f'Mongdol-{style}.ttf' if rond == 100 else f'Mongdol-R{rond}-{style}.ttf'
                label = f'{family} {style} TTF 받기'
                sample = link.locator('.download-sample')
                assert sample.inner_text() == '몽돌'
                assert sample.evaluate('el => getComputedStyle(el).fontWeight') == str((col + 1) * 100)
                assert sample.evaluate('el => getComputedStyle(el).fontVariationSettings') == f'"ROND" {rond}'
                assert link.get_attribute('href').endswith('/' + filename)
                assert link.get_attribute('aria-label') == label
                box = link.bounding_box()
                assert min(box['width'], box['height']) >= 44, box
                assert link.evaluate('''el => {
                  const outer = el.getBoundingClientRect();
                  return [...el.children].every(child => {
                    const range = document.createRange(); range.selectNodeContents(child);
                    const rects = [...range.getClientRects()];
                    const lines = new Set(rects.map(r => Math.round(r.top)));
                    return rects.length > 0 && rects.every(r => r.left >= outer.left - 1 && r.right <= outer.right + 1) && lines.size === 1;
                  });
                }'''), (width, row, col, '칸 글자 잘림')
            wrapper = page.locator('.download-table-wrap')
            links.first.focus()
            assert links.first.evaluate('el => document.activeElement === el')
            page.keyboard.press('Tab')
            assert links.nth(1).evaluate('el => document.activeElement === el')
            if width >= 768:
                assert wrapper.evaluate('el => el.scrollWidth <= el.clientWidth + 1')
            elif width <= 700:
                assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
                head = table.locator('tbody th').first
                left = head.bounding_box()['x']
                wrapper.evaluate('el => el.scrollLeft = el.scrollWidth')
                assert abs(head.bounding_box()['x'] - left) <= 1
            page.close()

    def table_geometry():
        for width in (360, 390, 430, 700, 701, 720, 768, 1024, 1440):
            page = new_page(browser, viewport={'width': width, 'height': 900})
            page.goto(url, wait_until='networkidle')
            rows = page.locator('.download-table tbody tr')
            heights = rows.evaluate_all('els => els.map(el => el.getBoundingClientRect().height)')
            assert len(heights) == 9 and max(heights) - min(heights) <= 1, (width, heights)
            tops = rows.first.locator('.download-sample').evaluate_all('els => els.map(el => el.getBoundingClientRect().top)')
            assert len(tops) == 9 and max(tops) - min(tops) <= 1, (width, tops)
            if width in (360, 1440):
                checks.notes.append(f'{width}px 표 행 높이 {min(heights):.2f}~{max(heights):.2f}px, 견본 윗선 차이 {max(tops) - min(tops):.2f}px')
            lines = page.locator('.download-table tbody td a').evaluate_all('''els => els.map(el => [...el.children].map(child => {
              const range = document.createRange(); range.selectNodeContents(child);
              return new Set([...range.getClientRects()].map(r => Math.round(r.top))).size;
            }))''')
            assert all(count == 1 for cell in lines for count in cell), (width, '두 줄 칸')
            wrapper = page.locator('.download-table-wrap')
            scrolls = wrapper.evaluate('el => el.scrollWidth > el.clientWidth + 1')
            assert scrolls or width not in (360, 390, 430, 701, 720), (width, '밀려야 하는 폭에서 표가 안 밀림')
            assert not scrolls or width < 768, (width, '768 이상에서 표가 밀림')
            if scrolls:
                head = page.locator('.download-table tbody th').first
                left = head.bounding_box()['x']
                wrapper.evaluate('el => el.scrollLeft = el.scrollWidth')
                assert abs(head.bounding_box()['x'] - left) <= 1, (width, '첫 열 밀림')
                assert wrapper.evaluate('el => el.scrollLeft > 0'), width
            page.close()

    def mobile_banner():
        for theme in ('light', 'dark'):
            page = new_page(browser, viewport={'width': 430, 'height': 900}, color_scheme=theme)
            page.goto(url, wait_until='networkidle')
            page.locator('.banner').screenshot(path=str(out / f'430-{theme}-banner.png'))
            page.locator('.download-table-wrap').screenshot(path=str(out / f'430-{theme}-downloads.png'))
            page.close()

    def sample_size():
        for width in (360, 390, 430, 700, 768, 1024, 1440):
            page = new_page(browser, viewport={'width': width, 'height': 900}, reduced_motion='no-preference')
            page.goto(url, wait_until='networkidle')
            samples = page.locator('.download-sample')
            sizes = samples.evaluate_all('els => els.map(el => parseFloat(getComputedStyle(el).fontSize))')
            assert len(sizes) == 81 and (all(size == 20 for size in sizes) if width <= 700 else
                                          all(size >= 28 for size in sizes) if width >= 1024 else True), (width, min(sizes), max(sizes))
            cells = page.locator('.download-table tbody td a')
            values = cells.evaluate_all('''els => els.map(el => {
              const box = el.getBoundingClientRect();
              const fits = [...el.children].every(child => {
                const range = document.createRange(); range.selectNodeContents(child);
                return [...range.getClientRects()].every(r => r.left >= box.left - .5 && r.right <= box.right + .5);
              });
              return [box.width, box.height, fits];
            })''')
            assert all(fits for _, _, fits in values), (width, values)
            assert max(height for _, height, _ in values) <= 72, (width, '줄 높이', max(height for _, height, _ in values))
            page.close()

    def download_alignment():
        for width in (360, 390, 430, 768, 1024, 1440):
            page = new_page(browser, viewport={'width': width, 'height': 900})
            page.goto(url, wait_until='networkidle')
            rows = page.locator('.download-row').evaluate_all('''els => els.map(el => {
              const row = el.getBoundingClientRect(), text = el.querySelector('span').getBoundingClientRect();
              const links = [...el.querySelectorAll('a')].map(a => a.getBoundingClientRect());
              return {delta: row.right - links.at(-1).right, overlap: text.right - links[0].left};
            })''')
            assert len(rows) == 3 and all(abs(row['delta']) <= .5 for row in rows), (width, rows)
            assert width != 360 or all(row['overlap'] <= 0 for row in rows), (width, rows)
            page.close()

    def variable_guide():
        for width in (360, 1440):
            page = new_page(browser, viewport={'width': width, 'height': 900}, color_scheme='light')
            page.goto(url, wait_until='networkidle')
            row = page.locator('.downloads > .download-row').first
            guide = page.locator('.variable-guide')
            table = page.locator('.download-table-wrap')
            assert row.locator('a').count() == 2
            assert 'font-weight' in guide.inner_text() and 'ROND' in guide.inner_text()
            boxes = [item.bounding_box() for item in (row, guide, table)]
            assert boxes[0]['y'] + boxes[0]['height'] <= boxes[1]['y']
            assert boxes[1]['y'] + boxes[1]['height'] <= boxes[2]['y']
            assert guide.evaluate('el => el.scrollWidth <= el.clientWidth && el.scrollHeight <= el.clientHeight')
            assert row.evaluate("el => [...el.children].every(child => child.getBoundingClientRect().right <= el.getBoundingClientRect().right + 1)")
            page.locator('.header-bar').evaluate("el => el.style.position = 'static'")
            page.locator('.downloads').screenshot(path=str(out / f'{width}-light-downloads-section.png'))
            if width == 1440:
                page.locator('.code-panel').screenshot(path=str(out / '1440-light-css-example.png'))
            page.close()

    def glyph_ink():
        for width in (360, 768, 1024, 1440, 1920):
            page = new_page(browser, viewport={'width': width, 'height': 900})
            page.goto(url, wait_until='networkidle')
            page.evaluate('document.fonts.ready')
            glyphs = page.locator('.glyph')
            for pressed in (False, True):
                if pressed:
                    for glyph in glyphs.all():
                        glyph.click()
                distances = []
                for index, glyph in enumerate(glyphs.all()):
                    assert glyph.get_attribute('aria-pressed') == str(pressed).lower()
                    image = Image.open(__import__('io').BytesIO(glyph.screenshot())).convert('RGB')
                    pixels = np.asarray(image)
                    rgb = glyph.evaluate("el => getComputedStyle(el).color.match(/\\d+/g).map(Number)")
                    mask = np.all(pixels == rgb, axis=2)
                    y, x = np.nonzero(mask)
                    assert len(x), (width, index)
                    radius = image.width / 2
                    distance = np.sqrt((x + .5 - radius) ** 2 + (y + .5 - radius) ** 2).max()
                    assert distance <= radius - 2, (width, index, distance, radius)
                    distances.append(distance / radius)
                assert max(distances) >= .88, (width, pressed, max(distances))
            for glyph in glyphs.all():
                glyph.click()
                assert glyph.get_attribute('aria-pressed') == 'false'
            page.close()

    checks.run('문구와 파일 표', copy_and_table)
    checks.run('표 행 높이와 첫 열', table_geometry)
    checks.run('견본 크기와 칸', sample_size)
    checks.run('파일 줄 오른쪽 끝', download_alignment)
    checks.run('글자판 잉크 거리', glyph_ink)
    checks.run('가변 글꼴 사용법 배치', variable_guide)
    download_details(browser, url, out, checks)
    checks.run('430 배너와 파일 표', mobile_banner)
    return checks
