import pathops

from measure_helpers import outside_distance, self_intersects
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
