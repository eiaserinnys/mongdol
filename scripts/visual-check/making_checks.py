import io

import numpy as np
from PIL import Image

from measurements import Checks, layout_problems, new_page

URL = 'https://seosoyoung.eiaserinnys.me/posts/mongdol-rounded-font-making/'
LINES = ['몽돌은 Pretendard 한글에서 겹쳐 그려진 획 조각을 먼저 한 덩어리로 합친 다음, 모서리를 둥글게 깎아 만들었습니다.',
         '자세한 과정은 서소영의 서재에 적어 두었습니다.']
FIGURE_LABEL = "겹쳐 그린 획 조각, 한 덩어리로 합친 모양, 모서리를 둥글게 깎은 모양으로 이어지는 '돌' 자"
THEMES = ('light', 'dark')
WIDTHS = (1440, 768, 390, 360)
STROKE_PX = 2
PAINT = (('.making-piece', '겹친 조각', 'accent', 'accent'), ('.making-merged', '합친 모양', 'surface', 'accent'),
         ('.making-round', '둥글게 깎은 글자', 'ink', None), ('.making-arrow', '화살표', 'muted', None))
GEOMETRY_JS = '''() => {
  const box = el => { const r = el.getBoundingClientRect(); return {left: r.left, right: r.right, top: r.top + scrollY, bottom: r.bottom + scrollY, width: r.width, height: r.height}; };
  const section = document.querySelector('#making'), figure = section.querySelector('svg');
  return {order: [...document.querySelectorAll('main > section')].map(el => el.id || el.className),
          before: box(document.querySelector('#try')), section: box(section), after: box(document.querySelector('#use')),
          column: box(section.querySelector('.section-head')), neighbor: box(document.querySelector('#try h2')), figure: box(figure),
          panels: [...figure.querySelectorAll('.making-panel')].map(box), arrows: [...figure.querySelectorAll('.making-arrow')].map(box),
          texts: figure.querySelectorAll('text').length, overflow: document.documentElement.scrollWidth - innerWidth};
}'''
STYLE_JS = '''els => els.map(el => { const s = getComputedStyle(el);
  return {fill: s.fill, stroke: s.stroke, width: s.strokeWidth, effect: s.vectorEffect, opacity: Number(s.fillOpacity)}; })'''
SAMPLE_JS = '''() => {
  const figure = document.querySelector('#making svg');
  const around = [[0, 0], [-3, 0], [3, 0], [0, -3], [0, 3], [-3, -3], [3, 3], [-3, 3], [3, -3]];
  const covering = (shapes, x, y) => shapes.filter(el => el.isPointInFill(new DOMPoint(x, y).matrixTransform(el.getScreenCTM().inverse()))).length;
  const find = (selector, count) => {
    const shapes = [...figure.querySelectorAll(selector)], area = shapes[0].closest('.making-panel').getBoundingClientRect();
    for (let y = Math.floor(area.top) + .5; y < area.bottom; y++)
      for (let x = Math.floor(area.left) + .5; x < area.right; x++)
        if (around.every(([dx, dy]) => covering(shapes, x + dx, y + dy) === count)) return [x, y];
    return null;
  };
  return {single: find('.making-piece', 1), overlap: find('.making-piece', 2), merged: find('.making-merged', 1), round: find('.making-round', 1)};
}'''


def open_page(browser, url, width, theme):
    page = new_page(browser, viewport={'width': width, 'height': 900}, color_scheme=theme)
    page.goto(url, wait_until='networkidle')
    assert page.locator('#making svg').count() == 1, '#making 안의 그림이 없음'
    return page


def token_colors(page, names):
    return page.evaluate('''names => Object.fromEntries(names.map(name => {
      const probe = document.createElement('div');
      probe.style.color = getComputedStyle(document.documentElement).getPropertyValue('--' + name);
      document.body.append(probe); const color = getComputedStyle(probe).color; probe.remove();
      return [name, color];
    }))''', names)


def check_geometry(values, width):
    order = values['order']
    assert order[order.index('try'):order.index('use') + 1] == ['try', 'making', 'use'], order
    assert values['before']['bottom'] <= values['section']['top'] + .5 and values['section']['bottom'] <= values['after']['top'] + .5, (width, '절 자리')
    panels, arrows, column, figure = values['panels'], values['arrows'], values['column'], values['figure']
    assert len(panels) == 3 and len(arrows) == 2 and values['texts'] == 0, (width, len(panels), len(arrows), values['texts'])
    for left, arrow, right in zip(panels, arrows, panels[1:]):
        assert left['right'] < arrow['left'] and arrow['right'] < right['left'], (width, '칸과 화살표 순서', left, arrow, right)
        shared = min(left['bottom'], right['bottom']) - max(left['top'], right['top'])
        assert shared >= .9 * min(left['height'], right['height']), (width, '한 줄이 아님', left, right)
        assert max(left['top'], right['top']) < arrow['top'] and arrow['bottom'] < min(left['bottom'], right['bottom']), (width, '화살표 높이', arrow)
    assert figure['left'] >= column['left'] - .5 and figure['right'] <= column['right'] + .5, (width, '글 단보다 넓음', figure, column)
    visible_left = panels[0]['left'] - STROKE_PX / 2
    assert abs(column['left'] - values['neighbor']['left']) <= 1 and abs(visible_left - column['left']) <= 1, (width, '왼쪽 선', visible_left, column['left'])
    assert panels[-1]['right'] <= column['right'] + .5, (width, '셋째 칸이 글 단 밖', panels[-1]['right'], column['right'])
    heights = [panel['height'] for panel in panels]
    assert width != 360 or min(heights) >= 80, (width, '글자 높이', heights)
    assert width != 1440 or max(heights) <= 240, (width, '글자 높이', heights)
    assert values['overflow'] <= 0, (width, '가로 넘침', values['overflow'])


