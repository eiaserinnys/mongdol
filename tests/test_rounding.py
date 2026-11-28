import json
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest
from fontTools.ttLib import TTFont

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import pipe
from common import PRET_VF, WEIGHTS
from geom import flatten_points, ttf_to_points
from measure_helpers import path_of, sarea
from merge_fn import to_path, xor_rel
from union import segments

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


def outside_distance(original, rounded):
    path = to_path(original)
    path.simplify(fix_winding=True)
    outlines = flatten_points([p for c in original for p in ttf_to_points([(x,y) for x,y,on in c], [on for x,y,on in c], [len(c)-1])], n_quad=32)
    edges = [(a,b) for poly in outlines for a,b in zip(poly, poly[1:] + poly[:1])]
    starts = np.array([a for a,b in edges], dtype=float)
    vec = np.array([[b[0]-a[0],b[1]-a[1]] for a,b in edges], dtype=float)
    lens = np.sum(vec * vec, axis=1)
    worst = 0.0
    for contour in rounded:
        for p0, q, p1 in segments([contour])[0]:
            for i in range(17):
                t = i / 16
                p = np.array(p0 if q is None and i == 0 else ((1-t)*p0[0]+t*p1[0], (1-t)*p0[1]+t*p1[1]) if q is None else ((1-t)**2*p0[0]+2*t*(1-t)*q[0]+t*t*p1[0], (1-t)**2*p0[1]+2*t*(1-t)*q[1]+t*t*p1[1]))
                if not path.contains(tuple(p)):
                    delta = p - starts
                    u = np.clip(np.divide(np.sum(delta*vec, axis=1), lens, out=np.zeros_like(lens), where=lens>0), 0, 1)
                    worst = max(worst, float(np.sqrt(np.min(np.sum((delta-u[:,None]*vec)**2, axis=1)))))
    return worst


def test_latin_ends_stay_inside_source(sample):
    _, items, results = sample
    failures = []
    for ch, gn, _ in items:
        if ch not in 'se':
            continue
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
                area = sarea(c)
                path = path_of(c)
                path.simplify(fix_winding=False)
                if abs(abs(path.area)-abs(area)) > 0.005*abs(area)+20:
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
