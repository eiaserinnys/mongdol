from itertools import permutations

from pathops import PathOpsError

from common import RONDS, WEIGHTS
from round_geometry import prepare_rounding
from rounding import round_glyph
from round_safety import overlap_masters
from seam_arcs import shrink_slots
from seam_model import OPEN, notch_guides, weight_support


class RootRenderer:
    def __init__(self):
        self.prepared = {}
        self.weight_outputs = {}

    def render(self, root, edits):
        name, _, masters, options = root
        if name not in self.prepared:
            self.prepared[name] = prepare_rounding(masters, options)
        out, records = {}, []
        for w in WEIGHTS:
            local = tuple((key, value) for key, value in edits if key[0] == w)
            key_at_weight = name, w, local
            if key_at_weight not in self.weight_outputs:
                factors = {key: value for key, value in local if isinstance(value, (int, float))}
                opened = {key for key, value in local if value == OPEN}
                bias = {key: value for key, value in local if isinstance(value, tuple)}
                basis = dict(options, corner_factors=factors, open_ends=opened, extent_bias=bias, ronds=RONDS)
                outlines, rows, _ = round_glyph(masters, basis, prepared=self.prepared[name], round_weights=(w,))
                self.weight_outputs[key_at_weight] = outlines, rows
            outlines, rows = self.weight_outputs[key_at_weight]
            out.update(outlines)
            records.extend(rows)
        return out, records


def align_duplicate_corners(out, records, problems):
    rows = {(r["w"], r["ci"], tuple(r["slot"])): r for r in records}
    for kind, location, _ in problems:
        if kind != "mid notch" or location[0] in WEIGHTS:
            continue
        left, right = weight_support(location[0])
        for w, other in ((left, right), (right, left)):
            for record in records:
                ci, (start, stop) = record["ci"], record["slot"]
                if record["w"] != w or stop - start != 4 or (other, ci, (start, stop)) in rows:
                    continue
                contour = out[w, 0][ci]
                for shift in (-4, 4):
                    target = start + shift
                    slot = target, target + 4
                    if (other, ci, slot) not in rows or (w, ci, slot) in rows:
                        continue
                    if contour[target:target + 4] != contour[start:stop]:
                        continue
                    adjusted = dict(out)
                    for r in (50, 100):
                        contours = list(out[w, r])
                        curve = list(contours[ci])
                        arc = curve[start:stop]
                        end = arc[-1 if shift < 0 else 0]
                        if any(p[:2] != end[:2] for p in curve[target:target + 4]):
                            boundary = arc[0 if shift < 0 else -1]
                            if any(p[:2] != boundary[:2] for p in curve[target:target + 4]):
                                break
                        curve[target:target + 4] = arc
                        curve[start:stop] = [[*end[:2], p[2]] for p in arc]
                        contours[ci] = curve
                        adjusted[w, r] = contours
                    else:
                        yield adjusted, [dict(row, slot=slot) if row is record else row for row in records]


def cuts(contours):
    for axis in (1, 0):
        bounds = sorted((min(p[axis] for p in c), max(p[axis] for p in c)) for c in contours)
        edge = bounds[0][1]
        for low, high in bounds[1:]:
            if edge < low:
                yield axis, (edge + low) / 2
            edge = max(edge, high)


def section_candidates(source, roots, render):
    divisions = list(cuts(source[400]))
    if not divisions:
        return
    sections = []
    for root in roots:
        out, records = render(root, ())
        sections.append((root[0], out, records))
        for axis, cut in divisions:
            for upper, lower in permutations(sections, 2):
                if root[0] not in (upper[0], lower[0]):
                    continue
                chosen = []
                rows = []
                offset = 0
                for (_, outlines, original), sign in ((upper, 1), (lower, -1)):
                    indices = [i for i, c in enumerate(outlines[400, 0])
                               if all(sign * (p[axis] - cut) > 0 for p in c)]
                    remap = {i: offset + j for j, i in enumerate(indices)}
                    rows.extend(dict(r, ci=remap[r["ci"]]) for r in original if r["ci"] in remap)
                    chosen.append((outlines, indices))
                    offset += len(indices)
                if all(indices for _, indices in chosen):
                    combined = {loc: [outlines[loc][i] for outlines, indices in chosen for i in indices]
                                for loc in out}
                    yield f"{upper[0]} and {lower[0]} across axis {axis} at {cut}", combined, rows



def section_ends(source, judge, stroke, render):
    from seam_tangents import facing_end_candidates
    from seam_model import SEAM_LOCATIONS

    base_root = ("first pass", judge.base_stage, None, {})
    def outline(root, edits):
        return (judge.base_out, judge.base_records) if root is base_root else render(root, edits)

    for label, out, rows in section_candidates(source, (base_root, stroke), outline):
        remaining, _ = judge.geometry(out, SEAM_LOCATIONS)
        if not remaining:
            yield label, out, rows
        elif len(remaining) <= 6 and all(k in ("mid notch", "notch") for k, _, _ in remaining):
            guides = [("mid notch", (w, 100), p) if k == "notch" else (k, w, p) for k, w, p in remaining]
            for fitted, updated in facing_end_candidates(out, rows, guides, preserve_radius=True):
                if not judge.geometry(fitted, SEAM_LOCATIONS)[0]:
                    yield label + ", retain facing ends", fitted, updated

def roots(source, merge, cfg, judge):
    try:
        masters, _ = merge()
    except (PathOpsError, ValueError):
        pass
    else:
        yield ("merged", "merged", masters["contours"], dict(cfg, visible_corners={}, shallow_caps=False, union_corners={}))
    owners = {w: judge.fill[w].visible_corner for w in WEIGHTS}
    trimmed = overlap_masters(source)
    raw = overlap_masters(source, preserve_arcs=range(len(source[400])))
    for label, masters in (("overlap", trimmed), ("overlap with original arcs", raw)):
        if label != "overlap" and raw == trimmed:
            continue
        options = dict(cfg, keep_overlaps=True, shallow_caps=False, union_corners=owners)
        yield label, "overlap", masters, options
        if len(masters[400]) > 1:
            yield label + " visible", "overlap", masters, dict(options, visible_corners=owners)


def half_round_candidates(out, records, problems):
    if any(kind != "mid notch" or location[1] != 50 for kind, location, _ in problems):
        return
    guides = list(notch_guides(out, records, problems))
    for count in (1, 2):
        slots = {key for _, by_weight in guides for near in by_weight.values() for key in near[:count]}
        for factor in (.85, .55, 0):
            adjusted, _ = shrink_slots(out, records, slots, {w: factor for w, _, _ in slots})
            yield {loc: contours if loc[1] == 50 else out[loc] for loc, contours in adjusted.items()}
