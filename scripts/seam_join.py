import math
from statistics import median

import numpy as np
import shapely
from shapely.geometry import Point
from shapely.ops import nearest_points

from common import WEIGHTS
from fill_shape import FILL_TOLERANCE
from seam_model import instance, source_at
from seam_notch import as_polygon, simplified
from union import deriv, ev, project, segments

ANGLES = np.linspace(0, -2 * math.pi, 24, endpoint=False)
DIRECTIONS = np.column_stack((np.cos(ANGLES), np.sin(ANGLES)))


def ink(contours):
    return as_polygon(simplified(contours))


def radial_controls(region, center, directions, radius):
    ends = center + radius * directions
    rays = shapely.linestrings(np.stack((np.repeat(center[None, :], len(ends), axis=0), ends), axis=1))
    hits = shapely.intersection(rays, region.boundary)
    distances = shapely.distance(Point(*center), hits)
    lengths = np.minimum(radius, np.nan_to_num(distances, nan=radius))
    return np.rint(center + directions * lengths[:, None])


def inscribe(controls, region, center):
    region = region.buffer(.55)
    t = np.linspace(0, 1, 13)[:, None, None]
    for _ in range(10):
        left = (controls + np.roll(controls, 1, axis=0)) / 2
        right = (controls + np.roll(controls, -1, axis=0)) / 2
        points = (1 - t) ** 2 * left + 2 * (1 - t) * t * controls + t ** 2 * right
        outside = ~shapely.intersects_xy(region, points[..., 0], points[..., 1]).all(axis=0)
        if not outside.any():
            return controls
        affected = outside | np.roll(outside, 1) | np.roll(outside, -1)
        controls = controls.copy()
        controls[affected] = np.rint(center + .84 * (controls[affected] - center))
    return None


def contour(points):
    return [[int(x), int(y), 0] for x, y in points]


def capsule(start, end, radius):
    dx, dy = end[0] - start[0], end[1] - start[1]
    length = math.hypot(dx, dy)
    if length < 1 or radius < 1:
        return None
    ux, uy = dx / length, dy / length

    def vertex(center, angle, reach, on):
        a, b = reach * math.cos(angle), reach * math.sin(angle)
        return [round(center[0] + a * ux - b * uy), round(center[1] + a * uy + b * ux), on]

    points = []
    for center, angle in ((end, math.pi / 2), (start, -math.pi / 2)):
        points.append(vertex(center, angle, radius, 1))
        for _ in range(4):
            points.append(vertex(center, angle - math.pi / 8, radius / math.cos(math.pi / 8), 0))
            angle -= math.pi / 4
            points.append(vertex(center, angle, radius, 1))
    return points


