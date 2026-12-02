import math

import pathops

from common import ALLO_CORNER_RATIO, MIN_CORNER_ANGLE, WEIGHTS
from geom import unit
from measure_helpers import sarea
from round_geometry import analyse_master, explicit
from seam_arcs import extend_handles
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



def indexed_segments(contour):
    n = len(contour)
    found = []
    for i, point in enumerate(contour):
        j = (i + 1) % n
        if not point[2]:
            continue
        if contour[j][2]:
            found.append((i, None, j))
        elif contour[(j + 1) % n][2]:
            found.append((i, j, (j + 1) % n))
    return found


def segment_point(contour, segment, t):
    start, control, end = (None if k is None else contour[k][:2] for k in segment)
    if control is None:
        return [a + (b - a) * t for a, b in zip(start, end)], [b - a for a, b in zip(start, end)]
    point = [(1 - t) ** 2 * a + 2 * t * (1 - t) * c + t * t * b for a, c, b in zip(start, control, end)]
    return point, [2 * (1 - t) * (c - a) + 2 * t * (b - c) for a, c, b in zip(start, control, end)]


def covered_along(contour, segments, index, backward, covered_at, depth):
    passed = []
    for _ in range(3):
        segment = next((s for s in segments if s[2 if backward else 0] == index), None)
        if segment is None:
            return None
        length = math.dist(contour[segment[0]][:2], contour[segment[2]][:2])
        steps = max(2, math.ceil(length))
        for step in range(1, steps + 1):
            t = 1 - step / steps if backward else step / steps
            if covered_at(*segment_point(contour, segment, t)):
                margin = min(1, depth / max(length, 1e-9))
                return segment, max(0.0, t - margin) if backward else min(1.0, t + margin), passed
        passed.append(segment)
        index = segment[0 if backward else 2]
    return None


def cut_polygon(contour, entry, exit_, passed_in, passed_out, run):
    (segment, t_in), (last, t_out) = entry, exit_
    points = [segment_point(contour, segment, t_in + (1 - t_in) * i / 8)[0] for i in range(9)]
    for part in reversed(passed_in):
        points += [segment_point(contour, part, i / 8)[0] for i in range(1, 9)]
    points += [contour[i][:2] for i in run]
    for part in passed_out:
        points += [segment_point(contour, part, i / 8)[0] for i in range(9)]
    points += [segment_point(contour, last, t_out * i / 8)[0] for i in range(9)]
    return [[x, y, 1] for x, y in points]


def grazes(contour, segment, t, others, sign):
    point, tangent = segment_point(contour, segment, t)
    tx, ty = unit(*tangent)
    inward = point[0] - sign * ty * .75, point[1] + sign * tx * .75
    outward = point[0] + sign * ty * .75, point[1] - sign * tx * .75
    return others.contains(inward) and not others.contains(outward)


def clip_corner(contour, run, others, covered, depth):
    segments = indexed_segments(contour)
    sign = 1 if sarea(contour) > 0 else -1

    def covered_at(point, tangent):
        tx, ty = unit(*tangent)
        return others.contains((point[0] - sign * ty * .75, point[1] + sign * tx * .75))

    backward = covered_along(contour, segments, run[0], True, covered_at, depth)
    forward = covered_along(contour, segments, run[-1], False, covered_at, depth)
    if backward is None or forward is None:
        return None
    entry_segment, t_in, passed_in = backward
    exit_segment, t_out, passed_out = forward
    first, last = entry_segment[2], exit_segment[0]
    if first == last:
        slide_back = grazes(contour, entry_segment, .25, others, sign)
        if slide_back == grazes(contour, exit_segment, .75, others, sign):
            return None
        if slide_back:
            last, t_out = exit_segment[2], 1.0
        else:
            first, t_in = entry_segment[0], 0.0
    n = len(contour)
    chain = [first]
    while chain[-1] != last:
        chain.append((chain[-1] + 1) % n)
        if len(chain) > n:
            return None
    if len(chain) < 2:
        return None
    entry = segment_point(contour, entry_segment, t_in)[0]
    exit_point = segment_point(contour, exit_segment, t_out)[0]
    if not all(others.contains(tuple(a + (b - a) * i / 20 for a, b in zip(entry, exit_point))) for i in range(1, 20)):
        return None
    cut = to_path([cut_polygon(contour, (entry_segment, t_in), (exit_segment, t_out), passed_in, passed_out, run)])
    uncovered = pathops.op(cut, covered, pathops.PathOp.DIFFERENCE)
    if abs(uncovered.area) > max(2.0, 0.02 * abs(cut.area)):
        return None
    clipped = [list(point) for point in contour]
    for k, index in enumerate(chain):
        share = k / (len(chain) - 1)
        clipped[index][:2] = [a + (b - a) * share for a, b in zip(entry, exit_point)]
    if entry_segment[1] is not None:
        start, control = contour[entry_segment[0]][:2], contour[entry_segment[1]][:2]
        clipped[entry_segment[1]][:2] = [a + (c - a) * t_in for a, c in zip(start, control)]
    if exit_segment[1] is not None:
        control, end = contour[exit_segment[1]][:2], contour[exit_segment[2]][:2]
        clipped[exit_segment[1]][:2] = [c + (b - c) * t_out for c, b in zip(control, end)]
    return clipped, tuple((a + b) / 2 for a, b in zip(entry, exit_point))


