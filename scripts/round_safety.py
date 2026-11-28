import pathops

from measure_helpers import curvature_changes, outside_distance, self_intersects
from merge_topology import interpolated_outline
from union import to_path


def preserve_supported_contours(source, rounded, records):
    invalid = set()
    for (weight, rond), contours in rounded.items():
        if not rond:
            continue
        reference = to_path(source[weight])
        reference.simplify(fix_winding=True)
        for index, contour in enumerate(contours):
            if self_intersects(contour):
                invalid.add(index)
        outline = to_path(contours)
        added = pathops.op(outline, reference, pathops.PathOp.DIFFERENCE)
        if abs(added.area) > 1 and outside_distance(source[weight], contours) > 2.25:
            for index, contour in enumerate(contours):
                if outside_distance(source[weight], [contour]) > 2.25:
                    invalid.add(index)
    keep_sharp(rounded, records, invalid)


def preserve_curvature(source, rounded, records):
    limit = curvature_changes(source[930])
    sharp, trial = rounded[930, 0], rounded[930, 100].copy()
    turns = curvature_changes(trial)
    required_caps = {row["ci"] for row in records if row["w"] == 930 and row["stroke_end"] and row["skewed"]}
    reverted = set()
    for i, contour in enumerate(trial):
        if turns <= limit:
            break
        if i in required_caps or contour == sharp[i]:
            continue
        trial[i] = sharp[i]
        reduced = curvature_changes(trial)
        if reduced < turns:
            reverted.add(i)
            turns = reduced
        else:
            trial[i] = contour
    if turns > limit:
        optional = set(range(len(trial))) - required_caps
        supported = [sharp[i] if i in optional else contour for i, contour in enumerate(trial)]
        if curvature_changes(supported) < turns:
            reverted.update(optional)
    keep_sharp(rounded, records, reverted)


def keep_sharp(rounded, records, invalid):
    if not invalid:
        return
    for (weight, rond), contours in rounded.items():
        if rond:
            for index in invalid:
                contours[index] = rounded[weight, 0][index]
    for row in records:
        if row["ci"] in invalid:
            row.update(e=0.0, r=0.0, note="unsafe", capped=False,
                       enter=(row["v"], row["d1"]), exit=(row["v"], row["d2"]))


def midpoint_contour(sharp, rounded, regular, source, fraction):
    reference = to_path(source)
    for scale in (fraction, (1 + fraction) / 2, (3 + fraction) / 4):
        blended = interpolated_outline(sharp, rounded, scale)
        if self_intersects(blended):
            continue
        added = pathops.op(to_path([blended]), reference, pathops.PathOp.DIFFERENCE)
        if abs(added.area) <= 1 or outside_distance(source, [blended]) <= 2.25:
            return blended
    return regular
