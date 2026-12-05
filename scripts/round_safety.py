import math

import pathops

from apex import clip_exposed, measure_coverage, round_exposed, sharp_count
from common import RONDS, WEIGHTS
from fill_shape import FillComparison
from measure_helpers import outside_distance, self_intersects
from merge_topology import split_at_crossing, split_overlapping
from outline_checks import outline_failures
from retraces import trim_retraces
from seam_notch import NOTCH_DEPTH, SeamComparison, glyph_seams, new_or_deeper
from stroke_checks import invalid_stroke_ends, stroke_details
from union import segments, to_path


def midpoint_contour(sharp, rounded, regular, source, fraction):
    blended = [
        [a[0] + (b[0] - a[0]) * fraction, a[1] + (b[1] - a[1]) * fraction, a[2]]
        for a, b in zip(sharp, rounded)
    ]
    reference = to_path(source)
    added = pathops.op(to_path([blended]), reference, pathops.PathOp.DIFFERENCE)
    if self_intersects(blended) or (abs(added.area) > 1 and outside_distance(source, [blended]) > 2.25):
        return regular
    return blended


def keep_sharp(rounded, records, indices):
    for (weight, rond), contours in rounded.items():
        if rond:
            for index in indices:
                contours[index] = rounded[weight, 0][index]
    for row in records:
        if row["ci"] in indices:
            row.update(e=0.0, r=0.0, note="unsafe", capped=False, round_curve=False, stroke_end=False,
                       enter=(row["v"], row["d1"]), exit=(row["v"], row["d2"]))


def overlap_masters(source, *, preserve_arcs=()):
    masters = {w: [] for w in WEIGHTS}
    for ci, group in enumerate(zip(*(source[w] for w in WEIGHTS), strict=True)):
        originals = {}
        for w, contour in zip(WEIGHTS, group, strict=True):
            normalized = []
            for start, control, _ in segments([contour])[0]:
                normalized.append([*start, 1])
                if control is not None:
                    normalized.append([*control, 0])
            originals[w] = normalized if ci in preserve_arcs else trim_retraces(normalized)
        parts = split_overlapping(originals) or split_at_crossing(originals) or [originals]
        for part in parts:
            for w in WEIGHTS:
                masters[w].append(part[w])
    return masters


def round_with_safety(source, merge, cfg, upem, preserve_turns, sharp_matches, *, split=True):
    from functools import cache

    from seam_model import SEAM_LOCATIONS, measure_at, seam_comparisons
    from seam_judge import Judge
    from seam_midpoint import midpoint_candidate
    from seam_repair import FULL_STAGES, repair

    comparisons = {w: FillComparison(source[w], w) for w in WEIGHTS}
    seams = {}
    merge = cache(merge)
    out, rows, stage, history, metadata = first_pass(
        source, merge, cfg, upem, preserve_turns, sharp_matches, comparisons, seams)
    if preserve_turns:
        return out, rows, stage, history, metadata
    seams = seam_comparisons(source, seams, comparisons)
    findings = {loc: measure_at(seams, out, loc)[0] for loc in SEAM_LOCATIONS}
    if stage in FULL_STAGES and not any(findings.values()):
        return out, rows, stage, history, metadata
    depth = max((depth for found in findings.values() for depth, _ in found), default=0)
    judge = Judge(source, out, rows, upem, sharp_matches, comparisons, seams, stage)
    best, stats = repair(judge, merge, cfg, split=split)
    metadata["repair"] = dict(stats, from_stage=stage, from_depth=depth)
    candidate = best[1:] if best is not None else (midpoint_candidate(judge, merge, cfg) if split else None)
    if candidate is None:
        return out, rows, stage, history, metadata
    kind, repaired, repaired_rows, operation = candidate
    for key in ("source_outline", "reduced_weights", "visible_recovery"):
        metadata.pop(key, None)
    metadata.update(replaced_stage=stage, repaired=operation)
    return repaired, repaired_rows, kind, history, metadata


