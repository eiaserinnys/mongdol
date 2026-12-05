import random
from collections import Counter
from contextlib import ExitStack
from multiprocessing import get_context

import pathops
from fontTools.ttLib import TTFont
from fontTools.varLib import interpolatable
from fontTools.varLib.instancer import OverlapMode, instantiateVariableFont

from apex import sharp_vertices
from build_full import VARIABLE
from common import worker_count, WEIGHTS
from fill_shape import FILL_TOLERANCE, FillComparison
from full_cache import glyph_categories
from full_masters import master_path, read_glyph
from measure_helpers import sarea, self_intersects
from outline_checks import CHECK_LOCATIONS, MASTER_LOCATIONS, MASTER_NAMES, MIDPOINTS, interpolation_key
from pipe import glyph_points
from sample_check import corner_metrics, stroke_metrics
from seam_notch import SeamComparison, Seams, new_or_deeper
from seam_model import MASTERS, MIDS, SEAM_LOCATIONS

GEOMETRY_LOCS = tuple(dict.fromkeys([*MASTER_LOCATIONS, *MIDPOINTS]))
STAGES = ("merged", "overlap", "reduced", "corners", "reduced corners", "original", "empty", "composite")



def ks_hangul():
    chars = [chr(cp) for cp in range(0xAC00, 0xD7A4) if len(chr(cp).encode("euc-kr")) == 2]
    assert len(chars) == 2350
    return chars

def cohorts(source):
    categories = glyph_categories(source)
    codepoints = source.getBestCmap()
    hangul = random.Random(2026).sample(range(0xAC00, 0xD7A4), 2000)
    latin = range(0x21, 0x7F)
    other = random.Random(2026).sample(sorted(categories["그 밖"]), 300)
    return {"한글": [codepoints[cp] for cp in hangul],
            "라틴 기본": [codepoints[cp] for cp in latin], "그 밖": other}


def stage_counts(source, glyphs):
    grouped = {}
    for kind, glyph_names in glyph_categories(source).items():
        rows = [glyphs[name] for name in glyph_names]
        stages = Counter(row["stage"] for row in rows)
        grouped[kind] = {stage: stages[stage] for stage in STAGES}
        grouped[kind]["부분 합치기"] = sum(row.get("partial", False) for row in rows if row["stage"] == "merged")
        grouped[kind]["측정 실패"] = sum(row.get("measurement_failed", False) for row in rows)
    return grouped


def static_instance(font, weight, roundness=None):
    location = {"wght": weight}
    if roundness is not None:
        location["ROND"] = roundness
    return instantiateVariableFont(font, location, overlap=OverlapMode.KEEP_AND_DONT_SET_FLAGS)


def outlines_for_weight(job):
    dist, directory, source_path, fallback, weight, ronds = job
    twists, excluded, flips, widths, errors = [], [], [], [], []
    with TTFont(dist / VARIABLE) as font, ExitStack() as stack:
        if weight in WEIGHTS:
            original = stack.enter_context(TTFont(directory / f"pret-{weight}.ttf"))
        else:
            with TTFont(source_path) as source:
                original = stack.enter_context(static_instance(source, weight))
        names = font.getGlyphOrder()
        with static_instance(font, weight, 0) as sharp:
            sharp_areas = {name: [sarea(c) for c in glyph_points(sharp, name)] for name in names}
        for rond in ronds:
            with static_instance(font, weight, rond) as instance:
                for name in names:
                    if (weight, rond) in MASTER_LOCATIONS and instance["hmtx"][name][0] != original["hmtx"][name][0]:
                        widths.append((name, weight, rond, original["hmtx"][name][0], instance["hmtx"][name][0]))
                    for i, contour in enumerate(glyph_points(instance, name)):
                        hit = (name, weight, rond, i)
                        try:
                            if self_intersects(contour):
                                old = glyph_points(original, name) if name in fallback else []
                                if i < len(old) and contour == old[i]:
                                    excluded.append(hit)
                                else:
                                    twists.append(hit)
                        except pathops.PathOpsError as error:
                            errors.append((*hit, str(error)))
                        areas = sharp_areas[name]
                        if i < len(areas) and abs(areas[i]) > 50 and areas[i] * sarea(contour) < 0:
                            flips.append(hit)
    return dict(twists=twists, excluded_twists=excluded, flips=flips, widths=widths, errors=errors)


def inspect_outlines(dist, directory, source_path, fallback):
    jobs = [(dist, directory, source_path, fallback, w, [r for weight, r in GEOMETRY_LOCS if weight == w])
            for w in sorted({weight for weight, _ in GEOMETRY_LOCS})]
    result = {key: [] for key in ("twists", "excluded_twists", "flips", "widths", "errors")}
    with get_context("spawn").Pool(worker_count()) as pool:
        for job, details in zip(jobs, pool.imap(outlines_for_weight, jobs)):
            for key, rows in details.items():
                result[key].extend(rows)
            print(f"윤곽 검사 wght {job[4]} ROND {job[5]}", flush=True)
    return result