class RoundedJoins:
    def __init__(self, judge):
        self.judge = judge
        self.curves = {w: segments(cs) for w, cs in judge.source.items()}
        self.source = {w: seam.polygon for w, seam in judge.seams.items()}
        rows = judge.base_records
        self.width = {w: median(r['t'] for r in rows if r['w'] == w and r['t'] > 1) for w in WEIGHTS}

    def edges(self, weight, point):
        edge = nearest_points(self.source[weight].boundary, Point(*point))[0].coords[0]
        if weight not in self.curves:
            self.curves[weight] = segments(source_at(self.judge.source, weight))
        near = []
        for ci, curve in enumerate(self.curves[weight]):
            for i, segment in enumerate(curve):
                t, distance = project(segment, edge)
                if distance < 2:
                    dx, dy = deriv(segment, t)
                    inward = 1 if (point[0] - edge[0]) * -dy + (point[1] - edge[1]) * dx >= 0 else -1
                    near.append((distance, ci, i, t, inward))
        for _, ci, i, t, inward in sorted(near)[:2]:
            yield ci, i, t, inward, math.dist(point, edge)

    def sites(self, weight, edge, offset):
        ci, i, t, inward, depth = edge
        width = np.interp(weight, WEIGHTS, [self.width[w] for w in WEIGHTS])
        result = {}
        for w in WEIGHTS:
            segment = self.curves[w][ci][i]
            dx, dy = deriv(segment, t)
            length = math.hypot(dx, dy)
            if length < 1e-6:
                return {}
            dx, dy = dx / length, dy / length
            x, y = ev(segment, t)
            reach = inward * offset * depth * self.width[w] / width
            result[w] = np.array((x - dy * reach, y + dx * reach)), DIRECTIONS @ [[dx, dy], [-dy, dx]]
        return result

    def edge_capsules(self, out, weight, edge):
        ci, i, t, sign, _ = edge
        curve = self.curves[weight][ci][i]
        length = math.dist(curve[0], curve[-1])
        if length < 3:
            return
        width = self.width.get(weight) or sum(self.width[w] for w in ((45, 400) if weight < 400 else (400, 930))) / 2
        for reach in (.35, .8, 1.5, 3.):
            extent = width * reach / length
            for fraction in (.22, .40, .48):
                caps = {}
                for w in WEIGHTS:
                    segment = self.curves[w][ci][i]
                    radius = self.width[w] * fraction
                    centers = []
                    for f in (max(0., t - extent), min(1., t + extent)):
                        dx, dy = deriv(segment, f)
                        norm = math.hypot(dx, dy)
                        if norm < 1e-6:
                            break
                        x, y = ev(segment, f)
                        centers.append((x - sign * dy * radius / norm, y + sign * dx * radius / norm))
                    if len(centers) != 2 or not all(self.source[w].contains(Point(p)) for p in centers):
                        break
                    inside = min(self.source[w].boundary.distance(Point(p)) for p in centers)
                    cap = capsule(*centers, min(radius, inside))
                    if not cap:
                        break
                    caps[w] = cap
                else:
                    yield {loc: [*cs, caps[loc[0]]] for loc, cs in out.items()}

    def stroke_patches(self, out, weight, point, sharp):
        current = source_at(self.judge.source, weight)
        coordinate = Point(point)
        widths = [self.width[w] for w in WEIGHTS]
        width = np.interp(weight, WEIGHTS, widths)
        for i, raw in enumerate(current):
            region = ink([raw])
            if region.is_empty or region.distance(coordinate) > 6:
                continue
            rings = {}
            for w in {*WEIGHTS, weight}:
                curve = segments([source_at(self.judge.source, w)[i]])[0]
                rings[w] = np.array([ev(segment, t / 8) for segment in curve for t in range(8)])
            anchor = rings[weight]
            indices = {tuple(p): j for j, p in enumerate(anchor)}
            triangles = shapely.get_parts(shapely.delaunay_triangles(shapely.multipoints(anchor)))
            if not len(triangles):
                continue
            ids = np.array([[indices[tuple(p)] for p in list(t.exterior.coords)[:3]] for t in triangles])
            vertices = anchor[ids]
            basis = np.moveaxis(vertices[:, 1:] - vertices[:, :1], 1, 2)
            inv = np.linalg.inv(basis)
            inset = region.buffer(-1)
            if inset.is_empty:
                continue
            center = np.array(nearest_points(inset, coordinate)[0].coords[0])
            for radius in (.25, .48, .8, 1.4, 2.1):
                shape = radial_controls(region, center, DIRECTIONS, width * radius)
                delta = shape[None, :, :] - vertices[:, :1, :]
                uv = np.einsum("ijk,ipk->ipj", inv, delta)
                bary = np.concatenate((1 - uv.sum(axis=2, keepdims=True), uv), axis=2)
                chosen = bary.min(axis=2).argmax(axis=0)
                coefficients = np.maximum(0, bary[chosen, np.arange(len(shape))])
                coefficients /= coefficients.sum(axis=1, keepdims=True)
                for taper in (1., .42):
                    curves, core = {}, {}
                    for w in WEIGHTS:
                        controls = np.einsum("pi,pij->pj", coefficients, rings[w][ids[chosen]])
                        piece = ink([self.judge.source[w][i]])
                        if taper < 1 and w != weight:
                            controls = controls.mean(axis=0) + taper * (controls - controls.mean(axis=0))
                        rounded = contour(np.rint(controls))
                        area = ink([rounded]).intersection(sharp[w]).intersection(piece)
                        if area.area < 1:
                            break
                        core[w] = np.array(area.representative_point().coords[0])
                        curves[w] = rounded
                    else:
                        for scale in (.6, .25, 1.):
                            fitted = dict(out)
                            for w in WEIGHTS:
                                controls = np.array([p[:2] for p in curves[w]])
                                small = np.rint(core[w] + scale * (controls - core[w]))
                                points = inscribe(small, sharp[w], core[w])
                                if points is None:
                                    break
                                for r in (0, 50, 100):
                                    fitted[w, r] = [*out[w, r], contour(points) if r == 0 else curves[w]]
                            else:
                                yield fitted

    def masters(self, sites, scale, regions, sharp_ink, out, location, depth):
        controls, centers = {}, {}
        for w, (center, directions) in sites.items():
            limit = self.width[w] * scale
            region = regions[w]
            point = Point(*center)
            if not region.contains(point):
                local = region.intersection(point.buffer(limit, quad_segs=12))
                parts = [g for g in shapely.get_parts(local) if g.geom_type == 'Polygon' and g.area > 0]
                if not parts:
                    return
                center = np.array(min(parts, key=point.distance).representative_point().coords[0])
            sample = radial_controls(region, center, directions, limit)
            if len(np.unique(sample, axis=0)) < 4:
                return
            controls[w] = sample
        preview = {loc: [*parts, contour(controls[loc[0]])] for loc, parts in out.items()}
        if self.judge.geometry(preview, (location,))[1] >= depth:
            return
        for w, sample in controls.items():
            patch = ink([contour(sample)])
            inside = patch.intersection(self.source[w]).intersection(sharp_ink[w])
            if inside.area < 1:
                return
            centers[w] = np.array(inside.representative_point().coords[0])
            controls[w] = inscribe(sample, self.source[w], centers[w])
            if controls[w] is None:
                return
        for scale in (1., .75, .48, .28):
            outlines = {}
            for w in WEIGHTS:
                center = centers[w]
                points = np.rint(center + scale * (controls[w] - center))
                points = inscribe(points, sharp_ink[w].intersection(self.source[w]), center)
                if points is None:
                    break
                outlines[w, 0] = contour(points)
                outlines[w, 50] = outlines[w, 100] = contour(controls[w])
            else:
                yield outlines

    def candidates(self, out, problems, *, stroke_only):
        sharp = {w: ink(out[w, 0]) for w in WEIGHTS}
        rounded = {w: ink(out[w, 100]) for w in WEIGHTS}
        for kind, location, point in problems[:3]:
            weight = location if kind == 'notch' else location[0]
            location = (weight, 100) if kind == 'notch' else location
            depth = self.judge.geometry(out, (location,))[1]
            guards = [{w: self.source[w] if w == weight else self.source[w].intersection(rounded[w])
                       for w in WEIGHTS}, self.source]
            yield from self.stroke_patches(out, weight, point, sharp)
            if stroke_only:
                continue
            for edge in self.edges(weight, point):
                yield from self.edge_capsules(out, weight, edge)
                for offset in (.65, 1.35, 2.4):
                    sites = self.sites(weight, edge, offset)
                    if not sites:
                        continue
                    for scale in (.35, .65, 1., 1.5, 2.1):
                        for regions in guards:
                            for outlines in self.masters(sites, scale, regions, sharp, out, location, depth):
                                yield {loc: [*parts, outlines[loc]] for loc, parts in out.items()}

    def attached(self, out, start):
        for w in (45, 125, 200, 300, 400, 520, 650, 790, 930):
            if w not in self.source:
                self.source[w] = ink(source_at(self.judge.source, w))
            for r in (0, 50, 100):
                parts = instance(out, w, r)
                for i in range(start, len(parts)):
                    patch, prior = ink([parts[i]]), ink(parts[:i])
                    if patch.intersection(prior).area < 1:
                        return False
                    if r == 0 and not prior.buffer(1).covers(patch):
                        return False
                    extra = patch.difference(prior.buffer(1))
                    if not extra.is_empty and not self.source[w].buffer(FILL_TOLERANCE).covers(extra):
                        return False
        return True
