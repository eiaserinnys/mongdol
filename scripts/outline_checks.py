from contextlib import ExitStack
from itertools import accumulate

import numpy as np
from pathops import PathOpsError
from fontTools.ttLib import TTFont
from fontTools.ttLib.tables import ttProgram
from fontTools.ttLib.tables._g_l_y_f import Glyph, GlyphCoordinates, flagOverlapSimple
from fontTools.varLib import interpolatable
from fontTools.varLib.models import VariationModel, normalizeLocation

from common import AXIS_LIMITS, RONDS, WEIGHTS
from fill_shape import FILL_TOLERANCE
from measure_helpers import outside_distance, sarea, self_intersects
from seam_gvar import IntermediateOutlines
from stroke_checks import invalid_stroke_ends, stroke_details

MIDPOINTS = ((200, 100), (650, 100), (400, 50), (650, 50), (200, 50), (930, 75), (45, 25))
MASTER_LOCATIONS = [(w, r) for w in WEIGHTS for r in RONDS]
SHARP_WEIGHTS = sorted(set(WEIGHTS) | {w for w, _ in MIDPOINTS})

MASTER_NAMES = [f"{w}-{r}" for w, r in MASTER_LOCATIONS]
CHECK_LOCATIONS = [normalizeLocation({"wght": w, "ROND": r}, AXIS_LIMITS | {"ROND": (0, 100, 100)})
                   for w, r in MASTER_LOCATIONS]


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


def report_key(name, problem):
    return name, problem.get("contour", problem.get("path")), problem["type"]


def interpolation_key(name, problem):
    return (*report_key(name, problem), problem.get("master"), problem.get("master_1"), problem.get("master_2"))


def interpolation_reports(directory, prefix):
    with ExitStack() as stack:
        fonts = [stack.enter_context(TTFont(directory / f"pret-{w}.ttf")) for w in WEIGHTS] if prefix == "pret" else [
            stack.enter_context(TTFont(directory / f"master-{w}-{r}.ttf")) for w, r in MASTER_LOCATIONS
        ]
        names = [f"{prefix}-{w}" for w in WEIGHTS] if prefix == "pret" else [
            f"{prefix}-{w}-{r}" for w, r in MASTER_LOCATIONS
        ]
        return list(interpolatable.test_gen([font.getGlyphSet() for font in fonts],
                                            names=names, upem=fonts[0]["head"].unitsPerEm))


def outline_failures(source, rounded, records, upem, preserve_turns, sharp_matches, overlap, comparisons, witnesses):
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
    options = dict(names=MASTER_NAMES, locations=CHECK_LOCATIONS, upem=upem)
    problems = list(interpolatable.test_gen(glyphset, **options))
    original_problems = set()
    if problems:
        originals = [{"sample": MasterOutline(outline_glyph(source[w]))} for w, _ in MASTER_LOCATIONS]
        original_problems = {interpolation_key(name, problem)
                             for name, problem in interpolatable.test_gen(originals, **options)}
    for name, problem in problems:
        if interpolation_key(name, problem) in original_problems:
            continue
        index = problem.get("contour", problem.get("path"))
        fail("interpolatable: " + problem["type"], indices if index is None else {index})

    master_points = [np.asarray(g.coordinates) for g in glyphs]
    flags = [p & 1 for p in first.flags]
    checked = dict(zip(MASTER_LOCATIONS, master_points))
    for loc, scalars in SCALARS.items():
        checked[loc] = sum(s * p for s, p in zip(scalars, master_points) if s)
        if isinstance(rounded, IntermediateOutlines):
            checked[loc] = checked[loc] + rounded.displacement(*loc)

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
            comparison = comparisons[weight]
            violations = []
            outside, deviation = comparison.deviation(contours, violations=violations)
            for violation in violations:
                witnesses.append(dict(violation, weight=weight, roundness=rond))
            if outside > FILL_TOLERANCE:
                fail_indices = {i for i, c in enumerate(contours) if outside_distance(source[weight], [c]) > 3}
                fail("outside source", fail_indices or indices)
            if deviation > FILL_TOLERANCE:
                changed = {i for i in indices if contours[i] != sharp[i]}
                responsible = set()
                if not failures.get("sharp raster"):
                    for i in changed:
                        with_sharp = contours[:i] + [sharp[i]] + contours[i + 1:]
                        try:
                            _, restored_deviation = comparison.deviation(with_sharp)
                        except PathOpsError:
                            continue
                        if restored_deviation < deviation - 0.25:
                            responsible.add(i)
                fail("shape outside corner regions", responsible or changed or indices)

    if preserve_turns:
        angles, reversals, unjoined = stroke_details(outlines[930, 100], records)
        invalid_ends = invalid_stroke_ends(angles, unjoined)
        if invalid_ends:
            fail("stroke end contacts", {ci for ci, _ in invalid_ends})
        if reversals:
            fail("curve reversals", {ci for ci, _ in reversals})
    return failures
