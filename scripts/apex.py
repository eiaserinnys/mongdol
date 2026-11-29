import math

from common import ALLO_CORNER_RATIO, MIN_CORNER_ANGLE, WEIGHTS
from geom import unit
from round_geometry import analyse_master, explicit
from union import pathops_union, ref_points, segments, to_path

CORNER_COSINE = math.cos(math.radians(MIN_CORNER_ANGLE))


def sharp_vertices(contours):
    united = ref_points(pathops_union(contours))
    hits = set()
    for contour in segments(united):
        for incoming, outgoing in zip(contour[-1:] + contour[:-1], contour):
            a, control_in, v = incoming
            _, control_out, b = outgoing
            if control_in is not None or control_out is not None:
                continue
            dx, dy = unit(v[0] - a[0], v[1] - a[1])
            ex, ey = unit(b[0] - v[0], b[1] - v[1])
            if dx * ey - dy * ex > 0 and dx * ex + dy * ey <= CORNER_COSINE:
                hits.add(v)
    return sorted(hits)


def vertex_runs(contour):
    runs = {}
    n = len(contour)
    for i, (x, y, on) in enumerate(contour):
        if not on or math.dist(contour[i - 1][:2], (x, y)) <= 1.5:
            continue
        j = (i + 1) % n
        while j != i and math.dist(contour[j][:2], (x, y)) <= 1.5:
            j = (j + 1) % n
        if j == i:
            continue
        run = list(range(i, j)) if j > i else [*range(i, n), *range(j)]
        if contour[run[-1]][2] and all(contour[(edge + offset) % n][2] for edge, offset in
                                       ((i, -1 if contour[i - 1][2] else -2),
                                        (run[-1], 1 if contour[j][2] else 2))):
            runs[i] = run
    return runs


def adjacent(contour, index, direction):
    n = len(contour)
    control = (index + direction) % n
    if contour[control][2]:
        return contour[control][:2], None
    return contour[(control + direction) % n][:2], control


def trim_edge(contour, vertex, endpoint, control, extent, moves):
    chord = math.dist(vertex, endpoint)
    if control is None:
        return [a + (b - a) * extent / chord for a, b in zip(vertex, endpoint)]
    point = contour[control][:2]
    fraction = extent / max(chord, 2 * math.dist(vertex, point))
    moves[control] = [a + (b - a) * fraction for a, b in zip(point, endpoint)]
    return [(1-fraction)**2*a + 2*fraction*(1-fraction)*b + fraction**2*c
            for a, b, c in zip(vertex, point, endpoint)]


def encoded(contours):
    return [[[round(x), round(y), on] for x, y, on in c] for c in contours]


def exposed_indices(contours):
    points = sharp_vertices(contours)
    return {(ci, i) for ci, contour in enumerate(contours) for i in vertex_runs(contour)
            if any(math.dist(contour[i][:2], point) <= 1.5 for point in points)}


def medium_bold(contours, heavy):
    return [[[x + (u - x) * 300 / 530, y + (v - y) * 300 / 530, on]
             for (x, y, on), (u, v, _) in zip(c, d, strict=True)]
            for c, d in zip(contours, heavy, strict=True)]



def tuck_exposed(outlines, records):
    result = dict(outlines)
    tucked = {}
    for (w, rond), contours in outlines.items():
        if not rond:
            continue
        encoded_contours = encoded(contours)
        keys = exposed_indices(encoded_contours)
        by_contour = {}
        for ci, i in sorted(keys):
            by_contour.setdefault(ci, []).append(i)
        for ci, indices in by_contour.items():
            contour = encoded_contours[ci]
            paths = to_path([c for j, c in enumerate(encoded_contours) if j != ci])
            runs = vertex_runs(contour)
            replacement = list(contours[ci])
            for i in indices:
                run = runs[i]
                v = contour[i][:2]
                p, _ = adjacent(contour, i, -1)
                q, _ = adjacent(contour, run[-1], 1)
                u, t = (unit(a[0] - v[0], a[1] - v[1]) for a in (p, q))
                directions = (unit(u[0] + t[0], u[1] + t[1]), u, t)
                limit = min(math.dist(v, p), math.dist(v, q)) * .5
                inside = next((point for distance in (2, 4, 8, 16, 24, 32, 48, 64, 96)
                               if distance <= limit
                               for dx, dy in directions
                               if paths.contains(point := (round(v[0] + dx * distance), round(v[1] + dy * distance)))), None)
                if inside is None:
                    continue
                for j in run:
                    replacement[j] = [*inside, contour[j][2]]
                if rond == 100:
                    tucked[w, ci, i] = inside
            if replacement != contours[ci]:
                if result[w, rond] is contours:
                    result[w, rond] = list(contours)
                result[w, rond][ci] = replacement
    if not tucked:
        return outlines, records
    updated = []
    for row in records:
        start, end = row["slot"]
        point = next((tucked[row["w"], row["ci"], i] for i in range(start, end)
                      if (row["w"], row["ci"], i) in tucked), None)
        updated.append(dict(row, note="tucked", apex_midpoint=point) if point is not None else row)
    return result, updated


