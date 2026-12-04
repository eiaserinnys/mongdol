import math

from shapely.geometry import Point
from shapely.ops import nearest_points

from common import WEIGHTS
from retraces import trim_retraces
from union import deriv, ev, project, segments


def restore_groups(source, witnesses):
    groups = set()
    for hit in witnesses:
        if hit["change"] != "removed":
            continue
        w, point = hit["weight"], hit["point"]
        distances = []
        for ci, contour in enumerate(source[w]):
            if trim_retraces(contour) == contour:
                continue
            bounds = [math.dist(vertex[:2], point) for vertex in contour]
            if min(bounds) > max(32, hit["distance"]):
                continue
            distances.append((min(project(edge, point)[1] for edge in segments([contour])[0]), ci))
        if distances and (closest := min(distances))[0] < 2:
            groups.add(closest[1])
    return tuple(sorted(groups))


def sharp_trace(contour):
    outline = [(tuple(a), tuple(control or ()), tuple(b)) for a, control, b in segments([contour])[0]
               if a != b or control is not None and control != a]
    return min((tuple(outline[i:] + outline[:i]) for i in range(len(outline))), default=())


def matching_slot(contour, row, base_out, previous):
    start, stop = row["slot"]
    first, last = previous["slot"]
    w, ci = previous["w"], previous["ci"]
    length = stop - start
    for offset in range(first, last - length + 1):
        if contour[start:stop] != base_out[w, 0][ci][offset:offset + length]:
            continue
        if last - first == length:
            return range(offset, offset + length)
        neighbors = [base_out[w, r][ci] for r in (50, 100)]
        if all(sharp_trace(c[offset:offset + length]) == sharp_trace(c[first:last])
               and c[offset][:2] == c[first][:2] and c[offset + length - 1][:2] == c[last - 1][:2]
               for c in neighbors):
            return range(offset, offset + length)
    return ()


def graft(out, records, base_out, base_records, witnesses, reach):
    replacements = {}
    row_sources = {(row["w"], row["ci"], tuple(row["v"])): row for row in base_records}
    grafted_rows = list(records)
    for w in sorted({hit["weight"] for hit in witnesses}):
        points = [hit["point"] for hit in witnesses if hit["weight"] == w]
        source_traces = [sharp_trace(c) for c in base_out[w, 0]]
        for ci, contour in enumerate(out[w, 0]):
            trace = sharp_trace(contour)
            matches = [j for j, candidate in enumerate(source_traces) if candidate == trace]
            if len(matches) != 1:
                continue
            j, = matches
            donor = base_out[w, 0][j]
            correspondence = {}
            for i, (x, y, on) in enumerate(contour):
                if not any(math.dist((x, y), point) <= reach for point in points):
                    continue
                if contour == donor:
                    correspondence[i] = i
                else:
                    indices = [n for n, value in enumerate(donor) if tuple(value) == (x, y, on)]
                    if len(indices) == 1:
                        correspondence[i] = indices[0]
            restored_slots = []
            for i, row in enumerate(records):
                if row["w"] != w or row["ci"] != ci:
                    continue
                start, stop = row["slot"]
                slot = range(start, stop)
                if not any(k in correspondence for k in slot) and not any(
                        math.dist(row["v"], point) <= reach for point in points):
                    continue
                previous = row_sources.get((w, j, tuple(row["v"])))
                if previous is not None and "enter" in previous and "enter" in row:
                    donor_slot = matching_slot(contour, row, base_out, previous)
                    if donor_slot:
                        correspondence.update(zip(slot, donor_slot))
                        restored_slots.append((i, row, previous))
                        continue
                for k in slot:
                    correspondence.pop(k, None)
            for r in (50, 100):
                donor = base_out[w, r][j]
                candidate = out[w, r][ci]
                restored = [donor[correspondence[k]] if k in correspondence else value
                            for k, value in enumerate(candidate)]
                if restored != candidate:
                    replacements[w, r, ci] = restored
            if (w, 100, ci) in replacements:
                fields = ("e", "r", "enter", "exit", "round_curve", "capped", "skewed", "note", "stroke_end")
                for i, row, previous in restored_slots:
                    grafted = dict(row, **{key: previous[key] for key in fields})
                    for field in ("apex_midpoint", "e_in", "e_out"):
                        if field in previous:
                            grafted[field] = previous[field]
                        else:
                            grafted.pop(field, None)
                    grafted_rows[i] = grafted
    if not replacements:
        return out, records
    return ({(w, r): [replacements.get((w, r, ci), c) for ci, c in enumerate(contours)]
             for (w, r), contours in out.items()}, grafted_rows)


