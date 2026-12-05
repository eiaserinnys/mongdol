"""Visible seam notches and sharp corners of a rounded outline against its source pieces.

A real corner is a convex turn of at least 30 degrees measured with 20-unit arms, so the 2-4 unit
steps left where two pieces meet do not count. A notch is a region of the source union that the
result lost, deeper than 6 units and farther than 8 units from every real corner. A sharp corner is
a real corner of at least 60 degrees that the result still fills 2.5 units inside.

The difference is taken with GEOS on 32-segment polygons because the PathOps difference of these
outlines both misses and invents regions. Depths are compared before any display rounding.
"""
import math
from functools import cached_property
from typing import NamedTuple

import numpy as np
import pathops
import shapely
from shapely.geometry import LineString, MultiLineString, MultiPolygon, Point, Polygon
from shapely.ops import polygonize, unary_union
from shapely.strtree import STRtree

from common import ALLO_CORNER_RATIO
from fill_shape import FillComparison, corner_regions, path_points
from union import ev, to_path

NOTCH_DEPTH = 6
DEPTH_SAMPLE_STEP = 2.0
CORNER_ARM = 20.0
CORNER_TURN = 30
CORNER_CLEARANCE = 8
SHARP_TURN = 60
SHARP_PROBE = 2.5
POLYGON_STEPS = 32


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


def dense(polygon, step=DEPTH_SAMPLE_STEP):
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
        if total <= 0:
            continue

        def at_many(values):
            v = np.asarray(values) % total
            index = np.minimum(np.searchsorted(offsets, v, side="right") - 1, count - 1)
            fraction = (v - offsets[index]) / np.maximum(lengths[index], 1e-9)
            return points[index] + (points[(index + 1) % count] - points[index]) * fraction[..., None]

        u = points - at_many(offsets[:-1] - CORNER_ARM)
        v = at_many(offsets[:-1] + CORNER_ARM) - points
        turns = np.degrees(np.arctan2(u[:, 0] * v[:, 1] - u[:, 1] * v[:, 0],
                                      u[:, 0] * v[:, 0] + u[:, 1] * v[:, 1])) * sign
        taken = []
        for i in sorted(range(count), key=lambda i: -turns[i]):
            if turns[i] < CORNER_TURN:
                break
            if all(min(abs(offsets[i] - offsets[j]), total - abs(offsets[i] - offsets[j])) > CORNER_ARM for j in taken):
                taken.append(i)
                bisector = (at_many(offsets[i] - 4) + at_many(offsets[i] + 4)) / 2 - points[i]
                length = np.linalg.norm(bisector)
                unit = tuple(bisector / length) if length > 1e-6 else (0.0, 0.0)
                found.append((tuple(points[i]), float(turns[i]), unit))
    return found


def as_polygon(path, steps=POLYGON_STEPS):
    rings = flattened(path, steps)
    if len(rings) == 1:
        polygon = Polygon(rings[0])
        if polygon.is_valid and polygon.area:
            return shapely.orient_polygons(polygon, exterior_cw=True)
    elif rings:
        shells, holes = [], []
        for ring in rings:
            polygon = Polygon(ring)
            (shells if polygon.exterior.is_ccw else holes).append(polygon)
        interiors = [[] for _ in shells]
        for hole in holes:
            owners = [i for i, shell in enumerate(shells) if shell.covers(hole)]
            if not owners:
                break
            interiors[min(owners, key=lambda i: shells[i].area)].append(hole.exterior)
        else:
            parts = [Polygon(shell.exterior, inner) if inner else shell
                     for shell, inner in zip(shells, interiors)]
            result = MultiPolygon(parts) if len(parts) != 1 else parts[0]
            if result.is_valid and result.boundary.is_simple:
                oriented = shapely.orient_polygons(result, exterior_cw=True)
                return unary_union(oriented.geoms) if len(parts) > 1 else oriented
    lines = [LineString(p + [p[0]]) for p in rings]
    linework = MultiLineString(lines)
    faces = polygonize(linework if linework.is_simple else unary_union(lines))
    return unary_union([face for face in faces if path.contains(face.representative_point().coords[0])])


