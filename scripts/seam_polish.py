import math
from collections import defaultdict

import numpy as np
from shapely.affinity import translate
from shapely.geometry import LineString, Point
from shapely.ops import nearest_points

from apex import measure_coverage
from fill_shape import path_points
from round_geometry import blossom, qder, qev
from seam_arcs import extend_handles, shrink_slots, slot_radius
from seam_ends import actual_end_records, lost_ends, rounded_ends, rounding_regressions, shape_metrics
from seam_join import RoundedJoins, ink
from seam_model import SEAM_LOCATIONS, nearby_rows, notch_guides
from seam_notch import NOTCH_DEPTH, flattened, new_or_deeper, signed_area, simplified


def crossing_cusps(comparison, contours, *, shallow=False):
    edges = list(path_points(simplified(contours)))
    previous = defaultdict(list)
    for edge in edges:
        previous[tuple(edge[-1])].append(edge)
    original_nodes = {tuple(p[:2]) for c in contours for p in c if p[2]}
    hits = []
    for p, control, end in edges:
        incoming = previous[tuple(p)]
        if len(incoming) != 1 or (not shallow and tuple(p) in original_nodes):
            continue
        start, before, _ = incoming[0]
        if not shallow and before is None and control is None:
            continue
        left = before or start
        right = control or end
        a, b = p[0] - left[0], p[1] - left[1]
        x, y = right[0] - p[0], right[1] - p[1]
        if min(math.hypot(a, b), math.hypot(x, y)) < (.01 if shallow else 1):
            continue
        turn = math.degrees(math.atan2(a * y - b * x, a * x + b * y))
        if turn >= (-42 if shallow else -80):
            continue
        point = Point(p)
        if comparison.polygon.contains(point):
            depth = comparison.boundary.distance(point)
            if depth > (.65 if shallow else NOTCH_DEPTH):
                hits.append((depth, tuple(p)))
    return sorted(hits, reverse=True)


def tangent_fillet(contours, point, reach):
    rings = flattened(simplified(contours), 24)
    ring = min(rings, key=lambda r: min(math.dist(point, v) for v in r))
    line = LineString([*ring, ring[0]])
    if line.length <= reach * 3:
        return None
    offset = line.project(Point(point))

    def at(t):
        return np.array(line.interpolate((offset + t) % line.length).coords[0])

    def frame(t):
        tangent = at(t + .5) - at(t - .5)
        tangent /= max(1e-8, np.linalg.norm(tangent))
        normal = np.array([-tangent[1], tangent[0]]) * np.sign(signed_area(ring))
        return at(t), tangent, normal

    a, left, na = frame(-reach)
    b, right, nb = frame(reach)
    back = reach * .38
    points = np.array([a, a + .6 * reach * left, b - .6 * reach * right, b,
                       b + back * nb, point + back * (na + nb), a + back * na])
    flags = [1, 0, 0, 1, 0, 0, 0]
    return (points, flags) if signed_area(points) < 0 else (points[::-1], flags[::-1])