def arc_points(contour, start, stop):
    return [(i, contour[i:i + 4]) for i in range(start, stop - 3)
            if [p[2] for p in contour[i:i + 4]] == [1, 0, 0, 1]]


def arc_midpoint(contour, index):
    a, b = contour[index + 1:index + 3]
    return (a[0] + b[0]) / 2, (a[1] + b[1]) / 2


def owning_arc(contour, start, stop, point):
    return min((i for i, arc in arc_points(contour, start, stop) if arc[0][:2] != arc[-1][:2]),
               key=lambda i: math.dist(arc_midpoint(contour, i), point), default=None)


def shrink_slots(out, records, slots, factors):
    changed = {}
    updated = []
    for row in records:
        w, ci, k = row["w"], row["ci"], row["k"]
        if (w, ci, k) not in slots:
            updated.append(row)
            continue
        factor = factors[w]
        incoming, outgoing = factor if isinstance(factor, tuple) else (factor, factor)
        start, stop = row["slot"]
        for r in (50, 100):
            key = w, r, ci
            if key not in changed:
                changed[key] = list(out[w, r][ci])
            sharp, rounded = out[w, 0][ci], changed[key]
            split = (start + stop + 1) // 2
            if incoming != outgoing and stop - start == 7 and rounded[start + 3][2]:
                if all(point[:2] == rounded[start][:2] for point in rounded[start + 1:start + 4]):
                    split = start + 5
                elif all(point[:2] == rounded[start + 3][:2] for point in rounded[start + 4:stop]):
                    split = start + 2
            for i in range(start, stop):
                x, y, on = rounded[i]
                u, v, _ = sharp[i]
                arm = incoming if i < split else outgoing
                rounded[i] = [round(u + arm * (x - u)), round(v + arm * (y - v)), on]
        emitted = changed[w, 100, ci]
        factor = math.sqrt(incoming * outgoing)
        update = dict(row, e=row["e"] * factor, r=row["r"] * factor,
                      enter=(emitted[start][:2], row["enter"][1]),
                      exit=(emitted[stop - 1][:2], row["exit"][1]),
                      e_in=math.dist(row["v"], emitted[start][:2]),
                      e_out=math.dist(row["v"], emitted[stop - 1][:2]))
        if "apex_midpoint" in row:
            owner = owning_arc(out[w, 100][ci], start, stop, row["apex_midpoint"])
            if owner is not None:
                update["apex_midpoint"] = arc_midpoint(emitted, owner)
        updated.append(update)
    return ({(w, r): [changed.get((w, r, ci), c) for ci, c in enumerate(contours)]
             for (w, r), contours in out.items()}, updated)


def align_arc_slots(out, records, keys):
    changed = {}
    for row in records:
        w, ci, k = row["w"], row["ci"], row["k"]
        start, stop = row["slot"]
        if (ci, k) not in keys or stop - start != 7:
            continue
        for r in (50, 100):
            slot = out[w, r][ci][start:stop]
            if ([p[2] for p in slot] != [1, 0, 0, 1, 0, 0, 1]
                    or any(p[:2] != slot[0][:2] for p in slot[1:4]) or slot[3][:2] == slot[-1][:2]):
                continue
            contour = changed.setdefault((w, r, ci), list(out[w, r][ci]))
            arc = slot[3:]
            last = arc[-1]
            contour[start:stop] = [*arc, [*last[:2], 0], [*last[:2], 0], last]
    return {(w, r): [changed.get((w, r, ci), c) for ci, c in enumerate(contours)]
            for (w, r), contours in out.items()}


