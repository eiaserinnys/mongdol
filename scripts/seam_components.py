from pathops import PathOpsError

from common import WEIGHTS
from merge_fn import merge_glyph
from outline_checks import outline_glyph
from seam_model import source_at
from seam_notch import as_polygon, simplified


def contact_groups(source, weights=(45, 200, 400, 650, 930)):
    groups = [{i} for i in range(len(source[400]))]
    for w in weights:
        pieces = [as_polygon(simplified([c])) for c in source_at(source, w)]
        for i, piece in enumerate(pieces):
            for j, other in enumerate(pieces[:i]):
                if piece.distance(other) <= 1:
                    a = next(group for group in groups if i in group)
                    b = next(group for group in groups if j in group)
                    if a is not b:
                        a.update(b)
                        groups.remove(b)
        if len(groups) < 2:
            break
    return groups


def contours_from_glyph(glyph):
    ends = [-1, *glyph.endPtsOfContours]
    return [[[*glyph.coordinates[i], glyph.flags[i] & 1] for i in range(start + 1, end + 1)]
            for start, end in zip(ends, ends[1:])]


def assemble_components(source, cfg, judge, groups=None):
    from round_safety import round_with_safety

    if groups is None:
        groups = contact_groups(source)
    if len(groups) < 2:
        return None
    def round_component(group):
        part = {w: [c for i, c in enumerate(cs) if i in group] for w, cs in source.items()}
        other = {w: [c for i, c in enumerate(cs) if i not in group] for w, cs in source.items()}

        def check(masters):
            return judge.sharp_matches({w: outline_glyph(contours_from_glyph(masters[w]) + other[w], True)
                                        for w in WEIGHTS})

        outlines, rows, stage, _, _ = round_with_safety(
            part, lambda: merge_glyph(None, None, part), cfg, judge.upem, False, check, split=False)
        return (outlines, rows) if stage in ("merged", "overlap") else None

    joined, records = {}, []
    for group in groups:
        key = frozenset(group)
        if key not in judge.rounded_components:
            judge.rounded_components[key] = round_component(group)
        component = judge.rounded_components[key]
        if component is None:
            return None
        outlines, rows = component
        offset = len(joined.get((400, 100), []))
        for loc, contours in outlines.items():
            joined.setdefault(loc, []).extend(contours)
        records.extend(dict(row, ci=row["ci"] + offset) for row in rows)
    return joined, records


def alternate_groups(judge, variants, problems):
    from shapely.geometry import Point
    from seam_model import SEAM_LOCATIONS

    groups = contact_groups(judge.source)
    if len(groups) < 2:
        return
    regions = {}
    def regions_at(w):
        if w not in regions:
            raw = source_at(judge.source, w)
            regions[w] = [as_polygon(simplified([raw[i] for i in sorted(group)])) for group in groups]
        return regions[w]

    def channels(out):
        shapes = regions_at(400)
        return [min(range(len(groups)), key=lambda g: sum(shapes[g].distance(Point(p[:2]))
                    for p in contour[::max(1, len(contour) // 4)])) for contour in out[400, 0]]

    def combine(base, rows, indices, alt, recs, other, target):
        outlines = {loc: [] for loc in base}
        updated = []
        for source, records, owners, select in ((base, rows, indices, False), (alt, recs, other, True)):
            chosen = [i for i, group in enumerate(owners) if (group == target) == select]
            offset = len(outlines[400, 0])
            remap = {i: offset + k for k, i in enumerate(chosen)}
            for loc, parts in outlines.items():
                parts.extend(source[loc][i] for i in chosen)
            updated.extend(dict(r, ci=remap[r["ci"]]) for r in records if r["ci"] in remap)
        return outlines, updated

    base, rows = judge.base_out, judge.base_records
    options = [(label, out, recs, channels(out)) for label, out, recs in variants]
    for _ in range(len(groups)):
        indices = channels(base)
        targets = set()
        for kind, loc, p in problems:
            shapes = regions_at(loc if kind == "notch" else loc[0])
            targets.add(min(range(len(groups)), key=lambda g: shapes[g].distance(Point(p))))
        rank = len(problems), round(judge.geometry(base, SEAM_LOCATIONS)[1], 1)
        choice = None
        for label, alt, recs, other in options:
            for target in sorted(targets):
                fitted, updated = combine(base, rows, indices, alt, recs, other, target)
                remaining, depth = judge.geometry(fitted, SEAM_LOCATIONS)
                score = len(remaining), round(depth, 1)
                if score >= rank or any(k == "sharp" for k, _, _ in remaining):
                    continue
                if judge.right_problems(fitted) or judge.full(fitted, updated, "overlap"):
                    continue
                yield label, fitted, updated, remaining
                if remaining:
                    choice = fitted, updated, remaining
                    rank = score
        if not choice:
            return
        base, rows, problems = choice


def supported_groups(judge, cfg, merge, search, errors):
    from functools import cache

    from seam_contacts import follows_source
    from seam_join import ink
    from seam_judge import Judge
    from seam_model import SEAM_LOCATIONS, instance
    from seam_support import local_sources

    source = judge.source
    base = judge.base_out
    original, _ = judge.geometry(base, SEAM_LOCATIONS)
    if not original or any(k not in ("notch", "mid notch") for k, _, _ in original):
        return
    groups = contact_groups(source, (45,))
    if len(groups) < 2 or groups == contact_groups(source):
        return
    donor = assemble_components(source, cfg, judge, groups)
    if not donor:
        return

    @cache
    def sharp(weight):
        return ink(instance(base, weight, 0)).buffer(1)

    candidate, rows = base, judge.base_records
    for _ in range(len(original)):
        problems, depth = judge.geometry(candidate, SEAM_LOCATIONS)
        if not problems:
            yield candidate, rows
            return
        rank = len(problems), depth
        sites = [((location, 100) if kind == "notch" else location, point)
                 for kind, location, point in problems]
        choice = None
        for _, fitted, records in local_sources(candidate, rows, donor, sites):
            try:
                remaining, distance = judge.geometry(fitted, SEAM_LOCATIONS)
                if (len(remaining), distance) >= rank or any(k == "sharp" for k, _, _ in remaining):
                    continue
                if judge.full(fitted, records, "overlap") or judge.right_problems(fitted):
                    continue
                if not follows_source(judge, base, fitted):
                    continue
                if any(not sharp(w).covers(ink(instance(fitted, w, 0)))
                       for w in (45, 125, 200, 300, 400, 520, 650, 790, 930)):
                    continue
            except PathOpsError as error:
                if len(errors) < 8:
                    errors.append(("supported group", str(error)))
                continue
            rank, choice = (len(remaining), distance), (fitted, records)
            if not remaining:
                yield choice
                return
        if not choice:
            break
        candidate, rows = choice
    if candidate is base:
        return
    trial = Judge(source, candidate, rows, judge.upem, judge.sharp_matches, judge.fill, judge.seams, "overlap")
    for mode in ({"assembled": (candidate, rows)}, {"rescue": True}):
        best, _ = search(source, merge, cfg, trial, **mode)
        if best and follows_source(judge, base, best[2]):
            yield best[2], best[3]


def finish_groups(judge, cfg, merge, search, best, stats):
    for fitted in supported_groups(judge, cfg, merge, search, stats["errors"]):
        grouped, stats["supported groups"] = search(judge.source, merge, cfg, judge, assembled=fitted)
        if grouped and (best is None or grouped[0] < best[0]):
            best = grouped
        if best and not best[0][0]:
            return best
    return best