class SeamComparison:
    """One source glyph at one weight; results are measured against it."""

    def __init__(self, source, weight=400, fill=None):
        self.contours = source
        self.weight = weight
        self.fill = fill if fill is not None else FillComparison(source, weight)
        path = self.fill.path
        self.polygon = as_polygon(path)
        self.boundary = self.polygon.boundary
        self.corners = real_corners(path)
        self.corner_points = shapely.points([p for p, _, _ in self.corners]) if self.corners else []
        self._results = {}
        self._piece_comparisons = {}
        self._source_corner_windows = {}
        self._exemptions = {}
        self._ring_depths = {}

    @cached_property
    def boundary_index(self):
        edges = []
        for ring in shapely.get_parts(self.boundary):
            coordinates = np.asarray(ring.coords)
            edges.extend(shapely.linestrings(np.stack((coordinates[:-1], coordinates[1:]), axis=1)))
        return STRtree(edges)

    @cached_property
    def possible_deep_loss(self):
        interior = self.polygon.buffer(-(NOTCH_DEPTH - 0.05), quad_segs=16)
        shapely.prepare(interior)
        return interior

    def depths(self, points):
        indices, distances = self.boundary_index.query_nearest(
            shapely.points(points), all_matches=False, return_distance=True)
        depth = np.full(len(points), math.inf)
        edge = np.full(len(points), -1)
        depth[indices[0]] = distances
        edge[indices[0]] = indices[1]
        return depth, edge

    @cached_property
    def end_contacts(self):
        pieces = [as_polygon(to_path([c])) for c in self.contours]
        contacts = []
        for i, a in enumerate(pieces):
            for j in range(i):
                contact = a.intersection(pieces[j])
                if contact.geom_type != "Point" or contact.is_empty:
                    continue
                windows = []
                for k in (i, j):
                    comparison = self.piece_comparison(k)
                    end_windows = [as_polygon(path) for _, path, _ in corner_regions(
                        comparison.visible_contours, comparison.corner_info, self.weight, ends_only=True)]
                    end_windows = [window for window in end_windows if window.covers(contact)]
                    if not end_windows:
                        break
                    windows.append(unary_union(end_windows).intersection(pieces[k]))
                if len(windows) == 2:
                    contacts.append((contact, windows))
        return contacts

    def piece_comparison(self, index):
        if index not in self._piece_comparisons:
            self._piece_comparisons[index] = FillComparison([self.contours[index]], self.weight)
        return self._piece_comparisons[index]

    def windows(self, fill):
        weights = sorted(ALLO_CORNER_RATIO)
        ratio = float(np.interp(self.weight, weights, [ALLO_CORNER_RATIO[w] for w in weights]))
        regions = corner_regions(fill.visible_contours, fill.corner_info, self.weight, corner_ratio=ratio)
        return [as_polygon(path) for _, path, _ in regions]

    @cached_property
    def corner_windows(self):
        return self.windows(self.fill)

    def piece_windows(self, anchors):
        for i, contour in enumerate(self.contours):
            possible = [p for p in anchors if any(on and math.dist((x, y), p.coords[0]) <= 1 for x, y, on in contour)]
            if not possible:
                continue
            fill = self.piece_comparison(i)
            owned = [p for p in possible if any(math.dist(q, p.coords[0]) <= 1 for q in fill.corners)]
            if owned:
                if i not in self._source_corner_windows:
                    self._source_corner_windows[i] = self.windows(fill)
                yield from (window for window in self._source_corner_windows[i]
                            if any(window.distance(p) <= 1 for p in owned))

    def exemption(self, indices, pieces=False):
        key = indices, pieces
        if key not in self._exemptions:
            anchors = [self.corner_points[i] for i in indices]
            windows = (self.piece_windows(anchors) if pieces else
                       (window for window in self.corner_windows if any(window.distance(p) <= 1 for p in anchors)))
            self._exemptions[key] = unary_union(list(windows)).buffer(.15)
            shapely.prepare(self._exemptions[key])
        return self._exemptions[key]

    def deepest(self, ring):
        key = ring.wkb
        if key not in self._ring_depths:
            if len(self._ring_depths) >= 128:
                self._ring_depths.pop(next(iter(self._ring_depths)))
            self._ring_depths[key] = self.ring_depth(ring)
        return self._ring_depths[key]

    def ring_depth(self, ring):
        points = dense(list(ring.coords)[:-1])
        if not len(points):
            return 0.0, []
        depths, edges = self.depths(points)
        index = int(np.argmax(depths))
        depth, point = float(depths[index]), points[index]
        if NOTCH_DEPTH - DEPTH_SAMPLE_STEP < depth <= NOTCH_DEPTH:
            starts = points
            ends = np.roll(points, -1, axis=0)
            left = depths
            right = np.roll(depths, -1)
            first_edge, last_edge = edges, np.roll(edges, -1)
            for _ in range(10):
                length = np.linalg.norm(ends - starts, axis=1)
                possible = ((left + right + length) / 2 > NOTCH_DEPTH) & (first_edge != last_edge)
                if not possible.any():
                    break
                starts, ends, left, right = starts[possible], ends[possible], left[possible], right[possible]
                first_edge, last_edge = first_edge[possible], last_edge[possible]
                middle = (starts + ends) / 2
                midpoint, middle_edge = self.depths(middle)
                index = int(np.argmax(midpoint))
                if midpoint[index] > depth:
                    depth, point = float(midpoint[index]), middle[index]
                if depth > NOTCH_DEPTH:
                    break
                starts, ends = np.concatenate((starts, middle)), np.concatenate((middle, ends))
                left, right = np.concatenate((left, midpoint)), np.concatenate((midpoint, right))
                first_edge = np.concatenate((first_edge, middle_edge))
                last_edge = np.concatenate((middle_edge, last_edge))
        return depth, point.tolist()

    def _measure_outline(self, contours):
        path = simplified(contours)
        polygon = as_polygon(path)
        notches, natural = [], {}
        loss = self.polygon.difference(polygon)
        separated = {}
        for contact, windows in self.end_contacts:
            if not loss.covers(contact) or polygon.contains(contact):
                continue
            curves = []
            for segment in path_points(path):
                a, control, b = segment
                if control is not None and abs((control[0] - a[0]) * (b[1] - a[1])
                                               - (control[1] - a[1]) * (b[0] - a[0])) > 1e-6:
                    curves.append(LineString([ev(segment, i / POLYGON_STEPS) for i in range(POLYGON_STEPS + 1)]))
            cut_curves = unary_union(curves).intersection(loss.boundary.buffer(1e-6))
            separated[contact] = (unary_union(windows).buffer(0.15),
                                  all(cut_curves.intersection(window).length > 1 for window in windows))
        for region in shapely.get_parts(loss):
            if region.is_empty or region.geom_type != "Polygon":
                continue
            if not shapely.intersects(self.possible_deep_loss, region):
                continue
            for contact, (window, rounded_ends) in separated.items():
                if region.covers(contact):
                    for part in shapely.get_parts(region.intersection(window)):
                        if part.geom_type == "Polygon" and not part.is_empty and part.covers(contact):
                            finding = self.deepest(part.exterior)
                            if finding[0] > NOTCH_DEPTH and rounded_ends:
                                key = contact.coords[0]
                                if key not in natural or finding[0] > natural[key][0]:
                                    natural[key] = finding
                            elif finding[0] > NOTCH_DEPTH:
                                notches.append(finding)
                    region = region.difference(window)
            for part in shapely.get_parts(region):
                if part.is_empty or part.geom_type != "Polygon":
                    continue
                nearby = tuple(np.flatnonzero(shapely.dwithin(self.corner_points, part.exterior, CORNER_CLEARANCE)))
                if nearby:
                    exemption = self.exemption(nearby)
                    if exemption.covers(part):
                        continue
                    x0, y0, x1, y1 = part.bounds
                    local_ink = shapely.clip_by_rect(polygon, x0 - CORNER_CLEARANCE, y0 - CORNER_CLEARANCE,
                                                     x1 + CORNER_CLEARANCE, y1 + CORNER_CLEARANCE)
                    part = part.intersection(local_ink.convex_hull)
                    part = part.difference(exemption)
                    if shapely.intersects(self.possible_deep_loss, part):
                        part = part.difference(self.exemption(nearby, pieces=True))
                for loss in shapely.get_parts(part):
                    if loss.is_empty or loss.geom_type != "Polygon":
                        continue
                    for ring in [loss.exterior, *loss.interiors]:
                        finding = self.deepest(ring)
                        if finding[0] > NOTCH_DEPTH:
                            notches.append(finding)
        sharp = []
        for point, turn, bisector in self.corners:
            if turn >= SHARP_TURN:
                probe = Point(*(p + SHARP_PROBE * v for p, v in zip(point, bisector)))
                if self.polygon.contains(probe) and polygon.contains(probe):
                    sharp.append(tuple(map(float, point)))
        return notches, sharp, list(natural.values())

    def findings(self, result, quantize=True):
        coordinate = round if quantize else float
        contours = tuple(tuple((coordinate(x), coordinate(y), int(on)) for x, y, on in contour)
                         for contour in result)
        if contours not in self._results:
            if len(self._results) == 512:
                self._results.pop(next(iter(self._results)))
            self._results[contours] = self._measure_outline(contours)
        return self._results[contours]

    def measure(self, result, quantize=True):
        notches, sharp, _ = self.findings(result, quantize)
        return notches, sharp

    def natural_separations(self, result, quantize=True):
        return self.findings(result, quantize)[2]


def weight_seams(source, result, comparison=None):
    """Notches [(depth, [x, y])] and sharp corners [[x, y]] of one weight."""
    return (comparison or SeamComparison(source)).measure(result)


def glyph_seams(sources, results, comparisons=None):
    """Measure {weight: contours} results, which must be the ROND 100 outlines, against their sources."""
    notches, sharp = {}, 0
    for weight, result in results.items():
        comparison = comparisons[weight] if comparisons else SeamComparison(sources[weight], weight)
        found, corners = comparison.measure(result)
        notches[weight] = found
        sharp += len(corners)
    return Seams(notches, sharp)


def new_or_deeper(old, new):
    remaining = list(old)
    worse = []
    for depth, point in sorted(new, reverse=True):
        candidates = [(math.dist(previous, point), i) for i, (_, previous) in enumerate(remaining)
                      if math.dist(previous, point) <= 20]
        if not candidates:
            worse.append((depth, point))
            continue
        previous_depth, _ = remaining.pop(min(candidates)[1])
        if depth > previous_depth + 1e-7:
            worse.append((depth, point))
    return worse
