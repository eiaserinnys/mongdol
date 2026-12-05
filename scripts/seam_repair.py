from itertools import islice, zip_longest
from functools import cache
from collections import defaultdict

from pathops import PathOpsError

from apex import encoded, measure_coverage, treatments
from common import WEIGHTS
from outline_checks import MASTER_LOCATIONS, outline_glyph
from round_safety import overlap_masters
from seam_arcs import (align_arc_slots, balance_contact_ends, extend_handles, fit_added_endpoint, graft, group_candidates, independent_guides,
                       moving_waist_candidates, overlap_fringe_candidates, restore_groups, shrink_slots)
from seam_ends import (actual_end_records, balance_end_slots, companion_ends, can_rebalance, end_owners, lost_ends, remote_short_regular,
                       rebalance_ends, restore_short_radii, rounded_ends, rounding_regressions, shape_metrics)
from seam_components import assemble_components, finish_groups
from seam_interpolation import repair_interpolated_contact
from seam_contacts import complete_contacts
from seam_support import StrokeSupports, supported_candidates
from seam_tangents import ContactCandidates, facing_end_candidates
from seam_sections import RootRenderer, align_duplicate_corners, half_round_candidates, roots, section_candidates, section_ends
from seam_model import (MASTERS, MIDS, SEAM_LOCATIONS, crossing_candidates, kink_slots,
                        notch_guides, proposals)

FULL_STAGES = ("merged", "overlap")
LIGHT_BUDGET = 160
FULL_BUDGET = 16