def round_exposed(outlines, records, scale):
    masters = {w: encoded(outlines[w, 100]) for w in WEIGHTS}
    active = {w: exposed_indices(masters[w]) for w in WEIGHTS}
    mid = exposed_indices(medium_bold(masters[400], masters[930]))
    active[400].update(mid)
    active[930].update(mid)
    targets = set().union(*active.values())
    if not targets:
        return outlines, records

    by_contour = {}
    for ci, i in sorted(targets):
        by_contour.setdefault(ci, []).append(i)

    result = {}
    applied = {}
    for (weight, rond), contours in outlines.items():
        result[weight, rond] = list(contours)
        for ci, indices in by_contour.items():
            contour = contours[ci]
            basis = [[round(x), round(y), on] for x, y, on in contour] if rond else contour
            runs = vertex_runs(basis) if rond else {}
            moves, inserts = {}, {}
            for i in indices:
                v = contour[i][:2]
                run = runs.get(i) if (ci, i) in active[weight] else None
                a = b = v
                if run:
                    v = basis[i][:2]
                    prev, control_in = adjacent(basis, i, -1)
                    nxt, control_out = adjacent(basis, run[-1], 1)
                    extent = min(math.dist(v, prev), math.dist(v, nxt)) * scale * rond / 100
                    a = trim_edge(basis, v, prev, control_in, extent, moves)
                    b = trim_edge(basis, v, nxt, control_out, extent, moves)
                    moves.update({j: b for j in run[1:]})
                    if rond == 100:
                        inward = unit(prev[0] - v[0], prev[1] - v[1])
                        outward = unit(nxt[0] - v[0], nxt[1] - v[1])
                        turn = math.acos(max(-1, min(1, -sum(x * y for x, y in zip(inward, outward)))))
                        if turn:
                            midpoint = tuple((x + 2 * y + z) / 4 for x, y, z in zip(a, v, b))
                            applied[weight, ci, i] = (contour[i][:2], extent, extent / math.tan(turn / 2), midpoint)
                inserts[i] = [[*a, 1], [*((x + y) / 2 for x, y in zip(a, v)), 0],
                              [*((x + y) / 2 for x, y in zip(v, b)), 0]]
                moves[i] = b
            result[weight, rond][ci] = [q for i, p in enumerate(contour)
                                       for q in [*inserts.get(i, ()), [*moves.get(i, p[:2]), p[2]]]]
    updated = []
    for record in records:
        ci = record["ci"]
        indices = by_contour.get(ci, ())
        start, end = record["slot"]
        change = next((applied.pop((record["w"], ci, i)) for i in indices
                       if start <= i < end and (record["w"], ci, i) in applied), None)
        if change:
            _, extent, radius, midpoint = change
            record = dict(record, e=extent, r=radius, convex=True, note="exposed round",
                          round_curve=True, apex_midpoint=midpoint)
        shifted = (start + 3 * sum(i < start for i in indices), end + 3 * sum(i < end for i in indices))
        updated.append(dict(record, slot=shifted))

    for weight in sorted({w for w, _, _ in applied}):
        existing = outlines[weight, 100]
        rows, _, _ = analyse_master([explicit(c) for c in existing], {"min_angle": MIN_CORNER_ANGLE})
        for (w, ci, i), (point, extent, radius, midpoint) in applied.items():
            if w != weight:
                continue
            row = next((row for row in rows[ci] if row and row["v"] == point
                        and (row.get("t_in") or row.get("t_out"))), None)
            if row is None:
                continue
            thickness = min(t for t in (row.get("t_in"), row.get("t_out")) if t)
            slot = i + 3 * sum(j < i for j in by_contour[ci])
            key = min((r["k"] for r in updated if r["w"] == w and r["ci"] == ci), default=0) - 1
            updated.append(dict(w=w, ci=ci, k=key, next_k=key, slot=(slot, slot + 4), v=point,
                                e=extent, r=radius, rt=ALLO_CORNER_RATIO[w] * thickness, t=thickness,
                                note="exposed round", convex=True, kind="corner", moved_to_end=False, apex_midpoint=midpoint,
                                stroke_end=False, round_curve=True, capped=False, skewed=False))
    return result, updated


def measure_coverage(outlines, records):
    updated = list(records)
    for w in WEIGHTS:
        contours = encoded(outlines[w, 100])
        candidates = [(i, r) for i, r in enumerate(updated)
                      if r["w"] == w and r["note"] in ("hidden", "partly_covered", "exposed round", "tucked")]
        if not candidates:
            continue
        exposed = set(sharp_vertices(contours))
        covering = {}
        for i, row in candidates:
            ci, point = row["ci"], tuple(round(x) for x in row.get("apex_midpoint", row["v"]))
            if row["note"] != "exposed round" and any(math.dist(point, hit) < .001 for hit in exposed):
                updated[i] = dict(row, convex=True, note="exposed sharp")
            else:
                if ci not in covering:
                    covering[ci] = to_path([c for j, c in enumerate(contours) if j != ci])
                if covering[ci].contains(row.get("apex_midpoint", point)):
                    updated[i] = dict(row, note="hidden")
                elif row["note"] == "tucked":
                    updated[i] = dict(row, note="exposed sharp", convex=True)
    return updated


def sharp_count(outlines):
    regular = encoded(outlines[400, 100])
    heavy = encoded(outlines[930, 100])
    return sum(len(sharp_vertices(contours)) for contours in (regular, medium_bold(regular, heavy), heavy))
