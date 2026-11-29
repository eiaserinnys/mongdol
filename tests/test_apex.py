import sys
from itertools import accumulate
from pathlib import Path

import pathops
import pytest
from fontTools.ttLib import TTFont

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import pipe
from apex import encoded, sharp_vertices
from common import PRET_VF, WEIGHTS
from full_cache import prepare_source
from union import pathops_union, ref_points, to_path


@pytest.fixture(scope="module")
def apex_glyphs(tmp_path_factory):
    source = Path(PRET_VF)
    assert source.is_file(), "Run scripts/fetch_source.py first"
    directory = tmp_path_factory.mktemp("apex")
    prepare_source(source, directory)
    pipe.load_rounding_fonts(directory, source)
    with TTFont(source) as font:
        cmap = font.getBestCmap()
    return {ch: (pipe._one((ch, cmap[ord(ch)], "한글"))["out"],
                 {w: pipe.glyph_points(pipe._FONTS[w], cmap[ord(ch)]) for w in WEIGHTS})
            for ch in "웃굿꿋스있것"}


def test_no_exposed_sharp_vertices(apex_glyphs):
    hits = {(ch, w): points for ch, (out, _) in apex_glyphs.items()
            for w in (930, 400)
            if (points := sharp_vertices(out[w, 100]))}
    assert not hits, hits


def test_sharp_fill_matches_source(apex_glyphs):
    for ch, (out, source) in apex_glyphs.items():
        for w in WEIGHTS:
            delta = pathops.op(to_path(out[w, 0]), to_path(source[w]), pathops.PathOp.XOR)
            assert abs(delta.area) < .01, (ch, w, delta.area)


def blend(regular, heavy, weight):
    share = (weight - 400) / (930 - 400)
    return [[[x + (u - x) * share, y + (v - y) * share, on] for (x, y, on), (u, v, _) in zip(c, d, strict=True)]
            for c, d in zip(regular, heavy, strict=True)]


def rounded_instance(out, weight):
    return blend(encoded(out[400, 100]), encoded(out[930, 100]), weight)


def lowest_union_contour(contours):
    united = ref_points(pathops_union(contours))
    return min(united, key=lambda contour: min(y for _, y, _ in contour))


def top_profile(contours, box):
    x0, y0, x1, y1 = box
    shape = to_path(contours)
    heights = []
    for x in range(round(x0) + 1, round(x1)):
        column = to_path([[[x - .5, y0, 1], [x + .5, y0, 1], [x + .5, y1, 1], [x - .5, y1, 1]]])
        bounds = pathops.op(shape, column, pathops.PathOp.INTERSECTION).bounds
        heights.append(bounds[3] if bounds[2] > bounds[0] else y0)
    return heights


def deepest_dip(heights):
    left = list(accumulate(heights, max))
    right = list(accumulate(reversed(heights), max))[::-1]
    return max(min(a, b) - h for a, b, h in zip(left, right, heights))


@pytest.mark.parametrize("weight", (930, 700))
def test_overlapping_apex_keeps_one_top_edge(apex_glyphs, weight):
    out, source = apex_glyphs["꿋"]
    apex = lowest_union_contour(blend(source[400], source[930], weight))
    top = max(y for _, y, _ in apex)
    xs = [x for x, y, _ in apex if abs(y - top) < .5]
    box = (min(xs), min(y for _, y, _ in apex), max(xs), top + 1)
    dip = deepest_dip(top_profile(rounded_instance(out, weight), box))
    assert dip <= 3, ("꿋", weight, box, round(dip, 2))


@pytest.fixture(scope="module")
def joint_glyphs(apex_glyphs):
    with TTFont(PRET_VF) as font:
        cmap = font.getBestCmap()
    return {ch: pipe._one((ch, cmap[ord(ch)], "한글"))["out"] for ch in "나띡곡"}


@pytest.mark.parametrize("ch, weight", (("나", 930), ("띡", 930), ("곡", 930), ("나", 700)))
def test_joined_strokes_have_no_sharp_vertices(joint_glyphs, ch, weight):
    hits = sharp_vertices(rounded_instance(joint_glyphs[ch], weight))
    assert not hits, (ch, weight, hits)
