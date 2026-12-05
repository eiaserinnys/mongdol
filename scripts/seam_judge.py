from common import WEIGHTS
from outline_checks import outline_failures
from seam_ends import actual_end_records, covered_cap_vertices, rounded_ends, shape_metrics
from seam_model import MASTERS, measure_at, right_angles, weight_support


class Judge:
    def __init__(self, source, base_out, base_records, upem, sharp_matches, strict, seams, base_stage):
        self.source = source
        self.base_stage = base_stage
        self.base_out = base_out
        self.base_records = base_records
        self.upem = upem
        self.sharp_matches = sharp_matches
        self.fill = strict
        self.fill_cache = {}
        self.rounded_components = {}
        self.seams = seams
        self.base_sharp = {w: set(measure_at(seams, base_out, (w, 100))[1]) for w in WEIGHTS}
        self.base_right = {w: len(points) for w, points in right_angles(base_out).items()}
        self.covered_caps = covered_cap_vertices(source, base_records, seams)
        actual = actual_end_records(base_records, self.covered_caps)
        self.base_metrics = shape_metrics(actual)
        self.base_ends = rounded_ends(actual)

    def geometry(self, out, locations):
        problems, depth = [], 0.0
        for w, r in locations:
            notches, sharp = measure_at(self.seams, out, (w, r))
            for value, point in notches:
                problems.append(("notch", w, point) if (w, r) in MASTERS else ("mid notch", (w, r), point))
                depth += value
            if (w, r) in MASTERS:
                problems.extend(("sharp", w, p) for p in sorted(set(sharp) - self.base_sharp[w]))
        return problems, depth

    def fill_at(self, weight, contours):
        key = weight, contours
        if key not in self.fill_cache:
            if len(self.fill_cache) == 512:
                self.fill_cache.pop(next(iter(self.fill_cache)))
            hits = []
            self.fill[weight].deviation(contours, violations=hits)
            self.fill_cache[key] = hits
        return self.fill_cache[key]

    def fill_problems(self, out):
        problems, witnesses = [], []
        for w in WEIGHTS:
            for r in (100, 50):
                contours = tuple(tuple((round(x), round(y), on) for x, y, on in c) for c in out[w, r])
                hits = self.fill_at(w, contours)
                witnesses.extend(dict(hit, weight=w, roundness=r) for hit in hits)
                problems.extend(("fill", w, hit["point"]) for hit in hits)
        return problems, witnesses

    def right_problems(self, out):
        return [("right angle", master, point) for w, points in right_angles(out).items()
                if len(points) > self.base_right[w] for master in weight_support(w) for point in points]

    def full(self, out, records, kind):
        witnesses = []
        return outline_failures(self.source, out, records, self.upem, False, self.sharp_matches,
                                kind != "merged", self.fill, witnesses)
