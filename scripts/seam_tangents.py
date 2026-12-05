from apex import measure_coverage
from seam_arcs import extend_handles, shrink_slots
from seam_ends import (actual_end_records, can_rebalance, cap_pairs, lost_ends, rebalance_ends,
                       rounded_ends, rounding_regressions, shape_metrics)
from seam_model import SEAM_LOCATIONS, nearby_rows, notch_guides


class ContactCandidates:
    def __init__(self, judge, recover_caps):
        self.judge = judge
        self.recover_caps = recover_caps
        self.caps = {}
        self.master = None

    def remember(self, root, edits, out, rows, problems, depth):
        if (len(problems) == 1 and problems[0][0] == "notch"
                and (self.master is None or depth < self.master[0])):
            actual = actual_end_records(measure_coverage(out, rows), self.judge.covered_caps)
            if not (rounding_regressions(self.judge.base_metrics, shape_metrics(actual))
                    or lost_ends(self.judge.base_ends, rounded_ends(actual), out, actual)):
                self.master = depth, root, edits, out, rows, problems[0]
        if (self.recover_caps and len(problems) <= 2 and len(problems) not in self.caps
                and all(p[0] == "mid notch" for p in problems)):
            if cap := recoverable_caps(self.judge, out, rows):
                self.caps[len(problems)] = root, edits, out, cap

    def candidates(self):
        if self.master:
            _, root, edits, out, rows, (_, w, point) = self.master
            nearest = nearby_rows(rows, w, point)
            if nearest:
                row = nearest[0]
                for arms in ((1., .55), (.55, 1.), (.75, .75)):
                    fitted, records = shrink_slots(out, rows, {(w, row["ci"], row["k"])}, {w: arms})
                    candidate = out | {(w, 100): fitted[w, 100]}
                    yield root, edits, "adjust full-round master at the seam", candidate, records
        for key in sorted(self.caps):
            root, edits, out, (rows, missing) = self.caps[key]
            for candidate, records in contact_tangents(self.judge, out, rows, missing):
                yield root, edits, "balance end extents and seam tangents", candidate, records


def facing_end_candidates(out, rows, problems, *, preserve_radius=False):
    mid = [p for p in problems if p[0] == "mid notch"]
    keys = {key for _, supports in notch_guides(out, rows, mid) for group in supports.values() for key in group}
    pairs = {}
    for left, right in cap_pairs(rows):
        for near, far, outgoing in ((left, right, True), (right, left, False)):
            key = near["w"], near["ci"], near["k"]
            if key in keys:
                pairs[key] = near, far, outgoing
                break
    if len({ci for _, ci, _ in pairs}) < 2:
        return
    slots = {(r["w"], r["ci"], r["k"]): r for r in rows}
    for (_, ci, k), (_, far, outgoing) in list(pairs.items()):
        for w in (45, 400, 930):
            key = w, ci, k
            partner = slots.get((w, ci, far["k"]))
            if key in keys and key not in pairs and partner and partner["e"] > 0 and slots[key]["e"] > 0:
                pairs[key] = slots[key], partner, outgoing
    plans = ((.024, .024, .45, 1.), (.024, .024, .85, .6))
    if preserve_radius:
        plans = ((.036, .022, 1., 1.), (.045, .022, .75, 1.), (.045, .022, 1., 1.))
    for regular, heavy, normal, far_normal in plans:
        candidate, records = out, rows
        for near, far, outgoing in pairs.values():
            w = near["w"]
            span = (near if outgoing else far)["Lout"]
            width = {45: .03, 400: regular, 930: heavy}[w] if preserve_radius else .024
            far_width = .77 - width if preserve_radius else .741
            for row, fraction, forward, transverse in ((near, width, outgoing, normal),
                                                       (far, far_width, not outgoing, far_normal)):
                extent = row.get("e_out" if forward else "e_in", row["e"])
                if extent <= 0:
                    break
                along = fraction * span / extent
                factors = (transverse, along) if forward else (along, transverse)
                candidate, records = shrink_slots(candidate, records, {(w, row["ci"], row["k"])}, {w: factors})
        if preserve_radius:
            for w, minimum in ((400, .8), (930, .3)):
                short = {(w, r["ci"], r["k"]) for r in records if r["w"] == w and r["convex"]
                         and r["note"] != "hidden" and 0 < r["r"] < minimum * r["rt"]}
                if not short:
                    continue
                for growth in (-.12, -.25, -.38, -.50, -.60, -.68, -.75, -.81, -.86, -.90, -.94):
                    fitted, updated = extend_handles(candidate, records, short, growth, maximum_ratio=minimum)
                    if all(r["r"] >= minimum * r["rt"] for r in updated if (r["w"], r["ci"], r["k"]) in short):
                        candidate, records = fitted, updated
                        break
            yield candidate, records
            continue
        yield candidate, records
        short = {(930, r["ci"], r["k"]) for r in records if r["w"] == 930 and r["convex"] and r["note"] != "hidden"
                 and 0 < r["r"] < .3 * r["rt"]}
        if short:
            for growth in (-.35, -.65, -.85):
                yield extend_handles(candidate, records, short, growth, maximum_ratio=.3)


def recoverable_caps(judge, out, rows):
    actual = actual_end_records(measure_coverage(out, rows), judge.covered_caps)
    missing = lost_ends(judge.base_ends, rounded_ends(actual), out, actual)
    if can_rebalance(missing):
        return actual, missing
    return None


def tangent_trials(out, rows, problems):
    seen = set()
    for _, supports in notch_guides(out, rows, problems):
        for count in (1, 2):
            sets = [keys[:count] for keys in supports.values()]
            for keys in [*sets, tuple(key for group in sets for key in group)]:
                if not keys or keys in seen:
                    continue
                seen.add(keys)
                for growth in (.35, .75, 1.3, -.25):
                    yield extend_handles(out, rows, set(keys), growth, maximum_ratio=3)


def contact_tangents(judge, out, rows, missing):
    for fitted, fitted_rows in rebalance_ends(out, rows, missing, judge.base_ends):
        problems, depth = judge.geometry(fitted, SEAM_LOCATIONS)
        for _ in range(3):
            if not problems or any(p[0] not in ('notch', 'mid notch') for p in problems):
                break
            best = None
            rank = len(problems), depth
            for candidate, records in tangent_trials(fitted, fitted_rows, problems):
                remaining, loss = judge.geometry(candidate, SEAM_LOCATIONS)
                score = len(remaining), loss
                if score >= rank or any(p[0] == 'sharp' for p in remaining):
                    continue
                actual = actual_end_records(measure_coverage(candidate, records), judge.covered_caps)
                if (lost_ends(judge.base_ends, rounded_ends(actual), candidate, actual)
                        or rounding_regressions(judge.base_metrics, shape_metrics(actual))
                        or judge.right_problems(candidate) or judge.fill_problems(candidate)[0]):
                    continue
                if not remaining:
                    yield candidate, records
                    continue
                best = candidate, records, remaining, loss
                rank = score
            if best is None:
                break
            fitted, fitted_rows, problems, depth = best
