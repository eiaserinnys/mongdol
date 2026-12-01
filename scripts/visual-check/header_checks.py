from measurements import Checks, new_page


def scrollbar_run(browser, url):
    checks = Checks('스크롤바')

    def visible_scrollbar():
        for theme in ('light', 'dark'):
            for width in (360, 390, 430, 768, 1024, 1440, 1920):
                page = new_page(browser, viewport={'width': width, 'height': 900}, color_scheme=theme)
                page.goto(url, wait_until='networkidle')
                values = page.evaluate('''() => {
                  const root = document.documentElement;
                  window.scrollTo(400, (root.scrollHeight - innerHeight) / 2);
                  return {overflow: root.scrollWidth - root.clientWidth, x: scrollX,
                          scrollbar: innerWidth - root.clientWidth};
                }''')
                assert values['scrollbar'] > 0 and values['overflow'] == 0 and values['x'] == 0, (width, theme, values)
                for fraction in (.5, 1):
                    page.evaluate('(fraction) => window.scrollTo(0, (document.documentElement.scrollHeight - innerHeight) * fraction)', fraction)
                    result = page.evaluate('''() => {
                      const root = document.documentElement, header = document.querySelector('.header-bar');
                      const rect = header.getBoundingClientRect(), probe = document.createElement('div');
                      probe.style.backgroundColor = getComputedStyle(root).getPropertyValue('--bg');
                      document.body.append(probe); const bg = getComputedStyle(probe).backgroundColor; probe.remove();
                      const points = [2, root.clientWidth / 2, root.clientWidth - 2].map(x => {
                        const el = document.elementFromPoint(x, rect.top + rect.height / 2);
                        return !!el && header.contains(el);
                      });
                      return {top: rect.top, points, color: getComputedStyle(header).backgroundColor, bg};
                    }''')
                    assert abs(result['top']) <= .5 and all(result['points']) and result['color'] == result['bg'], (width, theme, result)
                page.close()

    checks.run('가로 넘침과 고정 머리', visible_scrollbar)
    return checks


def run(browser, url, out):
    checks = Checks('머리 바')

    def sticky():
        for theme in ('light', 'dark'):
            for width in (360, 390, 430, 768, 1440, 1920):
                page = new_page(browser, viewport={'width': width, 'height': 900}, color_scheme=theme)
                page.goto(url, wait_until='networkidle')

                def measure():
                    result = page.evaluate('''() => {
                      const header = document.querySelector('.header-bar'), rect = header.getBoundingClientRect();
                      const probe = document.createElement('div');
                      probe.style.backgroundColor = getComputedStyle(document.documentElement).getPropertyValue('--bg');
                      document.body.append(probe); const bg = getComputedStyle(probe).backgroundColor; probe.remove();
                      const width = document.documentElement.clientWidth;
                      const points = [2, width / 2, width - 2].map(x => {
                        const el = document.elementFromPoint(x, rect.top + rect.height / 2);
                        return !!el && header.contains(el);
                      });
                      return {top: rect.top, bottom: rect.bottom, points, color:getComputedStyle(header).backgroundColor, bg};
                    }''')
                    assert abs(result['top']) <= .5 and all(result['points']) and result['color'] == result['bg'], (width, theme, result)

                for fraction in (.5, 1):
                    page.evaluate('(fraction) => window.scrollTo(0, (document.documentElement.scrollHeight - innerHeight) * fraction)', fraction)
                    measure()
                    if fraction == .5 and width in (390, 1440):
                        page.screenshot(path=str(out / f'{width}-{theme}-sticky-mid.png'))
                if width == 360:
                    page.locator('.download-table-wrap').scroll_into_view_if_needed()
                    page.evaluate("window.scrollBy(0, document.querySelector('.download-table-wrap').getBoundingClientRect().top - 30)")
                    page.locator('.download-table-wrap').evaluate('el => el.scrollLeft = el.scrollWidth')
                    measure()
                page.close()

    def navigation():
        for width in (360, 768, 1440, 1920):
            page = new_page(browser, viewport={'width': width, 'height': 900})
            page.goto(url, wait_until='networkidle')
            for link in page.locator('.header nav a').all():
                target = link.get_attribute('href')
                link.click()
                heading = page.locator(f'{target} h2').bounding_box()
                bottom = page.locator('.header-bar').bounding_box()['height']
                assert heading['y'] >= bottom - .5, (width, target, heading['y'], bottom)
            for selector in ('#try-text', '#copy-css', '.download-table tbody td a'):
                page.evaluate('window.scrollTo(0, 0)')
                target = page.locator(selector).first
                target.focus()
                assert target.bounding_box()['y'] >= page.locator('.header-bar').bounding_box()['height'] - .5, (width, selector)
            for previous, selector in (('.glyph:last-child', '#try-text'), ('#weight', '#making a'), ('#making a', '#copy-css')):
                page.locator(previous).focus()
                page.keyboard.press('Tab')
                target = page.locator(selector)
                assert target.evaluate('el => document.activeElement === el'), (width, selector, 'Tab 초점')
                assert target.bounding_box()['y'] >= page.locator('.header-bar').bounding_box()['height'] - .5, (width, selector, '가려진 초점')
            page.close()

    checks.run('스크롤과 배경', sticky)
    checks.run('메뉴와 초점', navigation)
    return checks
