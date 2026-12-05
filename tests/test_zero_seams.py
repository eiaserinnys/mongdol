import hashlib
import json
import sys
from multiprocessing import Pool
from pathlib import Path

import numpy as np
import pytest
from fontTools.misc.fixedTools import floatToFixedToFloat
from fontTools.ttLib import TTFont

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import pipe
from common import PRET_VF, WEIGHTS, worker_count
from fill_shape import FillComparison
from outline_checks import MASTER_LOCATIONS, MODEL, SHARP_WEIGHTS, normalized, outline_failures, outline_glyph
from seam_notch import NOTCH_DEPTH

CHARS = "꾸꾼뙸싊쫆쫈똁편뜂쭰쮨쩵쪭곬뷄돐췘쎏쓴셸턴꽔혤곋됪깗넏귢꽩츐튒눦뤊풚휞쑐죡죤륐춝꽚뗺똖괈"
LOCATIONS = ((45, 100), (400, 100), (930, 100), (200, 100), (650, 100),
             (45, 50), (200, 50), (400, 50), (650, 50), (930, 50))


@pytest.fixture(scope="module")
def results(request):
    assert Path(PRET_VF).is_file()
    run = "test-zero-seams"
    directory = Path(pipe.rdir(run))
    with TTFont(PRET_VF) as font:
        cmap = font.getBestCmap()
    items = [(ch, cmap[ord(ch)], "hangul") for ch in CHARS]
    (directory / "sel.json").write_text(json.dumps({"items": items, "skipped": []}, ensure_ascii=False))
    pipe.cmd_prep(run)
    pipe._init(run)

    def with_source(record):
        source = {w: pipe.glyph_points(font, record["gn"]) for w, font in pipe._FONTS.items()}
        return record, source

    class Glyphs(dict):
        def __missing__(self, ch):
            name = cmap[ord(ch)]
            value = with_source(pipe._one((ch, name, "hangul")))
            self[ch] = value
            return value

    glyphs = Glyphs()
    selected = {case.callspec.params["ch"] for case in request.session.items
                if case.module is request.module and hasattr(case, "callspec") and "ch" in case.callspec.params}
    batch = [item for item in reversed(items) if item[0] in selected]
    if len(batch) > 1:
        with Pool(min(len(batch), worker_count()), initializer=pipe._init, initargs=(run,)) as pool:
            for record in pool.imap_unordered(pipe._one, batch):
                glyphs[record["ch"]] = with_source(record)
    return glyphs


def instance(out, weight, rond):
    glyphs = [outline_glyph(out[loc]) for loc in MASTER_LOCATIONS]
    arrays = [np.asarray(g.coordinates) for g in glyphs]
    location = {k: floatToFixedToFloat(v, 14) for k, v in normalized(weight, rond).items()}
    coords = sum(s * p for s, p in zip(MODEL.getMasterScalars(location), arrays) if s)
    if hasattr(out, "variations"):
        from fontTools.varLib.models import supportScalar

        for variation in out.variations(0):
            coords = coords + supportScalar(location, variation.axes) * np.asarray(variation.coordinates[:-4])
    flags = [flag & 1 for flag in glyphs[0].flags]
    result, start = [], 0
    for end in glyphs[0].endPtsOfContours:
        result.append([[float(x), float(y), int(on)]
                       for (x, y), on in zip(coords[start:end + 1], flags[start:end + 1])])
        start = end + 1
    return result


def source_at(source, weight):
    if weight in source:
        return source[weight]
    low, high = (45, 400) if weight < 400 else (400, 930)
    t = floatToFixedToFloat((weight - low) / (high - low), 14)
    return [[[x + (u - x) * t, y + (v - y) * t, on] for (x, y, on), (u, v, _) in zip(a, b)]
            for a, b in zip(source[low], source[high])]


def baseline(result, source):
    from merge_fn import merge_glyph
    from round_safety import first_pass

    name = result["gn"]
    advances = {w: font["hmtx"][name][0] for w, font in pipe._FONTS.items()}
    upem = pipe._FONTS[400]["head"].unitsPerEm
    matches = pipe._SHARP_RASTER.glyph_check(name, advances, upem, SHARP_WEIGHTS)
    return first_pass(source, lambda: merge_glyph(result["ch"], name, source, preserve_turns=False),
                      pipe.CFG, upem, False, matches)


