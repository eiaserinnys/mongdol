import math
from functools import cached_property

import numpy as np
import pathops

from common import ALLO_CORNER_RATIO, ALLO_END_RATIO
from round_geometry import Contour, analyse_master, explicit, seg_point_normal
from stroke_ends import stroke_end_measurement
from union import ev, pathops_union, ref_points, segments, to_path

FILL_TOLERANCE = 3


def boundary_samples(seg, step):
    start, control, end = seg
    length = (math.dist(start, end) if control is None else
              math.dist(start, control) + math.dist(control, end))
    count = max(1, math.ceil(length / step))
    return [ev(seg, i / count) for i in range(count + 1)]


def side_window(segs, index, backward, extent):
    origin = segs[index][0]
    points = [origin]
    step = -1 if backward else 1
    for offset in range(len(segs)):
        seg = segs[(index + offset * step - int(backward)) % len(segs)]
        if backward:
            seg = seg[2], seg[1], seg[0]
        for end in (boundary_samples(seg, 8)[1:] if seg[1] else [seg[2]]):
            start = points[-1]
            length = math.dist(start, end)
            if length >= extent:
                if length:
                    points.append(tuple(a + extent / length * (b - a) for a, b in zip(start, end)))
                return points
            extent -= length
            points.append(end)
    return points


def convex_hull(points):
    def half(sequence):
        chain = []
        for point in sequence:
            while len(chain) >= 2:
                a, b = chain[-2:]
                if (b[0] - a[0]) * (point[1] - a[1]) > (b[1] - a[1]) * (point[0] - a[0]):
                    break
                chain.pop()
            chain.append(point)
        return chain[:-1]

    ordered = sorted({tuple(point) for point in points})
    return half(ordered) + half(reversed(ordered))


def corner_regions(contours, info, weight, *, ends_only=False, corner_ratio=None):
    regions = []
    for rows, contour in zip(info, contours):
        c = Contour(contour)
        segs = [c.seg_after(k) for k in range(len(rows))]
        candidates = {
            k: row for k, row in enumerate(rows)
            if row and row["convex"] and row["ang"] >= 30 and (row["t_in"] or row["t_out"])
        }
        if not candidates:
            continue
        stops = [k for k, row in enumerate(rows) if row and row["ang"] >= 30]
        following = dict(zip(stops, stops[1:] + stops[:1]))
        edge_lengths = {}
        for k in candidates:
            stop = following[k]
            indices = range(k, k + ((stop - k) % len(rows) or len(rows)))
            edge_lengths[k] = sum(rows[j % len(rows)]["len_out"] for j in indices)
        source_rows = {
            (0, k): dict(row, t=min(t for t in (row["t_in"], row["t_out"]) if t),
                         next_k=following[k], Lout=edge_lengths[k])
            for k, row in candidates.items()
        }
        ends, _ = stroke_end_measurement(source_rows)
        end_members = ends | {(0, source_rows[key]["next_k"]) for key in ends}

        def extent(key):
            row = source_rows[key]
            ratio = ALLO_END_RATIO if key in end_members else (
                ALLO_CORNER_RATIO[weight] if corner_ratio is None else corner_ratio)
            return 1.2 * row["t"] * max(1, ratio * math.tan(math.radians(min(row["ang"], 170)) / 2))

        def add_region(points):
            points = convex_hull(points)
            if len(points) < 3:
                return
            region = pathops.Path()
            region.moveTo(*points[0])
            for point in points[1:]:
                region.lineTo(*point)
            region.close()
            if region.area:
                regions.append((region.bounds, region, boundary_edges(region)))

        for key, row in source_rows.items():
            _, k = key
            if key in ends:
                other = row["next_k"]
                length = min(extent(key), extent((0, other)))
                before = side_window(segs, k, True, length)
                end = side_window(segs, k, False, edge_lengths[k])
                after_end = side_window(segs, other, False, length)
                add_region(before[::-1] + end[1:] + after_end[1:])
            elif not ends_only and key not in end_members:
                before = side_window(segs, k, True, extent(key))
                after = side_window(segs, k, False, extent(key))
                add_region(before[::-1] + after[1:])
    return regions


def path_points(path):
    for verb, points in path:
        if verb == pathops.PathVerb.MOVE:
            first, = points
            previous = first
            continue
        if verb == pathops.PathVerb.CLOSE:
            yield previous, None, first
            continue
        if verb == pathops.PathVerb.LINE:
            end, = points
            yield previous, None, end
        elif verb == pathops.PathVerb.QUAD:
            control, end = points
            yield previous, control, end
        else:
            raise ValueError(f"Unexpected fill segment {verb}")
        previous = end