def first_pass(source, merge, cfg, upem, preserve_turns, sharp_matches, comparisons=None, seam_comparisons=None):
    from rounding import round_glyph

    history = {}
    metadata = {"fill_witnesses": {}}

    if comparisons is None:
        comparisons = {w: FillComparison(source[w], w) for w in WEIGHTS}
    if seam_comparisons is None:
        seam_comparisons = {}

    def check(stage, operation, count):
        try:
            outlines, records = operation()
            witnesses = []
            failures = outline_failures(source, outlines, records, upem, preserve_turns, sharp_matches,
                                        stage != "merged", comparisons, witnesses)
            if witnesses:
                metadata["fill_witnesses"][stage] = witnesses
            if not failures and not preserve_turns:
                best = outlines, records
                remaining = sharp_count(outlines)
                if remaining:
                    clipped, clipped_rows = clip_exposed(outlines, records)
                    if clipped is not outlines:
                        count = sharp_count(clipped)
                        if count < remaining and not outline_failures(
                            source, clipped, clipped_rows, upem, preserve_turns, sharp_matches,
                            stage != "merged", comparisons, [],
                        ):
                            remaining = count
                            best = clipped, clipped_rows
                    basis, basis_rows = best
                    for scale in (.9, .68, .42, .2) if remaining else ():
                        adjusted, updated = round_exposed(basis, basis_rows, scale)
                        if adjusted is basis:
                            break
                        adjusted, updated = round_exposed(adjusted, updated, scale)
                        count = sharp_count(adjusted)
                        if count < remaining and not outline_failures(
                            source, adjusted, updated, upem, preserve_turns, sharp_matches,
                            stage != "merged", comparisons, [],
                        ):
                            remaining = count
                            best = adjusted, updated
                            if not remaining:
                                break
                outlines, records = best
        except Exception as error:
            history[stage] = {repr(error): list(range(count))}
            return None, [], set(range(count))
        if failures:
            history[stage] = {reason: sorted(indices) for reason, indices in failures.items()}
        if not failures and not preserve_turns:
            records = measure_coverage(outlines, records)
        return outlines, records, set().union(*failures.values())

    def rounded(masters, options):
        use_visibility = preserve_turns or options.get("visible_recovery")
        visible = {w: comparisons[w].visible_corner for w in WEIGHTS} if use_visibility and len(masters[400]) > 1 else {}
        owners = {w: comparisons[w].visible_corner for w in WEIGHTS} if options.get("keep_overlaps") and not preserve_turns else {}
        options = dict(options, visible_corners=visible, shallow_caps=preserve_turns, union_corners=owners)
        out, records, _ = round_glyph(masters, options)
        if preserve_turns:
            emitted = [[[round(x), round(y), on] for x, y, on in contour] for contour in out[930, 100]]
            angles, _, unjoined = stroke_details(emitted, records)
            open_ends = {(930, ci, k) for ci, k in invalid_stroke_ends(angles, unjoined)}
            if open_ends:
                out, records, _ = round_glyph(masters, dict(options, open_ends=open_ends))
        return out, records

    def merged():
        masters, metadata["merge_status"] = merge()
        metadata["merged_with_overlaps"] = bool(masters["kept"])
        return rounded(masters["contours"], cfg)

    merged_out, merged_rows, invalid = check("merged", merged, len(source[400]))
    if not invalid:
        return merged_out, merged_rows, "merged", history, metadata

    overlap_cfg = dict(cfg, keep_overlaps=True)
    partitioned = None

    def round_overlaps(options):
        nonlocal partitioned
        if partitioned is None:
            partitioned = overlap_masters(source)
        return rounded(partitioned, options)

    def seams(outlines):
        if not seam_comparisons:
            seam_comparisons.update({w: SeamComparison(source[w], w, comparisons[w]) for w in WEIGHTS})
        return glyph_seams(source, {w: outlines[w, 100] for w in WEIGHTS}, seam_comparisons)

    def prefer_union_corners(outlines, rows, stage):
        kept = outlines, rows, stage, history, metadata
        if preserve_turns:
            return kept
        before = seams(outlines)
        if stage == "overlap" and before.depth <= NOTCH_DEPTH:
            return kept
        visible, visible_rows, failures = check(
            "overlap visible", lambda: round_overlaps(dict(overlap_cfg, visible_recovery=True)), count)
        if failures:
            return kept
        after = seams(visible)
        limit = NOTCH_DEPTH if stage == "overlap" else max(NOTCH_DEPTH, before.depth)
        if (after.depth > limit or after.sharp > before.sharp
                or any(new_or_deeper(before.notches[w], after.notches[w]) for w in WEIGHTS)):
            return kept
        metadata.pop("source_outline", None)
        metadata.pop("reduced_weights", None)
        metadata.update(visible_recovery=True, replaced_stage=stage,
                        notch_depth={"before": before.depth, "after": after.depth})
        return visible, visible_rows, "overlap", history, metadata

    count = len(source[400])
    overlap, overlap_rows, invalid = check("overlap", lambda: round_overlaps(overlap_cfg), count)
    if partitioned:
        count = len(partitioned[400])
        if overlap is None:
            invalid = set(range(count))
    if not invalid:
        return prefer_union_corners(overlap, overlap_rows, "overlap")

    reduced_cfg = dict(overlap_cfg, radius_factors={index: 0.5 for index in invalid})
    fill_failures = {"outside source", "shape outside corner regions"}
    overlap_witnesses = metadata["fill_witnesses"].get("overlap", [])
    if not preserve_turns and overlap_witnesses and set(history["overlap"]) <= fill_failures:
        radius_weights = {hit["weight"] for hit in overlap_witnesses}
        if radius_weights != set(WEIGHTS):
            localized_cfg = dict(reduced_cfg, radius_weights=radius_weights)
            local, local_rows, local_failures = check("reduced weights", lambda: round_overlaps(localized_cfg), count)
            if not local_failures:
                metadata["reduced_weights"] = sorted(radius_weights)
                return prefer_union_corners(local, local_rows, "reduced")

    reduced, reduced_rows, remaining = check("reduced", lambda: round_overlaps(reduced_cfg), count)
    if not remaining:
        return prefer_union_corners(reduced, reduced_rows, "reduced")

    corner_cfg = dict(overlap_cfg, corner_only=remaining,
                      corner_regions={w: comparisons[w].in_corner for w in WEIGHTS})
    corners, corner_rows, corner_failures = check("corners", lambda: round_overlaps(corner_cfg), count)
    if not corner_failures:
        return prefer_union_corners(corners, corner_rows, "corners")

    corner_cfg["radius_factors"] = dict.fromkeys(corner_failures, 0.5)
    corners, corner_rows, corner_failures = check("reduced corners", lambda: round_overlaps(corner_cfg), count)
    if not corner_failures:
        return prefer_union_corners(corners, corner_rows, "reduced corners")

    if corners is not None and set(history["reduced corners"]) <= fill_failures:
        witnesses = metadata["fill_witnesses"]["reduced corners"]
        limited_weights = {hit["weight"] for hit in witnesses}
        localized = dict(corner_cfg, corner_only_weights=limited_weights)
        localized.pop("radius_factors")
        nearest = []
        for hit in witnesses:
            weight = hit["weight"]
            near = sorted((row for row in corner_rows if row["w"] == weight and row["round_curve"]),
                          key=lambda row: math.dist(row["v"], hit["point"]))
            nearest.append([(weight, row["ci"], row["k"]) for row in near[:2]])
        for n in (1, 2):
            factors = {key: 0 for choices in nearest for key in choices[:n]}
            local, local_rows, local_failures = check(
                "local corners", lambda: round_overlaps(dict(localized, corner_factors=factors)), count)
            if not local_failures:
                return prefer_union_corners(local, local_rows, "reduced corners")

        untrimmed = overlap_masters(source, preserve_arcs=range(len(source[400])))
        source_options = dict(localized, corner_only=range(len(untrimmed[400])), visible_recovery=True)
        original, original_rows, original_failures = check(
            "source corners", lambda: rounded(untrimmed, source_options), len(untrimmed[400]))
        if not original_failures:
            return prefer_union_corners(original, original_rows, "corners")

    def partly_sharp():
        out, rows = corners or reduced or overlap, corner_rows or reduced_rows or overlap_rows
        keep_sharp(out, rows, corner_failures if corners is not None else remaining)
        return out, rows

    if corners is not None or reduced is not None or overlap is not None:
        out, rows, failures = check("original", partly_sharp, count)
        if not failures:
            return prefer_union_corners(out, rows, "original")

    originals = {(w, rond): source[w] for w in WEIGHTS for rond in RONDS}
    rows = reduced_rows or overlap_rows
    if not rows:
        try:
            zero = dict(overlap_cfg, ronds=(100,), radius_factors=dict.fromkeys(range(len(source[400])), 0))
            _, rows, _ = round_glyph(source, zero)
        except Exception as error:
            history["original measurement"] = {repr(error): list(range(len(source[400])))}
    for row in rows:
        row.update(e=0.0, r=0.0, note="unsafe", capped=False, round_curve=False, stroke_end=False,
                   enter=(row["v"], row["d1"]), exit=(row["v"], row["d2"]))
    metadata["source_outline"] = True
    return prefer_union_corners(originals, rows, "original")