def check_output(result, source):
    name = result["gn"]
    advances = {w: font["hmtx"][name][0] for w, font in pipe._FONTS.items()}
    upem = pipe._FONTS[400]["head"].unitsPerEm
    sharp_matches = pipe._SHARP_RASTER.glyph_check(name, advances, upem, SHARP_WEIGHTS)
    comparisons = {w: FillComparison(source[w], w) for w in WEIGHTS}
    failures = outline_failures(source, result["out"], result["records"], upem, False, sharp_matches,
                                result["stage"] != "merged", comparisons, [])
    assert not failures, (result["ch"], failures)
    assert result["stage"] in ("merged", "overlap"), (result["ch"], result["stage"])
    from seam_notch import SeamComparison

    for weight, rond in LOCATIONS:
        measured = SeamComparison(source_at(source, weight)).measure(instance(result["out"], weight, rond),
                                                                      quantize=weight in WEIGHTS)
        assert not measured[0], (result["ch"], weight, rond, measured[0])


@pytest.mark.parametrize("ch", list("꾸꾼뙸싊쫆쫈똁편뜂쭰쮨쩵쪭"))
def test_strict_local_restoration(results, ch):
    check_output(*results[ch])


@pytest.mark.parametrize("ch", list("튒눦뤊풚휞쑐죡죤륐춝꽚뗺똖괈"))
def test_interpolated_joint(results, ch):
    from fontTools.varLib import interpolatable
    from outline_checks import CHECK_LOCATIONS, MasterOutline
    from seam_gvar import IntermediateOutlines

    result, source = results[ch]
    check_output(result, source)
    if ch in "튒쑐죡죤똖꽚춝":
        assert not isinstance(result["out"], IntermediateOutlines), ch
    masters = [{ch: MasterOutline(outline_glyph(result["out"][loc], result["stage"] == "overlap"))}
               for loc in MASTER_LOCATIONS]
    assert not list(interpolatable.test_gen(masters, locations=CHECK_LOCATIONS,
                                            upem=pipe._FONTS[400]["head"].unitsPerEm))


@pytest.mark.parametrize("ch", list("곬뷄돐췘쎏쓴셸턴꽔혤"))
def test_combined_seams_and_intermediate_weights(results, ch):
    check_output(*results[ch])


@pytest.mark.parametrize("ch", list("곋됪깗넏"))
def test_prior_regressions_stay_safe(results, ch):
    check_output(*results[ch])


def test_deterministic_output(results):
    first, _ = results["꾸"]
    second = pipe._one((first["ch"], first["gn"], first["kind"]))
    def digest(result):
        points = [(loc, result["out"][loc]) for loc in MASTER_LOCATIONS]
        return hashlib.sha256(json.dumps(points, ensure_ascii=False).encode()).hexdigest()
    assert digest(first) == digest(second)


def test_metadata_version_1001():
    from full_metadata import name_variable
    from copy import deepcopy

    with TTFont(PRET_VF) as source:
        font = deepcopy(source)
        name_variable(font, source)
        assert font["name"].getDebugName(3).startswith("1.001;MGDL;")
        assert font["name"].getDebugName(5) == "Version 1.001"
        assert abs(font["head"].fontRevision - 1.001) <= 1e-4


def test_false_boolean_region_and_pinch(results):
    from seam_notch import SeamComparison

    for ch, weight, expected in (("귢", 930, False), ("꽩", 45, False)):
        result, source = results[ch]
        notches, _ = SeamComparison(source[weight]).measure(result["out"][weight, 100])
        assert bool(notches) == expected, (ch, notches)
    result, source = results["꽩"]
    base = baseline(result, source)
    notches, _ = SeamComparison(source[45]).measure(base[0][45, 100])
    assert notches and max(depth for depth, _ in notches) > NOTCH_DEPTH


def test_natural_point_separation_is_reported(results):
    from seam_notch import SeamComparison

    result, source = results["츐"]
    base = baseline(result, source)
    comparison = SeamComparison(source[400])
    notches, _ = comparison.measure(base[0][400, 100])
    assert not notches
    assert comparison.natural_separations(base[0][400, 100])


def test_positive_width_neck_is_not_a_natural_separation():
    from seam_notch import SeamComparison

    source = [[[0, 0, 1], [0, 40, 1], [40, 40, 1], [40, 30, 1], [60, 30, 1],
               [60, 40, 1], [100, 40, 1], [100, 0, 1], [60, 0, 1], [60, 10, 1],
               [40, 10, 1], [40, 0, 1]]]
    result = [[[0, 0, 1], [0, 40, 1], [40, 40, 1], [40, 0, 1]],
              [[60, 0, 1], [60, 40, 1], [100, 40, 1], [100, 0, 1]]]
    comparison = SeamComparison(source)
    notches, _ = comparison.measure(result, quantize=False)
    assert notches
    assert not comparison.natural_separations(result)


