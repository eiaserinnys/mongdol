import sys
from pathlib import Path

import pytest
from fontTools.ttLib import TTFont

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import pipe
from common import PRET_VF
from full_cache import prepare_source
from stroke_checks import stroke_details


@pytest.fixture(scope="module")
def rounded(tmp_path_factory):
    assert Path(PRET_VF).is_file(), "Run scripts/fetch_source.py first"
    directory = tmp_path_factory.mktemp("review-rounding")
    prepare_source(Path(PRET_VF), directory)
    pipe.load_rounding_fonts(directory, PRET_VF)
    with TTFont(PRET_VF) as source:
        cmap = source.getBestCmap()
    return {ch: pipe._one((ch, cmap[ord(ch)], "review")) for ch in "꿈끓쭠ϒ"}


def test_hangul_retains_rounded_corners(rounded):
    observed = {
        ch: (rounded[ch]["stage"], sum(
            row["w"] == 930 and row["convex"] and row["note"] != "hidden"
            and row["rt"] > 0 and row["r"] < .3 * row["rt"] for row in rounded[ch]["records"]
        ))
        for ch in "꿈끓쭠"
    }
    assert all(stage != "original" and short <= 2 for stage, short in observed.values()), observed


def test_upsilon_open_fallback_has_no_invalid_stroke_end(rounded):
    record = rounded["ϒ"]
    angles, _, unjoined = stroke_details(record["out"][930, 100], record["records"])
    invalid = [(ci, k, angle) for ci, k, angle in angles if angle is None or not 75 <= angle <= 105]
    assert not (invalid or unjoined), (invalid, unjoined)
