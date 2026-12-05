from functools import cache
from itertools import zip_longest
import math

from fontTools.misc.fixedTools import floatToFixedToFloat
from fontTools.pens.pointPen import SegmentToPointPen
from fontTools.pens.recordingPen import RecordingPointPen
from fontTools.varLib import interpolatable

from apex import encoded, sharp_vertices
from common import WEIGHTS
from outline_checks import CHECK_LOCATIONS, MASTER_LOCATIONS, MODEL, MasterOutline, normalized, outline_glyph
from seam_gvar import IntermediateOutlines, displaced_contours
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


@cache
def interpolation_weights(weight, rond):
    location = {axis: floatToFixedToFloat(value, 14) for axis, value in normalized(weight, rond).items()}
    return tuple((scale, master) for scale, master in zip(MODEL.getMasterScalars(location), MASTER_LOCATIONS) if scale)


def instance(out, weight, rond):
    if (weight, rond) in out:
        return out[weight, rond]
    contours = interpolated_masters(out, weight, rond)
    if isinstance(out, IntermediateOutlines):
        return displaced_contours(out, weight, rond, contours)
    return contours


def interpolated_masters(out, weight, rond):
    active = [(s, out[loc]) for s, loc in interpolation_weights(weight, rond)]
    if len(active) == 2:
        (a, left), (b, right) = active
        return [[[a * round(x) + b * round(u), a * round(y) + b * round(v), on]
                 for (x, y, on), (u, v, _) in zip(c, d, strict=True)] for c, d in zip(left, right, strict=True)]
    result = []
    for contours in zip(*(outline for _, outline in active), strict=True):
        contour = []
        for points in zip(*contours, strict=True):
            x = sum(s * round(p[0]) for (s, _), p in zip(active, points))
            y = sum(s * round(p[1]) for (s, _), p in zip(active, points))
            contour.append([x, y, points[0][2]])
        result.append(contour)
    return result


def right_angles(out):
    """Square corners left on the merged outline at 400, 700 and 930, as check_full counts them."""
    regular, heavy = encoded(out[400, 100]), encoded(out[930, 100])
    t = floatToFixedToFloat(300 / 530, 14)
    middle = [[[x[0] + (y[0] - x[0]) * t, x[1] + (y[1] - x[1]) * t, x[2]] for x, y in zip(c, d)]
              for c, d in zip(regular, heavy)]
    if isinstance(out, IntermediateOutlines):
        middle = displaced_contours(out, 700, 100, middle)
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
    for _, problem in interpolatable.test_gen([{"sample": glyph} for glyph in glyphs],
                                             locations=CHECK_LOCATIONS, upem=upem):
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


def kink_edits(records, contours):
    for ci in sorted(contours)[:3]:
        keys = [(r["w"], r["ci"], r["k"]) for r in records
                if r["ci"] == ci and r["w"] == 930 and r["k"] >= 0 and r["round_curve"]]
        for factor in (0.9, 0.85, 0.8):
            for left, right in zip(keys, keys[1:] + keys[:1]):
                yield [left, right], factor


FACTORS = (0.9, 0.85, 0.8, 0.5, 0.0, 0.75, 0.25)


OPEN = "open"


def proposals(problems, out, records, edits):
    kinds, contours = {}, set()
    for kind, weight, where in problems:
        if weight is None:
            contours.update(where)
        else:
            kinds.setdefault(kind, {}).setdefault(tuple(where), set()).add(weight)
    current = dict(edits)
    seen = {edits}

    def proposal(keys, value):
        updated = dict(current)
        updated.update(dict.fromkeys(keys, value))
        result = tuple(sorted(((k, v) for k, v in updated.items() if v != 1.0), key=lambda item: str(item[0])))
        if result not in seen:
            seen.add(result)
            return result
        return None

    def edits_for(kind, sites):
        local = []
        for point, weights in list(sites.items())[:3]:
            rows = {}
            for weight in sorted(weights):
                if kind == "mid notch":
                    blended = instance(out, *weight)
                    for master in weight_support(weight[0]):
                        rows[master] = nearby_rows(records, master, point, blended)
                else:
                    rows[weight] = nearby_rows(records, weight, point)
            keys = [(w, row["ci"], row["k"]) for w, found in rows.items() for row in found[:1]]
            if len(keys) >= 2:
                for factor in (0.9, 0.75, 0.5, 0.0):
                    yield keys, factor
                yield keys, (0.6, 1.0)
                yield keys, (1.0, 0.6)
            for w, found in rows.items():
                neighbors = [(w, r["ci"], r["k"]) for r in found]
                if not neighbors:
                    continue
                primary = neighbors[0]
                if found[0]["capped"]:
                    yield [primary], OPEN
                if kind in ("fill", "notch", "mid notch"):
                    yield [primary], (0.6, 1.0)
                    yield [primary], (1.0, 0.6)
                values = {"fill": (0.0, 0.5, 0.9), "shape": (1.0, 1.1, 1.2)}.get(kind, (0.9, 0.75, 0.5, 0.0))
                for factor in values:
                    yield [primary], factor
                    if len(neighbors) > 1:
                        yield neighbors[:2], factor
                local.extend(neighbors)
        for key in dict.fromkeys(local):
            for factor in FACTORS:
                yield [key], factor
            yield [key[:2] + (None,)], .8

    edits_by_kind = [kink_edits(records, contours), *(edits_for(k, sites) for k, sites in kinds.items())]
    for group in zip_longest(*edits_by_kind):
        for item in group:
            if item is not None and (result := proposal(*item)) is not None:
                yield result
