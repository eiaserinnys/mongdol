import math
from itertools import product

import numpy as np
import shapely
from pathops import PathOpsError
from shapely.affinity import affine_transform
from shapely.geometry import Point, Polygon, box
from shapely.geometry.polygon import orient
from shapely.ops import nearest_points

from common import WEIGHTS
from fill_shape import FILL_TOLERANCE
from merge_fn import merge_glyph
from rounding import round_glyph
from seam_arcs import shrink_slots
from seam_join import RoundedJoins, contour, ink
from seam_model import SEAM_LOCATIONS, instance, notch_guides, source_at, weight_support
from union import ev, segments


def polygons(region):
    return [p for p in shapely.get_parts(region) if p.geom_type == "Polygon" and p.area > 1]


def boundary_controls(region):
    ring = list(orient(region.simplify(.28), sign=-1).exterior.coords)
    controls = []
    for a, b in zip(ring, ring[1:]):
        n = max(1, math.ceil(math.dist(a, b) / 7))
        controls.extend((a[0] + (b[0] - a[0]) * i / n, a[1] + (b[1] - a[1]) * i / n) for i in range(n))
    return np.array(controls)


class PieceMap:
    def __init__(self, source, index, weight):
        nodes = {}
        for w in {*WEIGHTS, weight}:
            raw = source_at(source, w)[index]
            nodes[w] = np.array([ev(s, step / 8) for s in segments([raw])[0] for step in range(8)])
        reference = nodes[weight]
        indices = {tuple(p): i for i, p in enumerate(reference)}
        triangles = shapely.get_parts(shapely.delaunay_triangles(shapely.multipoints(reference)))
        ids = np.array([[indices[p] for p in list(t.exterior.coords)[:3]] for t in triangles], dtype=int)
        self.vertices = {w: coords[ids] for w, coords in nodes.items()}
        corners = self.vertices[weight]
        self.origin = corners[:, :1, :]
        self.inverse = np.linalg.inv(np.moveaxis(corners[:, 1:] - self.origin, 1, 2))

    def project(self, points):
        uv = np.einsum("ijk,ipk->ipj", self.inverse, points[None, :, :] - self.origin)
        weights = np.concatenate((1 - uv.sum(axis=2, keepdims=True), uv), axis=2)
        choice = weights.min(axis=2).argmax(axis=0)
        factors = weights[choice, np.arange(len(points))]
        return {w: np.einsum("pi,pij->pj", factors, self.vertices[w][choice]) for w in WEIGHTS}


def convex_regions(source, silhouette, center):
    center = Point(center)
    near = center.buffer(170, quad_segs=4)
    regions = []
    for curve in source:
        for piece in polygons(ink([curve]).intersection(silhouette).intersection(near)):
            if piece.buffer(.7).covers(piece.convex_hull):
                regions.append(piece.convex_hull)
                continue
            triangles = shapely.get_parts(shapely.constrained_delaunay_triangles(piece))
            for seed in sorted(triangles, key=lambda tri: (tri.distance(center), -tri.area))[:3]:
                hull = seed
                bound = piece.buffer(.55)
                for tri in sorted(triangles, key=seed.distance):
                    merged = hull.union(tri).convex_hull
                    if bound.covers(merged):
                        hull = merged
                regions.append(hull)
    return sorted(regions, key=center.distance)[:7]


def reachable_regions(regions, fraction, target):
    choices = []
    for low, high in product(*regions):
        low, high = (p.buffer(-.85).simplify(.32) for p in (low, high))
        if low.is_empty or high.is_empty:
            continue
        a = np.array(low.exterior.coords)[:-1]
        b = np.array(high.exterior.coords)[:-1]
        coords = ((1 - fraction) * a[:, None, :] + fraction * b[None, :, :]).reshape(-1, 2)
        reach = target.intersection(shapely.multipoints(coords).convex_hull.buffer(-.55))
        if reach.area > 7:
            choices.append((reach.area, low, high, reach))
    return sorted(choices, key=lambda row: -row[0])


def scaled_at(region, ratio, point):
    return affine_transform(region, [ratio, 0, 0, ratio, point[0] * (1 - ratio), point[1] * (1 - ratio)])