def exposed_by_roundness(outlines):
    found = {}
    for (w, rond), contours in outlines.items():
        if rond:
            found.setdefault(rond, set()).update(exposed_indices(encoded(contours)))
    found[100] |= exposed_indices(medium_bold(encoded(outlines[400, 100]), encoded(outlines[930, 100])))
    return found


def clip_exposed(outlines, records, only=None):
    result = dict(outlines)
    clipped = {}
    targets = exposed_by_roundness(outlines)
    for w, rond in sorted(outlines):
        contours = outlines[w, rond]
        if not rond:
            continue
        current = list(contours)
        sources = outlines[w, 0]
        for ci, i in sorted(targets[rond]):
            if only is not None and (ci, i) not in only:
                continue
            runs = vertex_runs(encoded([current[ci]])[0])
            if i not in runs:
                continue
            others = to_path([c for j, c in enumerate(encoded(current)) if j != ci])
            covered = to_path([c for j, c in enumerate(sources) if j != ci])
            vertex = current[ci][i][:2]
            regular = encoded(result[400, 100]) if (w, rond) == (930, 100) else None

            def shapes(contours):
                yield contours, vertex
                if regular is not None:
                    yield medium_bold(regular, contours), medium_bold([regular[ci]], [contours[ci]])[0][i][:2]

            before = [set(sharp_vertices(shape)) for shape, _ in shapes(encoded(current))]
            for depth in (1.5, 4, 8, 16):
                cut = clip_corner(current[ci], runs[i], others, covered, depth)
                if cut is None:
                    continue
                trial = encoded(current[:ci] + [cut[0]] + current[ci + 1:])
                if all(not any(math.dist(hit, point) < 12 or all(math.dist(hit, old) > .5 for old in previous)
                               for hit in sharp_vertices(shape))
                       for (shape, point), previous in zip(shapes(trial), before)):
                    break
            else:
                continue
            current[ci], midpoint = cut
            if rond == 100:
                clipped[w, ci, i] = midpoint
        if current != contours:
            result[w, rond] = current
    if not clipped:
        return outlines, records
    updated = []
    for row in records:
        start, end = row["slot"]
        point = next((clipped[row["w"], row["ci"], i] for i in range(start, end)
                      if (row["w"], row["ci"], i) in clipped), None)
        updated.append(dict(row, note="tucked", apex_midpoint=point) if point is not None else row)
    return result, updated


