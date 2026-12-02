import math

import numpy as np
from fontTools.misc.fixedTools import floatToFixedToFloat
from fontTools.pens.pointPen import SegmentToPointPen
from fontTools.pens.recordingPen import RecordingPointPen
from fontTools.varLib import interpolatable

from apex import encoded, sharp_vertices
from common import WEIGHTS
from outline_checks import MASTER_LOCATIONS, MODEL, MasterOutline, normalized, outline_glyph
from seam_notch import SeamComparison

MASTERS = tuple((w, 100) for w in WEIGHTS)
MIDS = ((200, 100), (650, 100), (45, 50), (200, 50), (400, 50), (650, 50), (930, 50))
SEAM_LOCATIONS = MASTERS + MIDS


def seam_comparisons(source, existing, strict=None):
    return {w: existing[w] if w in existing else SeamComparison(source_at(source, w), w, (strict or {}).get(w))
            for w in (45, 200, 400, 650, 930)}


def measure_at(comparisons, out, location):
    w, r = location
    return comparisons[w].measure(instance(out, w, r), quantize=w in WEIGHTS)


def source_at(source, weight):
    if weight in source:
        return source[weight]
    low, high = (45, 400) if weight <= 400 else (400, 930)
    t = floatToFixedToFloat((weight - low) / (high - low), 14)
    return [[[x + (u - x) * t, y + (v - y) * t, on] for (x, y, on), (u, v, _) in zip(c, d)]
            for c, d in zip(source[low], source[high])]


def instance(out, weight, rond):
    if (weight, rond) in out:
        return out[weight, rond]
    glyphs = [outline_glyph(out[loc]) for loc in MASTER_LOCATIONS]
    arrays = [np.asarray(g.coordinates) for g in glyphs]
    location = {axis: floatToFixedToFloat(value, 14) for axis, value in normalized(weight, rond).items()}
    coords = sum(s * p for s, p in zip(MODEL.getMasterScalars(location), arrays) if s)
    flags = [flag & 1 for flag in glyphs[0].flags]
    result, start = [], 0
    for end in glyphs[0].endPtsOfContours:
        result.append([[float(x), float(y), int(on)]
                       for (x, y), on in zip(coords[start:end + 1], flags[start:end + 1])])
        start = end + 1
    return result


def right_angles(out):
    """Square corners left on the merged outline at 400, 700 and 930, as check_full counts them."""
    regular, heavy = encoded(out[400, 100]), encoded(out[930, 100])
    t = floatToFixedToFloat(300 / 530, 14)
    middle = [[[x[0] + (y[0] - x[0]) * t, x[1] + (y[1] - x[1]) * t, x[2]] for x, y in zip(c, d)]
              for c, d in zip(regular, heavy)]
    return {400: sharp_vertices(regular), 700: sharp_vertices(middle), 930: sharp_vertices(heavy)}


def weight_support(weight):
    return {200: (45, 400), 650: (400, 930), 700: (400, 930)}.get(weight, (weight,))


def nearby_rows(records, weight, point, interpolated=None):
    def distance(row):
        vertices = (row["v"], row["enter"][0], row["exit"][0])
        if interpolated is not None:
            start, end = row["slot"]
            vertices = [p[:2] for p in interpolated[row["ci"]][start:end]] or vertices
        return min(math.dist(vertex, point) for vertex in vertices), row["ci"], row["k"]

    rows = (r for r in records if r["w"] == weight and "enter" in r and (r["round_curve"] or r["e"] > 0))
    return sorted(rows, key=distance)[:3]


def notch_guides(out, records, problems):
    for kind, location, point in problems:
        mid = kind == "mid notch"
        blended = instance(out, *location) if mid else None
        weights = weight_support(location[0]) if mid else (location,)
        slots = {w: tuple((w, r["ci"], r["k"]) for r in nearby_rows(records, w, point, blended)[:2])
                 for w in weights}
        yield (location[0] if mid else None), slots


def crossing_candidates(out, records, problem):
    kind, location, point = problem
    if kind != "mid notch":
        return
    for ci, contour in enumerate(instance(out, *location)):
        for i, (x, y, on) in enumerate(contour):
            neighbors = (contour[i - 1], contour[(i + 1) % len(contour)])
            if not on or not all(p[2] for p in neighbors) or math.dist((x, y), point) > 1:
                continue
            for w in weight_support(location[0]):
                target = out[w, 0][ci][i]
                if math.dist(target[:2], out[w, 100][ci][i][:2]) <= 1 or any(
                        row["w"] == w and row["ci"] == ci and row["slot"][0] <= i < row["slot"][1] for row in records):
                    continue
                for fraction in (.55, .75, 1.0):
                    adjusted = dict(out)
                    for r in (50, 100):
                        contours = list(out[w, r])
                        piece = list(contours[ci])
                        piece[i] = [round(p + fraction * (q - p)) for p, q in zip(piece[i][:2], target[:2])] + [1]
                        contours[ci] = piece
                        adjusted[w, r] = contours
                    yield adjusted, records


def drawn_contours(glyph):
    recording = RecordingPointPen()
    glyph.draw(SegmentToPointPen(recording, False))
    contours = []
    for verb, args, _ in recording.value:
        if verb == "beginPath":
            contours.append([])
        elif verb == "addPoint":
            contours[-1].append(args[0])
    return contours


def kink_slots(out, records, overlap, upem):
    glyphs = [MasterOutline(outline_glyph(out[loc], overlap)) for loc in MASTER_LOCATIONS]
    slots = set()
    for _, problem in interpolatable.test_gen([{"sample": glyph} for glyph in glyphs], upem=upem):
        if problem["type"] != "kink":
            continue
        ci = problem["contour"]
        for master in (problem["master_1_idx"], problem["master_2_idx"]):
            w, r = MASTER_LOCATIONS[master]
            point = drawn_contours(glyphs[master])[ci][problem["value"]]
            indices = [i for i, (x, y, _) in enumerate(out[w, r][ci]) if (round(x), round(y)) == tuple(point)]
            rows = [row for row in records if row["w"] == w and row["ci"] == ci and "slot" in row]
            covering = [row for row in rows if any(row["slot"][0] <= i <= row["slot"][1] for i in indices)]
            nearest = sorted(rows, key=lambda row: math.dist(row["v"], point))[:1]
            slots.update((w, row["ci"], row["k"]) for row in covering or nearest)
    return slots