def run(browser, url, out):
    checks = Checks('만든 방법')

    def layout():
        for theme in THEMES:
            for width in WIDTHS:
                page = open_page(browser, url, width, theme)
                assert page.locator('#making h2').inner_text() == '만든 방법'
                assert page.locator('#making p').all_inner_texts() == LINES
                link = page.locator('#making a')
                assert link.count() == 1 and link.inner_text() == '서소영의 서재'
                assert link.get_attribute('href') == URL, link.get_attribute('href')
                assert link.evaluate('el => el.getAttributeNames()') == ['href'], '본문 바깥 링크 꼴이 첫 화면 소개와 다름'
                assert page.get_by_role('img', name=FIGURE_LABEL).count() == 1, '그림 이름이 다름'
                values = page.evaluate(GEOMETRY_JS)
                check_geometry(values, width)
                assert not layout_problems(page), layout_problems(page)
                panels, column = values['panels'], values['column']
                heights = ', '.join(f'{panel["height"]:.0f}' for panel in panels)
                tops = ', '.join(f'{panel["top"]:.1f}' for panel in panels)
                checks.notes.append(f'{width}px {theme}: 칸 글자 높이 {heights}px, 그림 너비 {values["figure"]["width"]:.0f}px, 글 단 너비 {column["width"]:.0f}px, '
                                    f'왼쪽 선(#try 제목 {values["neighbor"]["left"]:.1f}, 이 절 글 단 {column["left"]:.1f}, 첫 칸 선 끝 {panels[0]["left"] - STROKE_PX / 2:.1f}), 칸 위쪽 {tops}')
                if width == 360:
                    page.locator('#weight').focus()
                    page.keyboard.press('Tab')
                    page.screenshot(path=str(out / f'{width}-{theme}-making-link-focus.png'))
                page.close()

    def paint():
        for theme in THEMES:
            for width in WIDTHS:
                page = open_page(browser, url, width, theme)
                tokens = token_colors(page, ['bg', 'surface', 'ink', 'muted', 'accent'])
                for selector, _, fill, stroke in PAINT:
                    styles = page.locator(f'#making {selector}').evaluate_all(STYLE_JS)
                    assert styles, (selector, '그림 요소 없음')
                    for style in styles:
                        assert style['fill'] == tokens[fill], (width, theme, selector, '채움', style['fill'], tokens[fill])
                        assert style['stroke'] == (tokens[stroke] if stroke else 'none'), (width, theme, selector, '선', style['stroke'])
                        assert not stroke or (style['effect'], style['width']) == ('non-scaling-stroke', f'{STROKE_PX}px'), (selector, style)
                        assert (0 < style['opacity'] < .5) == (selector == '.making-piece'), (selector, '반투명', style['opacity'])
                page.evaluate("window.scrollTo(0, document.querySelector('#making svg').getBoundingClientRect().top + scrollY - 160)")
                points = page.evaluate(SAMPLE_JS)
                assert all(points.values()), (width, theme, points)
                pixels = np.asarray(Image.open(io.BytesIO(page.screenshot())).convert('RGB'), dtype=int)
                shown = {name: pixels[int(y), int(x)] for name, (x, y) in points.items()}
                rgb = {name: np.array([int(part) for part in value[4:-1].split(',')]) for name, value in tokens.items()}
                single, overlap = (np.abs(shown[name] - rgb['bg']).max() for name in ('single', 'overlap'))
                assert single >= 20 and overlap - single >= 20, (width, theme, '겹친 곳이 진하지 않음', single, overlap)
                assert np.abs(shown['merged'] - rgb['surface']).max() <= 3, (width, theme, '합친 모양 화소', shown['merged'])
                assert np.abs(shown['round'] - rgb['ink']).max() <= 3, (width, theme, '둥근 글자 화소', shown['round'])
                if width in (1440, 360):
                    checks.notes.append(f'{width}px {theme}: 화소가 --bg에서 떨어진 정도는 조각 하나 {single}, 겹친 곳 {overlap}(0~255)')
                page.close()

    def resize():
        page = open_page(browser, url, 1440, 'light')
        wide = page.evaluate(GEOMETRY_JS)
        check_geometry(wide, 1440)
        page.set_viewport_size({'width': 360, 'height': 900})
        check_geometry(page.evaluate(GEOMETRY_JS), 360)
        page.set_viewport_size({'width': 1440, 'height': 900})
        assert page.evaluate(GEOMETRY_JS)['panels'] == wide['panels'], '넓혔다 되돌린 뒤 칸 자리가 다름'
        page.close()

    for name, operation in (('자리와 세 칸', layout), ('토큰 색과 겹침', paint), ('창 크기', resize)):
        checks.run(name, operation)
    checks.notes.append('색 대응(채움, 선): ' + ', '.join(
        f'{label} --{fill}, {"--" + stroke if stroke else "선 없음"}' for _, label, fill, stroke in PAINT) + f'. 겹친 조각의 채움은 반투명이고 선 두께는 {STROKE_PX}px 고정')
    return checks