def mapped_patch(points, maps, low, high, guards, weights, weight, passive, core):
    lo, hi = weights
    ends = {lo: [], hi: []}
    for point, hint in zip(points, maps[lo]):
        domain = low.intersection(scaled_at(high, (weight - lo) / (weight - hi), point))
        for w, shape in guards.items():
            if domain.is_empty:
                return None
            domain = domain.intersection(scaled_at(shape, (weight - lo) / (weight - w), point))
        if domain.is_empty:
            return None
        a = np.array(nearest_points(Point(hint), domain)[1].coords[0])
        ends[lo].append(a)
        ends[hi].append(point + (a - point) * (weight - hi) / (weight - lo))
    outlines = {}
    for w, region in ((lo, low), (hi, high)):
        coords = np.array(ends[w])
        if ink([contour(np.rint(coords))]).area < 4:
            anchor = np.array(region.representative_point().coords[0])
            coords += .03 * (points - points.mean(axis=0)) + .015 * (anchor - coords)
        outlines[w] = contour(np.rint(coords))
    for scale in (.16, .075, .035):
        shape = contour(np.rint(core + scale * (points - points.mean(axis=0))))
        local = ink([shape])
        if not local.is_empty and passive.buffer(.9).covers(local):
            outlines[next(w for w in WEIGHTS if w not in weights)] = shape
            return outlines
    return None


def local_patches(judge, out, weight, sites, cfg, extra=(), blend_radius=0, overlap=0):
    source = judge.source
    raw = source_at(source, weight)
    union, _ = merge_glyph(None, None, dict.fromkeys(WEIGHTS, raw))
    rounded, _, _ = round_glyph(union["contours"], dict(cfg, visible_corners={}, union_corners={}, shallow_caps=False))
    ideal = ink(rounded[400, 100]).intersection(ink(raw))
    roi = shapely.union_all([Point(p).buffer(245, quad_segs=12) for p in sites])
    rounded_ink = ink(instance(out, weight, 100))
    loss = ideal.difference(rounded_ink).intersection(roi)
    close = [part for part in polygons(loss) if any(part.distance(Point(p)) < 25 for p in sites)]
    target = ideal.intersection(shapely.union_all(close).buffer(40)).intersection(roi.buffer(40))
    lo, hi = weights = weight_support(weight)
    fraction = (weight - lo) / (hi - lo)
    inactive = next(w for w in WEIGHTS if w not in weights)
    visible = {w: ink(out[w, 100]) for w in WEIGHTS}
    extra_weights = (125, 300) if weight == 200 else (520, 675, 700, 725, 790)
    extra_weights = sorted(set(extra_weights).union(extra))
    guard_ink = {w: ink(source_at(source, w)) for w in extra_weights}
    joins = RoundedJoins(judge)
    for index, raw_piece in enumerate(raw):
        support = ink([raw_piece])
        if overlap:
            support = support.buffer(overlap)
        for piece in polygons(target.intersection(support)):
            if piece.difference(rounded_ink).area < 1:
                continue
            mapping = PieceMap(source, index, weight)
            wanted = boundary_controls(piece)
            corresponding = mapping.project(wanted)
            centers = {w: coords.mean(axis=0) for w, coords in corresponding.items()}
            regions = [convex_regions(source[w], visible[w], centers[w]) for w in weights]
            passive = visible[inactive].intersection(ink([source[inactive][index]])).buffer(-3)
            if passive.is_empty:
                continue
            core = np.array(nearest_points(Point(centers[inactive]), passive)[1].coords[0])
            guards = {}
            for w in extra_weights:
                center = centers[lo] + (centers[hi] - centers[lo]) * ((w - lo) / (hi - lo))
                guards[w] = guard_ink[w].intersection(Point(center).buffer(240)).buffer(1).simplify(.25)
            sharp_map = PieceMap(source, index, 400)
            anchor = np.array(ink([source[400][index]]).representative_point().coords[0])
            covered = Polygon()
            for _, low, high, reach in reachable_regions(regions, fraction, Polygon(wanted).buffer(0)):
                if blend_radius:
                    reach = reach.buffer(-blend_radius).buffer(blend_radius)
                for part in polygons(reach):
                    if part.difference(covered).area < 3:
                        continue
                    points = boundary_controls(part)
                    patch = mapped_patch(points, mapping.project(points), low, high, guards, weights, weight, passive, core)
                    if patch is None:
                        continue
                    offset = points - points.mean(axis=0)
                    sharp = sharp_map.project(anchor + offset * (3 / max(1, np.linalg.norm(offset, axis=1).max())))
                    fitted = {(w, r): [*cs, patch[w] if r else contour(np.rint(sharp[w]))] for (w, r), cs in out.items()}
                    if joins.attached(fitted, len(out[400, 0])):
                        yield {loc: contours[-1] for loc, contours in fitted.items()}
                        covered = covered.union(part)


