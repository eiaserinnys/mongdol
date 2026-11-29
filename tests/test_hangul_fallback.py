import json
import sys
from pathlib import Path

import pytest
from fontTools.ttLib import TTFont

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import pipe
from common import PRET_VF
from fill_shape import FillComparison
from measure_helpers import self_intersects

FALLBACK_CHARS = tuple(map(chr, (0xCAC8, 0xCB3E, 0xCDF4)))
OVERLAP_CHAR = chr(0xAF5F)


@pytest.fixture(scope="module")
def outlines():
    assert Path(PRET_VF).is_file(), "Pretendard source is required; run scripts/fetch_source.py"
    run = "test-hangul-fallback"
    directory = Path(pipe.rdir(run))
    with TTFont(PRET_VF) as font:
        cmap = font.getBestCmap()
    items = [(ch, cmap[ord(ch)], "hangul") for ch in (*FALLBACK_CHARS, OVERLAP_CHAR)]
    (directory / "sel.json").write_text(json.dumps({"items": items, "skipped": []}, ensure_ascii=False))
    pipe.cmd_prep(run)
    pipe._init(run)
    return {ch: (pipe._one((ch, name, kind)), {w: pipe.glyph_points(font, name)
                    for w, font in pipe._FONTS.items()}) for ch, name, kind in items}


def test_hangul_fallback_keeps_safe_heavy_rounding(outlines):
    failures = []
    for ch in FALLBACK_CHARS:
        result, source = outlines[ch]
        contours = [[[round(x), round(y), on] for x, y, on in contour]
                    for contour in result["out"][930, 100]]
        outside, deviation = FillComparison(source[930], 930).deviation(contours)
        if result["stage"] == "original" or max(outside, deviation) > 3 or any(map(self_intersects, contours)):
            failures.append((ch, result["stage"], outside, deviation))
    assert not failures, failures


def test_visible_corner_beside_overlap_reaches_regular_target(outlines):
    result, _ = outlines[OVERLAP_CHAR]
    corners = [r for r in result["records"] if r["w"] == 400 and r["convex"] and r["note"] != "hidden" and r["rt"] > 0]
    assert corners
    short = [(r["v"], r["r"] / r["rt"], r["note"]) for r in corners if r["r"] < 0.8 * r["rt"]]
    assert not short, (OVERLAP_CHAR, result["stage"], short)
