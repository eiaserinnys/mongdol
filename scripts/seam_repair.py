from itertools import islice, zip_longest

from pathops import PathOpsError

from apex import encoded, measure_coverage, treatments
from common import RONDS, WEIGHTS
from outline_checks import MASTER_LOCATIONS, outline_failures, outline_glyph
from round_geometry import prepare_rounding
from round_safety import overlap_masters
from rounding import round_glyph
from seam_arcs import (align_arc_slots, balance_contact_ends, extend_handles, graft, group_candidates, independent_guides,
                       moving_waist_candidates, overlap_fringe_candidates, restore_groups, shrink_slots)
from seam_ends import (actual_end_records, balance_end_slots, covered_cap_vertices, end_owners, lost_ends,
                       rebalance_ends, rounded_ends, rounding_regressions, shape_metrics)
from seam_model import (MASTERS, MIDS, SEAM_LOCATIONS, crossing_candidates, instance, kink_slots, measure_at,
                        nearby_rows, notch_guides, right_angles, weight_support)

FULL_STAGES = ("merged", "overlap")
FACTORS = (0.9, 0.85, 0.8, 0.5, 0.0, 0.75, 0.25)
OPEN = "open"
LIGHT_BUDGET = 160
FULL_BUDGET = 16


class Judge:
    def __init__(self, source, base_out, base_records, upem, sharp_matches, strict, seams, base_stage):
        self.source = source
        self.base_stage = base_stage
        self.base_out = base_out
        self.base_records = base_records
        self.upem = upem
        self.sharp_matches = sharp_matches
        self.fill = strict
        self.fill_cache = {}
        self.seams = seams
        self.base_sharp = {w: set(measure_at(seams, base_out, (w, 100))[1]) for w in WEIGHTS}
        self.base_right = {w: len(points) for w, points in right_angles(base_out).items()}
        self.covered_caps = covered_cap_vertices(source, base_records, seams)
        actual = actual_end_records(base_records, self.covered_caps)
        self.base_metrics = shape_metrics(actual)
        self.base_ends = rounded_ends(actual)

    def geometry(self, out, locations):
        problems, depth = [], 0.0
        for w, r in locations:
            notches, sharp = measure_at(self.seams, out, (w, r))
            for value, point in notches:
                problems.append(("notch", w, point) if (w, r) in MASTERS else ("mid notch", (w, r), point))
                depth += value
            if (w, r) in MASTERS:
                problems.extend(("sharp", w, p) for p in sorted(set(sharp) - self.base_sharp[w]))
        return problems, depth

    def fill_at(self, weight, contours):
        key = weight, contours
        if key not in self.fill_cache:
            if len(self.fill_cache) == 32:
                self.fill_cache.pop(next(iter(self.fill_cache)))
            hits = []
            self.fill[weight].deviation(contours, violations=hits)
            self.fill_cache[key] = hits
        return self.fill_cache[key]

    def fill_problems(self, out):
        problems, witnesses = [], []
        for w in WEIGHTS:
            for r in (100, 50):
                contours = tuple(tuple((round(x), round(y), on) for x, y, on in c) for c in out[w, r])
                hits = self.fill_at(w, contours)
                witnesses.extend(dict(hit, weight=w, roundness=r) for hit in hits)
                problems.extend(("fill", w, hit["point"]) for hit in hits)
        return problems, witnesses

    def right_problems(self, out):
        return [("right angle", master, point) for w, points in right_angles(out).items()
                if len(points) > self.base_right[w] for master in weight_support(w) for point in points]

    def full(self, out, records, kind):
        witnesses = []
        return outline_failures(self.source, out, records, self.upem, False, self.sharp_matches,
                                kind != "merged", self.fill, witnesses)


