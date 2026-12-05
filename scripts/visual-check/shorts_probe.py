import os
from pathlib import Path


def scenario(probe):
    site = os.environ.get('MONGDOL_SITE')
    local_url = probe.serve(Path(site)) if site else None
    probe.context_options(locale='ko-KR', reduced_motion='reduce')

    def visit(page, ctx):
        page.goto(local_url or ctx['base_url'], wait_until='networkidle')
        page.locator('.shorts').scroll_into_view_if_needed()

    def reflect_modal_inertness(page):
        page.evaluate("""() => {
            document.querySelectorAll('body > header, body > footer, main > :not(dialog)').forEach(el => el.inert = true);
        }""")

    def first(page, ctx):
        visit(page, ctx)
        assert page.locator('.shorts img').is_visible()
        return page.locator('.hero')

    def opened(page, ctx):
        visit(page, ctx)
        page.locator('.shorts').click()
        page.wait_for_function("!document.querySelector('.shorts-dialog video').paused")
        assert page.locator('.shorts-close').evaluate('el => el === document.activeElement')
        page.screenshot(path=str(ctx['out'] / f"modal-{ctx['width']}-{ctx['theme']}.png"))
        reflect_modal_inertness(page)
        return page.locator('.shorts-dialog')

    def loading(page, ctx):
        held = []
        page.route('**/shorts/mongdol-shorts.mp4', lambda route: held.append(route))
        visit(page, ctx)
        page.locator('.shorts').click()
        video = page.locator('.shorts-dialog video')
        assert video.is_visible() and video.evaluate('el => el.readyState === 0 && !!el.poster')
        reflect_modal_inertness(page)
        return page.locator('.shorts-dialog')

    def error(page, ctx):
        page.route('**/shorts/mongdol-shorts.mp4', lambda route: route.fulfill(status=204, body=''))
        visit(page, ctx)
        page.locator('.shorts').click()
        page.locator('.shorts-error').wait_for(state='visible')
        assert page.locator('.shorts-dialog video').is_hidden()
        assert page.get_by_role('link', name='유튜브에서 보기').is_visible()
        reflect_modal_inertness(page)
        return page.locator('.shorts-dialog')

    def focus(page, ctx):
        visit(page, ctx)
        card = page.locator('.shorts')
        card.click()
        assert page.locator('.shorts-close').evaluate('el => el === document.activeElement')
        page.locator('.shorts-close').click()
        assert card.evaluate('el => el === document.activeElement')
        return page.locator('.hero')

    def keyboard(page, ctx):
        visit(page, ctx)
        card = page.locator('.shorts')
        card.focus()
        page.keyboard.press('Enter')
        assert page.locator('.shorts-close').evaluate('el => el === document.activeElement')
        page.keyboard.press('Tab')
        assert page.evaluate("document.activeElement === document.body || document.querySelector('.shorts-dialog').contains(document.activeElement)")
        page.keyboard.press('Escape')
        assert not page.locator('.shorts-dialog').evaluate('el => el.open')
        assert card.evaluate('el => el === document.activeElement')
        return page.locator('.hero')

    def narrow(page, ctx):
        page.set_viewport_size({'width': 360, 'height': 1000})
        visit(page, ctx)
        card = page.locator('.shorts').bounding_box()
        actions = page.locator('.actions').bounding_box()
        assert card['y'] >= actions['y'] + actions['height']
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
        return page.locator('.hero')

    def resize(page, ctx):
        visit(page, ctx)
        page.locator('.shorts').click()
        for width in (390, 1440):
            page.set_viewport_size({'width': width, 'height': 1000})
            rect = page.locator('.shorts-dialog').bounding_box()
            content = page.locator('html').bounding_box()
            assert abs(rect['x'] + rect['width'] / 2 - content['x'] - content['width'] / 2) <= 1
            assert rect['width'] <= width and rect['height'] <= 1000
        reflect_modal_inertness(page)
        return page.locator('.shorts-dialog')

    for name, state in (('first', first), ('opened', opened), ('loading', loading), ('error', error),
                        ('focus', focus), ('keyboard', keyboard), ('narrow', narrow), ('resize', resize)):
        probe.state(name, state, widths=[1440, 390], themes=['light', 'dark'])