def balance_contact_ends(out, records, slots):
    weights = tuple(sorted({w for w, _, _ in slots}))
    if weights not in ((45, 400), tuple(WEIGHTS)):
        return
    active = {(row["w"], row["ci"], row["k"]): row for row in records
              if (row["w"], row["ci"], row["k"]) in slots and row["slot"][1] - row["slot"][0] == 7}
    contours = {(ci, k) for _, ci, k in active
                if all((w, ci, k) in active for w in weights)}
    anchor = weights[-1]
    for end in sorted(contours):
        if any(active[w, *end]["kind"] != "end" for w in weights):
            continue
        tip_row = active[anchor, *end]
        partner = next((row for row in records if row["w"] == anchor and row["ci"] == end[0]
                        and row["next_k"] == end[1] and row["kind"] == "end"
                        and 1 <= row["Lout"] <= 1.3 * min(row["t"], tip_row["t"])), None)
        if partner is None:
            continue
        for neighbor in sorted(contours):
            if neighbor[0] == end[0] or active[anchor, *neighbor]["kind"] == "end":
                continue
            if any(math.dist(active[w, *end]["v"], active[w, *neighbor]["v"]) > active[w, *end]["t"] for w in weights):
                continue
            end_slots = {(w, *end) for w in weights}
            other_slots = {(w, *neighbor) for w in weights}
            if anchor == 400:
                options = (((.85, .22), (.35, .8)), ((.95, .12), (.45, .7)))
                tip_factors, side_factors = {45: .95}, {45: .75}
            else:
                options = (((.77, .25), (.42, .65)),)
                tip_factors, side_factors = {45: .9, 400: .7}, {45: .35, 400: .35}
            for tip, side in options:
                for a, b in ((tip, side), (tip[::-1], side[::-1])):
                    adjusted, rows = shrink_slots(out, records, end_slots, tip_factors | {anchor: a})
                    if anchor == 930:
                        adjusted, rows = shrink_slots(adjusted, rows, {(930, end[0], partner["k"])}, {930: 1.5})
                    adjusted, rows = shrink_slots(adjusted, rows, other_slots, side_factors | {anchor: b})
                    if anchor == 930:
                        adjusted, rows = extend_handles(adjusted, rows, {(930, *neighbor)}, .6)
                    yield align_arc_slots(adjusted, rows, {end, neighbor}), rows


def slot_radius(points):
    a, b, c, d = (p[:2] for p in points)
    mid = [(x + y) / 2 for x, y in zip(b, c)]
    cross = abs((mid[0] - a[0]) * (d[1] - a[1]) - (mid[1] - a[1]) * (d[0] - a[0]))
    return math.dist(a, mid) * math.dist(mid, d) * math.dist(d, a) / (2 * cross) if cross else 0


def advance_cap(out, records, left, right, fraction):
    w, ci = left["w"], left["ci"]
    first, join = left["slot"]
    second, stop = right["slot"]
    vx, vy = (b - a for a, b in zip(left["v"], right["v"]))
    length = math.hypot(vx, vy)
    if length == 0:
        return out, records
    nx, ny = -vy / length, vx / length
    target = tuple((a + b) / 2 for a, b in zip(left["v"], right["v"]))
    adjusted = dict(out)
    for r in (50, 100):
        contours = list(out[w, r])
        contour = list(contours[ci])
        x, y = ((a + b) / 2 for a, b in zip(contour[join - 1][:2], contour[second][:2]))
        distance = fraction * ((target[0] - x) * nx + (target[1] - y) * ny)
        for i in (join - 2, join - 1, second, second + 1):
            x, y, on = contour[i]
            contour[i] = [round(x + distance * nx), round(y + distance * ny), on]
        contours[ci] = contour
        adjusted[w, r] = contours
    contour, original = adjusted[w, 100][ci], out[w, 100][ci]
    changed = {}
    for row, start, end, field, point_index in ((left, first, join, "exit", join - 1),
                                                 (right, second, stop, "enter", second)):
        before = slot_radius(original[start:end])
        after = slot_radius(contour[start:end])
        updated = dict(row, **{field: (contour[point_index][:2], row[field][1])})
        if before:
            updated["r"] *= after / before
        if "apex_midpoint" in row:
            updated["apex_midpoint"] = arc_midpoint(contour, start)
        changed[row["k"]] = updated
    return adjusted, [changed.get(row["k"], row) if (row["w"], row["ci"]) == (w, ci) else row for row in records]