def roots(source, merge, cfg, judge):
    try:
        masters, _ = merge()
    except (PathOpsError, ValueError):
        pass
    else:
        yield ("merged", "merged", masters["contours"], dict(cfg, visible_corners={}, shallow_caps=False, union_corners={}))
    owners = {w: judge.fill[w].visible_corner for w in WEIGHTS}
    trimmed = overlap_masters(source)
    raw = overlap_masters(source, preserve_arcs=range(len(source[400])))
    for label, masters in (("overlap", trimmed), ("overlap with original arcs", raw)):
        if label != "overlap" and raw == trimmed:
            continue
        options = dict(cfg, keep_overlaps=True, shallow_caps=False, union_corners=owners)
        yield label, "overlap", masters, options
        if len(masters[400]) > 1:
            yield label + " visible", "overlap", masters, dict(options, visible_corners=owners)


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

    def kink_edits():
        for ci in sorted(contours)[:3]:
            keys = [(r["w"], r["ci"], r["k"]) for r in records
                    if r["ci"] == ci and r["w"] == 930 and r["k"] >= 0 and r["round_curve"]]
            for factor in (0.9, 0.85, 0.8):
                for left, right in zip(keys, keys[1:] + keys[:1]):
                    yield [left, right], factor

    edits_by_kind = [kink_edits(), *(edits_for(k, sites) for k, sites in kinds.items())]
    for group in zip_longest(*edits_by_kind):
        for item in group:
            if item is not None and (result := proposal(*item)) is not None:
                yield result


