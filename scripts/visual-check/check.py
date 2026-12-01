import argparse
import functools
import io

import numpy as np
from PIL import Image
import http.server
import subprocess
import sys
import threading
from pathlib import Path

from playwright.sync_api import sync_playwright

import banner_checks
import header_checks
import making_checks
import og_checks
import page_checks
import revisions
import site3
from measurements import ROOT, Checks, contrast, layout_problems, new_page
from page_checks import LONG


def scenes(browser, url, out, checks):
    for theme in ('light', 'dark'):
        for width in (1440, 768, 390, 360):
            def scene():
                page = new_page(browser, viewport={'width': width, 'height': 900}, color_scheme=theme)
                held = []
                page.route('**/fonts/MongdolVariable.woff2', lambda route: held.append(route))
                page.goto(url, wait_until='networkidle')
                problems = layout_problems(page)
                assert not problems, problems
                prefix = f'{width}-{theme}'
                page.screenshot(path=str(out / f'{prefix}-first.png'))
                page.locator('.banner').screenshot(path=str(out / f'{prefix}-banner.png'))
                full = out / f'{prefix}.png'
                page.screenshot(path=str(full), full_page=True)
                ratio = contrast(full, page.locator('#contrast-probe').bounding_box())
                assert ratio >= 4.5, f'화소 대비 부족: {ratio:.2f}'
                page.locator('#weights').screenshot(path=str(out / f'{prefix}-matrix.png'))
                page.locator('#glyphs').screenshot(path=str(out / f'{prefix}-glyphs.png'))
                page.locator('.glyph').nth(0).click()
                page.locator('.glyph').nth(3).click()
                page.locator('#glyphs').screenshot(path=str(out / f'{prefix}-glyphs-pressed.png'))
                page.locator('#making').screenshot(path=str(out / f'{prefix}-making.png'))
                table = page.locator('.download-table-wrap')
                table.screenshot(path=str(out / f'{prefix}-downloads.png'))
                if width == 360:
                    table.evaluate('el => el.scrollLeft = el.scrollWidth')
                    table.screenshot(path=str(out / f'{prefix}-downloads-end.png'))
                section = page.locator('#try')
                section.screenshot(path=str(out / f'{prefix}-try.png'))
                page.locator('#try-text').focus()
                page.locator('#font-loading').wait_for(state='visible')
                section.screenshot(path=str(out / f'{prefix}-try-loading.png'))
                for route in held:
                    route.abort()
                page.locator('#font-error').wait_for(state='visible')
                section.screenshot(path=str(out / f'{prefix}-try-failure.png'))
                page.unroute('**/fonts/MongdolVariable.woff2')
                page.locator('#try-text').fill(LONG)
                page.wait_for_function("document.querySelector('#try-text').dataset.font === 'ready'")
                section.screenshot(path=str(out / f'{prefix}-try-200.png'))
                problems = layout_problems(page)
                assert not problems, problems
                page.close()
            checks.run(f'장면 {width} {theme}', scene)


