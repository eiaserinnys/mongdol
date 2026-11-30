from itertools import combinations

import pathops
from fontTools.ttLib import TTFont
from fontTools.ttLib.removeOverlaps import removeOverlaps
from fontTools.varLib.instancer import OverlapMode, instantiateVariableFont, setRibbiBits

from full_metadata import set_style_names
from pipe import glyph_points
from union import to_path


def has_overlap(contours):
    paths = []
    for contour in contours:
        path = to_path([contour])
        area = -path.area if path.clockwise else path.area
        if area:
            paths.append((path, area, path.bounds))
    parents = {}
    for (i, (a, a_area, ab)), (j, (b, b_area, bb)) in combinations(enumerate(paths), 2):
        if ab[2] <= bb[0] or bb[2] <= ab[0] or ab[3] <= bb[1] or bb[3] <= ab[1]:
            continue
        intersection = abs(pathops.op(a, b, pathops.PathOp.INTERSECTION).area)
        if intersection < 1e-3:
            continue
        smaller, larger = (i, j) if abs(a_area) <= abs(b_area) else (j, i)
        inner, outer = paths[smaller][0], paths[larger][0]
        if abs(pathops.op(inner, outer, pathops.PathOp.DIFFERENCE).area) > 1e-3:
            return True
        if abs(abs(a_area) - abs(b_area)) < 1e-3:
            return True
        if smaller not in parents or abs(paths[larger][1]) < abs(paths[parents[smaller]][1]):
            parents[smaller] = larger
    return any(paths[child][1] * paths[parent][1] > 0 for child, parent in parents.items())


def overlapping_glyphs(font):
    return [name for name in font.getGlyphOrder() if has_overlap(glyph_points(font, name))]


def export_static(variable, out, style, weight, rond):
    name = f'Mongdol-{style}.ttf' if rond == 100 else f'Mongdol-R{rond}-{style}.ttf'
    path = out / name
    with TTFont(variable, recalcTimestamp=False) as font:
        instantiateVariableFont(font, {'wght': weight, 'ROND': rond}, inplace=True, overlap=OverlapMode.REMOVE)
        set_style_names(font, style, rond)
        setRibbiBits(font)
        font.save(path)
    with TTFont(path, recalcTimestamp=False) as font:
        residual = overlapping_glyphs(font)
        if residual:
            removeOverlaps(font, glyphNames=residual)
            font.save(path)
    print(f'{name}: {len(residual)} glyphs cleaned after integer encoding', flush=True)