def moving_waist_candidates(out, records, mid_slots):
    high = set(mid_slots.get(650, {}).get(930, ()))
    if len(high) != 2:
        return
    caps = {(row["w"], row["ci"], row["k"]): row for row in records
            if row["capped"] and (row["w"], row["ci"], row["k"]) in high}
    for (w, ci, _), left in caps.items():
        right = caps.get((w, ci, left["next_k"]))
        if right is None:
            continue
        a, b = left["slot"], right["slot"]
        if a[1] != b[0] or a[1] - a[0] != 4 or b[1] - b[0] != 4:
            continue
        low = {slot for slots in mid_slots.get(200, {}).values() for slot in slots}
        basis, rows = out, records
        if low:
            basis, rows = shrink_slots(out, records, low, {45: .55, 400: .55})
            basis = align_arc_slots(basis, rows, {slot[1:] for slot in low})
        for fraction in (.6, .75, .45):
            yield advance_cap(basis, rows, left, right, fraction)


def independent_guides(guides):
    groups = []
    for weight, slots in guides:
        keys = {slot[1:] for pair in slots.values() for slot in pair}
        group = [(weight, slots)]
        for i in reversed([i for i, (other, _) in enumerate(groups) if keys & other]):
            other, members = groups.pop(i)
            keys.update(other)
            group.extend(members)
        if keys:
            groups.append((keys, group))
    return groups


def group_candidates(out, records, keys, group):
    slots = {slot for _, by_weight in group for pair in by_weight.values() for slot in pair}
    mids = {}
    for weight, by_weight in group:
        if weight is not None:
            mids.setdefault(weight, by_weight)
    yield from balance_contact_ends(out, records, slots)
    yield from moving_waist_candidates(out, records, mids)
    aligned = align_arc_slots(out, records, keys)
    yield aligned, records
    for factor in (.9, .75, .55, .42, .35):
        yield shrink_slots(aligned, records, slots, {w: factor for w, _, _ in slots})


def overlap_fringe_candidates(out, records, problem):
    kind, weight, point = problem
    if kind != "notch" or weight != 930:
        return
    nearby = []
    for row in records:
        if row["w"] != weight or "enter" not in row:
            continue
        ci, (first, edge) = row["ci"], row["slot"]
        contour = out[weight, 100][ci]
        if (edge + 1 >= len(contour) or [p[2] for p in contour[edge - 1:edge + 2]] != [1, 0, 1]
                or math.dist(contour[first][:2], point) > 16
                or any(p[:2] != contour[first][:2] for p in contour[first:edge])):
            continue
        segment = tuple(tuple(p[:2]) for p in contour[edge - 1:edge + 2])
        t, distance = project(segment, point)
        if 0 < t <= .08 and 0 < distance <= 3:
            nearby.append((distance, ci, edge, t, segment, row))
    for distance, ci, edge, t, segment, row in sorted(nearby, key=lambda hit: hit[:3])[:1]:
        if not all([p[2] for p in contours[ci][edge - 1:edge + 2]] == [1, 0, 1] for contours in out.values()):
            continue
        join = round(3 * t, 2)
        direction = tuple(v - u for u, v in zip(ev(segment, t), point))
        tangent = deriv(segment, t)
        size = math.hypot(*tangent)
        if not size:
            continue
        for scale in (5.5, 6.5):
            shift = tuple(round(scale * normal + along * distance / (2 * size))
                          for normal, along in zip(direction, tangent))
            yield subdivide_fringe(out, records, row, edge, join, shift)