def test_straight_cut_ends_are_not_a_natural_separation():
    from seam_notch import SeamComparison

    def rectangle(x0, y0, x1, y1):
        return [[x0, y0, 1], [x0, y1, 1], [x1, y1, 1], [x1, y0, 1]]

    comparison = SeamComparison([rectangle(0, 0, 100, 20), rectangle(100, 20, 200, 40)])
    result = [rectangle(0, 0, 78, 20), rectangle(122, 20, 200, 40)]
    assert not comparison.natural_separations(result)


def test_heavy_corner_quality_does_not_regress(results):
    from sample_check import corner_metrics

    for ch in "혤셸꾸꾼뙸싊":
        result, source = results[ch]
        base = baseline(result, source)
        name = result["gn"]
        before = corner_metrics({name: {"records": base[1]}}, [name], 930)
        after = corner_metrics({name: result}, [name], 930)
        assert not (name in after[0] and name not in before[0]), (ch, before, after)
        assert after[2] >= before[2], (ch, before, after)


def test_unsafe_visible_recovery_remains_rejected(results):
    result, source = results["넏"]
    base = baseline(result, source)
    assert base[2] == "reduced"
    assert not base[4].get("visible_recovery")
    check_output(result, source)


@pytest.mark.parametrize("depth, expected", [(5.99, False), (6.0, False), (6.01, True), (7.0, True)])
def test_depth_threshold_before_display_rounding(depth, expected):
    from seam_notch import SeamComparison

    source = [[[0, 0, 1], [0, 200, 1], [200, 200, 1], [200, 0, 1]]]
    result = [[[0, 0, 1], [0, 200, 1], [80, 200, 1], [80, 200 - depth, 1],
               [120, 200 - depth, 1], [120, 200, 1], [200, 200, 1], [200, 0, 1]]]
    notches, _ = SeamComparison(source).measure(result, quantize=False)
    assert bool(notches) == expected, notches


@pytest.mark.parametrize("cut", [
    [(122, 40), (122, 27), (120, 27), (120, 39), (10, 39), (0, 29)],
    [(22, 40), (22, 27), (120, 27), (120, 25), (20, 25), (20, 39), (10, 39), (0, 29)],
])
def test_notch_connected_to_a_corner_cut_is_still_measured(cut):
    from seam_notch import SeamComparison

    source = [[[0, 0, 1], [1000, 0, 1], [1000, 40, 1], [0, 40, 1]]]
    result = [[[0, 0, 1], [1000, 0, 1], [1000, 40, 1], *[[x, y, 1] for x, y in cut]]]
    notches, _ = SeamComparison(source).measure(result)
    assert any(depth > 12 and point[0] >= 48 for depth, point in notches), notches


def test_serialized_intermediate_contacts_and_sharp_statics(results, tmp_path):
    from build_full import VARIABLE, interpolate_masters
    from full_masters import master_path, origin, set_outline
    from full_metadata import name_variable
    from full_overlaps import export_static
    from seam_gvar import IntermediateOutlines, install_variations
    from seam_verify import audit_intermediates, subset_font

    glyphs = {results[ch][0]["gn"]: results[ch][0] for ch in "눦륐"}
    corrected = {gn: record["out"] for gn, record in glyphs.items()}
    assert all(isinstance(out, IntermediateOutlines) for out in corrected.values())
    for loc in MASTER_LOCATIONS:
        font = pipe._FONTS[loc[0]]
        with subset_font(font.reader.file.name, glyphs) as master:
            for gn, record in glyphs.items():
                set_outline(master, gn, loc, record, origin(font, gn))
            master.save(master_path(tmp_path, *loc))
    with subset_font(PRET_VF, glyphs) as source, interpolate_masters(source, tmp_path) as font:
        name_variable(font, source)
        control = tmp_path / "nine-masters.ttf"
        font.save(control)
        assert install_variations(font, corrected.items()) == 2
        path = tmp_path / VARIABLE
        font.save(path)
    statics = []
    for weight in (45, 200, 400, 650, 930):
        style = str(weight)
        export_static(path, tmp_path, style, weight, 0)
        statics.append((style, weight, tmp_path / f"Mongdol-R0-{style}.ttf"))
    report = audit_intermediates(path, PRET_VF, corrected, statics, control)
    assert not report["errors"], report
    assert report["variable_sharp_max"] == report["static_sharp_max"] == 0
    assert len(report["ots"]) == 6 and set(report["ots"].values()) == {0}