def colors(browser, url, out):
    expected = {
        'light': '#fafdff #e1f1fc #143049 #4b6479 #0b78c2 #ffffff #bcd6ea #0b78c2 #ffd23f #143049'.split(),
        'dark': '#0f2236 #183a58 #f4f9fd #b0c8dc #8fd0ff #0f2236 #3a5a78 #ffd84d #ffd84d #0f2236'.split(),
    }
    keys = 'bg surface ink muted accent accent-ink line focus sun sun-ink'.split()
    for theme in expected:
        for width in (1440, 390):
            page = new_page(browser, viewport={'width': width, 'height': 900}, color_scheme=theme)
            page.goto(url, wait_until='networkidle')
            values = page.evaluate("keys => keys.map(k => getComputedStyle(document.documentElement).getPropertyValue('--' + k).trim())", keys)
            assert values == expected[theme], (theme, values)
            rgb = lambda h: 'rgb(' + ', '.join(str(int(h[i:i+2], 16)) for i in (1, 3, 5)) + ')'
            palette = dict(zip(keys, map(rgb, values)))
            def style(locator, prop): return locator.evaluate('(el, prop) => getComputedStyle(el)[prop]', prop)
            assert style(page.locator('.brand-mark').first, 'backgroundColor') == palette['sun']
            button = page.locator('.primary').first
            assert (style(button, 'backgroundColor'), style(button, 'color')) == (palette['sun'], palette['sun-ink'])
            button.hover()
            assert (style(button, 'backgroundColor'), style(button, 'color')) == (palette['accent'], palette['accent-ink'])
            if width == 1440: page.screenshot(path=str(out / f'{width}-{theme}-primary-hover.png'))
            glyph = page.locator('.glyph').first
            glyph.click()
            assert (style(glyph, 'backgroundColor'), style(glyph, 'color')) == (palette['sun'], palette['sun-ink'])
            assert style(page.locator('.glyph').nth(1), 'backgroundColor') == palette['bg']
            cell = page.locator('.download-table a').first
            before = cell.bounding_box()
            cell.hover()
            after = cell.bounding_box()
            assert (style(cell, 'backgroundColor'), style(cell, 'boxShadow'), style(cell, 'color')) == ('rgba(0, 0, 0, 0)', 'none', palette['sun-ink'])
            pseudo = cell.evaluate("el => { const s = getComputedStyle(el, '::before'); return [s.content, s.backgroundColor, s.borderRadius, s.top, s.right, s.bottom, s.left] }")
            assert pseudo == ['\"\"', palette['sun'], '12px', '4px', '4px', '4px', '4px'], pseudo
            assert abs(before['width'] - after['width']) <= 1 and abs(before['height'] - after['height']) <= 1
            if width == 1440 and theme == 'light': page.screenshot(path=str(out / '1440-light-cell-hover.png'))
            page.close()
    context = browser.new_context(viewport={'width': 390, 'height': 900}, has_touch=True, is_mobile=True)
    page = context.new_page()
    page.goto(url, wait_until='networkidle')
    assert not page.evaluate("matchMedia('(hover: hover)').matches")
    cell = page.locator('.download-table a').first
    cell.evaluate("el => el.addEventListener('click', e => e.preventDefault(), {once: true})")
    cell.tap()
    assert cell.evaluate("el => getComputedStyle(el).backgroundColor") == 'rgba(0, 0, 0, 0)'
    assert cell.evaluate("el => getComputedStyle(el, '::before').content") == 'none'
    context.close()


def cell_ring(browser, url, out, theme):
    page = new_page(browser, viewport={'width': 1440, 'height': 900}, color_scheme=theme, device_scale_factor=2)
    try:
        page.goto(url, wait_until='networkidle')
        cell = page.locator('.download-table a').first
        cell.hover()
        box = cell.bounding_box()
        colors = page.evaluate("""() => ['--bg', '--sun'].map(k => getComputedStyle(document.documentElement).getPropertyValue(k).trim())""")
        bg, sun = [np.array(tuple(bytes.fromhex(value[1:])), dtype=float) for value in colors]
        image = Image.open(io.BytesIO(page.screenshot())).convert('RGB')
        pixels = np.asarray(image, dtype=float)
        x0, y0, width, height = (box[k] for k in ('x', 'y', 'width', 'height'))
        left, top = max(0, int((x0 - 12) * 2)), max(0, int((y0 - 12) * 2))
        right, bottom = min(image.width, int((x0 + width + 40) * 2)), min(image.height, int((y0 + height + 12) * 2))
        crop = image.crop((left, top, right, bottom))
        crop.resize((crop.width * 4, crop.height * 4), Image.Resampling.NEAREST).save(out / f'1440-{theme}-cell-hover-zoom.png')
        yy, xx = np.indices(pixels.shape[:2])
        x, y = (xx + .5) / 2, (yy + .5) / 2
        outer = (x >= x0 - 1) & (x < x0 + width + 1) & (y >= y0 - 1) & (y < y0 + height + 1)
        inner = (x + .25 > x0 + 4) & (x - .25 < x0 + width - 4) & (y + .25 > y0 + 4) & (y - .25 < y0 + height - 4)
        values = pixels[outer & ~inner]
        direction = sun - bg
        t = np.clip((values - bg) @ direction / (direction @ direction), 0, 1)
        distance = np.max(np.abs(values - (bg + t[:, None] * direction)), axis=1)
        yellow = (distance <= 12) & (t > .05)
        assert not yellow.any(), f'{theme}: 노란 화소 {yellow.sum()}개, 최대 t={t[yellow].max():.3f}'
        for x_css in (x0 + 6, x0 + width - 6):
            sample = pixels[int((y0 + height / 2) * 2), int(x_css * 2)]
            assert np.max(np.abs(sample - sun)) <= 2, (theme, sample, sun)
    finally:
        page.close()