def interpolation_reports(directory):
    with ExitStack() as stack:
        originals = {w: stack.enter_context(TTFont(directory / f"pret-{w}.ttf")) for w in WEIGHTS}
        masters = [stack.enter_context(TTFont(master_path(directory, w, r))) for w, r in MASTER_LOCATIONS]
        args = dict(names=MASTER_NAMES, locations=CHECK_LOCATIONS, upem=masters[0]["head"].unitsPerEm)
        reports = list(interpolatable.test_gen([f.getGlyphSet() for f in masters], **args))
        implicated = sorted({name for name, _ in reports})
        original_keys = {interpolation_key(name, problem) for name, problem in interpolatable.test_gen(
            [originals[w].getGlyphSet() for w, _ in MASTER_LOCATIONS], glyphs=implicated, **args)}
    excluded, outstanding = [], []
    for name, problem in reports:
        (excluded if interpolation_key(name, problem) in original_keys else outstanding).append((name, problem))
    return outstanding, excluded


def measure_fill_weight(job):
    dist, directory, weight, selected, ks_set, acceptance_names = job
    fill_violations = []
    max_deviation = ks_deviation = 0.0
    with TTFont(dist / VARIABLE) as variable, TTFont(directory / f"pret-{weight}.ttf") as source:
        comparisons = {name: FillComparison(glyph_points(source, name), weight) for name in selected}
        for rond in (50, 100):
            with static_instance(variable, weight, rond) as font:
                for name, comparison in comparisons.items():
                    try:
                        deviation = comparison.deviation(glyph_points(font, name))[1]
                    except (pathops.PathOpsError, ValueError) as error:
                        fill_violations.append((name, weight, rond, str(error)))
                        continue
                    if name in ks_set:
                        ks_deviation = max(ks_deviation, deviation)
                    if name in acceptance_names:
                        max_deviation = max(max_deviation, deviation)
                    if deviation > FILL_TOLERANCE:
                        fill_violations.append((name, weight, rond, deviation))
    return fill_violations, max_deviation, ks_deviation


def measure_shape(dist, directory, groups, glyphs):
    variable = TTFont(dist / VARIABLE)
    selected = set().union(*map(set, groups.values()))
    ks_names = groups["KS"]
    with static_instance(variable, 930, 100) as heavy:
        glyph_table = heavy["glyf"]

        def components(name):
            glyph = glyph_table[name]
            if glyph.isComposite():
                return set().union(*(components(part.glyphName) for part in glyph.components))
            return {name}

        parts = {name: components(name) for name in selected}
        results = {}
        for name in set().union(*parts.values()):
            path = glyphs[name].get("path")
            results[name] = read_glyph(directory / path) if path else {"records": []}
        strokes = set().union(*(parts[name] for name in groups["라틴 기본"] + groups["그 밖"]))
        angles, bad_angles, missing, reversals, unjoined = stroke_metrics(results, strokes, heavy)
    def hangul_metrics(hangul):
        short30, short80, ends, moved = corner_metrics(results, hangul, 930)
        _, thin, _, _ = corner_metrics(results, hangul, 45)
        _, regular, _, _ = corner_metrics(results, hangul, 400)
        return dict(short30=short30, short80=short80, thin=thin, regular=regular, ends=ends, moved=moved)

    hangul = hangul_metrics(groups["한글"])
    ks = hangul_metrics(ks_names)
    _, short_latin_parts, _, _ = corner_metrics(results, set().union(*(parts[name] for name in groups["라틴 기본"])), 930)
    short_latin = sorted(name for name in groups["라틴 기본"] if parts[name].intersection(short_latin_parts))

    fill_violations = []
    max_deviation = ks_deviation = 0.0
    ks_set = set(ks_names)
    acceptance_names = set().union(*(groups[key] for key in ("한글", "라틴 기본", "그 밖")))
    jobs = [(dist, directory, w, sorted(selected), ks_set, acceptance_names) for w in WEIGHTS]
    with get_context("spawn").Pool(min(worker_count(), len(jobs))) as pool:
        for violations, deviation, ks_max in pool.imap(measure_fill_weight, jobs):
            fill_violations.extend(violations)
            max_deviation = max(max_deviation, deviation)
            ks_deviation = max(ks_deviation, ks_max)
    variable.close()
    ks.update(max_deviation=ks_deviation, fill=[hit for hit in fill_violations if hit[0] in ks_set])
    return dict(**hangul, ks=ks,
                short_latin=short_latin, angles=angles, bad_angles=bad_angles, missing_angles=missing,
                reversals=reversals, unjoined=unjoined, fill=[hit for hit in fill_violations if hit[0] in acceptance_names], max_deviation=max_deviation)


