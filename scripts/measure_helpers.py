import math

import numpy as np

from geom import flatten_points, ttf_to_points, unit
from union import ev, pathops_union, ref_points, segments, to_path


def sarea(contour):
    points = [
        ev(seg, i / steps)
        for seg in segments([contour])[0]
        for steps in (8 if seg[1] is not None else 1,)
        for i in range(steps)
    ]
    return sum(a[0] * b[1] - a[1] * b[0] for a, b in zip(points, points[1:] + points[:1])) / 2


def end_angle(first, second):
    a, u = first
    b, v = second
    across = unit(b[0] - a[0], b[1] - a[1])
    along = unit(u[0] - v[0], u[1] - v[1])
    if across == (0, 0) or along == (0, 0):
        return 0.0
    return math.degrees(math.acos(max(-1, min(1, sum(x*y for x, y in zip(across, along))))))


def curvature_changes(contours):
    def direction(a, b):
        return unit(b[0] - a[0], b[1] - a[1])

    total = 0
    for contour in ref_points(pathops_union(contours)):
        tangents = []
        for a, control, b in segments([contour])[0]:
            if max(math.dist(a, b), math.dist(a, control or b)) < 1e-6:
                continue
            chord = direction(a, b)
            incoming = direction(a, control or b)
            outgoing = direction(control or a, b)
            tangents.extend([incoming if any(incoming) else chord,
                             outgoing if any(outgoing) else chord])
        signs = []
        for a, b in zip(tangents, tangents[1:] + tangents[:1]):
            cross = a[0]*b[1] - a[1]*b[0]
            if abs(cross) > 0.01:
                signs.append(cross > 0)
        total += sum(a != b for a, b in zip(signs, signs[1:] + signs[:1]))
    return total


def self_intersects(contour):
    area = abs(sarea(contour))
    path = to_path([contour])
    path.simplify(fix_winding=False)
    return abs(abs(path.area) - area) > 0.005 * area + 20


def outside_distance(original, rounded):
    if not original:
        return math.inf if rounded else 0.0
    path = to_path(original)
    path.simplify(fix_winding=True)
    outside = []
    for contour in ref_points(pathops_union(rounded)):
        for seg in segments([contour])[0]:
            for i in range(17):
                point = ev(seg, i / 16)
                if not path.contains(point):
                    outside.append(point)
    if not outside:
        return 0.0

    points = [
        ttf_to_points([(x, y) for x, y, _ in c], [on for _, _, on in c], [len(c) - 1])[0]
        for c in original
    ]
    outlines = flatten_points(points, n_quad=32)
    edges = [(a, b) for poly in outlines for a, b in zip(poly, poly[1:] + poly[:1]) if a != b]
    if not edges:
        return math.inf
    starts = np.asarray([a for a, _ in edges])
    vectors = np.asarray([b for _, b in edges]) - starts
    lengths_squared = np.sum(vectors * vectors, axis=1)
    furthest = 0.0
    for start in range(0, len(outside), 128):
        delta = np.asarray(outside[start:start + 128])[:, None, :] - starts
        projection = np.clip(np.sum(delta * vectors, axis=2) / lengths_squared, 0, 1)
        remaining = delta - projection[:, :, None] * vectors
        distance_squared = np.sum(remaining * remaining, axis=2)
        furthest = max(furthest, float(distance_squared.min(axis=1).max()))
    return math.sqrt(furthest)