def interaction(browser, url, out):
    page = new_page(browser, viewport={'width': 360, 'height': 900}, color_scheme='dark')
    held = []
    page.route('**/fonts/MongdolVariable.woff2', lambda route: held.append(route))
    page.goto(url, wait_until='networkidle')
    text = page.locator('#try-text')
    text.focus()
    page.locator('#font-loading').wait_for(state='visible')
    for route in held:
        route.abort()
    page.locator('#font-error').wait_for(state='visible')
    page.unroute('**/fonts/MongdolVariable.woff2')
    page.locator('#retry-font').click()
    page.wait_for_function("document.querySelector('#try-text').dataset.font === 'ready'")
    assert text.evaluate('el => document.activeElement === el'), '다시 시도 뒤 초점이 글 칸이 아님'
    text.fill('몽돌')
    text.press('End')
    text.press('Enter')
    assert text.input_value() == '몽돌\n'
    text.fill(LONG)
    assert len(text.input_value()) == 200
    assert not layout_problems(page), layout_problems(page)
    page.screenshot(path=str(out / 'long.png'), full_page=True)
    entered = text.input_value()
    page.evaluate('window.scrollTo(0, 300)')
    scroll_before = page.evaluate('window.scrollY')
    page.set_viewport_size({'width': 1440, 'height': 900})
    assert text.input_value() == entered and not layout_problems(page)
    assert abs(page.evaluate('window.scrollY') - scroll_before) <= 1
    page.set_viewport_size({'width': 360, 'height': 900})
    page.locator('#roundness').focus()
    page.keyboard.press('Home')
    assert page.locator('#roundness').input_value() == '0'
    assert '"ROND" 0' in text.evaluate('el => getComputedStyle(el).fontVariationSettings')
    page.keyboard.press('End')
    assert page.locator('#roundness').input_value() == '100'
    page.locator('#weight').focus()
    page.keyboard.press('Home')
    assert page.locator('#weight').input_value() == '45'
    assert '"wght" 45' in text.evaluate('el => getComputedStyle(el).fontVariationSettings')
    page.keyboard.press('Tab')
    assert page.locator('#making a').evaluate('el => document.activeElement === el'), '굵기 다음 초점이 제작기 링크가 아님'
    page.keyboard.press('Tab')
    assert page.locator('#copy-css').evaluate('el => document.activeElement === el'), '제작기 링크 다음 초점이 복사 단추가 아님'
    text.press('Escape')
    assert text.input_value() == entered
    glyph = page.locator('.glyph').first
    glyph.focus()
    assert glyph.evaluate("el => getComputedStyle(el).fontVariationSettings.includes('\"ROND\" 0')")
    page.close()


