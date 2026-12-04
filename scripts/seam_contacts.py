from common import WEIGHTS
from seam_join import ink
from seam_model import instance, nearby_rows, source_at, weight_support


def hidden_extensions(out, rows, problems):
    table = {(r["w"], r["ci"], r["k"]): r for r in rows}
    pairs = {}
    for kind, location, point in problems:
        if kind != "mid notch" or location[0] in WEIGHTS:
            continue
        low, high = weight_support(location[0])
        blended = instance(out, *location)
        for a, b in ((low, high), (high, low)):
            for near in nearby_rows(rows, a, point, blended):
                ci, k = near["ci"], near["k"]
                far = table.get((b, ci, k))
                if (far and far["note"] == "hidden" and near["note"] != "hidden"
                        and near["r"] > 0 and far["slot"] == near["slot"]):
                    pairs[a, b, ci, k] = near, far
    if not pairs:
        return
    tags = sorted(pairs)[:4]
    groups = [tags, *([tag] for tag in tags)] if len(tags) > 1 else [tags]
    for factor in (.35, .6, 1., 1.3, 1.7):
        for group in groups:
            for incoming, outgoing in ((factor, 0), (0, factor), (factor, factor)):
                candidate = dict(out)
                for tag in group:
                    a, b, ci, _ = tag
                    near, far = pairs[tag]
                    start, stop = near["slot"]
                    for rond in (50, 100):
                        visible = out[a, rond][ci]
                        run = candidate[b, rond][ci]
                        if any(tuple(q[:2]) != tuple(far["v"]) for q in run[start:stop]):
                            continue
                        first, last = visible[start], visible[stop - 1]
                        point = [v + incoming * (n - x) + outgoing * (n - y)
                                 for v, n, x, y in zip(far["v"], near["v"], first, last)]
                        curve = list(run)
                        curve[start:stop] = [[*point, q[2]] for q in run[start:stop]]
                        contours = list(candidate[b, rond])
                        contours[ci] = curve
                        candidate[b, rond] = contours
                yield candidate, rows


def follows_source(judge, base, candidate):
    for w in (125, 200, 300, 520, 650, 790):
        region = ink(source_at(judge.source, w)).buffer(3)
        for rond in (50, 100):
            prior = ink(instance(base, w, rond))
            added = ink(instance(candidate, w, rond)).difference(prior.buffer(1))
            if not added.is_empty and not region.covers(added):
                return False
    return True


def recover_tangents(out, rows, problems):
    from seam_arcs import arc_points, slot_radius
    import math

    targets = {(w, tuple(p)) for kind, w, p in problems if kind == "right angle"}
    for index, row in enumerate(rows):
        w, ci = row["w"], row["ci"]
        if row["r"] <= 0 or not targets:
            continue
        start, stop = row["slot"]
        for i, arc in arc_points(out[w, 100][ci], start, stop):
            for end, control in ((0, 1), (3, 2)):
                vertex = tuple(round(v) for v in arc[end][:2])
                if (w, vertex) not in targets or vertex != tuple(round(v) for v in arc[control][:2]):
                    continue
                tangent = [a - b for a, b in zip(row["v"], vertex)]
                size = math.hypot(*tangent)
                if size < 1:
                    continue
                for length in (1, 2, 3):
                    curve = list(out[w, 100][ci])
                    curve[i + control] = [*(round(a + d * min(1., length / size))
                                            for a, d in zip(vertex, tangent)), 0]
                    before = slot_radius(arc)
                    if before <= 0:
                        continue
                    contours = list(out[w, 100])
                    contours[ci] = curve
                    updated = list(rows)
                    updated[index] = dict(row, r=row["r"] * slot_radius(curve[i:i + 4]) / before)
                    yield out | {(w, 100): contours}, updated


def rounded_tangents(out, rows, problems):
    from seam_arcs import shrink_slots, slot_radius

    for candidate, records in recover_tangents(out, rows, problems):
        yield candidate, records
        index = next(i for i, (a, b) in enumerate(zip(rows, records)) if a is not b)
        row = records[index]
        w, ci, k = row["w"], row["ci"], row["k"]
        if w != 400 or row["r"] >= .8 * row["rt"]:
            continue
        start, stop = row["slot"]
        if stop - start != 4:
            continue
        incoming = out[w, 100][ci][start][:2] == out[w, 100][ci][start + 1][:2]
        for extent in (1.25, 1.5, 2.):
            arms = (extent, 1.) if incoming else (1., extent)
            expanded, updated = shrink_slots(candidate, records, {(w, ci, k)}, {w: arms})
            for factor in (.75, .5, .25):
                curve = list(expanded[w, 100][ci])
                arc = curve[start:stop]
                end, handle = (3, 2) if incoming else (0, 1)
                curve[start + handle] = [*(round(a + factor * (b - a))
                                           for a, b in zip(arc[end][:2], arc[handle][:2])), 0]
                radius = slot_radius(arc)
                if radius <= 0:
                    continue
                restored = updated[index]["r"] * slot_radius(curve[start:stop]) / radius
                if restored < .8 * row["rt"]:
                    continue
                contours = list(expanded[w, 100])
                contours[ci] = curve
                adjusted = list(updated)
                adjusted[index] = dict(updated[index], r=restored)
                yield expanded | {(w, 100): contours}, adjusted


