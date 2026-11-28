import pathops

from common import RONDS, WEIGHTS
from fill_shape import FillComparison
from measure_helpers import outside_distance, self_intersects
from merge_topology import split_at_crossing, split_overlapping
from outline_checks import outline_failures
from retraces import trim_retraces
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
            row.update(e=0.0, r=0.0, note="unsafe", capped=False, round_curve=False,
                       enter=(row["v"], row["d1"]), exit=(row["v"], row["d2"]))


def round_with_safety(source, merge, cfg, upem, preserve_turns, sharp_matches):
    from rounding import round_glyph

    history = {}
    comparisons = {w: FillComparison(source[w], w) for w in WEIGHTS}
    metadata = {"fill_witnesses": {}}

    def check(stage, operation, count):
        try:
            outlines, records = operation()
            witnesses = []
            failures = outline_failures(source, outlines, records, upem, preserve_turns, sharp_matches,
                                        stage != "merged", comparisons, witnesses)
            if witnesses:
                metadata["fill_witnesses"][stage] = witnesses
        except Exception as error:
            history[stage] = {repr(error): list(range(count))}
            return None, [], set(range(count))
        if failures:
            history[stage] = {reason: sorted(indices) for reason, indices in failures.items()}
        return outlines, records, set().union(*failures.values())

    def rounded(masters, options):
        visible = {w: comparisons[w].visible_corner for w in WEIGHTS} if preserve_turns and len(masters[400]) > 1 else {}
        out, records, _ = round_glyph(masters, dict(options, visible_corners=visible, shallow_caps=preserve_turns))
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

    def overlap_masters():
        nonlocal partitioned
        partitioned = {w: [] for w in WEIGHTS}
        for group in zip(*(source[w] for w in WEIGHTS)):
            originals = {}
            for w, contour in zip(WEIGHTS, group):
                normalized = []
                for start, control, _ in segments([contour])[0]:
                    normalized.append([*start, 1])
                    if control is not None:
                        normalized.append([*control, 0])
                originals[w] = trim_retraces(normalized)
            parts = split_overlapping(originals) or split_at_crossing(originals) or [originals]
            for part in parts:
                for w in WEIGHTS:
                    partitioned[w].append(part[w])
        return partitioned

    def round_overlaps(options):
        masters = partitioned if partitioned is not None else overlap_masters()
        return rounded(masters, options)

    count = len(source[400])
    overlap, overlap_rows, invalid = check("overlap", lambda: round_overlaps(overlap_cfg), count)
    if partitioned:
        count = len(partitioned[400])
        if overlap is None:
            invalid = set(range(count))
    if not invalid:
        return overlap, overlap_rows, "overlap", history, metadata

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
                return local, local_rows, "reduced", history, metadata

    reduced, reduced_rows, remaining = check("reduced", lambda: round_overlaps(reduced_cfg), count)
    if not remaining:
        return reduced, reduced_rows, "reduced", history, metadata

    corner_cfg = dict(overlap_cfg, corner_only=remaining,
                      corner_regions={w: comparisons[w].in_corner for w in WEIGHTS})
    corners, corner_rows, corner_failures = check("corners", lambda: round_overlaps(corner_cfg), count)
    if not corner_failures:
        return corners, corner_rows, "corners", history, metadata

    corner_cfg["radius_factors"] = dict.fromkeys(corner_failures, 0.5)
    corners, corner_rows, corner_failures = check("reduced corners", lambda: round_overlaps(corner_cfg), count)
    if not corner_failures:
        return corners, corner_rows, "reduced corners", history, metadata

    def partly_sharp():
        out, rows = corners or reduced or overlap, corner_rows or reduced_rows or overlap_rows
        keep_sharp(out, rows, corner_failures if corners is not None else remaining)
        return out, rows

    if corners is not None or reduced is not None or overlap is not None:
        out, rows, failures = check("original", partly_sharp, count)
        if not failures:
            return out, rows, "original", history, metadata

    originals = {(w, rond): source[w] for w in WEIGHTS for rond in RONDS}
    rows = reduced_rows or overlap_rows
    if not rows:
        try:
            zero = dict(overlap_cfg, ronds=(100,), radius_factors=dict.fromkeys(range(len(source[400])), 0))
            _, rows, _ = round_glyph(source, zero)
        except Exception as error:
            history["original measurement"] = {repr(error): list(range(len(source[400])))}
    for row in rows:
        row.update(e=0.0, r=0.0, note="unsafe", capped=False, round_curve=False,
                   enter=(row["v"], row["d1"]), exit=(row["v"], row["d2"]))
    metadata["source_outline"] = True
    return originals, rows, "original", history, metadata