def protruding_weights(judge, base, candidate, weight):
    lo, hi = weight_support(weight)
    leaks = []
    for w in range(lo, hi + 1, 10):
        boundary = ink(source_at(judge.source, w)).buffer(FILL_TOLERANCE)
        for rond in (50, 100):
            old = ink(instance(base, w, rond))
            added = ink(instance(candidate, w, rond)).difference(old.buffer(1))
            if not added.is_empty and not boundary.covers(added):
                leaks.append((added.difference(boundary).area, w))
                break
    return [w for _, w in sorted(leaks, reverse=True)]


def repair_interpolated_contact(judge, cfg, merge, search, errors):
    problems, _ = judge.geometry(judge.base_out, SEAM_LOCATIONS)
    if not problems or any(k != "mid notch" or loc[0] in WEIGHTS for k, loc, _ in problems):
        return
    families = [fit_contacts(judge, cfg, problems, radius, overlap)
                for radius, overlap in ((16, 7), (0, 0), (10, 12))]
    if all(loc[0] == 200 for _, loc, _ in problems):
        families.insert(0, swept_contacts(judge, cfg))
    else:
        families.append(swept_contacts(judge, cfg))
    for candidates in families:
        try:
            for fitted in candidates:
                best, _ = search(judge.source, merge, cfg, judge, assembled=fitted,
                                 candidate_operation="fit joint across weights")
                if best:
                    return best
        except PathOpsError as error:
            errors.append(("interpolated contact", str(error)))


def fit_contacts(judge, cfg, problems, blend_radius, overlap):
    out, rows = judge.base_out, judge.base_records
    guides = [slots for _, guide in notch_guides(out, rows, problems) for slots in guide.values()]
    for count, factor in ((0, 1.), (1, .85), (2, .85)):
        keys = {key for group in guides for key in group[:count]}
        base, records = shrink_slots(out, rows, keys, {w: factor for w, _, _ in keys}) if keys else (out, rows)
        remaining = judge.geometry(base, SEAM_LOCATIONS)[0] if keys else problems
        if any(k != "mid notch" or loc[0] in WEIGHTS for k, loc, _ in remaining):
            continue
        checks = tuple(dict.fromkeys([loc for _, loc, _ in remaining] + list(SEAM_LOCATIONS)))
        extra = {loc[0]: set() for _, loc, _ in remaining}
        for _ in range(3):
            candidate = base
            for weight in sorted(extra):
                for _, loc, point in remaining:
                    if loc != (weight, 100):
                        continue
                    for patch in local_patches(judge, candidate, weight, [point], cfg, extra[weight],
                                               blend_radius, overlap):
                        candidate = {loc: [*cs, patch[loc]] for loc, cs in candidate.items()}
            if any(judge.geometry(candidate, (loc,))[0] for loc in checks):
                break
            leaks = {w: protruding_weights(judge, out, candidate, w) for w in extra}
            if not any(leaks.values()):
                yield candidate, records
                break
            if not any(set(weights[:4]) - extra[w] for w, weights in leaks.items()):
                break
            for w, weights in leaks.items():
                extra[w].update(weights[:4])


def affine_region(region, scale, offset):
    return affine_transform(region, [scale, 0, 0, scale, *offset])


def swept_regions(wanted, needed, site, weight, limits, masters, maps):
    low, high = weight_support(weight)
    fraction = (weight - low) / (high - low)
    xmin, ymin, xmax, ymax = needed.bounds
    centers = [p.representative_point() for p in polygons(needed)]
    centers.extend((Point(site), nearest_points(Point(site), needed)[1]))
    near = needed.buffer(2)
    centers.extend(Point(x, y) for x in np.linspace(xmin, xmax, 4)
                   for y in np.linspace(ymin, ymax, 4) if near.covers(Point(x, y)))
    seen = set()
    for seed in centers:
        point = np.array(seed.coords[0])
        domain = masters[low].intersection(scaled_at(masters[high], (weight-low)/(weight-high), point))
        for w, border in limits.items():
            domain = domain.intersection(scaled_at(border, (weight-low)/(weight-w), point))
            if domain.is_empty:
                break
        for region in polygons(domain):
            for index, mapping in maps.items():
                anchors = mapping.project(point[None, :])
                nearest = nearest_points(Point(anchors[low][0]), region)[1]
                for anchor in (nearest, region.representative_point(), region.centroid):
                    left = np.array(anchor.coords[0])
                    right = (point - (1 - fraction) * left) / fraction
                    for width in (.4, 1., 1.45):
                        end_width = (1 - (1 - fraction) * width) / fraction
                        if end_width < .05:
                            continue
                        a, b = left - width * point, right - end_width * point
                        key = width, tuple(np.round(a, 0 if width == 1 else 1))
                        if key in seen:
                            continue
                        seen.add(key)
                        area = wanted
                        for w, body in ((low, masters[low]), (high, masters[high]), *limits.items()):
                            t = (w - low) / (high - low)
                            k, d = (1 - t) * width + t * end_width, (1 - t) * a + t * b
                            bounds = np.array(area.bounds) * k + np.tile(d, 2) + [-2, -2, 2, 2]
                            local = body.intersection(box(*bounds))
                            area = area.intersection(affine_region(local, 1/k, -d/k))
                            if area.is_empty:
                                break
                        for part in polygons(area):
                            for g in polygons(part.buffer(-1.4).buffer(1.4)):
                                if g.intersection(needed).area >= 3:
                                    yield g, width, end_width, a, b, index, anchors


