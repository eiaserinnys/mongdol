from functools import cache
from itertools import combinations

from shapely.geometry import LineString, Point

from apex import clip_exposed
from common import RONDS
from rounding import round_glyph
from seam_join import RoundedJoins
from seam_model import SEAM_LOCATIONS, instance
from seam_notch import as_polygon, simplified


def local_sources(out, records, sources, locations):
    outlines, source_rows = sources
    nearby = set()
    for location, point in locations:
        point = Point(*point)
        distances = []
        for i, contour in enumerate(instance(outlines, *location)):
            piece = as_polygon(simplified([contour]))
            if not piece.is_empty:
                distances.append((piece.distance(point), i))
        nearby.update(i for _, i in sorted(distances)[:2])

    @cache
    def ink(weight):
        return as_polygon(simplified(out[weight, 100])).buffer(.05)

    for size in (1, 2):
        for chosen in combinations(sorted(nearby), size):
            remap = {i: len(out[400, 0]) + j for j, i in enumerate(chosen)}
            candidate = {loc: [*contours, *(outlines[loc][i] for i in chosen)] for loc, contours in out.items()}
            rows = list(records)
            for row in source_rows:
                ci = row['ci']
                if ci not in remap:
                    continue
                attached = dict(row, ci=remap[ci])
                start, stop = row['slot']
                pts = [p[:2] for p in outlines[row['w'], 100][ci][start:stop]]
                if pts and ink(row['w']).covers(LineString(pts) if len(pts) > 1 else Point(pts[0])):
                    attached['note'] = 'hidden'
                rows.append(attached)
            yield chosen, candidate, rows


def independent_strokes(masters, cfg):
    outlines, rows = {}, []
    options = dict(cfg, ronds=RONDS, visible_corners={}, union_corners={}, shallow_caps=False)
    for i in range(len(masters[400])):
        one, one_rows, _ = round_glyph({w: [cs[i]] for w, cs in masters.items()}, options)
        for loc, contours in one.items():
            outlines.setdefault(loc, []).extend(contours)
        rows.extend(dict(r, ci=i) for r in one_rows)
    return outlines, rows


class StrokeSupports:
    def __init__(self, judge, root, render, cfg):
        self.judge = judge
        self.root = root
        self.render = render
        self.cfg = cfg
        self.bases = {}

    def basis(self, independent):
        if independent not in self.bases:
            self.bases[independent] = independent_strokes(self.root[2], self.cfg) if independent else self.render(self.root, ())
        return self.bases[independent]

    def candidates(self, out, rows, problems):
        sites = [((v, 100) if k == 'notch' else v, p) for k, v, p in problems]
        locations = tuple(dict.fromkeys(loc for loc, _ in sites))
        for independent in (False, True):
            for parts, fitted, recs in local_sources(out, rows, self.basis(independent), sites):
                remaining, _ = self.judge.geometry(fitted, locations)
                label = f'round source stroke {parts}' if independent else f'retain source stroke {parts}'
                yield label, fitted, recs
                if all(k == 'sharp' for k, _, _ in remaining):
                    clipped, updated = clip_exposed(fitted, recs)
                    if clipped is not fitted:
                        yield label + ' and smooth exposed join', clipped, updated


def supported_candidates(judge, strokes, problems, *, stroke_only=False, basis=None):
    out, rows = basis if basis is not None else (judge.base_out, judge.base_records)
    joins = RoundedJoins(judge)
    _, depth = judge.geometry(out, SEAM_LOCATIONS)
    for _ in range(max(3, min(7, len(problems)))):
        best_rank = len(problems), round(depth, 1)
        choice = None
        def candidates():
            if not stroke_only:
                yield from strokes.candidates(out, rows, problems)
            for fitted in joins.candidates(out, problems, stroke_only=stroke_only):
                yield "round local joint", fitted, rows

        active = tuple(dict.fromkeys((w, 100) if k == "notch" else w for k, w, _ in problems
                                     if k in ("notch", "mid notch")))

        def improvement(fitted):
            local, depth_here = judge.geometry(fitted, active)
            if (len(local), round(depth_here, 1)) >= best_rank:
                return None
            remaining, next_depth = judge.geometry(fitted, SEAM_LOCATIONS)
            rank = len(remaining), round(next_depth, 1)
            if rank < best_rank and all(k != "sharp" for k, _, _ in remaining):
                return rank, remaining, next_depth
            return None

        for label, fitted, recs in candidates():
            result = improvement(fitted)
            if not result or judge.right_problems(fitted) or judge.full(fitted, recs, "overlap"):
                continue
            if label == "round local joint" and not joins.attached(fitted, len(out[400, 0])):
                continue
            rank, remaining, next_depth = result
            if not remaining:
                yield label, fitted, recs
                continue
            best_rank = rank
            choice = fitted, recs, remaining, next_depth
            if stroke_only and len(remaining) < len(problems) and all(p in problems for p in remaining):
                break
        if not choice:
            return
        out, rows, problems, depth = choice
