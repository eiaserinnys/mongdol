import io
from urllib.parse import urljoin, urlparse

from PIL import Image

from banner_checks import BANNER_ALT
from measurements import Checks, new_page

OG_SIZE = (1200, 630)
OG_META = {
    'og:image': 'https://mongdol.eiaserinnys.me/og.png',
    'og:image:type': 'image/png',
    'og:image:width': str(OG_SIZE[0]),
    'og:image:height': str(OG_SIZE[1]),
    'og:image:alt': BANNER_ALT,
    'og:type': 'website',
    'og:url': 'https://mongdol.eiaserinnys.me/',
    'twitter:card': 'summary_large_image',
}
OG_SHOTS = ('og-original.png', 'og-500.png', 'og-square-200.png', 'og-vs-banner-1440-light.png')
META_JS = '''() => Object.fromEntries([...document.head.querySelectorAll('meta[property], meta[name]')]
  .map(el => [el.getAttribute('property') || el.getAttribute('name'), el.getAttribute('content')]))'''


def run(browser, url, site, out):
    checks = Checks('미리보기')

    def meta():
        page = new_page(browser, viewport={'width': 1440, 'height': 900}, color_scheme='light')
        page.goto(url, wait_until='load')
        values = page.evaluate(META_JS)
        page.close()
        shown = {key: values.get(key) for key in OG_META}
        assert shown == OG_META, shown

    def served():
        page = new_page(browser)
        response = page.request.get(urljoin(url, urlparse(OG_META['og:image']).path))
        body = response.body()
        page.close()
        assert response.status == 200, response.status
        assert response.headers['content-type'] == 'image/png', response.headers['content-type']
        with Image.open(io.BytesIO(body)) as image:
            assert image.size == OG_SIZE, image.size
        checks.notes.append(f'og.png: {len(body)} bytes, {OG_SIZE[0]}×{OG_SIZE[1]}, 로컬 서버 응답 200 image/png')

    def shots():
        for name in OG_SHOTS:
            (out / name).unlink(missing_ok=True)
        with Image.open(site / 'og.png') as source:
            image = source.convert('RGB')
        image.save(out / OG_SHOTS[0])
        width, height = image.size
        image.resize((500, round(height * 500 / width)), Image.Resampling.LANCZOS).save(out / OG_SHOTS[1])
        left = (width - height) // 2
        image.crop((left, 0, left + height, height)).resize((200, 200), Image.Resampling.LANCZOS).save(out / OG_SHOTS[2])
        page = new_page(browser, viewport={'width': 1440, 'height': 900}, color_scheme='light')
        page.goto(url, wait_until='networkidle')
        background = page.evaluate("getComputedStyle(document.documentElement).getPropertyValue('--bg').trim()")
        banner = Image.open(io.BytesIO(page.locator('.banner').screenshot())).convert('RGB')
        page.close()
        gap = 40
        pair = Image.new('RGB', (max(banner.width, width), banner.height + gap + height), background)
        pair.paste(banner, ((pair.width - banner.width) // 2, 0))
        pair.paste(image, ((pair.width - width) // 2, banner.height + gap))
        pair.save(out / OG_SHOTS[3])
        checks.notes.append(f'{OG_SHOTS[3]}: 위는 1440 밝은 첫 화면 배너({banner.width}×{banner.height}), 아래는 og.png 원본. '
                            f'{OG_SHOTS[1]}은 폭 500 축소, {OG_SHOTS[2]}는 가운데 {height}×{height}를 200×200으로 축소')

    for name, operation in (('메타 태그', meta), ('그림 응답', served), ('비교 그림', shots)):
        checks.run(name, operation)
    return checks