def search(source, merge, cfg, judge, light_budget=LIGHT_BUDGET, full_budget=FULL_BUDGET):
    stats = {"light": 0, "full": 0, "passed": 0, "errors": [], "closest": None}
    best, closest = None, None
    seen, seen_outputs, queue = set(), {}, []
    prepared, weight_outputs, eased_slots = {}, {}, set()
    stop_at = light_budget

    def finished():
        return stats["light"] >= stop_at or stats["full"] >= full_budget or (best and best[0][0] == 0)

    def render(root, edits):
        name, _, masters, options = root
        if name not in prepared:
            prepared[name] = prepare_rounding(masters, options)
        out, records = {}, []
        for w in WEIGHTS:
            local = tuple((key, value) for key, value in edits if key[0] == w)
            id_ = name, w, local
            if id_ not in weight_outputs:
                factors = {key: value for key, value in local if isinstance(value, (int, float))}
                opened = {key for key, value in local if value == OPEN}
                bias = {key: value for key, value in local if isinstance(value, tuple)}
                basis = dict(options, corner_factors=factors, open_ends=opened, extent_bias=bias, ronds=RONDS)
                outlines, rows, _ = round_glyph(masters, basis, prepared=prepared[name], round_weights=(w,))
                weight_outputs[id_] = outlines, rows
            outlines, rows = weight_outputs[id_]
            out.update(outlines)
            records.extend(rows)
        return out, records

    def ease_kinks(root, edits, operation, out, records):
        slots = kink_slots(out, records, root[1] != "merged", judge.upem)
        if (root[0], frozenset(slots)) in eased_slots:
            return
        eased_slots.add((root[0], frozenset(slots)))
        for factor in (.9, .85, .8) if slots else ():
            eased, rows = shrink_slots(out, records, slots, dict.fromkeys({w for w, _, _ in slots}, factor))
            if not assess(root, edits, f"{operation or 'root'}, ease interpolation kink {factor}", eased, rows,
                          ease_kink=False)[0] or finished():
                return

    def assess(root, edits, operation, out, records, preferred=(), *, recover_end=True, recover_radius=True,
               ease_kink=True):
        nonlocal best, closest, stop_at
        if finished():
            return [], []
        name, kind, _, _ = root
        fingerprint = (kind, preferred, bool(edits),
                       tuple(tuple(tuple(tuple(point) for point in c) for c in encoded(out[loc]))
                                   for loc in MASTER_LOCATIONS),
                       tuple((r["w"], r["ci"], r["k"], r["r"], r["rt"], r["e"], r["note"],
                              r.get("e_in"), r.get("e_out"), tuple(r.get("apex_midpoint", ()))) for r in records))
        if (cached := seen_outputs.get(fingerprint)) is not None:
            return cached
        stats["light"] += 1
        problems, depth = judge.geometry(out, preferred)
        witnesses = []
        if not problems:
            fill, witnesses = judge.fill_problems(out)
            problems, depth = judge.geometry(out, MASTERS)
            problems += fill + judge.right_problems(out)
            if not fill and (not edits or len(problems) <= 2):
                mid, mid_depth = judge.geometry(out, MIDS)
                problems += mid
                depth += mid_depth
        if not problems:
            rendered, records = records, actual_end_records(measure_coverage(out, records), judge.covered_caps)
            metrics = shape_metrics(records)
            problems = lost_ends(judge.base_ends, rounded_ends(records), out, records)
            if recover_end and 0 < len(problems) <= 2:
                for adjusted, updated in rebalance_ends(out, records, problems, judge.base_ends):
                    assess(root, edits, f"{operation or 'root'}, recover end extent",
                           adjusted, updated, recover_end=False)
                    if finished():
                        break
            regresses = rounding_regressions(judge.base_metrics, metrics)
            if not problems and recover_radius and metrics[930][0] and not judge.base_metrics[930][0]:
                short = {(930, r["ci"], r["k"]) for r in records if r["w"] == 930 and r["convex"]
                         and r["note"] != "hidden" and r["rt"] > 0 and 0 < r["r"] / r["rt"] < .3}
                if len(short) == 1:
                    adjusted, updated = extend_handles(out, records, short, -.65)
                    remaining, _ = assess(root, edits, "restore short arc radius", adjusted, updated,
                                          recover_end=False, recover_radius=False)
                    if len(remaining) == 1:
                        for covered, rows in overlap_fringe_candidates(adjusted, updated, remaining[0]):
                            assess(root, edits, "restore short arc radius and close overlap fringe", covered, rows,
                                   recover_end=False, recover_radius=False)
                        if remaining[0][0] == "mid notch":
                            _, by_weight = next(notch_guides(adjusted, updated, remaining))
                            for slot in by_weight.get(400, ()):
                                restored, rows = shrink_slots(adjusted, updated, {slot}, {400: .65})
                                assess(root, edits, "restore arc radius and adjust supporting master", restored, rows,
                                       recover_end=False, recover_radius=False)
            if regresses:
                problems.extend(("shape", row["w"], row["v"]) for row in records
                                if row["convex"] and row["note"] != "hidden" and row["rt"] > 0
                                and row["r"] / row["rt"] < 0.3)
            if not problems and not regresses:
                stats["full"] += 1
                failures = judge.full(out, records, kind)
                problems = [("outline " + reason, None, sorted(indices)) for reason, indices in failures.items()]
                if not failures:
                    stats["passed"] += 1
                    score = (sum(bool(metrics[w][1]) for w in WEIGHTS),
                             sum(1 - min(metrics[w][1].values(), default=1) for w in WEIGHTS),
                             kind != "merged", len(edits) + bool(operation))
                    if best is None or score < best[0]:
                        best = (score, kind, out, records, {"root": name, "edits": edits, "operation": operation})
                        stop_at = min(stop_at, stats["light"] + 24)
                    seen_outputs[fingerprint] = [], witnesses
                    return [], witnesses
                if ease_kink and set(failures) == {"interpolatable: kink"}:
                    ease_kinks(root, edits, operation, out, rendered)
        if problems:
            count = len({(kind, w, tuple(p)) for kind, w, p in problems})
            if closest is None or count < closest:
                closest = count
                stats["closest"] = (name, problems[:8])
            if root[2] is not None:
                queue.append(((count, depth, len(edits)), root, edits, problems, out, records))
        seen_outputs[fingerprint] = problems, witnesses
        return problems, witnesses

    def adjust_seams(root, edits, operation, out, records, problems, *, continue_once=True):
        if not problems or any(p[0] not in ("notch", "mid notch") for p in problems):
            return
        closest_local = None

        def assess_local(repaired, rows, label):
            nonlocal closest_local
            remaining, _ = assess(root, edits, label, repaired, rows)
            if (continue_once and remaining and len(remaining) < len(problems)
                    and all(p[0] in ("notch", "mid notch") for p in remaining)):
                rank = len(remaining), judge.geometry(repaired, SEAM_LOCATIONS)[1]
                if closest_local is None or rank < closest_local[0]:
                    closest_local = rank, repaired, rows, remaining, label

        if len(problems) == 1:
            for repaired, rows in crossing_candidates(out, records, problems[0]):
                assess_local(repaired, rows, "restore displaced crossing")
                if finished():
                    return

        primary, neighboring, mid_slots = set(), set(), {}
        for weight, by_weight in notch_guides(out, records, problems):
            for w, keys in by_weight.items():
                if keys:
                    primary.add(keys[0])
                    neighboring.update(keys)
                    if weight is not None:
                        mid_slots.setdefault(weight, {}).setdefault(w, keys)
        if len(problems) == 1 and mid_slots:
            aligned = align_arc_slots(out, records, {slot[1:] for slot in neighboring})
            assess_local(aligned, records, "align interpolated arcs")
            for slot in sorted(primary):
                repaired, rows = shrink_slots(out, records, {slot}, {slot[0]: .85})
                assess_local(repaired, rows, "adjust one arc at the interpolated seam")
                if finished():
                    return
        for repair, rows in moving_waist_candidates(out, records, mid_slots):
            assess_local(repair, rows, "carry cap midpoint towards source")
            if finished():
                return
        if root[2] is None and any(kind == "mid notch" for kind, _, _ in problems):
            for repair, rows in balance_contact_ends(out, records, neighboring):
                assess_local(repair, rows, "balance contacting ends and align arcs")
                if finished():
                    return
        if all(kind == "mid notch" for kind, _, _ in problems):
            for repair, rows in balance_end_slots(out, records, primary):
                assess_local(repair, rows, f"{operation or 'root'}, rebalance end rounding")
                if finished():
                    return
        for slots in (primary, neighboring if neighboring != primary else set()):
            if not slots:
                continue
            weights = sorted({w for w, _, _ in slots})
            trials = [dict.fromkeys(weights, f) for f in (.9, .75, .55, .35)]
            if len(weights) > 1:
                trials.extend(dict.fromkeys(weights, .55) | {weights[-1]: f} for f in (.45, .35))
                trials.append(dict.fromkeys(weights, .65) | {weights[-1]: .35})
                trials.extend(dict.fromkeys(weights, .65) | {weights[-1]: f} for f in ((.4, 1.0), (1.0, .4)))
            for factors in trials:
                repaired, rows = shrink_slots(out, records, slots, factors)
                assess_local(repaired, rows, f"{operation or 'root'}, local trim {factors}")
                if finished():
                    return

            if slots == neighboring:
                heavy_slots = {slot for slot in slots if slot[0] == weights[-1]}
                for trim, growth in ((.9, .78), (.85, .82), (.9, .9)):
                    factors = dict.fromkeys(weights, .65) | {weights[-1]: trim}
                    repaired, rows = shrink_slots(out, records, slots, factors)
                    repaired, rows = extend_handles(repaired, rows, heavy_slots, growth)
                    assess_local(repaired, rows, f"{operation or 'root'}, tangent handles {growth}")
                    if finished():
                        return
        if closest_local and not finished():
            _, repaired, rows, remaining, label = closest_local
            adjust_seams(root, edits, label, repaired, rows, remaining, continue_once=False)

    def adjust_independent(root, out, records, problems):
        groups = independent_guides(notch_guides(out, records, problems))
        if len(groups) < 2:
            return
        score = len(problems), judge.geometry(out, SEAM_LOCATIONS)[1]
        for _ in range(4):
            if len(problems) == 1:
                for candidate, rows in crossing_candidates(out, records, problems[0]):
                    assess(root, (), "restore displaced crossing", candidate, rows)
                    if best or finished():
                        return
            improved = None
            for keys, group in groups:
                for candidate, rows in group_candidates(out, records, keys, group):
                    remaining, _ = assess(root, (), "repair separate seams", candidate, rows)
                    if best or finished():
                        return
                    if not remaining or any(kind not in ("notch", "mid notch") for kind, _, _ in remaining):
                        continue
                    rank = len(remaining), judge.geometry(candidate, SEAM_LOCATIONS)[1]
                    if rank >= score or improved and rank >= improved[0]:
                        continue
                    actual = actual_end_records(measure_coverage(candidate, rows), judge.covered_caps)
                    if not (lost_ends(judge.base_ends, rounded_ends(actual), candidate, actual)
                            or rounding_regressions(judge.base_metrics, shape_metrics(actual))):
                        improved = rank, candidate, rows, remaining
            if not improved:
                return
            score, out, records, problems = improved
            groups = independent_guides(notch_guides(out, records, problems))

    def attempt(root, edits, preferred=(), *, replay=True):
        name, kind, masters, options = root
        if (name, edits) in seen or finished():
            return
        seen.add((name, edits))
        try:
            out, records = render(root, edits)
            if not edits and not judge.sharp_matches(
                    {w: outline_glyph(out[w, 0], kind != "merged") for w in WEIGHTS}):
                return
            problems, witnesses = assess(root, edits, None, out, records, preferred)
            basis, basis_rows, basis_operation = out, records, None
            if not edits:
                adjust_seams(root, edits, None, out, records, problems)
            if witnesses:
                if replay and name in ("overlap", "overlap visible"):
                    groups = restore_groups(source, witnesses)
                    if groups:
                        raw = overlap_masters(source, preserve_arcs=groups)
                        attempt((f"{name} with source groups {groups}", kind, raw, options), (), replay=False)
                for reach in (12, 32, 64):
                    repaired, rows = graft(out, records, judge.base_out, judge.base_records, witnesses, reach)
                    if repaired is not out:
                        operation = f"restore arc {reach}"
                        restored_problems, restored_witnesses = assess(root, edits, operation, repaired, rows)
                        if restored_problems and not restored_witnesses and basis_operation is None:
                            basis, basis_rows, basis_operation = repaired, rows, operation
                            problems = restored_problems
            if any(p[0] in ("right angle", "sharp") for p in problems):
                treatment_limit = 3 if any(p[0] == "fill" for p in problems) else 6
                for operation, post, rows in islice(treatments(basis, basis_rows, problems), treatment_limit):
                    if basis_operation:
                        operation = f"{basis_operation}, {operation}"
                    post_problems, _ = assess(root, edits, operation, post, rows, preferred)
                    if not edits:
                        adjust_seams(root, edits, operation, post, rows, post_problems)
                        if replay and (owners := end_owners(options, judge.base_ends, post_problems)):
                            variant = dict(options, visible_corners=owners)
                            attempt((name + " preserving exposed ends", kind, masters, variant), (), replay=False)
                    if finished():
                        break
        except (PathOpsError, ValueError) as error:
            if len(stats["errors"]) < 8:
                stats["errors"].append((name, repr(error)))

    if judge.base_stage in FULL_STAGES:
        base_problems, _ = judge.geometry(judge.base_out, SEAM_LOCATIONS)
        basis = ("first pass", judge.base_stage, None, {})
        adjust_seams(basis, (), None, judge.base_out, judge.base_records, base_problems)
        if not best and not finished():
            adjust_independent(basis, judge.base_out, judge.base_records, base_problems)

    for root in roots(source, merge, cfg, judge):
        attempt(root, ())
        if finished():
            break
    expanded = set()
    for _ in range(4):
        if finished():
            break
        frontier, queue = sorted(queue, key=lambda row: row[0]), []
        by_failure, by_root = {}, {}
        for row in frontier:
            by_root.setdefault(row[1][0], row)
            for kind, _, _ in row[3]:
                by_failure.setdefault(kind, row)
        batches = []
        for row in [*by_failure.values(), *by_root.values(), *frontier[:4]]:
            _, root, edits, problems, out, records = row
            key = root[0], edits
            if key in expanded:
                continue
            expanded.add(key)
            preferred = tuple(dict.fromkeys((w, 100) if kind == "notch" else w
                                             for kind, w, _ in problems if kind in ("notch", "mid notch")))
            batches.append(zip((root,) * 12, proposals(problems, out, records, edits), (preferred,) * 12))
        for group in zip_longest(*batches):
            for attempt_args in group:
                if attempt_args is not None:
                    attempt(*attempt_args)
                if finished():
                    if best:
                        stats["closest"] = None
                    return best, stats
    if best:
        stats["closest"] = None
    return best, stats


def repair(source, merge, cfg, upem, sharp_matches, strict, base_out, base_records, seams, base_stage):
    judge = Judge(source, base_out, base_records, upem, sharp_matches, strict, seams, base_stage)
    return search(source, merge, cfg, judge)