def search(source, merge, cfg, judge, light_budget=LIGHT_BUDGET, full_budget=FULL_BUDGET,
           assembled=None, rescue=False, candidate_operation=None, fit_intermediate=False, restore_overlap=False):
    stats = {"light": 0, "full": 0, "passed": 0, "errors": [], "closest": None}
    best, closest = None, None
    seen, seen_outputs, queue = set(), {}, []
    render = RootRenderer().render
    eased_slots = set()
    base_problems, _ = judge.geometry(judge.base_out, SEAM_LOCATIONS)
    mid_locations = tuple(dict.fromkeys(loc for _, loc, _ in base_problems)) if base_problems and all(
        kind == "mid notch" and loc[0] not in WEIGHTS for kind, loc, _ in base_problems) else ()
    multiple_sites = bool(mid_locations) and sum(loc[1] == 100 for _, loc, _ in base_problems) > 1
    permit_short = judge.base_stage not in FULL_STAGES or any(p[0] == "notch" for p in base_problems)
    seam_points = defaultdict(set)
    def remember_seams(problems):
        for kind, loc, p in problems:
            if kind in ("notch", "mid notch"):
                seam_points[loc if kind == "notch" else loc[0]].add(tuple(p))

    remember_seams(base_problems)
    stop_at = light_budget
    contacts = ContactCandidates(judge, judge.base_stage not in FULL_STAGES)

    def finished():
        return stats["light"] >= stop_at or stats["full"] >= full_budget or (best and best[0][:2] == (False, 0))

    @cache
    def stroke_supports():
        root = next(r for r in roots(source, merge, cfg, judge) if r[0] == "overlap")
        return StrokeSupports(judge, root, render, cfg)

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
               ease_kink=True, recover_half=True):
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
        problems, depth = judge.geometry(out, preferred if multiple_sites or restore_overlap else preferred or mid_locations)
        witnesses = []
        if not problems:
            fill, witnesses = judge.fill_problems(out)
            problems, depth = judge.geometry(out, MASTERS)
            problems += fill + judge.right_problems(out)
            if not fill and (not edits or len(problems) <= 2):
                mid, mid_depth = judge.geometry(out, MIDS)
                problems += mid
                depth += mid_depth
        if len(problems) == 1 and witnesses and operation != "fit endpoint to source":
            for fitted, rows in fit_added_endpoint(out, records, witnesses, judge.seams):
                assess(root, edits, "fit endpoint to source", fitted, rows)
        remember_seams(problems)
        if recover_half and problems and not preferred:
            for repaired in half_round_candidates(out, records, problems):
                assess(root, edits, "adjust half-round seam", repaired, records, recover_half=False)
                if finished():
                    break
        if not problems:
            rendered, records = records, actual_end_records(measure_coverage(out, records), judge.covered_caps)
            metrics = shape_metrics(records)
            problems = lost_ends(judge.base_ends, rounded_ends(records), out, records, measured=rescue)
            if recover_end and can_rebalance(problems):
                for adjusted, updated in rebalance_ends(out, records, problems, judge.base_ends):
                    assess(root, edits, f"{operation or 'root'}, recover end extent",
                           adjusted, updated, recover_end=False)
                    if finished():
                        break
            if recover_end and not problems and any(metrics[w][2] < judge.base_metrics[w][2] for w in WEIGHTS):
                for adjusted, updated in companion_ends(out, records, judge):
                    assess(root, edits, "restore adjacent cap extent", adjusted, updated, recover_end=False)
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
            short = bool(metrics[400][1] and not judge.base_metrics[400][1])
            remote = remote_short_regular(out, records, seam_points) if short and permit_short else set()
            regresses |= short and (not permit_short or bool(remote))
            if remote and recover_radius and not problems:
                adjusted, updated = extend_handles(out, records, remote, -.25, maximum_ratio=.8)
                assess(root, edits, "restore regular radius outside seam", adjusted, updated, recover_radius=False)
            if (regresses or short) and recover_radius and not problems:
                for adjusted, updated in restore_short_radii(out, records, judge.base_metrics):
                    assess(root, edits, "restore exposed corner radius", adjusted, updated, recover_radius=False)
                    if finished():
                        break
            if regresses:
                problems.extend(("shape", row["w"], row["v"]) for row in records
                                if row["convex"] and row["note"] != "hidden" and row["rt"] > 0
                                and (row["r"] / row["rt"] < 0.3 or (not judge.base_metrics[row["w"]][1]
                                     and row["r"] / row["rt"] < 0.8)))
            if not problems and not regresses:
                stats["full"] += 1
                failures = judge.full(out, records, kind)
                problems = [("outline " + reason, None, sorted(indices)) for reason, indices in failures.items()]
                if not failures:
                    stats["passed"] += 1
                    score = (short, sum(bool(metrics[w][1]) for w in WEIGHTS),
                             sum(1 - min(metrics[w][1].values(), default=1) for w in WEIGHTS),
                             kind != "merged", len(edits) + bool(operation))
                    if best is None or score < best[0]:
                        best = (score, kind, out, records, {"root": name, "edits": edits, "operation": operation})
                        if not short:
                            retained = all(min(metrics[w][1].values(), default=1) >=
                                           min(judge.base_metrics[w][1].values(), default=1) for w in WEIGHTS)
                            stop_at = min(stop_at, stats["light"] + (0 if retained else 24))
                    seen_outputs[fingerprint] = [], witnesses
                    return [], witnesses
                if ease_kink and set(failures) == {"interpolatable: kink"}:
                    ease_kinks(root, edits, operation, out, rendered)
        if problems:
            if not preferred:
                contacts.remember(root, edits, out, records, problems, depth)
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

        for aligned, rows in align_duplicate_corners(out, records, problems):
            assess_local(aligned, rows, "align duplicated corner across weight masters")
            if finished() or best and not best[0][0]:
                return

        if root[0] == "first pass" and all(p[0] == "mid notch" for p in problems):
            for repaired, rows in facing_end_candidates(out, records, problems, preserve_radius=True):
                assess_local(repaired, rows, "retain facing stroke ends across the interpolated joint")
                if finished() or best and not best[0][0]:
                    return

        if len(problems) == 1:
            for repaired, rows in crossing_candidates(out, records, problems[0]):
                assess_local(repaired, rows, "restore displaced crossing")
                if finished():
                    return

        if root[0] == "first pass" and continue_once:
            locations = tuple(dict.fromkeys((w, 100) if k == "notch" else w for k, w, _ in problems))
            for label, candidate, rows in stroke_supports().candidates(out, records, problems):
                if not judge.geometry(candidate, locations)[0]:
                    assess(("stroke support", "overlap", None, {}), (), label, candidate, rows)
                    if best and not best[0][0]:
                        return
        if root[0] == "first pass" and continue_once and any(k == "notch" for k, _, _ in problems):
            for label, candidate, rows in supported_candidates(judge, stroke_supports(), problems, stroke_only=True):
                assess(("stroke support", "overlap", None, {}), (), label, candidate, rows)
                if finished() or best and not best[0][0]:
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
            trials = [dict.fromkeys(weights, f) for f in (.9, .83, .75, .55, .35)]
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
                    if finished():
                        return
            improved = None
            for keys, group in groups:
                for candidate, rows in group_candidates(out, records, keys, group):
                    remaining, _ = assess(root, (), "repair separate seams", candidate, rows)
                    if finished():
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

    def finish():
        nonlocal best, stop_at
        if fit_intermediate and mid_locations and not best:
            best = repair_interpolated_contact(judge, cfg, merge, search, stats["errors"])
        if best:
            stats["closest"] = None
        if (assembled is None and judge.base_stage in FULL_STAGES and (not best or best[0][0])
                and base_problems and all(k in ("mid notch", "notch") for k, _, _ in base_problems)):
            stop_at = stats["light"] + 16
            for label, candidate, rows in section_ends(source, judge, stroke_supports().root, render):
                assess(("sections", "overlap", None, {}), (), label, candidate, rows)
                if best and not best[0][0]:
                    return best, stats
            for label, candidate, rows in supported_candidates(judge, stroke_supports(), base_problems):
                if stats["full"] >= full_budget or finished():
                    break
                assess(("stroke support", "overlap", None, {}), (), label, candidate, rows)
                if best and not best[0][0]:
                    break
        if best or stats["full"] >= full_budget:
            return best, stats
        stop_at = stats["light"] + 12
        for args in contacts.candidates():
            assess(*args)
            if finished():
                break
        if best:
            stats["closest"] = None
        return best, stats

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

    if restore_overlap:
        attempt(next(root for root in roots(source, merge, cfg, judge) if root[0] == "overlap"), ())
        return best, stats

    if rescue:
        for label, kind, candidate, rows in complete_contacts(judge, merge, cfg, render, stroke_supports()):
            assess(("local contact", kind, None, {}), (), label, candidate, rows)
            if finished() or best and not best[0][0]:
                break
        return best, stats

    if assembled is not None:
        out, rows = assembled
        root = (candidate_operation or "components", "overlap", None, {})
        problems, _ = assess(root, (), candidate_operation or "assemble contact groups", out, rows)
        if candidate_operation:
            return best, stats
        if not best:
            for candidate, records in facing_end_candidates(out, rows, problems):
                assess(root, (), "round facing ends at the interpolated joint", candidate, records)
                if finished():
                    break
        if not best:
            adjust_seams(root, (), None, out, rows, problems)
        return finish()

    if judge.base_stage not in FULL_STAGES:
        for label, out, rows in section_candidates(source, roots(source, merge, cfg, judge), render):
            assess(("sections", "overlap", None, {}), (), label, out, rows)
            if best and not best[0][0]:
                return best, stats

    if judge.base_stage in FULL_STAGES:
        basis = ("first pass", judge.base_stage, None, {})
        adjust_seams(basis, (), None, judge.base_out, judge.base_records, base_problems)
        if not finished() and (not best or best[0][0]):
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
                    return finish()
    return finish()