def subdivide_fringe(out, records, row, edge, fraction, shift):
    ci, w = row["ci"], row["w"]
    start = row["slot"][0]

    def lerp(a, b):
        return [x + fraction * (y - x) for x, y in zip(a, b)]

    adjusted = {}
    for (weight, rond), contours in out.items():
        pieces = list(contours)
        contour = list(contours[ci])
        a, b, c = [p[:2] for p in contour[edge - 1:edge + 2]]
        first, second = lerp(a, b), lerp(b, c)
        knot = lerp(first, second)
        if weight == w and rond:
            movement = [d * rond / 100 for d in shift]
            for i in range(start, edge):
                if contour[i][:2] == a:
                    contour[i] = [*(p + d for p, d in zip(a, movement)), contour[i][2]]
            first = [p + .45 * d for p, d in zip(first, movement)]
        contour[edge:edge + 1] = [[*first, 0], [*knot, 1], [*second, 0]]
        pieces[ci] = contour
        adjusted[weight, rond] = pieces

    def record(actual):
        if actual["ci"] != ci:
            return actual
        slot = tuple(i + 2 * (i > edge) for i in actual["slot"])
        if actual is row:
            point = tuple(adjusted[w, 100][ci][start][:2])
            return dict(actual, slot=slot, apex_midpoint=point, enter=(point, actual["enter"][1]),
                        exit=(point, actual["exit"][1]))
        return dict(actual, slot=slot)

    return adjusted, [record(actual) for actual in records]


def extend_handles(out, records, slots, growth, maximum_ratio=.45):
    changed = {}
    updated = []
    for row in records:
        w, ci, k = row["w"], row["ci"], row["k"]
        start, stop = row["slot"]
        if ((w, ci, k) not in slots or stop - start < 4 or row["rt"] <= 0
                or not 0 < row["r"] / row["rt"] <= maximum_ratio):
            updated.append(row)
            continue
        update = dict(row)
        for r in (50, 100):
            key = w, r, ci
            contour = changed.setdefault(key, list(out[w, r][ci]))
            arcs = [(i, slot_radius(arc)) for i, arc in arc_points(contour, start, stop)]
            target = next(((i, radius) for i, radius in arcs if radius), None)
            if target is None:
                continue
            i, before = target
            for edge, handle in ((i, i + 1), (i + 3, i + 2)):
                contour[handle] = [round(y + growth * (y - x))
                                   for x, y in zip(contour[edge][:2], contour[handle][:2])] + [0]
            if r == 100:
                update["r"] *= slot_radius(contour[i:i + 4]) / before
                if "apex_midpoint" in row and i == owning_arc(out[w, 100][ci], start, stop, row["apex_midpoint"]):
                    update["apex_midpoint"] = arc_midpoint(contour, i)
        updated.append(update)
    return ({(w, r): [changed.get((w, r, ci), c) for ci, c in enumerate(contours)]
             for (w, r), contours in out.items()}, updated)


def fit_added_endpoint(out, records, witnesses, seams):
    for hit in witnesses:
        if hit["change"] != "added":
            continue
        w, r, p = hit["weight"], hit["roundness"], hit["point"]
        q = nearest_points(seams[w].boundary, Point(p))[0].coords[0]
        for j, row in enumerate(records):
            if row["w"] != w or "enter" not in row:
                continue
            ci = row["ci"]
            start, stop = row["slot"]
            contour = out[w, r][ci]
            arc = contour[start:stop]
            if len(arc) != 4 or [v[2] for v in arc] != [1, 0, 0, 1]:
                continue
            for index, handle, side in ((start, start + 1, "enter"), (stop - 1, stop - 2, "exit")):
                if math.dist(contour[index][:2], p) > .5:
                    continue
                moved = list(contour)
                for i in (index, handle):
                    x, y, on = contour[i]
                    moved[i] = [round(x + q[0] - p[0]), round(y + q[1] - p[1]), on]
                changed = list(out[w, r])
                changed[ci] = moved
                rows = list(records)
                if r == 100 and (radius := slot_radius(arc)):
                    key = "e_in" if side == "enter" else "e_out"
                    rows[j] = dict(row, **{side: (moved[index][:2], row[side][1]),
                                          key: math.dist(moved[index][:2], row["v"]),
                                          "r": row["r"] * slot_radius(moved[start:stop]) / radius})
                yield dict(out) | {(w, r): changed}, rows