def complete_contacts(judge, merge, cfg, render, strokes):
    from seam_components import assemble_components
    from seam_model import SEAM_LOCATIONS
    from seam_sections import roots, section_candidates
    from seam_support import supported_candidates
    from seam_tangents import facing_end_candidates

    def bases():
        yield "first pass", judge.base_stage, judge.base_out, judge.base_records
        combined = assemble_components(judge.source, cfg, judge)
        if combined:
            yield "components", "overlap", *combined
        for label, out, rows in section_candidates(judge.source, roots(judge.source, merge, cfg, judge), render):
            yield label, "overlap", out, rows

    closest = []
    for label, kind, base, records in bases():
        if kind not in ("merged", "overlap"):
            continue
        problems, _ = judge.geometry(base, SEAM_LOCATIONS)
        if any(k not in ("mid notch", "notch") for k, _, _ in problems):
            continue
        guides = [("mid notch", (w, 100), p) if k == "notch" else (k, w, p) for k, w, p in problems]
        locations = tuple(dict.fromkeys(loc for _, loc, _ in guides))
        def variants():
            yield label, base, records
            for candidate, rows in facing_end_candidates(base, records, guides, preserve_radius=True):
                yield label + ", retain facing ends", candidate, rows
                if label == "first pass" and judge.geometry(candidate, locations)[0]:
                    for fitted, updated in hidden_extensions(candidate, rows, problems):
                        if not judge.geometry(fitted, locations)[0] and follows_source(judge, base, fitted):
                            yield "extend buried end across the joint", fitted, updated

        for operation, out, rows in variants():
            remaining, depth = judge.geometry(out, SEAM_LOCATIONS)
            if remaining:
                rank = len(remaining), round(depth, 1)
                if (operation != "first pass" and not any(k == "sharp" for k, _, _ in remaining)
                        and rank not in [item[0] for item in closest]):
                    closest.append((rank, out, rows, remaining))
                    closest.sort(key=lambda item: item[0])
                    del closest[2:]
                continue
            angles = judge.right_problems(out)
            if angles:
                for adjusted, updated in rounded_tangents(out, rows, angles):
                    yield operation + ", restore quantized tangent", kind, adjusted, updated
            else:
                yield operation, kind, out, rows

    yield from group_contacts(judge, merge, cfg, render)

    for _, out, rows, problems in closest:
        yield from ((label, "overlap", fitted, recs)
                    for label, fitted, recs in supported_candidates(judge, strokes, problems, basis=(out, rows)))


def group_contacts(judge, merge, cfg, render):
    from seam_arcs import shrink_slots
    from seam_components import alternate_groups
    from seam_model import SEAM_LOCATIONS, notch_guides
    from seam_sections import align_duplicate_corners, roots
    from seam_tangents import facing_end_candidates

    original, _ = judge.geometry(judge.base_out, SEAM_LOCATIONS)
    if not original or any(k == "sharp" for k, _, _ in original):
        return
    def variants():
        for root in roots(judge.source, merge, cfg, judge):
            out, rows = render(root, ())
            problems, _ = judge.geometry(out, SEAM_LOCATIONS)
            guides = [("mid notch", (v, 100), p) if k == "notch" else (k, v, p)
                      for k, v, p in problems if k in ("notch", "mid notch")]
            yield root[0], out, rows
            for candidate, records in facing_end_candidates(out, rows, guides, preserve_radius=True):
                yield root[0] + ", retain facing ends", candidate, records
            for candidate, records in align_duplicate_corners(out, rows, problems):
                yield root[0] + ", align corner", candidate, records

    for label, out, rows, problems in alternate_groups(judge, variants(), original):
        if not problems:
            yield label, "overlap", out, rows
            continue
        if len(problems) > 2:
            continue
        for _, guide in notch_guides(out, rows, problems):
            slots = sorted({key for group in guide.values() for key in group})
            for keys in [[key] for key in slots] + [slots]:
                for f in (.97, .93, .85, .75, .65, .45, 1.05, 1.15):
                    c, r = shrink_slots(out, rows, set(keys), {w: f for w, _, _ in keys})
                    if not judge.geometry(c, SEAM_LOCATIONS)[0]:
                        yield label + ", adjust contact extent", "overlap", c, r
