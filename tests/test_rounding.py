import json
import pickle
import subprocess
import sys
from pathlib import Path

import pytest
from fontTools.ttLib import TTFont
from fontTools.varLib.instancer import instantiateVariableFont

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import pipe
from common import PRET_VF, WEIGHTS
from measure_helpers import curvature_changes, end_angle, outside_distance, self_intersects
from merge_fn import xor_rel
from stroke_ends import is_stroke_end

CHARS = 'se&Paeæg깃놋롰가A⅏プ깩x7췀췊な'


@pytest.fixture(scope='session')
def sample():
    assert Path(PRET_VF).is_file(), 'Pretendard source is required; run scripts/fetch_source.py'
    run = 'test-rounding'
    d = Path(pipe.rdir(run))
    source = TTFont(PRET_VF)
    cmap = source.getBestCmap()
    items = [(ch, cmap[ord(ch)], 'hangul' if '가' <= ch <= '힣' else 'latin') for ch in dict.fromkeys(CHARS)]
    (d / 'sel.json').write_text(json.dumps({'items': items, 'skipped': []}, ensure_ascii=False))
    pipe.cmd_prep(run)
    pipe._init(run)
    results = {ch: pipe._one((ch, gn, kind)) for ch, gn, kind in items}
    return d, items, results


def test_latin_stroke_ends(sample):
    _, items, results = sample
    failures = []
    for ch, gn, _ in items:
        if ch not in 'sea':
            continue
        result = results[ch]
        rows = {(r['ci'], r['k']): r for r in result['records'] if r['w'] == 930}
        angles = []
        for key, first in rows.items():
            second = rows.get((key[0], first['next_k']))
            if not second or not is_stroke_end(first, second):
                continue
            if first["skewed"] and not first["capped"]:
                failures.append((ch, "unjoined end", first["v"]))
            angle = end_angle(first['enter'], second['exit'])
            angles.append(angle)
            if not 75 <= angle <= 105:
                failures.append((ch, 'angle', round(angle, 2)))
        assert angles, f'{ch}: no stroke ends measured'
        source930 = pipe.glyph_points(pipe._FONTS[930], gn)
        original_changes = curvature_changes(source930)
        rounded_changes = curvature_changes(result['out'][(930, 100)])
        if rounded_changes > original_changes:
            failures.append((ch, 'curvature changes', original_changes, rounded_changes))
        for w in WEIGHTS:
            original = pipe.glyph_points(pipe._FONTS[w], gn)
            for rond in (0, 50, 100):
                d = outside_distance(original, results[ch]['out'][(w, rond)])
                if d > 3:
                    failures.append((ch,w,rond,round(d,2)))
    assert not failures, failures


def test_self_intersections(sample):
    failures = []
    for ch in '&Pae':
        for loc, contours in sample[2][ch]['out'].items():
            for i, c in enumerate(contours):
                if self_intersects(c):
                    failures.append((ch,loc,i))
    assert not failures, failures


def test_short_shared_end_corners(sample):
    failures = [(ch, r['v'], r['r']/r['rt']) for ch in '깃놋' for r in sample[2][ch]['records'] if r['w'] == 930 and r['convex'] and r['note'] != 'hidden' and r['rt'] > 0 and r['r'] < .3*r['rt']]
    assert not failures, failures


def test_acute_corner(sample):
    failures = [(r['v'], r['r']/r['rt']) for r in sample[2]['롰']['records'] if r['w'] == 930 and r['convex'] and r['note'] != 'hidden' and r['rt'] > 0 and r['r'] < .3*r['rt']]
    assert not failures, failures


@pytest.fixture(scope='session')
def built_sample(sample):
    d, items, results = sample
    with (d / 'work.pkl').open('wb') as f:
        pickle.dump({gn: results[ch] for ch, gn, _ in items}, f)
    pipe.cmd_build('test-rounding')
    return d


def test_ae_interpolatable(built_sample):
    d = built_sample
    command = [sys.executable, '-m', 'fontTools.varLib.interpolatable', '--glyphs', 'ae'] + [str(d/f'master-{w}-{r}.ttf') for w in WEIGHTS for r in (0,50,100)]
    p = subprocess.run(command, capture_output=True, text=True, timeout=60)
    assert p.returncode == 0 and not (p.stdout+p.stderr).strip(), p.stdout+p.stderr


def test_zero_matches_source(sample):
    for ch, gn, _ in sample[1]:
        if ch not in '가A':
            continue
        for w in WEIGHTS:
            original = pipe.glyph_points(pipe._FONTS[w], gn)
            assert xor_rel(original, sample[2][ch]['out'][(w,0)]) < 0.0005