def round_exposed(outlines, records, scale, only=None, bias=(1.0, 1.0), force=None):
    masters = {w: encoded(outlines[w, 100]) for w in WEIGHTS}
    active = {w: exposed_indices(masters[w]) for w in WEIGHTS}
    mid = exposed_indices(medium_bold(masters[400], masters[930]))
    active[400].update(mid)
    active[930].update(mid)
    if force:
        for w, runs in force.items():
            active[w].update(runs)
    targets = set().union(*active.values())
    if only is not None:
        targets &= only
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
                    base_extent = min(math.dist(v, prev), math.dist(v, nxt)) * scale * rond / 100
                    extent_in = min(math.dist(v, prev), base_extent * bias[0])
                    extent_out = min(math.dist(v, nxt), base_extent * bias[1])
                    extent = math.sqrt(extent_in * extent_out)
                    a = trim_edge(basis, v, prev, control_in, extent_in, moves)
                    b = trim_edge(basis, v, nxt, control_out, extent_out, moves)
                    moves.update({j: b for j in run[1:]})
                    if rond == 100:
                        inward = unit(prev[0] - v[0], prev[1] - v[1])
                        outward = unit(nxt[0] - v[0], nxt[1] - v[1])
                        turn = math.acos(max(-1, min(1, -sum(x * y for x, y in zip(inward, outward)))))
                        if turn:
                            midpoint = tuple((x + 2 * y + z) / 4 for x, y, z in zip(a, v, b))
                            arms = (math.dist(v, [round(x) for x in a]), math.dist(v, [round(x) for x in b]))
                            applied[weight, ci, i] = (contour[i][:2], extent, extent / math.tan(turn / 2), midpoint, arms)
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
            _, extent, radius, midpoint, (e_in, e_out) = change
            record = dict(record, e=extent, r=radius, convex=True, note="exposed round",
                          round_curve=True, apex_midpoint=midpoint, e_in=e_in, e_out=e_out)
        shifted = (start + 3 * sum(i < start for i in indices), end + 3 * sum(i < end for i in indices))
        updated.append(dict(record, slot=shifted))

    for weight in sorted({w for w, _, _ in applied}):
        existing = outlines[weight, 100]
        rows, _, _ = analyse_master([explicit(c) for c in existing], {"min_angle": MIN_CORNER_ANGLE})
        for (w, ci, i), (point, extent, radius, midpoint, _) in applied.items():
            if w != weight:
                continue
            row = next((row for row in rows[ci] if row and row["v"] == point
                        and (row.get("t_in") or row.get("t_out"))), None)
            if row is None:
                continue
            thickness = min(t for t in (row.get("t_in"), row.get("t_out")) if t)
            slot = i + 3 * sum(j < i for j in by_contour[ci])
            key = min(0, min((r["k"] for r in updated if r["w"] == w and r["ci"] == ci), default=0)) - 1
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


def treatments(out, records, problems):
    clipped, rows = clip_exposed(out, records)
    if clipped is not out:
        yield "clip", clipped, rows
        for scale in (.08, .12):
            small, small_rows = round_exposed(clipped, rows, scale)
            if small is not clipped:
                yield f"clip and round remaining runs {scale}", small, small_rows
    bends = [(w, point) for kind, w, point in problems if kind == "right angle"]
    if len(bends) == 1:
        w, point = bends[0]
        targets = {(ci, i) for ci, i in exposed_by_roundness(out)[100]
                   if math.dist(out[w, 100][ci][i][:2], point) <= 1.5}
        if targets:
            rounded, updated = round_exposed(out, records, .15, only=targets)
            slots = {(w, row["ci"], row["k"]) for row in updated
                     if row["w"] == w and math.dist(row["v"], point) <= 1.5}
            yield "round local angle and extend tangent handles", *extend_handles(rounded, updated, slots, .4)
    bases = [(clipped, rows)]
    if clipped is not out:
        bases.append((out, records))
    for basis, rows in bases:
        forced = {}
        for kind, w, point in problems:
            if kind != "sharp":
                continue
            for ci, contour in enumerate(encoded(basis[w, 100])):
                for i in vertex_runs(contour):
                    if math.dist(contour[i][:2], point) <= 8:
                        forced.setdefault(w, set()).add((ci, i))
        if forced:
            targets = set().union(*forced.values())
            for scale in (.5, .55, .2, .08):
                rounded, updated = round_exposed(basis, rows, scale, only=targets, force=forced)
                if rounded is not basis:
                    yield f"round exposed source corner {scale}", rounded, updated
                    for extent in (.08, .2):
                        finish, records_after = round_exposed(rounded, updated, extent)
                        if finish is not rounded:
                            yield f"round source corner {scale} and remaining runs {extent}", finish, records_after
        first = round_exposed(basis, rows, .68)
        if first[0] is not basis:
            yield "round .68", *round_exposed(*first, .68)
    for scale in (0.2, 0.08):
        first = round_exposed(out, records, scale)
        if first[0] is not out:
            yield f"round {scale}", *round_exposed(*first, scale)
    for target in sorted(set().union(*exposed_by_roundness(out).values()))[:4]:
        clipped, rows = clip_exposed(out, records, only={target})
        if clipped is not out:
            yield "clip run", clipped, rows
        for bias in ((1.25, 1.0), (1.0, 1.25)):
            rounded, rows = round_exposed(out, records, 0.12, only={target}, bias=bias)
            if rounded is not out:
                yield "round run", rounded, rows
