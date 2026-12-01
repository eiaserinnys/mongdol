import os
import zipfile
from pathlib import Path

import numpy as np
from fontTools.ttLib import TTFont
from PIL import Image, ImageChops, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
DIST = Path(os.environ.get('MONGDOL_DIST', ROOT / 'dist'))
STYLES = ('Thin', 'ExtraLight', 'Light', 'Regular', 'Medium', 'SemiBold', 'Bold', 'ExtraBold', 'Black')
ROUNDNESS = (0, 13, 25, 38, 50, 63, 75, 88, 100)
WEIGHTS = tuple(range(100, 1000, 100))
# W100 몽돌 ROND 0에서 렌더러 반올림 차이가 약 2.2% 남는다
WEIGHT_RENDER_TOLERANCE = .03


def filename(style, rond):
    return f'Mongdol-{style}.ttf' if rond == 100 else f'Mongdol-R{rond}-{style}.ttf'


def render(path, text, weight=None, rond=None):
    font = ImageFont.truetype(str(path), 160)
    if weight is not None:
        font.set_variation_by_axes([weight] if rond is None else [weight, rond])
    image = Image.new('1', (400, 220))
    ImageDraw.Draw(image).text((10, 10), text, font=font, fill=1)
    return image.convert('L')


def render_gray(path, text, axes):
    font = ImageFont.truetype(str(path), 160)
    font.set_variation_by_axes(axes)
    image = Image.new('L', (400, 220))
    ImageDraw.Draw(image).text((10, 10), text, font=font, fill=255)
    return np.asarray(image).astype(int)


def test_static_names_and_images():
    pairs, ps_names = set(), set()
    variable = DIST / 'MongdolVariable.ttf'
    for weight, style in zip(range(100, 1000, 100), STYLES):
        for rond in ROUNDNESS:
            path = DIST / filename(style, rond)
            family = 'Mongdol' if rond == 100 else f'Mongdol R{rond}'
            ps = f'Mongdol-{style}' if rond == 100 else f'MongdolR{rond}-{style}'
            with TTFont(path) as font:
                assert 'fvar' not in font and font['OS/2'].usWeightClass == weight
                names = font['name']
                values = {i: names.getDebugName(i) for i in (1, 2, 4, 6, 16, 17)}
                assert values == {1: family if style in ('Regular', 'Bold') else f'{family} {style}',
                                  2: style if style in ('Regular', 'Bold') else 'Regular',
                                  4: family if style == 'Regular' else f'{family} {style}',
                                  6: ps, 16: family, 17: style}
                assert names.getName(16, 3, 1, 0x0412).toUnicode() == ('몽돌' if rond == 100 else f'몽돌 R{rond}')
                pairs.add((values[16], values[17])); ps_names.add(values[6])
            for text in ('몽돌', 'Ag'):
                a, b = render(path, text), render(variable, text, weight, rond)
                difference = np.asarray(ImageChops.difference(a, b)) > 0
                ink = np.asarray(b) > 0
                assert difference.sum() <= ink.sum() * .02, (style, rond, text, difference.sum(), ink.sum())
        assert ImageChops.difference(render(DIST / filename(style, 0), '몽돌Ag'), render(DIST / filename(style, 100), '몽돌Ag')).getbbox()
    assert len(pairs) == len(ps_names) == 81


def test_all_zip():
    expected = {'MongdolVariable.ttf', 'OFL.txt'} | {filename(style, rond) for style in STYLES for rond in ROUNDNESS}
    expected |= {f'MongdolVariable-R{rond}.ttf' for rond in ROUNDNESS}
    expected |= {f'MongdolVariable-W{weight}.ttf' for weight in WEIGHTS}
    with zipfile.ZipFile(DIST / 'Mongdol-All.zip') as archive:
        assert set(archive.namelist()) == expected


def test_roundness_variable_fonts():
    variable = DIST / 'MongdolVariable.ttf'
    families = set()
    with TTFont(variable) as font:
        families.add(font['name'].getDebugName(16))
    for rond in ROUNDNESS:
        path = DIST / f'MongdolVariable-R{rond}.ttf'
        with TTFont(path) as font:
            axis, = font['fvar'].axes
            assert (axis.axisTag, axis.minValue, axis.maxValue) == ('wght', 45, 930)
            assert [font['name'].getDebugName(instance.subfamilyNameID) for instance in font['fvar'].instances] == list(STYLES)
            family = font['name'].getDebugName(16)
            assert family == f'Mongdol R{rond} Variable'
            assert font['name'].getName(16, 3, 1, 0x0412).toUnicode() == f'몽돌 R{rond} Variable'
            assert font['name'].getDebugName(6) == f'MongdolR{rond}Variable-Regular'
            families.add(family)
        for weight in (100, 400, 930):
            a, b = render(path, '몽돌', weight), render(variable, '몽돌', weight, rond)
            difference = np.asarray(ImageChops.difference(a, b)) > 0
            ink = np.asarray(b) > 0
            assert difference.sum() <= ink.sum() * .02, (rond, weight, difference.sum(), ink.sum())
    assert len(families) == 10


def test_weight_variable_fonts():
    variable = DIST / 'MongdolVariable.ttf'
    families = set()
    with TTFont(variable) as font:
        families.add(font['name'].getDebugName(16))
    for rond in ROUNDNESS:
        with TTFont(DIST / f'MongdolVariable-R{rond}.ttf') as font:
            families.add(font['name'].getDebugName(16))
    for weight in WEIGHTS:
        path = DIST / f'MongdolVariable-W{weight}.ttf'
        with TTFont(path) as font:
            axis, = font['fvar'].axes
            assert (axis.axisTag, axis.minValue, axis.maxValue) == ('ROND', 0, 100)
            assert font['OS/2'].usWeightClass == weight
            instances = font['fvar'].instances
            assert [instance.coordinates for instance in instances] == [{'ROND': rond} for rond in ROUNDNESS]
            assert [font['name'].getDebugName(instance.subfamilyNameID) for instance in instances] == [f'R{rond}' for rond in ROUNDNESS]
            assert [font['name'].getDebugName(instance.postscriptNameID) for instance in instances] == [f'MongdolW{weight}Variable-R{rond}' for rond in ROUNDNESS]
            family = font['name'].getDebugName(16)
            assert family == f'Mongdol W{weight} Variable'
            assert font['name'].getName(16, 3, 1, 0x0412).toUnicode() == f'몽돌 W{weight} Variable'
            assert font['name'].getDebugName(6) == f'MongdolW{weight}Variable-Regular'
            families.add(family)
        for rond in (0, 50, 100):
            for text in ('몽돌', 'Ag'):
                a = render_gray(path, text, [rond])
                b = render_gray(variable, text, [weight, rond])
                assert np.abs(a - b).sum() <= b.sum() * WEIGHT_RENDER_TOLERANCE, (weight, rond, text)
        for rond, other in ((0, 100), (100, 0)):
            near = far = 0
            for text in ('몽돌', 'Ag'):
                a = render_gray(path, text, [rond])
                near += np.abs(a - render_gray(variable, text, [weight, rond])).sum()
                far += np.abs(a - render_gray(variable, text, [weight, other])).sum()
            assert near < far, (weight, rond, near, far)
    assert len(families) == 19