def test_overlap_interpolation(sample, built_sample):
    _, items, _ = sample
    d = built_sample
    names = [gn for ch, gn, _ in items if ch in '⅏プ']
    failures = []
    for rond in (0, 50, 100):
        with instantiateVariableFont(TTFont(d / 'Test-VF.ttf'), {'wght': 650, 'ROND': rond}) as font:
            failures.extend((gn, rond) for gn in names
                            if any(self_intersects(c) for c in pipe.glyph_points(font, gn)))
    command = [sys.executable, '-m', 'fontTools.varLib.interpolatable', '--glyphs', ' '.join(names)]
    command += [str(d / f'master-{w}-{r}.ttf') for w in WEIGHTS for r in (0, 50, 100)]
    result = subprocess.run(command, capture_output=True, text=True, timeout=60)
    assert not failures and result.returncode == 0 and not (result.stdout + result.stderr).strip(), (
        failures, result.stdout, result.stderr
    )


def test_heavy_corner_radius(sample):
    failures = []
    for ch in '깩x7':
        rows = [row for row in sample[2][ch]['records'] if row['w'] == 930 and row['convex']
                and row['rt'] > 0 and row['note'] != 'hidden']
        if ch == '깩':
            rows = [row for row in rows if abs(row['v'][0] - 548) < 2 and abs(row['v'][1] - 1278) < 2]
        else:
            assert any(row['moved_to_end'] for row in rows)
            assert all(row['capped'] for row in rows if row['moved_to_end'])
        assert rows, f'{ch}: no matching corner'
        failures.extend((ch, row['v'], round(row['r'] / row['rt'], 3))
                        for row in rows if row['r'] < 0.8 * row['rt'])
    assert not failures, failures


def test_pathops_failures_stay_local(sample, built_sample):
    for ch in '췀췊':
        result = sample[2][ch]
        assert result['status'] == 'ok', result
        glyph = result['gn']
        with TTFont(built_sample / 'Test-VF.ttf') as font:
            assert glyph in font['gvar'].variations


def test_overlap_zero_fill_at_intermediate_weight(built_sample):
    from sample_check import compare_sharp_renders

    _, _, mismatches = compare_sharp_renders(built_sample / 'Test-VF.ttf', '⅏プ췀', weights=(650,))
    assert not mismatches, mismatches


def test_x_preserves_stroke_sides(sample, built_sample):
    import math

    from fill_shape import FillComparison

    result = sample[2]['x']
    glyph = result['gn']
    with TTFont(built_sample / 'master-930-100.ttf') as rounded:
        source = pipe.glyph_points(pipe._FONTS[930], glyph)
        _, deviation = FillComparison(source, 930).deviation(pipe.glyph_points(rounded, glyph))
    assert deviation <= 3, deviation
    ends = {(r['ci'], r['k']): r for r in result['records'] if r['w'] == 930}
    overruns = []
    for (ci, _), first in ends.items():
        if first['stroke_end']:
            second = ends[ci, first['next_k']]
            window = 1.2 * min(first['t'], second['t'])
            overruns.extend(round(depth - window, 2) for depth in (
                math.dist(first['v'], first['enter'][0]), math.dist(second['v'], second['exit'][0]),
            ) if depth > window)
    assert not overruns, f'x: cap contacts past the stroke-end window by {overruns} units'


def test_ampersand_preserves_smooth_loop(sample, built_sample):
    from fill_shape import FillComparison

    glyph = sample[2]['&']['gn']
    with TTFont(built_sample / 'master-930-100.ttf') as rounded:
        source = pipe.glyph_points(pipe._FONTS[930], glyph)
        _, deviation = FillComparison(source, 930).deviation(pipe.glyph_points(rounded, glyph))
    assert deviation <= 3, f'&: {deviation:.3f} units outside corner windows'


def test_original_crossing_splits_across_masters(sample, built_sample):
    from outline_checks import MASTER_LOCATIONS, MIDPOINTS
    from sample_check import compare_sharp_renders

    result = sample[2]['な']
    glyph = result['gn']
    twists = []
    for weight, rond in MASTER_LOCATIONS:
        with TTFont(built_sample / f'master-{weight}-{rond}.ttf') as font:
            if any(self_intersects(c) for c in pipe.glyph_points(font, glyph)):
                twists.append((weight, rond))
    with TTFont(built_sample / 'Test-VF.ttf') as vf:
        for weight, rond in MIDPOINTS:
            with instantiateVariableFont(vf, {'wght': weight, 'ROND': rond}) as font:
                if any(self_intersects(c) for c in pipe.glyph_points(font, glyph)):
                    twists.append((weight, rond))
    _, _, mismatches = compare_sharp_renders(built_sample / 'Test-VF.ttf', 'な', weights=(650,))
    assert result['stage'] != 'original' and not twists and not mismatches, (result['stage'], twists, mismatches)
