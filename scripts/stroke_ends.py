import math
from itertools import product

from geom import unit, winding
from measure_helpers import end_angle
from union import ev


def is_stroke_end(first, second):
    return (
        first["convex"] and second["convex"]
        and first["t"] and second["t"]
        and 1 < first["Lout"] <= 1.9 * min(first["t"], second["t"])
        and 150 <= first["ang"] + second["ang"] <= 210
        and sum(a * b for a, b in zip(first["d1"], second["d2"])) < -0.85
    )


def stroke_end_measurement(rows):
    candidates = []
    for key, first in rows.items():
        partner = key[0], first["next_k"]
        second = rows.get(partner)
        if key != partner and second and is_stroke_end(first, second):
            candidates.append((first["Lout"] / min(first["t"], second["t"]), key, partner))
    starts, used, moved = set(), set(), set()
    for width_ratio, key, partner in sorted(candidates):
        if key in used or partner in used:
            continue
        starts.add(key)
        used.update((key, partner))
        if width_ratio > 1.3:
            moved.update((key, partner))
    return starts, moved


def contact(arc, row, side):
    index, direction = (0, "d1") if side == "in" else (-1, "d2")
    return (arc["pts"][index], arc[direction]) if arc else (row["v"], row[direction])


def cap_contacts(walk_in, walk_out, limits, width, polys, *, refine_contacts=False, shallow=False):
    max_in, max_out = limits

    def at(a, b):
        incoming, outgoing = walk_in(a), walk_out(b)
        p, u = incoming[:2]
        q, v = outgoing[:2]
        axis = unit(u[0] - v[0], u[1] - v[1])
        chord = (q[0] - p[0], q[1] - p[1])
        offset = sum(a * b for a, b in zip(axis, chord))
        return offset, incoming, outgoing

    best, best_handle = None, 0.0
    depths = (0.55, 0.72, 0.9, 1.1, 1.35, 1.65, 2.0)
    offsets = (0, -0.19, 0.19, -0.24, 0.24) if refine_contacts else (0,)
    factors = (0.5, 0.45, 0.4, 0.3, 0.2) if refine_contacts else (0.5, 0.4, 0.3, 0.2)
    trials = product(depths, offsets) if shallow else ((d, f) for f, d in product(offsets, depths))
    for depth, fraction in trials:
        offset = fraction * width
        a, b = min(depth * width, max_in), min(depth * width, max_out)
        diff = at(a, b)[0] - offset
        if diff > 0:
            low, high = 0, a
            if at(low, b)[0] > offset:
                continue
            for _ in range(12):
                a = (low + high) / 2
                if at(a, b)[0] > offset:
                    high = a
                else:
                    low = a
        else:
            low, high = 0, b
            if at(a, low)[0] < offset:
                continue
            for _ in range(12):
                b = (low + high) / 2
                if at(a, b)[0] < offset:
                    high = b
                else:
                    low = b
        _, incoming, outgoing = at(a, b)
        p, u = incoming[:2]
        q, v = outgoing[:2]
        if refine_contacts and not 75 <= end_angle((p, u), (q, v)) <= 105:
            continue
        diameter = math.dist(p, q)
        if min(a, b, diameter) <= 1:
            continue
        for factor in factors:
            handle = diameter * factor
            if handle <= best_handle:
                break
            c = (p[0] + u[0] * handle, p[1] + u[1] * handle)
            d = (q[0] - v[0] * handle, q[1] - v[1] * handle)
            mid = ((c[0] + d[0]) / 2, (c[1] + d[1]) / 2)
            if all(winding(polys, *ev(seg, i / 12))
                   for seg in ((p, c, mid), (mid, d, q)) for i in range(1, 12)):
                best = (p, c, d, q), incoming, outgoing, (a, b)
                if handle >= width * (0.4 if shallow else 0.5):
                    return best
                best_handle = handle
                break
    return best



def split_cap(points):
    p, c, d, q = points

    def midpoint(a, b):
        return tuple((x + y) / 2 for x, y in zip(a, b))

    center = midpoint(c, d)
    middle = tuple(round(x) for x in center)
    approach = tuple(round(x) for x in midpoint(c, center))
    departure = tuple(2 * x - y for x, y in zip(middle, approach))
    return (
        (p, midpoint(p, c), approach, middle),
        (middle, departure, midpoint(d, q), q),
    )
