import sys
from pathlib import Path

import pathops
import pytest
from fontTools.ttLib import TTFont

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import pipe
from apex import sharp_vertices
from common import PRET_VF, WEIGHTS
from full_cache import prepare_source
from union import to_path


@pytest.fixture(scope="module")
def apex_glyphs(tmp_path_factory):
    source = Path(PRET_VF)
    assert source.is_file(), "Run scripts/fetch_source.py first"
    directory = tmp_path_factory.mktemp("apex")
    prepare_source(source, directory)
    pipe.load_rounding_fonts(directory, source)
    with TTFont(source) as font:
        cmap = font.getBestCmap()
    return {ch: (pipe._one((ch, cmap[ord(ch)], "한글"))["out"],
                 {w: pipe.glyph_points(pipe._FONTS[w], cmap[ord(ch)]) for w in WEIGHTS})
            for ch in "웃굿꿋스있것"}


def test_no_exposed_sharp_vertices(apex_glyphs):
    hits = {(ch, w): points for ch, (out, _) in apex_glyphs.items()
            for w in (930, 400)
            if (points := sharp_vertices(out[w, 100]))}
    assert not hits, hits


def test_sharp_fill_matches_source(apex_glyphs):
    for ch, (out, source) in apex_glyphs.items():
        for w in WEIGHTS:
            delta = pathops.op(to_path(out[w, 0]), to_path(source[w]), pathops.PathOp.XOR)
            assert abs(delta.area) < .01, (ch, w, delta.area)
