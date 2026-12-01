from pathlib import Path

import numpy as np
from PIL import Image

from measurements import Checks, new_page

ROUNDNESS = (0, 13, 25, 38, 50, 63, 75, 88, 100)
STYLES = ('Thin', 'ExtraLight', 'Light', 'Regular', 'Medium', 'SemiBold', 'Bold', 'ExtraBold', 'Black')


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
            assert table.locator('thead th[scope="col"]').all_inner_texts() == ['둥글기', '가변', *names]
            assert table.locator('tbody th[scope="row"]').all_inner_texts() == ['가변', *map(str, ROUNDNESS)]
            assert table.locator('th').evaluate_all('els => Math.min(...els.map(el => parseFloat(getComputedStyle(el).fontSize)))') >= 13
            links = table.locator('tbody td a')
            assert links.count() == 100
            for index, link in enumerate(links.all()):
                row, col = divmod(index, 10)
                style = STYLES[col - 1] if col else None
                if row == 0:
                    rond = None
                    filename = 'MongdolVariable.ttf' if col == 0 else f'MongdolVariable-W{col * 100}.ttf'
                    label = 'Mongdol Variable TTF 받기' if col == 0 else f'Mongdol W{col * 100} Variable TTF 받기'
                    sample = link.locator('.variable-sample')
                    assert sample.get_attribute('class').split() == ['variable-sample', 'both' if col == 0 else 'round']
                    assert link.locator('span').last.inner_text() == ('가변 TTF ↓' if col == 0 else 'TTF ↓')
                    assert sample.inner_text() == '몽돌'
                    if col:
                        assert sample.evaluate('el => getComputedStyle(el).fontWeight') == str(col * 100), (width, col)
                else:
                    rond = ROUNDNESS[row - 1]
                    family = f'Mongdol R{rond} Variable' if col == 0 else ('Mongdol' if rond == 100 else f'Mongdol R{rond}')
                    filename = (f'MongdolVariable-R{rond}.ttf' if col == 0 else
                                f'Mongdol-{style}.ttf' if rond == 100 else f'Mongdol-R{rond}-{style}.ttf')
                    label = f'{family} TTF 받기' if col == 0 else f'{family} {style} TTF 받기'
                    sample = link.locator('.variable-sample' if col == 0 else '.download-sample')
                    assert sample.inner_text() == '몽돌'
                    if col:
                        assert sample.evaluate('el => getComputedStyle(el).fontWeight') == str(col * 100)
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

    def variable_row_geometry():
        for width in (360, 390, 430, 700, 701, 720, 768, 1024, 1440):
            page = new_page(browser, viewport={'width': width, 'height': 900})
            page.goto(url, wait_until='networkidle')
            rows = page.locator('.download-table tbody tr')
            heights = rows.evaluate_all('els => els.map(el => el.getBoundingClientRect().height)')
            assert abs(heights[0] - heights[1]) <= 1, (width, heights[:2])
            tops = rows.first.locator('.variable-sample').evaluate_all('els => els.map(el => el.getBoundingClientRect().top)')
            assert len(tops) == 10 and max(tops) - min(tops) <= 1, (width, tops)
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
            samples = page.locator('.download-sample, .variable-sample')
            sizes = samples.evaluate_all('els => els.map(el => parseFloat(getComputedStyle(el).fontSize))')
            assert len(sizes) == 100 and (all(size == 20 for size in sizes) if width <= 700 else
                                          all(size >= 28 for size in sizes) if width >= 1024 else True), (width, min(sizes), max(sizes))
            cells = page.locator('.download-table tbody td a')
            before = cells.evaluate_all('els => els.map(el => {const r=el.getBoundingClientRect(); return [r.width,r.height]})')
            page.locator('.variable-sample span').evaluate_all('els => els.forEach(el => el.getAnimations().forEach(a => {a.pause(); a.currentTime=1800}))')
            weights = page.locator('.variable-sample:not(.round) span').evaluate_all('els => els.map(el => parseFloat(getComputedStyle(el).fontWeight))')
            assert len(weights) == 20 and all(weight == 900 for weight in weights), (width, weights)
            rounds = page.locator('.variable-sample:is(.round, .both) span').evaluate_all('els => els.map(el => getComputedStyle(el).fontVariationSettings)')
            assert len(rounds) == 20 and all(value == '"ROND" 100' for value in rounds), (width, rounds)
            fixed = page.locator('.variable-sample.round').evaluate_all('els => els.map(el => [...el.children].map(c => getComputedStyle(c).fontWeight))')
            assert fixed == [[str(w), str(w)] for w in range(100, 1000, 100)], (width, fixed)
            values = cells.evaluate_all('''els => els.map(el => {
              const box = el.getBoundingClientRect();
              const fits = [...el.children].every(child => {
                const range = document.createRange(); range.selectNodeContents(child);
                return [...range.getClientRects()].every(r => r.left >= box.left - .5 && r.right <= box.right + .5);
              });
              return [box.width, box.height, fits];
            })''')
            assert all(fits and abs(w - old[0]) <= 1 and abs(h - old[1]) <= 1 for (w, h, fits), old in zip(values, before)), (width, values)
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

    def variable_animation():
        page = new_page(browser, viewport={'width': 1440, 'height': 900}, reduced_motion='no-preference')
        page.goto(url, wait_until='networkidle')
        sample = page.locator('.variable-sample').first
        cell = sample.locator('..')
        first = sample.locator('span').first
        start, box = float(first.evaluate('el => getComputedStyle(el).fontWeight')), cell.bounding_box()
        page.wait_for_timeout(800)
        end, next_box = float(first.evaluate('el => getComputedStyle(el).fontWeight')), cell.bounding_box()
        assert 100 <= start <= 900 and 100 <= end <= 900 and abs(start - end) > 10, (start, end)
        assert abs(box['width'] - next_box['width']) <= 1 and abs(box['height'] - next_box['height']) <= 1
        weights = page.locator('.variable-sample:not(.round) span:first-child').evaluate_all('els => els.map(el => parseFloat(getComputedStyle(el).fontWeight))')
        assert len(weights) == 10 and max(weights) - min(weights) <= 1, weights
        round_first = page.locator('.variable-sample.round').nth(3).locator('span').first
        rond_of = "el => parseFloat(getComputedStyle(el).fontVariationSettings.match(/[\\d.]+$/)[0])"
        values = []
        for time in (0, 1800, 3600):
            round_first.evaluate('(el, time) => el.getAnimations().forEach(a => {a.pause(); a.currentTime = time})', time)
            values.append(round_first.evaluate(rond_of))
        assert values == [0, 100, 0], values
        assert round_first.evaluate('el => getComputedStyle(el).fontWeight') == '400'
        both = page.locator('.variable-sample.both span').first
        assert both.evaluate("el => getComputedStyle(el).fontVariationSettings.includes('ROND')")
        page.close()
        page = new_page(browser, reduced_motion='reduce')
        page.goto(url, wait_until='networkidle')
        for sample in page.locator('.variable-sample:not(.round)').all():
            assert [child.evaluate('el => getComputedStyle(el).fontWeight') for child in sample.locator('span').all()] == ['100', '900']
        for sample in page.locator('.variable-sample:is(.round, .both)').all():
            assert [child.evaluate('el => getComputedStyle(el).fontVariationSettings') for child in sample.locator('span').all()] == ['"ROND" 0', '"ROND" 100']
        for index, sample in enumerate(page.locator('.variable-sample.round').all()):
            assert [child.evaluate('el => getComputedStyle(el).fontWeight') for child in sample.locator('span').all()] == [str(index * 100 + 100)] * 2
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
    checks.run('가변 행 높이와 첫 열', variable_row_geometry)
    checks.run('견본 크기와 칸', sample_size)
    checks.run('파일 줄 오른쪽 끝', download_alignment)
    checks.run('글자판 잉크 거리', glyph_ink)
    checks.run('가변 굵기 애니메이션', variable_animation)
    checks.run('430 배너와 파일 표', mobile_banner)
    return checks
