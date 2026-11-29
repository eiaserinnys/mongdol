import math
import sys
from itertools import accumulate
from pathlib import Path

import pathops
import pytest
from fontTools.ttLib import TTFont

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import pipe
from apex import encoded, sharp_vertices
from common import MIN_CORNER_ANGLE, PRET_VF, WEIGHTS
from full_cache import prepare_source
from geom import unit
from union import pathops_union, ref_points, segments, to_path


@pytest.fixture(scope="module")
def apex_glyphs(tmp_path_factory):
    source = Path(PRET_VF)
    assert source.is_file(), "Run scripts/fetch_source.py first"
    directory = tmp_path_factory.mktemp("apex")
    prepare_source(source, directory)
    pipe.load_rounding_fonts(directory, source)
    with TTFont(source) as font:
        cmap = font.getBestCmap()
    return {ch: (pipe._one((ch, cmap[ord(ch)], "한글")),
                 {w: pipe.glyph_points(pipe._FONTS[w], cmap[ord(ch)]) for w in WEIGHTS})
            for ch in "웃굿꿋스있것끗쬿"}


def test_no_exposed_sharp_vertices(apex_glyphs):
    hits = {(ch, w): points for ch, (result, _) in apex_glyphs.items()
            for w in (930, 400)
            if (points := sharp_vertices(result["out"][w, 100]))}
    assert not hits, hits


def test_sharp_fill_matches_source(apex_glyphs):
    for ch, (result, source) in apex_glyphs.items():
        for w in WEIGHTS:
            delta = pathops.op(to_path(result["out"][w, 0]), to_path(source[w]), pathops.PathOp.XOR)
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


def apex_box(source, weight):
    apex = lowest_union_contour(blend(source[400], source[930], weight))
    top = max(y for _, y, _ in apex)
    xs = [x for x, y, _ in apex if abs(y - top) < .5]
    return min(xs), min(y for _, y, _ in apex), max(xs), top + 1


@pytest.mark.parametrize("weight", (930, 700))
def test_overlapping_apex_keeps_one_top_edge(apex_glyphs, weight):
    result, source = apex_glyphs["꿋"]
    box = apex_box(source, weight)
    dip = deepest_dip(top_profile(rounded_instance(result["out"], weight), box))
    assert dip <= 3, ("꿋", weight, box, round(dip, 2))


def direction(a, b):
    return unit(b[0] - a[0], b[1] - a[1])


def turn(u, v):
    return math.atan2(u[0] * v[1] - u[1] * v[0], u[0] * v[0] + u[1] * v[1])


def equivalent_radius(run, angle):
    (start, first, _), (_, last, end) = run[0], run[-1]
    incoming, outgoing = direction(start, first), direction(last, end)
    cross = incoming[0] * outgoing[1] - incoming[1] * outgoing[0]
    if abs(cross) < 1e-3:
        return abs((end[0] - start[0]) * incoming[1] - (end[1] - start[1]) * incoming[0]) / 2
    t = ((end[0] - start[0]) * outgoing[1] - (end[1] - start[1]) * outgoing[0]) / cross
    vertex = (start[0] + incoming[0] * t, start[1] + incoming[1] * t)
    return (math.dist(start, vertex) + math.dist(end, vertex)) / 2 / math.tan(angle / 2)


def union_corners(contours, box):
    x0, y0, x1, y1 = box
    corner, smooth = math.radians(MIN_CORNER_ANGLE), math.radians(3)

    def inside(point):
        return x0 - .5 <= point[0] <= x1 + .5 and y0 - .5 <= point[1] <= y1 + .5

    for contour in segments(ref_points(pathops_union(contours))):
        parts = [part for part in contour if math.dist(part[0], part[2]) > 1e-6]
        n = len(parts)
        kinks = [turn(direction(parts[j - 1][1] or parts[j - 1][0], parts[j - 1][2]),
                      direction(parts[j][0], parts[j][1] or parts[j][2])) for j in range(n)]
        for j in range(n):
            if kinks[j] >= corner and inside(parts[j][0]):
                yield parts[j][0], 0.0
            if parts[j][1] is None or (parts[j - 1][1] is not None and abs(kinks[j]) < smooth):
                continue
            run = [parts[j]]
            while len(run) < n and parts[(j + len(run)) % n][1] is not None \
                    and abs(kinks[(j + len(run)) % n]) < smooth:
                run.append(parts[(j + len(run)) % n])
            angle = sum(turn(direction(s, c), direction(c, e)) for s, c, e in run) + \
                sum(kinks[(j + i) % n] for i in range(1, len(run)))
            if angle >= corner and all(inside(p) for part in run for p in part):
                yield [(a + b) / 2 for a, b in zip(run[0][0], run[-1][2])], equivalent_radius(run, angle)


def corner_targets(records, weight):
    share = (weight - 400) / (930 - 400)
    rows = {(r["w"], r["ci"], r["k"]): r for r in records if r["convex"] and r["rt"] > 0}
    return [([a + (b - a) * share for a, b in zip(rows[400, ci, k]["v"], heavy["v"])],
             rows[400, ci, k]["rt"] + (heavy["rt"] - rows[400, ci, k]["rt"]) * share)
            for (w, ci, k), heavy in rows.items() if w == 930 and (400, ci, k) in rows]


@pytest.mark.parametrize("ch, weight", [(ch, w) for ch in "꿋끗쬿" for w in (930, 700)])
def test_overlapping_apex_corners_reach_target(apex_glyphs, ch, weight):
    result, source = apex_glyphs[ch]
    goals = corner_targets(result["records"], weight)
    short = []
    for point, radius in union_corners(rounded_instance(result["out"], weight), apex_box(source, weight)):
        goal = min(goals, key=lambda g: math.dist(g[0], point))[1]
        if radius < 0.8 * goal:
            short.append((tuple(round(c) for c in point), round(radius, 1), round(goal, 1)))
    assert not short, (ch, weight, short)


@pytest.fixture(scope="module")
def joint_glyphs(apex_glyphs):
    with TTFont(PRET_VF) as font:
        cmap = font.getBestCmap()
    return {ch: pipe._one((ch, cmap[ord(ch)], "한글"))["out"] for ch in "나띡곡"}


@pytest.mark.parametrize("ch, weight", (("나", 930), ("띡", 930), ("곡", 930), ("나", 700)))
def test_joined_strokes_have_no_sharp_vertices(joint_glyphs, ch, weight):
    hits = sharp_vertices(rounded_instance(joint_glyphs[ch], weight))
    assert not hits, (ch, weight, hits)