def swept_patches(judge, out, weight, rond, site, cfg):
    low, high = weight_support(weight)
    inactive = next(w for w in WEIGHTS if w not in (low, high))
    raw = source_at(judge.source, weight)
    union, _ = merge_glyph(None, None, dict.fromkeys(WEIGHTS, raw))
    rounded, _, _ = round_glyph(union["contours"], dict(cfg, visible_corners={}, union_corners={}, shallow_caps=False))
    base = ink(instance(out, weight, rond))
    raw_ink = ink(raw)
    point = Point(site)
    roi = point.buffer(160)
    ideal = ink(rounded[400, rond]).intersection(raw_ink)
    near = [part for part in polygons(ideal.difference(base).intersection(roi)) if part.distance(point) < 32]
    if not near:
        near = [part for part in polygons(raw_ink.difference(base).intersection(roi)) if part.distance(point) < 6]
        ideal = raw_ink.buffer(-1.5)
    needed = shapely.union_all(near)
    wanted = needed.buffer(30).intersection(ideal)
    if wanted.is_empty:
        return
    maps = {i: PieceMap(judge.source, i, weight) for i, cs in enumerate(raw) if ink([cs]).distance(point) < 100}
    masters = {w: ink(out[w, rond]) for w in WEIGHTS}
    probes = (595, 625, 675, 700, 725, 790, 880, 900) if weight == 650 else (125, 175, 250, 300)
    guards = sorted(set(range(low + 56, high, 56)).union(probes) - {weight})
    limits = {w: ink(source_at(judge.source, w)).buffer(1.5) for w in guards}
    pool = list(swept_regions(wanted, needed, site, weight, limits, masters, maps))
    joins = RoundedJoins(judge)
    covered = base
    for _ in range(min(8, len(pool))):
        scores = [g.difference(covered).area for g, *_ in pool]
        i = int(np.argmax(scores))
        if scores[i] < 3:
            break
        g, width, end_width, a, b, index, anchors = pool.pop(i)
        if g.interiors:
            continue
        points = boundary_controls(g)
        delta = points - points.mean(axis=0)
        passive = masters[inactive].intersection(ink([judge.source[inactive][index]])).buffer(-4)
        if passive.is_empty:
            continue
        seed = nearest_points(Point(anchors[inactive][0]), passive)[1].coords[0]
        anchor = np.array(ink([judge.source[400][index]]).representative_point().coords[0])
        sharp = PieceMap(judge.source, index, 400).project(anchor + delta * (4/max(1, np.linalg.norm(delta, axis=1).max())))
        ends = {low: width * points + a, high: end_width * points + b, inactive: seed + .09 * delta}
        patch = {(w, r): contour(np.rint(ends[w] if r else sharp[w])) for w, r in out}
        if joins.attached({loc: [*cs, patch[loc]] for loc, cs in out.items()}, len(out[400, 0])):
            covered = covered.union(g)
            yield patch


def swept_contacts(judge, cfg):
    base = judge.base_out
    fitted = base
    for _ in range(2):
        problems, before = judge.geometry(fitted, SEAM_LOCATIONS)
        sites = [(loc, p) for kind, loc, p in problems if kind == "mid notch" and loc[0] not in WEIGHTS]
        for (w, r), p in sorted(sites, key=lambda row: -row[0][1]):
            if judge.seams[w].measure(instance(fitted, w, r), quantize=False)[0]:
                for patch in swept_patches(judge, fitted, w, r, p, cfg):
                    fitted = {loc: [*cs, patch[loc]] for loc, cs in fitted.items()}
        remaining, after = judge.geometry(fitted, SEAM_LOCATIONS)
        if not remaining:
            if all(not protruding_weights(judge, base, fitted, w) for w in {loc[0] for loc, _ in sites}):
                yield fitted, judge.base_records
            return
        if after >= before - .2:
            return