def repair(judge, merge, cfg, *, split=True):
    source, base_out, base_stage = judge.source, judge.base_out, judge.base_stage
    best, stats = search(source, merge, cfg, judge, fit_intermediate=split and base_stage in FULL_STAGES)
    if (best is None or best[0][0]) and split and (base_stage not in FULL_STAGES or judge.geometry(base_out, MASTERS)[1] > 0):
        assembled = assemble_components(source, cfg, judge)
        if assembled is not None:
            component, component_stats = search(source, merge, cfg, judge, assembled=assembled)
            stats["components"] = component_stats
            if component and (best is None or component[0] < best[0]):
                best = component
    if split and (best is None or best[0][0]):
        rescued, stats["contacts"] = search(source, merge, cfg, judge, rescue=True)
        if rescued and (best is None or rescued[0] < best[0]):
            best = rescued
    if split and (best is None or best[0][0]):
        best = finish_groups(judge, cfg, merge, search, best, stats)
    if split and best is None and base_stage not in FULL_STAGES:
        issues, _ = judge.geometry(base_out, SEAM_LOCATIONS)
        if issues and all(kind == "mid notch" for kind, _, _ in issues):
            best, stats["restore_overlap"] = search(source, merge, cfg, judge, restore_overlap=True)
    if split and best and best[1] == "overlap":
        from seam_polish import polish

        score, kind, out, rows, operation = best
        out, rows = polish(judge, out, rows, kind)
        best = score, kind, out, rows, operation
    return best, stats