def operations(out, suites, command):
    failed = {failure.split(':')[0] for suite in suites for failure in suite.failures}

    def result(*names):
        return '실패' if any(name in failed for name in names) else '통과'

    rows = [
        ('14 누른 뒤 초점', result('조작 조작 흐름', '머리 바 메뉴와 초점'), '다시 시도 뒤 글 칸에 초점이 돌아오고, 메뉴와 초점 이동 때 머리 바가 대상을 가리지 않는다. 서소영의 서재 링크는 같은 탭에서 글로 가는 보통 링크라 누른 뒤 초점을 옮기는 동작이 없다.'),
        ('15 Tab과 Esc', result('조작 조작 흐름', '5차 문구와 파일 표', '머리 바 메뉴와 초점'), '굵기 슬라이더 다음 Tab이 서소영의 서재 링크로, 그다음 Tab이 복사 단추로 가고, 파일 표의 Tab은 다음 칸으로 가며 맨 위 가변 행의 첫 칸에서 둘째 칸으로도 간다. 글자판은 Enter와 Space, 터치로 켜고 끈다.'),
        ('16 최소 폭', result('새 200자', '새 9×9 표', '새 머리 한 줄', '만든 방법 자리와 세 칸', '머리 바 스크롤과 배경', '스크롤바 가로 넘침과 고정 머리', '5차 문구와 파일 표', '5차 견본 크기와 칸', '5차 파일 줄 오른쪽 끝', '5차 가변 굵기 애니메이션', '5차 가변 행 높이와 첫 열', '2차 1 단서와 상태 높이', '장면 장면 360 light', '장면 장면 360 dark'),
         '360px에서 파일 표만 가로로 밀리며 둥글기 머리는 남고, 견본과 파일 링크가 잘리거나 겹치지 않는다. 가변 행의 글은 모든 칸에서 한 줄이고 가변 행 높이와 견본 윗선이 0 행과 1px 이내로 같으며, 표가 밀리는 701~735px에서도 첫 열이 제자리에 남는다. 글 칸 아래 안내 줄은 420px 이하에서 두 줄 높이를 잡는다. 만든 방법 그림은 세 칸이 한 줄에 있고 칸마다 글자 높이가 80px 이상이다.'),
        ('17 오류', result('1차 1 안내 줄과 진행 막대', '2차 1 단서와 상태 높이', '장면 장면 1440 light'),
         '전체 글꼴 요청을 끊으면 글 칸 아래 같은 높이의 안내 줄(360에서는 안내가 두 줄이라 로딩과 오류도 그 높이)이 실패 안내와 다시 시도로 바뀐다. 만든 방법 그림은 페이지 안 SVG라 따로 받는 것이 없어 로딩과 실패 상태가 없다.'),
        ('18 창 크기', result('조작 조작 흐름', '만든 방법 창 크기'), '360에서 1440으로 넓혔다가 되돌려도 입력한 글, 배치, 스크롤 위치가 그대로다. 만든 방법 그림은 1440에서 360으로 줄였다가 되돌리면 폭에 맞춰 다시 선다.'),
    ]
    lines = ['# 화면 조작 결과', '', '| 항목 | 결과 | 근거 |', '| --- | --- | --- |']
    lines += [f'| {name} | {state} | {reason} |' for name, state, reason in rows]
    lines += ['', '| 대상 | 여는 법 | 첫 초점 | Enter | Esc | 닫은 뒤 초점 |', '| --- | --- | --- | --- | --- | --- |',
              '| 직접 살펴보기 글 칸 | 글 칸 누르기 또는 Tab | 글 칸(전체 글꼴을 불러옴) | 줄바꿈 | 입력 유지 | Tab으로 다음 슬라이더 |', '',
              '만든 방법 절의 대화상자, 시트, 팝오버, 메뉴, 줄 안 편집: 없음', '',
              '## 배너 측정', '']
    lines += [f'- {note}' for suite in suites if suite.label != '만든 방법' for note in suite.notes]
    lines += ['', '## 가변 행 둥글기 화소 차이', '', '1440px 밝은 테마, 모션 켜짐. 3.6초 주기의 20%(둥근 상태)와 70%(각진 상태)에서 각 셀을 캡처해 RGB 화소가 다른 위치를 셌다.', '', '| 굵기 | 다른 화소 수 |', '| --- | ---: |']
    lines += [f'| W{weight} | {count} |' for suite in suites for weight, count in getattr(suite, 'roundness_diffs', {}).items()]
    lines += ['', '비교 캡처: `1440-light-roundness-comparison.png` (왼쪽 둥근 상태, 오른쪽 각진 상태)']
    lines += ['', '## 만든 방법 절', '']
    lines += [f'- {note}' for suite in suites if suite.label == '만든 방법' for note in suite.notes]
    lines += ['', f'증거 캡처: `1440-light-first.png`(1440 밝은 첫 화면), `360-dark.png`(360 어두운 전체), `{banner_checks.PAIR_SHOT}`(배너 이웃 쌍 근접), `1440-light-cell-hover-zoom.png`, `1440-dark-cell-hover-zoom.png`(표 칸 근접), ' + ', '.join(f'`{name}`' for name in og_checks.OG_SHOTS) + '(공유 미리보기 그림), `1440-light-making.png`와 `360-dark-making.png`(만든 방법 절, 두 테마와 네 폭), `360-light-making-link-focus.png`(링크 초점)',
              '', '## 검사 결과', '']
    all_failures = [failure for suite in suites for failure in suite.failures]
    lines += [f'- {failure}' for failure in all_failures] or ['실패 없음']
    before = out / 'before.md'
    if before.is_file():
        lines += ['', before.read_text(encoding='utf-8').strip()]
    lines += ['', f'실행: `{command}`', '', f'산출물: `{out}` (장면 PNG, banner/ 배너 그림 열두 장)', '']
    (out / 'operations.md').write_text('\n'.join(lines), encoding='utf-8')


