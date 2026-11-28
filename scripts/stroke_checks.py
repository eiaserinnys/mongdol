from geom import unit
from measure_helpers import end_angle
from union import deriv, segments


def has_curvature_reversal(points):
    signs = []
    previous = None
    for edge in segments([points])[0][:-1]:
        start = unit(*deriv(edge, 0))
        finish = unit(*deriv(edge, 1))
        if not any(start) or not any(finish):
            continue
        for a, b in ((previous, start), (start, finish)):
            if a is not None:
                cross = a[0] * b[1] - a[1] * b[0]
                if abs(cross) > 0.01:
                    signs.append(cross > 0)
        previous = finish
    return bool(signs) and any(sign != signs[0] for sign in signs)


def stroke_details(outlines, records):
    rows = {(r["ci"], r["k"]): r for r in records if r["w"] == 930}
    angles, reversals, unjoined = [], [], []

    def points(row):
        start, end = row["slot"]
        return outlines[row["ci"]][start:end]

    def contact(row, incoming):
        if not row.get("round_curve"):
            return None
        contour = outlines[row["ci"]]
        start, end = row["slot"]
        corner = contour[start:end]
        if not incoming:
            corner = corner[::-1]
        point = corner[0][:2]
        for control in corner[1:]:
            direction = unit(*((b - a) * (1 if incoming else -1) for a, b in zip(point, control)))
            if any(direction):
                return point, direction
        return None

    joined = {(ci, row["next_k"]) for (ci, _), row in rows.items() if row["stroke_end"] and row["capped"]}
    for (ci, k), row in rows.items():
        if row["stroke_end"] and row["note"] != "hidden":
            partner = rows.get((ci, row["next_k"]))
            enter = contact(row, True)
            exit = contact(partner, False) if partner else None
            angle = end_angle(enter, exit) if enter and exit else 0
            angles.append((ci, k, angle or None))
            if row["skewed"] and not row["capped"]:
                unjoined.append((ci, k))
        if row.get("round_curve") and (ci, k) not in joined:
            curve = points(row)
            if row["stroke_end"] and row["capped"]:
                curve = curve + points(rows[ci, row["next_k"]])[1:]
            if has_curvature_reversal(curve):
                reversals.append((ci, k))
    return angles, reversals, unjoined


def invalid_stroke_ends(angles, unjoined):
    return {(ci, k) for ci, k, angle in angles if angle is None or not 75 <= angle <= 105} | set(unjoined)
