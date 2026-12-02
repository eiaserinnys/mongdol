import math

from shapely.geometry import LineString, Point

from apex import encoded
from common import WEIGHTS
from sample_check import corner_metrics
from seam_arcs import arc_midpoint, arc_points, shrink_slots
from seam_notch import as_polygon, simplified
from union import segments


def cap_pairs(records):
    rows = {(r["w"], r["ci"], r["k"]): r for r in records
            if r["kind"] == "end" and r["convex"] and r["note"] != "hidden"}
    for (w, ci, _), row in rows.items():
        partner = rows.get((w, ci, row["next_k"]))
        if partner and 1 <= row["Lout"] <= 1.3 * min(row["t"], partner["t"]):
            yield row, partner


def covered_cap_vertices(source, records, seams):
    pairs = {w: [] for w in WEIGHTS}
    for left, right in cap_pairs(records):
        pairs[left["w"]].append((tuple(left["v"]), tuple(right["v"])))
    vertices = {}
    for w, caps in pairs.items():
        if not caps:
            continue
        straight = {frozenset((a, b)) for contour in segments(source[w]) for a, control, b in contour if control is None}
        exterior = seams[w].boundary.buffer(.75)
        covered, exposed = set(), set()
        for a, b in caps:
            span = LineString((a, b))
            buried = frozenset((a, b)) in straight and span.intersection(exterior).length < span.length / 4
            (covered if buried else exposed).update((a, b))
        vertices[w] = covered - exposed
    return vertices


def actual_end_records(records, covered=None):
    if covered:
        records = [dict(row, kind="corner") if row["kind"] == "end"
                   and tuple(row["v"]) in covered.get(row["w"], ()) else row for row in records]
    extents = {}
    for left, right in cap_pairs(records):
        for row, field in ((left, "e_out"), (right, "e_in")):
            if field in row:
                key = row["w"], row["ci"], row["k"]
                extent = row[field]
                extents[key] = min(extents.get(key, extent), extent)
    return [dict(row, e=extents[key]) if (key := (row["w"], row["ci"], row["k"])) in extents else row
            for row in records]


def rounded_ends(records):
    ends = {w: [] for w in WEIGHTS}
    for row, partner in cap_pairs(records):
        if row.get("e_out", row["e"]) + partner.get("e_in", partner["e"]) >= .75 * row["Lout"]:
            ends[row["w"]].append((row["v"], partner["v"]))
    return ends


def split_cap(out, records, w, left, right):
    path = LineString((left, right))
    length = path.length
    if length == 0:
        return ()
    axis = tuple((b - a) / length for a, b in zip(left, right))
    contours = encoded(out[w, 100])
    pieces = []
    for vertex, incoming in ((left, False), (right, True)):
        matches = [r for r in records if r["w"] == w and r["kind"] == "end" and r["convex"]
                   and r["note"] != "hidden" and "enter" in r and math.dist(vertex, r["v"]) <= .5]
        if len(matches) != 1:
            return ()
        row, = matches
        start, stop = row["slot"]
        contour = contours[row["ci"]]
        active = [i for i, arc in arc_points(contour, start, stop) if arc[0][:2] != arc[-1][:2]]
        if len(active) != 1:
            return ()
        contact = contour[start if incoming else stop - 1][:2]
        extent = (-1 if incoming else 1) * sum((p - q) * d for p, q, d in zip(contact, vertex, axis))
        if not 0 < extent < length or path.distance(Point(contact)) > .75:
            return ()
        pieces.append((row, extent, contact, arc_midpoint(contour, active[0])))
    if pieces[0][0]["ci"] == pieces[1][0]["ci"] or sum(part[1] for part in pieces) > length:
        return ()
    exposed = as_polygon(simplified(contours)).boundary.buffer(.75)
    if (any(not exposed.covers(Point(mid)) for _, _, _, mid in pieces)
            or not exposed.covers(LineString([piece[2] for piece in pieces]))):
        return ()
    return tuple((row, extent) for row, extent, _, _ in pieces)


def lost_ends(before, after, out=None, records=None):
    lost = []
    for w in WEIGHTS:
        for left, right in before[w]:
            if any((math.dist(left, a) <= 8 and math.dist(right, b) <= 8)
                   or (math.dist(left, b) <= 8 and math.dist(right, a) <= 8) for a, b in after[w]):
                continue
            if out is not None:
                split = split_cap(out, records, w, left, right)
                if sum(extent for _, extent in split) >= .75 * math.dist(left, right):
                    continue
            lost.append(("end", w, left))
    return lost


def recover_end_extent(out, records, problem, base_ends):
    _, w, point = problem
    for left, right in cap_pairs(records):
        if left["w"] != w or math.dist(left["v"], point) > 8:
            continue
        parts = ((left, left.get("e_out", left["e"])), (right, right.get("e_in", right["e"])))
        yield from expand_end(out, records, w, parts, left["Lout"])
    for left, right in base_ends[w]:
        if math.dist(left, point) <= 1:
            parts = split_cap(out, records, w, left, right)
            yield from expand_end(out, records, w, parts, math.dist(left, right))


def expand_end(out, records, w, parts, length):
    missing = .75 * length - sum(extent for _, extent in parts)
    if missing > 0:
        for row, extent in sorted(parts, key=lambda part: -part[1]):
            if extent > 0 and (factor := 1 + (missing + 1) / extent) <= 1.5:
                yield shrink_slots(out, records, {(w, row["ci"], row["k"])}, {w: factor})


def rebalance_ends(out, records, problems, base_ends):
    candidates = [(out, records)]
    for problem in problems:
        candidates = [change for outlines, rows in candidates
                      for change in recover_end_extent(outlines, rows, problem, base_ends)]
    return candidates


def balance_end_slots(out, records, slots):
    for left, right in cap_pairs(records):
        w, ci, k = right["w"], right["ci"], right["k"]
        if ((w, ci, k) not in slots or "enter" not in left or "enter" not in right
                or left["e"] <= 0 or right["e"] <= 0):
            continue
        for arms in ((.25, .68), (.68, .25)):
            rounded, updated = shrink_slots(out, records, {(w, ci, k)}, {w: arms})
            yield shrink_slots(rounded, updated, {(w, ci, left["k"])}, {w: 1.5})


def end_owners(options, base_ends, problems):
    owners = dict(options.get("visible_corners", {}))
    restored = False
    for w in owners:
        points = [p for kind, weight, left in problems if kind == "end" and weight == w
                  for pair in base_ends[w] if math.dist(pair[0], left) <= 1 for p in pair]
        if points:
            before = owners[w]
            owners[w] = lambda row, before=before, points=points: before(row) or any(
                math.dist(row["v"], p) <= 1 for p in points)
            restored = True
    return owners if restored else {}


def shape_metrics(records):
    return {w: corner_metrics({"glyph": {"records": records}}, ["glyph"], w)[:3] for w in WEIGHTS}


def rounding_regressions(before, after):
    return (bool(after[930][0]) and not before[930][0]
            or any(after[w][2] < before[w][2] for w in WEIGHTS))
