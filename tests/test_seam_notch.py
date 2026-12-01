import json
import sys
from pathlib import Path

import pytest
from fontTools.ttLib import TTFont

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import pipe
from common import PRET_VF
from seam_notch import NOTCH_DEPTH, glyph_seams

SMALLER_STAGE_CHAR = "넏"
OVERLAP_NOTCH_CHAR = "됪"
NEW_NOTCH_TRAP_CHAR = "깗"


@pytest.fixture(scope="module")
def outlines():
    assert Path(PRET_VF).is_file(), "Pretendard source is required; run scripts/fetch_source.py"
    run = "test-seam-notch"
    directory = Path(pipe.rdir(run))
    with TTFont(PRET_VF) as font:
        cmap = font.getBestCmap()
    chars = (SMALLER_STAGE_CHAR, OVERLAP_NOTCH_CHAR, NEW_NOTCH_TRAP_CHAR)
    items = [(ch, cmap[ord(ch)], "hangul") for ch in chars]
    (directory / "sel.json").write_text(json.dumps({"items": items, "skipped": []}, ensure_ascii=False))
    pipe.cmd_prep(run)
    pipe._init(run)
    return {ch: (pipe._one((ch, name, kind)), {w: pipe.glyph_points(font, name)
                    for w, font in pipe._FONTS.items()}) for ch, name, kind in items}


def seams_at(outlines, ch, weight):
    result, source = outlines[ch]
    return glyph_seams(source, {weight: result["out"][weight, 100]})


def test_fallback_glyph_returns_to_full_radius_without_a_seam_notch(outlines):
    result, _ = outlines[SMALLER_STAGE_CHAR]
    assert (result["stage"], result.get("visible_recovery")) == ("overlap", True)
    seams = seams_at(outlines, SMALLER_STAGE_CHAR, 45)
    assert not seams.notches[45], seams


def test_overlapped_glyph_loses_its_heavy_seam_notch(outlines):
    seams = seams_at(outlines, OVERLAP_NOTCH_CHAR, 930)
    assert seams.depth <= NOTCH_DEPTH, seams


def test_visible_corner_rounding_is_rejected_when_it_would_open_a_notch(outlines):
    result, _ = outlines[NEW_NOTCH_TRAP_CHAR]
    seams = seams_at(outlines, NEW_NOTCH_TRAP_CHAR, 400)
    assert not seams.notches[400], seams
    assert not result.get("visible_recovery")
