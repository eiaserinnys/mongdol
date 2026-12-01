"""Visible seam notches and sharp corners of a rounded outline against its source pieces.

A real corner is a convex turn of at least 30 degrees measured with 20-unit arms, so the 2-4 unit
steps left where two pieces meet do not count. A notch is a region of the source union that the
result lost, deeper than 6 units and farther than 8 units from every real corner. A sharp corner is
a real corner of at least 60 degrees that the result still fills 2.5 units inside.
"""
import math
from typing import NamedTuple

import numpy as np
import pathops

from fill_shape import boundary_edges, distances
from union import ev, to_path

NOTCH_DEPTH = 6
CORNER_ARM = 20.0
CORNER_TURN = 30
CORNER_CLEARANCE = 8
SHARP_TURN = 60
SHARP_PROBE = 2.5


class Seams(NamedTuple):
    notches: dict
    sharp: int

    @property
    def depth(self):
        return max((depth for rows in self.notches.values() for depth, _ in rows), default=0)


def simplified(contours):
    path = to_path(contours)
    path.simplify(fix_winding=True)
    return path


def flattened(path, steps):
    contours, current = [], []
    for verb, points in path:
        if verb == pathops.PathVerb.MOVE:
            current = [points[0]]
        elif verb == pathops.PathVerb.CLOSE:
            if len(current) > 2:
                contours.append(current)
        elif verb == pathops.PathVerb.LINE:
            current.append(points[0])
        else:
            segment = current[-1], *points
            current.extend(ev(segment, i / steps) for i in range(1, steps + 1))
    return contours


def dense(polygon, step=2.0):
    points = []
    for a, b in zip(polygon, polygon[1:] + polygon[:1]):
        length = math.dist(a, b)
        count = max(1, int(length / step))
        if length > 1e-9:
            points += [(a[0] + (b[0] - a[0]) * i / count, a[1] + (b[1] - a[1]) * i / count) for i in range(count)]
    return np.asarray(points, float)


def signed_area(polygon):
    x, y = np.asarray(polygon, float).T
    return float(np.sum(x * np.roll(y, -1) - np.roll(x, -1) * y)) / 2


def real_corners(path):
    """(point, turn in degrees, unit bisector) of every real corner of a simplified path."""
    polygons = flattened(path, 16)
    if not polygons:
        return []
    sign = 1 if max(map(signed_area, polygons), key=abs) > 0 else -1
    found = []
    for polygon in polygons:
        points = dense(polygon)
        count = len(points)
        if count < 8:
            continue
        lengths = np.linalg.norm(np.roll(points, -1, 0) - points, axis=1)
        offsets = np.concatenate([[0], np.cumsum(lengths)])
        total = offsets[-1]

        def at(offset):
            offset %= total
            i = min(int(np.searchsorted(offsets, offset, side="right")) - 1, count - 1)
            fraction = (offset - offsets[i]) / max(lengths[i], 1e-9)
            return points[i] + (points[(i + 1) % count] - points[i]) * fraction

        turns = []
        for i in range(count):
            u = points[i] - at(offsets[i] - CORNER_ARM)
            v = at(offsets[i] + CORNER_ARM) - points[i]
            turns.append(math.degrees(math.atan2(u[0] * v[1] - u[1] * v[0], u[0] * v[0] + u[1] * v[1])) * sign)
        taken = []
        for i in sorted(range(count), key=lambda i: -turns[i]):
            if turns[i] < CORNER_TURN:
                break
            if all(min(abs(offsets[i] - offsets[j]), total - abs(offsets[i] - offsets[j])) > CORNER_ARM for j in taken):
                taken.append(i)
                bisector = (at(offsets[i] - 4) + at(offsets[i] + 4)) / 2 - points[i]
                length = np.linalg.norm(bisector)
                unit = tuple(bisector / length) if length > 1e-6 else (0.0, 0.0)
                found.append((tuple(points[i]), turns[i], unit))
    return found


def weight_seams(source, result):
    """Notches [(depth, [x, y])] and sharp corners [[x, y]] of one weight."""
    original = simplified(source)
    # pathops returns wrong differences for unrounded coordinates; the font stores integers anyway.
    rounded = simplified([[[round(x), round(y), on] for x, y, on in contour] for contour in result])
    corners = real_corners(original)
    corner_points = np.asarray([point for point, _, _ in corners]) if corners else np.zeros((0, 2))
    edges = boundary_edges(original)
    notches = []
    for region in flattened(pathops.op(original, rounded, pathops.PathOp.DIFFERENCE), 8):
        points = dense(region)
        if len(points) < 3:
            continue
        depth = math.sqrt(float(np.concatenate(
            [distances(points[i:i + 256], edges) for i in range(0, len(points), 256)]).max()))
        if depth <= NOTCH_DEPTH:
            continue
        if len(corner_points) and np.min(np.linalg.norm(points[:, None, :] - corner_points[None], axis=2)) <= CORNER_CLEARANCE:
            continue
        middle = points.mean(0)
        notches.append((round(depth, 1), [round(float(middle[0])), round(float(middle[1]))]))
    sharp = []
    for point, turn, bisector in corners:
        if turn < SHARP_TURN:
            continue
        probe = (point[0] + SHARP_PROBE * bisector[0], point[1] + SHARP_PROBE * bisector[1])
        if original.contains(probe) and rounded.contains(probe):
            sharp.append([round(float(point[0])), round(float(point[1]))])
    return notches, sharp


def glyph_seams(sources, results):
    """Measure {weight: contours} results, which must be the ROND 100 outlines, against their sources."""
    notches, sharp = {}, 0
    for weight, result in results.items():
        notches[weight], corners = weight_seams(sources[weight], result)
        sharp += len(corners)
    return Seams(notches, sharp)