def main():
    parser = argparse.ArgumentParser(description='Capture and measure the Mongdol landing page')
    parser.add_argument('--site', required=True, type=Path)
    parser.add_argument('--out', required=True, type=Path)
    parser.add_argument('--before', action='store_true', help='record failures to <out>/before.md and exit 0 only if some check fails')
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
            suites = [banner_checks.run(browser, url, args.site, args.out), page_checks.run(browser, url, args.site), *revisions.run(browser, url, args.out), site3.run(browser, url, args.site, args.out), header_checks.run(browser, url, args.out), og_checks.run(browser, url, args.site, args.out), making_checks.run(browser, url, args.out)]
            scene_checks = Checks('장면')
            scenes(browser, url, args.out, scene_checks)
            flow = Checks('조작')
            flow.run('조작 흐름', lambda: interaction(browser, url, args.out))
            flow.run('색상', lambda: colors(browser, url, args.out))
            for theme in ('light', 'dark'):
                flow.run(f'노란 고리 없음 {theme}', lambda: cell_ring(browser, url, args.out, theme))
            suites += [scene_checks, flow]
            browser.close()
            browser = playwright.chromium.launch(ignore_default_args=['--hide-scrollbars'])
            suites.append(header_checks.scrollbar_run(browser, url))
            browser.close()
    finally:
        server.shutdown()
        server.server_close()
        thread.join()
    failures = [failure for suite in suites for failure in suite.failures]
    if args.before:
        commit = subprocess.run(['git', '-C', str(ROOT), 'rev-parse', '--short', 'HEAD'], capture_output=True, text=True, check=True).stdout.strip()
        lines = ['## 구현 전 실패', '', f'고치기 전 코드({commit})에서 화면 검사 {len(failures)}건이 실패했다.', '']
        (args.out / 'before.md').write_text('\n'.join(lines + [f'- {failure}' for failure in failures]) + '\n', encoding='utf-8')
        print(f'구현 전 실패 {len(failures)}건 기록: {args.out / "before.md"}')
        sys.exit(0 if failures else 1)
    operations(args.out, suites, ' '.join(sys.argv))
    assert not failures, '\n'.join(failures)
    print('화면 검사 통과: 3폭 2테마 장면, 배너 열두 장과 폭별 글자 크기, 가변 행을 더한 10×9 표, 직접 살펴보기, 만든 방법, 조작, 공유 미리보기 그림')


if __name__ == '__main__':
    main()