def apex_for_weight(job):
    dist, weight, hangul = job
    with TTFont(dist / VARIABLE) as variable, static_instance(variable, weight, 100) as font:
        findings = {ch: hits for ch, name in hangul.items() if (hits := sharp_vertices(glyph_points(font, name)))}
    return weight, findings


def hangul_apex_reports(dist, source):
    cmap = source.getBestCmap()
    hangul = {chr(cp): cmap[cp] for cp in range(0xAC00, 0xD7A4)}
    reports = {}
    jobs = [(dist, weight, hangul) for weight in (930, 700, 400)]
    with get_context("spawn").Pool(min(worker_count(), len(jobs))) as pool:
        for weight, findings in pool.imap(apex_for_weight, jobs):
            for ch, hits in findings.items():
                reports.setdefault(ch, {})[weight] = hits
            print(f"합친 한글 윤곽 검사 wght {weight}", flush=True)
    return reports


def seam_instances(path, stack, locations):
    with TTFont(path) as variable:
        return ({loc: stack.enter_context(static_instance(variable, *loc)) for loc in locations},
                variable.getBestCmap())


def seam_job(job):
    ch, sources, results = job
    comparisons = {w: SeamComparison(contours, w) for w, contours in sources.items()}
    findings, separations = {}, {}
    sharp_count = 0
    for (w, r), outline in results.items():
        notches, sharp, natural = comparisons[w].findings(outline, quantize=w in WEIGHTS)
        findings[w, r] = notches
        if natural:
            separations[f"{w}/{r}"] = natural
        if (w, r) in MASTERS:
            sharp_count += len(sharp)
    return ch, (Seams({w: findings[w, 100] for w in WEIGHTS}, sharp_count), findings, separations)


def measure_seams(pool, originals, source_cmap, fonts, cmap, chars):
    jobs = ((ch, {w: glyph_points(font, source_cmap[ord(ch)]) for w, font in originals.items()},
             {loc: glyph_points(font, cmap[ord(ch)]) for loc, font in fonts.items()}) for ch in chars)
    seams = {}
    for i, (ch, found) in enumerate(pool.imap(seam_job, jobs, chunksize=16), 1):
        seams[ch] = found
        if i % 2000 == 0 or i == len(chars):
            print(f"이음매 홈 검사 {i}/{len(chars)}", flush=True)
    return seams


def hangul_seam_reports(dist, directory, source_path, reference):
    hangul = [chr(cp) for cp in range(0xAC00, 0xD7A4)]
    with ExitStack() as stack, get_context("spawn").Pool(worker_count()) as pool:
        source = stack.enter_context(TTFont(source_path))
        originals = {w: stack.enter_context(TTFont(directory / f"pret-{w}.ttf")) for w in WEIGHTS}
        originals.update({w: stack.enter_context(static_instance(source, w)) for w in (200, 650)})
        source_cmap = source.getBestCmap()
        built, cmap = seam_instances(dist / VARIABLE, stack, SEAM_LOCATIONS)
        measured = measure_seams(pool, originals, source_cmap, built, cmap, hangul)
        seams = {ch: m[0] for ch, m in measured.items()}
        natural = {ch: m[2] for ch, m in measured.items() if m[2]}
        notches = {ch: {f"{w}/{r}": hits for (w, r), hits in m[1].items() if hits}
                   for ch, m in measured.items() if any(m[1].values())}
        report = dict(count=sum(bool(found.depth) for found in seams.values()),
                      intermediate_count=sum(any(m[1][loc] for loc in MIDS) for m in measured.values()),
                      notches=notches, natural_separations=natural)
        if reference is None:
            return report, None, seams
        previous, previous_cmap = seam_instances(reference, stack, SEAM_LOCATIONS)
        changed = [ch for ch in hangul if any(
            glyph_points(built[loc], cmap[ord(ch)]) != glyph_points(previous[loc], previous_cmap[ord(ch)])
            for loc in SEAM_LOCATIONS)]
        previous_measurements = measure_seams(pool, originals, source_cmap, previous, previous_cmap, changed)
    before = dict(seams, **{ch: m[0] for ch, m in previous_measurements.items()})
    worse = {}
    for ch in changed:
        changes = {loc: new_or_deeper(previous_measurements[ch][1][loc], measured[ch][1][loc])
                   for loc in SEAM_LOCATIONS}
        changes = {loc: hits for loc, hits in changes.items() if hits}
        if changes:
            worse[ch] = dict(before=round(before[ch].depth, 1),
                             after=round(max(depth for hits in changes.values() for depth, _ in hits), 1),
                             notches={w: changes[w, 100] for w in WEIGHTS if (w, 100) in changes},
                             locations={f"{w}/{r}": hits for (w, r), hits in changes.items()})
    report.update(changed=len(changed), reference_count=sum(bool(found.depth) for found in before.values()),
                  worse=worse)
    return report, before, seams
