"""Fit compatible corner arcs where the raw strokes meet only between weight masters."""

import math
from itertools import combinations

import numpy as np
from shapely.geometry import LineString, Point

from apex import measure_coverage, sharp_vertices
from common import WEIGHTS
from fill_shape import FILL_TOLERANCE
from measure_helpers import outside_distance, self_intersects
from rounding import round_glyph
from seam_ends import actual_end_records, lost_ends, rounded_ends, rounding_regressions, shape_metrics
from seam_gvar import CHECK_WEIGHTS, IntermediateOutlines, weight_coordinate
from seam_join import ink
from seam_model import SEAM_LOCATIONS, instance, source_at
from seam_notch import SeamComparison
from seam_sections import roots


def coordinates(outline):
    return np.array([q[:2] for contour in outline for q in contour])


def arc_displacements(sharp, base, factors):
    result = list(base)
    for (ci, a, b), factor in factors.items():
        curve = list(result[ci])
        for i in range(a, b):
            x, y, on = base[ci][i]
            u, v, _ = sharp[ci][i]
            curve[i] = [x + round(factor * (u - x)), y + round(factor * (v - y)), on]
        result[ci] = curve
    return result


def local_sharp_guides(sharp, base, sites):
    base_points = coordinates(base)
    target = coordinates(sharp)
    distances = np.min([np.linalg.norm(base_points - point, axis=1) for point in sites], axis=0)
    for radius in (36, 64, 96, 144, 208, 288):
        scale = np.clip((2 * radius - distances) / radius, 0, 1)
        falloff = scale * scale * (3 - 2 * scale)
        for strength in (.75, .9, .97, 1.):
            delta = np.rint((target - base_points) * (strength * falloff[:, None])).astype(int)
            points = iter(base_points + delta)
            shape = [[[*next(points), on] for _, _, on in contour] for contour in base]
            yield shape, delta


def fit_arcs(out, rows, weight, rond, comparison):
    sharp, base = instance(out, weight, 0), instance(out, weight, rond)
    before = comparison.measure(base, quantize=False)[0]
    spills = ink(base).difference(comparison.polygon.buffer(2.4))
    sites = [p for _, p in before] + [part.representative_point().coords[0]
                                       for part in getattr(spills, "geoms", (spills,)) if not part.is_empty]
    if not sites:
        return np.zeros((sum(map(len, base)), 2), dtype=int)
    for shape, delta in local_sharp_guides(sharp, base, sites):
        if (not comparison.measure(shape, quantize=False)[0] and not any(map(self_intersects, shape))
                and outside_distance(comparison.contours, shape) <= FILL_TOLERANCE
                and not (weight == 700 and rond == 100 and sharp_vertices(shape))):
            return delta
    if not before:
        return None
    support = (45, 400) if weight < 400 else (400, 930)
    slots = {(row["ci"], *row["slot"]) for row in rows if row["w"] in support and row["r"] > 0}
    candidates = []
    for ci, a, b in slots:
        run = base[ci][a:b]
        if len(run) < 2 or all(math.dist(q[:2], s[:2]) < .5 for q, s in zip(run, sharp[ci][a:b])):
            continue
        edge = LineString([q[:2] for q in run])
        candidates.append((min(edge.distance(Point(p)) for _, p in before), (ci, a, b)))
    near = [key for _, key in sorted(candidates)[:8]]
    groups = [(key,) for key in near] + list(combinations(near[:5], 2)) + [near[:n] for n in (3, 5, 8)]
    current = {}
    rank = len(before), sum(d for d, _ in before)
    for _ in range(4):
        improved = None
        for group in groups:
            if all(current.get(k) == 1 for k in group):
                continue
            for strength in (.50, .75, .90, .98, 1.):
                factors = current | dict.fromkeys(group, strength)
                result = arc_displacements(sharp, base, factors)
                hits = comparison.measure(result, quantize=False)[0]
                score = len(hits), sum(d for d, _ in hits)
                if score >= rank:
                    continue
                if not hits:
                    if any(self_intersects(result[i]) for i in {ci for ci, _, _ in factors}):
                        continue
                    return np.rint(coordinates(result) - coordinates(base)).astype(int)
                improved, rank = factors, score
        if not improved:
            break
        current = improved
    return None


def corrected_masters(judge, out, rows, weights):
    corrections = []
    for i, weight in enumerate(weights):
        if weight in WEIGHTS:
            continue
        if weight not in judge.seams:
            judge.seams[weight] = SeamComparison(source_at(judge.source, weight), weight)
        comparison = judge.seams[weight]
        half = fit_arcs(out, rows, weight, 50, comparison)
        if half is None:
            return None
        full = fit_arcs(out, rows, weight, 100, comparison)
        if full is None:
            return None
        if half.any() or full.any():
            corrections.append((tuple(map(weight_coordinate, weights[i-1:i+2])), half, full))
    if corrections:
        return IntermediateOutlines(out, corrections)
    return None


def candidate_roots(judge, merge, cfg):
    if judge.base_stage in ("overlap", "merged"):
        yield "first pass", judge.base_stage, judge.base_out, judge.base_records
    for label, kind, masters, options in roots(judge.source, merge, cfg, judge):
        if label == "overlap visible":
            out, rows, _ = round_glyph(masters, options)
            yield label, kind, out, rows


def midpoint_candidate(judge, merge, cfg):
    issues, _ = judge.geometry(judge.base_out, SEAM_LOCATIONS)
    if not issues or any(k != "mid notch" or loc[0] in WEIGHTS for k, loc, _ in issues):
        return
    for name, kind, out, rows in candidate_roots(judge, merge, cfg):
        issues, _ = judge.geometry(out, SEAM_LOCATIONS)
        if any(k != "mid notch" or loc[0] in WEIGHTS for k, loc, _ in issues) or judge.full(out, rows, kind):
            continue
        measured = actual_end_records(measure_coverage(out, rows), judge.covered_caps)
        metrics = shape_metrics(measured)
        if (rounding_regressions(judge.base_metrics, metrics) or
                (metrics[400][1] and not judge.base_metrics[400][1]) or
                lost_ends(judge.base_ends, rounded_ends(measured), out, measured, measured=True)):
            continue
        candidate = corrected_masters(judge, out, measured, CHECK_WEIGHTS)
        if candidate is None or judge.full(candidate, measured, kind) or judge.geometry(candidate, SEAM_LOCATIONS)[0]:
            continue
        for w in CHECK_WEIGHTS:
            raw = source_at(judge.source, w)
            for rond in (50, 100):
                shape = instance(candidate, w, rond)
                if (any(self_intersects(c) for c in shape) or outside_distance(raw, shape) > FILL_TOLERANCE
                        or judge.seams[w].measure(shape, quantize=w in WEIGHTS)[0]
                        or w == 700 and rond == 100 and sharp_vertices(shape)):
                    break
            else:
                continue
            break
        else:
            return kind, candidate, measured, {"root": name, "operation": "fit arcs at intermediate stroke contacts"}
