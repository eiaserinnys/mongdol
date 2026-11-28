import json
import subprocess
import sys
from pathlib import Path

import pytest
from fontTools.ttLib import TTFont

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import pipe
from common import PRET_VF, WEIGHTS
from measure_helpers import curvature_changes, end_angle, outside_distance, self_intersects
from merge_fn import xor_rel
from stroke_ends import is_stroke_end

CHARS = 'se&Paeæg깃놋롰가A'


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
    assert all(rec['status'] == 'ok' for rec in results.values()), results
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


def test_ae_interpolatable(sample):
    d, items, results = sample
    import pickle
    with (d / 'work.pkl').open('wb') as f:
        pickle.dump({gn: results[ch] for ch, gn, _ in items}, f)
    pipe.cmd_build('test-rounding')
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