def boundary_edges(path):
    edges = [(a, b) for seg in path_points(path)
             for points in [boundary_samples(seg, 18) if seg[1] else (seg[0], seg[2])]
             for a, b in zip(points, points[1:]) if a != b]
    if not edges:
        return None
    a, b = np.asarray(edges).transpose(1, 0, 2)
    direction = b - a
    dx, dy = direction.T
    return a, dx, dy, dx * dx + dy * dy


def distances(points, edges):
    if edges is None:
        return np.full(len(points), math.inf)
    a, dx, dy, lengths = edges
    x = points[:, None, 0] - a[:, 0]
    y = points[:, None, 1] - a[:, 1]
    t = np.clip((x * dx + y * dy) / lengths, 0, 1)
    return np.min((x - t * dx) ** 2 + (y - t * dy) ** 2, axis=1)


class FillComparison:
    def __init__(self, source, weight):
        self.source = source
        self.weight = weight

    @cached_property
    def path(self):
        path = to_path(self.source)
        path.simplify(fix_winding=True)
        return path

    @cached_property
    def edges(self):
        return boundary_edges(self.path)

    @cached_property
    def visible_contours(self):
        return [explicit(c) for c in ref_points(pathops_union(self.source))]

    @cached_property
    def corner_info(self):
        return analyse_master(self.visible_contours, {"min_angle": 30})[0]

    @cached_property
    def corners(self):
        return [row["v"] for rows in self.corner_info for row in rows
                if row and row["convex"] and row["ang"] >= 30]

    @cached_property
    def regions(self):
        return corner_regions(self.visible_contours, self.corner_info, self.weight)

    def visible_corner(self, row):
        if not any(math.dist(row["v"], point) <= 2 for point in self.corners):
            return False
        for edge, length, incoming in ((row["sin"], row["len_in"], True),
                                       (row["sout"], row["len_out"], False)):
            fraction = min(0.25, 6 / length)
            (x, y), (dx, dy) = seg_point_normal(edge, 1 - fraction if incoming else fraction)
            if self.path.contains((x - 0.75 * dy, y + 0.75 * dx)) == self.path.contains(
                (x + 0.75 * dy, y - 0.75 * dx)
            ):
                return False
        return True

    def deviation(self, rounded, *, violations=None):
        if self.source == rounded:
            return 0.0, 0.0
        actual = to_path(rounded)
        actual.simplify(fix_winding=True)
        if actual == self.path:
            return 0.0, 0.0

        def measure(positive, negative, edges, positive_edges, mask):
            difference = pathops.op(positive, negative, pathops.PathOp.DIFFERENCE)
            if not difference or not difference.area:
                return 0.0
            points = np.asarray([p for seg in path_points(difference) for p in boundary_samples(seg, 5)])
            if not len(points):
                return 0.0
            maximum = 0.0
            location = None
            for start in range(0, len(points), 128):
                samples = points[start:start + 128]
                squared = distances(samples, edges)
                for index in np.argsort(squared)[::-1]:
                    distance = float(squared[index])
                    if distance <= maximum:
                        break
                    if distance > FILL_TOLERANCE ** 2:
                        point = tuple(samples[index])
                        if negative.contains(point):
                            continue
                        if not positive.contains(point) and distances(samples[index:index + 1], positive_edges)[0] > 0.25 ** 2:
                            continue
                        if mask and self.in_corner(point):
                            continue
                    maximum = distance
                    location = samples[index]
                    break
            distance = math.sqrt(maximum)
            if violations is not None and distance > FILL_TOLERANCE:
                point = tuple(map(float, location))
                violations.append(dict(distance=distance, point=point, in_corner=self.in_corner(point),
                                       change="removed" if mask else "added"))
            return distance

        actual_edges = boundary_edges(actual)
        outside = measure(actual, self.path, self.edges, actual_edges, False)
        missing = measure(self.path, actual, actual_edges, self.edges, True)
        return outside, max(outside, missing)

    def in_corner(self, point):
        x, y = point
        return any(left - 0.15 <= x <= right + 0.15 and bottom - 0.15 <= y <= top + 0.15
                   and (region.contains((x, y)) or distances(np.array([point]), edges)[0] <= 0.15 ** 2)
                   for (left, bottom, right, top), region, edges in self.regions)