def blend_crossing(judge, out, rows, point):
    neighbors = nearby_rows(rows, 930, point)
    if not neighbors:
        return
    row = neighbors[0]
    owners = {r["w"]: r for r in rows if (r["ci"], r["k"]) == (row["ci"], row["k"])}
    if len(owners) != 3:
        return
    for reach in (20., 32., 12.):
        active = tangent_fillet(out[930, 100], point, reach)
        if active is None:
            continue
        outline, flags = active
        units = outline - outline.mean(axis=0)
        for passive in (.45, .75):
            patches = {}
            for loc, contours in out.items():
                w, rond = loc
                owner = owners[w]
                ratio = owner["t"] / row["t"]
                points = None
                if w == 930 and rond:
                    hits = crossing_cusps(judge.seams[w], contours, shallow=True)
                    near = [(math.dist(p, point), p) for _, p in hits if math.dist(p, point) < 1.5 * reach]
                    fitted = tangent_fillet(contours, min(near)[1], reach * (.68 if rond == 50 else 1)) if near else None
                    if fitted is not None and fitted[1] == flags:
                        points = fitted[0]
                if points is None:
                    target = ink(contours).intersection(ink([contours[owner["ci"]]]))
                    center = np.array(owner["v"]) + ratio * (outline.mean(axis=0) - row["v"])
                    for scale in (1., .6, .36, .15):
                        offsets = units * ratio * (passive if w != 930 else 1.) * scale
                        domain = target.intersection(Point(center).buffer(2.8 * reach))
                        for dx, dy in offsets:
                            domain = domain.intersection(translate(target, -dx, -dy))
                            if domain.is_empty:
                                break
                        if not domain.is_empty:
                            anchor = nearest_points(Point(center), domain)[1].coords[0]
                            points = anchor + offsets
                            break
                if points is None:
                    break
                patches[loc] = [[round(x), round(y), flag] for (x, y), flag in zip(points, flags)]
            if len(patches) == len(out):
                result = {loc: [*cs, patches[loc]] for loc, cs in out.items()}
                after = crossing_cusps(judge.seams[930], result[930, 100], shallow=True)
                if all(math.dist(p, point) > reach for _, p in after):
                    yield result, rows


def fit_crossing(judge, out, rows, hits):
    point = hits[0][1]
    _, hints = next(notch_guides(out, rows, [('notch', 930, point)]))
    for key in hints[930]:
        for scale in (.75, .55, .35, .15):
            candidate, records = shrink_slots(out, rows, {key}, {930: scale})
            local = next(r for r in records if (r['w'], r['ci'], r['k']) == key)
            if local['r'] < .305 * local['rt']:
                variants = (extend_handles(candidate, records, {key}, amount, maximum_ratio=.305)
                            for amount in (-.20, -.44, -.68))
            else:
                variants = ((candidate, records),)
            for fitted, adjusted in variants:
                after = crossing_cusps(judge.seams[930], fitted[930, 100])
                if any(math.dist(p, point) < 20 for _, p in after) or new_or_deeper(hits, after):
                    continue
                yield fitted, adjusted


def align_shoulders(out, rows):
    contours = list(out[930, 100])
    changed = {}
    records = list(rows)
    for i, row in enumerate(rows):
        if (row['w'] != 930 or not row.get('e_in') or not row.get('e_out')
                or min(row['e_in'], row['e_out']) > .7 * max(row['e_in'], row['e_out'])):
            continue
        ci = row['ci']
        start, stop = row['slot']
        c = changed.get(ci, contours[ci])
        if stop - start != 4 or [p[2] for p in c[start:stop]] != [1, 0, 0, 1]:
            continue
        p = c[start]
        previous = c[start - 1]
        if previous[2]:
            continue
        a, b = p[0] - previous[0], p[1] - previous[1]
        x, y = c[start + 1][0] - p[0], c[start + 1][1] - p[1]
        length, handle = math.hypot(a, b), math.hypot(x, y)
        if min(length, handle) < 8:
            continue
        angle = abs(math.degrees(math.atan2(a * y - b * x, a * x + b * y)))
        if not 2 <= angle <= 8:
            continue
        choices = []
        for offset in range(-5, 6):
            scale = (handle + offset) / length
            cx, cy = round(p[0] + a * scale), round(p[1] + b * scale)
            dx, dy = cx - p[0], cy - p[1]
            choices.append((abs(math.atan2(a * dy - b * dx, a * dx + b * dy)), abs(offset), cx, cy))
        _, _, cx, cy = min(choices)
        before = slot_radius(c[start:stop])
        if before <= 0:
            continue
        c = list(c)
        c[start + 1] = [cx, cy, 0]
        after = slot_radius(c[start:stop])
        if after <= 0:
            continue
        records[i] = dict(row, r=row['r'] * after / before)
        changed[ci] = c
    if changed:
        for ci, c in changed.items():
            contours[ci] = c
        yield out | {(930, 100): contours}, records


