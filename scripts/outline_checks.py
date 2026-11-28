from itertools import accumulate

import numpy as np
import pathops
from fontTools.ttLib.tables import ttProgram
from fontTools.ttLib.tables._g_l_y_f import Glyph, GlyphCoordinates, flagOverlapSimple
from fontTools.varLib import interpolatable
from fontTools.varLib.models import VariationModel, normalizeLocation

from common import AXIS_LIMITS, RONDS, WEIGHTS
from measure_helpers import curvature_changes, outside_distance, sarea, self_intersects
from union import pathops_union, ref_points, to_path

MIDPOINTS = ((200, 100), (650, 100), (400, 50), (650, 50), (200, 50), (930, 75), (45, 25))
MASTER_LOCATIONS = [(w, r) for w in WEIGHTS for r in RONDS]
SHARP_WEIGHTS = sorted(set(WEIGHTS) | {w for w, _ in MIDPOINTS})


def normalized(weight, rond):
    return normalizeLocation({"wght": weight, "ROND": rond}, AXIS_LIMITS)


MODEL = VariationModel([normalized(*loc) for loc in MASTER_LOCATIONS], axisOrder=["wght", "ROND"])
INSTANCES = set(MIDPOINTS) | {(w, 0) for w in SHARP_WEIGHTS}
SCALARS = {loc: MODEL.getMasterScalars(normalized(*loc)) for loc in INSTANCES - set(MASTER_LOCATIONS)}


def outline_glyph(contours, overlap=False):
    glyph = Glyph()
    glyph.numberOfContours = len(contours)
    glyph.program = ttProgram.Program()
    glyph.program.fromBytecode(b"")
    glyph.coordinates = GlyphCoordinates((round(x), round(y)) for c in contours for x, y, _ in c)
    glyph.flags = bytearray(on for c in contours for _, _, on in c)
    if overlap and glyph.flags:
        glyph.flags[0] |= flagOverlapSimple
    glyph.endPtsOfContours = [end - 1 for end in accumulate(map(len, contours))]
    return glyph


class MasterOutline:
    def __init__(self, glyph):
        self.glyph = glyph

    def draw(self, pen):
        self.glyph.draw(pen, None)


def visible_outside_distance(source, contours):
    if source == contours:
        return 0
    return outside_distance(source, ref_points(pathops_union(contours)))


def outline_failures(source, rounded, upem, preserve_turns, sharp_matches, overlap):
    failures = {}

    def fail(reason, indices):
        failures.setdefault(reason, set()).update(indices)

    glyphs = [outline_glyph(rounded[loc], overlap) for loc in MASTER_LOCATIONS]
    first = glyphs[0]
    shape = tuple(first.flags), first.endPtsOfContours
    indices = set(range(first.numberOfContours))
    if any((tuple(g.flags), g.endPtsOfContours) != shape for g in glyphs):
        return {"incompatible points": indices}
    sharp_masters = {w: g for (w, rond), g in zip(MASTER_LOCATIONS, glyphs) if not rond}
    if not sharp_matches(sharp_masters):
        fail("sharp raster", indices)
    glyphset = [{"sample": MasterOutline(g)} for g in glyphs]
    for _, problem in interpolatable.test_gen(glyphset, upem=upem):
        index = problem.get("contour", problem.get("path"))
        fail("interpolatable: " + problem["type"], indices if index is None else {index})

    master_points = [np.asarray(g.coordinates) for g in glyphs]
    flags = [p & 1 for p in first.flags]
    checked = dict(zip(MASTER_LOCATIONS, master_points))
    for loc, scalars in SCALARS.items():
        checked[loc] = sum(s * p for s, p in zip(scalars, master_points) if s)

    outlines = {}
    for loc, coords in checked.items():
        points = [[float(x), float(y), on] for (x, y), on in zip(coords, flags)]
        start = 0
        contours = []
        for end in first.endPtsOfContours:
            contours.append(points[start:end + 1])
            start = end + 1
        outlines[loc] = contours

    for (weight, rond), contours in outlines.items():
        sharp = outlines[weight, 0]
        for i, contour in enumerate(contours):
            if self_intersects(contour):
                fail("self intersection", {i})
            if rond and abs(area := sarea(sharp[i])) > 50 and sarea(contour) * area < 0:
                fail("flipped contour", {i})
        if rond and (weight, rond) in MASTER_LOCATIONS:
            source_path, shape_path = to_path(source[weight]), to_path(contours)
            source_path.simplify(fix_winding=True)
            shape_path.simplify(fix_winding=True)
            added = pathops.op(shape_path, source_path, pathops.PathOp.DIFFERENCE)
            if abs(added.area) > 1 and visible_outside_distance(source[weight], contours) > 3:
                fail_indices = {i for i, c in enumerate(contours) if outside_distance(source[weight], [c]) > 3}
                fail("outside source", fail_indices or indices)

    if preserve_turns:
        sharp, trial = rounded[930, 0], rounded[930, 100]
        changes = curvature_changes(trial)
        if changes > curvature_changes(source[930]):
            improved = {
                i for i in indices
                if curvature_changes(trial[:i] + [sharp[i]] + trial[i + 1:]) < changes
            }
            fail("extra curvature changes", improved or indices)
    return failures