def round_shallow_shoulders(out, rows):
    weight, rond = 930, 100
    for index, row in enumerate(rows):
        if (row["w"] != weight or not row["round_curve"] or not row.get("e_in")
                or row["e_in"] >= .7 * row.get("e_out", 0)):
            continue
        ci = row["ci"]
        first, stop = row["slot"]
        curve, sharp = out[weight, rond][ci], out[weight, 0][ci]
        if (stop - first != 4 or [p[2] for p in curve[first:stop]] != [1, 0, 0, 1]
                or sharp[first - 1][2] or not sharp[first - 2][2]):
            continue
        a, b, v = (sharp[j][:2] for j in (first - 2, first - 1, first))
        if math.dist(curve[first - 2][:2], a) > 1 or abs(a[1] - v[1]) >= .25 * abs(a[0] - v[0]):
            continue
        reach = .95 * min(row["e_out"], math.dist(a, v))
        if reach < 1.1 * row["e_in"]:
            continue
        low, high = 0., 1.
        for _ in range(20):
            t = (low + high) / 2
            entry = qev(a, b, v, t)
            if math.dist(v, entry) > reach:
                low = t
            else:
                high = t
        tangent = qder(a, b, v, t)
        length = math.hypot(*tangent)
        previous_radius = slot_radius(curve[first:stop])
        if not length or not previous_radius:
            continue
        direction = tuple(d / length for d in tangent)
        lead = blossom(a, b, v, 0, t)
        control = tuple(x + d * reach * (math.sqrt(2) - 1) for x, d in zip(entry, direction))
        fitted = list(curve)
        for j, point, on in ((first - 1, lead, 0), (first, entry, 1), (first + 1, control, 0)):
            fitted[j] = [*map(round, point), on]
        contours = list(out[weight, rond])
        contours[ci] = fitted
        records = list(rows)
        extent = math.dist(v, fitted[first][:2])
        records[index] = dict(row, e_in=extent, e=math.sqrt(extent * row["e_out"]),
                              r=row["r"] * slot_radius(fitted[first:stop]) / previous_radius,
                              enter=(fitted[first][:2], direction))
        yield out | {(weight, rond): contours}, records


def polish(judge, out, rows, stage):
    def accept(candidate, records):
        records = actual_end_records(measure_coverage(candidate, records), judge.covered_caps)
        if (judge.geometry(candidate, SEAM_LOCATIONS)[0] or judge.right_problems(candidate)
                or rounding_regressions(judge.base_metrics, shape_metrics(records))
                or lost_ends(judge.base_ends, rounded_ends(records), candidate, records, measured=True)
                or judge.full(candidate, records, stage)):
            return None
        return candidate, records

    for candidate, records in align_shoulders(out, rows):
        if accepted := accept(candidate, records):
            out, rows = accepted
    for candidate, records in round_shallow_shoulders(out, rows):
        if accepted := accept(candidate, records):
            out, rows = accepted
            break
    hits = crossing_cusps(judge.seams[930], out[930, 100])
    if hits:
        for candidate, records in fit_crossing(judge, out, rows, hits):
            if accepted := accept(candidate, records):
                out, rows = accepted
                break
    before = judge.seams[930].measure(judge.base_out[930, 100])[0]
    if before:
        for depth, p in crossing_cusps(judge.seams[930], out[930, 100], shallow=True):
            if depth > NOTCH_DEPTH or all(math.dist(p, q) > 160 for _, q in before):
                continue
            for candidate, records in blend_crossing(judge, out, rows, p):
                if (accepted := accept(candidate, records)) and RoundedJoins(judge).attached(candidate, len(out[930, 100])):
                    return accepted
    return out, rows
