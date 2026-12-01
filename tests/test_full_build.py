import sys
from pathlib import Path

import pytest
import uharfbuzz as hb
from fontTools import subset
from fontTools.ttLib import TTFont

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from common import PRET_VF


@pytest.fixture(scope="module")
def source(tmp_path_factory):
    assert Path(PRET_VF).is_file(), "Run scripts/fetch_source.py first"
    path = tmp_path_factory.mktemp("full-build") / "source.ttf"
    opts = subset.Options()
    opts.layout_features = ["rlig", "kern"]
    opts.name_IDs = ["*"]
    opts.name_languages = ["*"]
    opts.glyph_names = True
    sub = subset.Subsetter(opts)
    sub.populate(text="AVATAR To Ty LT Wa. ガポヂビボ eé´")
    with TTFont(PRET_VF) as font:
        sub.subset(font)
        font.save(path)
    return path


def shape(path, weight, rond, text, script):
    font = hb.Font(hb.Face(path.read_bytes()))
    axes = {"wght": weight}
    if rond is not None:
        axes["ROND"] = rond
    font.set_variations(axes)
    buffer = hb.Buffer()
    buffer.add_str(text)
    buffer.guess_segment_properties()
    buffer.script = script
    hb.shape(font, buffer)
    return [(info.codepoint, pos.x_advance, pos.y_advance, pos.x_offset, pos.y_offset)
            for info, pos in zip(buffer.glyph_infos, buffer.glyph_positions)]


@pytest.fixture(scope="module")
def build(source):
    from build_full import build_variable
    return build_variable(source, source.parent / "work")


def test_transplants_weight_dependent_layout(source, build):
    kana = "ガポヂビボ"
    assert [row[0] for row in shape(source, 400, None, kana, "Kana")] != [
        row[0] for row in shape(source, 930, None, kana, "Kana")
    ]
    for weight in (400, 930):
        for rond in (0, 100):
            for sample, script in [(kana, "Kana"), ("AVATAR To Ty LT Wa.", "Latn")]:
                assert shape(build.path, weight, rond, sample, script) == shape(source, weight, None, sample, script)


def test_mongdol_names(source, build):
    with TTFont(build.path) as font:
        names = font["name"]
        assert names.getName(16, 3, 1, 0x0412).toUnicode() == "몽돌"
        assert all("pretendard" not in n.toUnicode().casefold() for n in names.names
                   if n.nameID in {1, 2, 3, 4, 6, 16, 17, 25})
        stat = font["STAT"].table
        index = next(i for i, axis in enumerate(stat.DesignAxisRecord.Axis) if axis.AxisTag == "ROND")
        assert {v.Value: names.getDebugName(v.ValueNameID) for v in stat.AxisValueArray.AxisValue
                if v.AxisIndex == index} == {0: "Sharp", 50: "Soft", 100: "Round"}


@pytest.mark.parametrize("field", ["revision", "unique_name", "version_name"])
def test_version_audit_accepts_1001_and_rejects_1000(source, build, tmp_path, monkeypatch, field):
    import full_contract

    target = tmp_path / "MongdolVariable.ttf"
    target.write_bytes(build.path.read_bytes())
    monkeypatch.setattr(full_contract, "distribution_files", lambda *_: [target])
    with TTFont(source) as original:
        instances = full_contract.source_instances(original)
        errors, _ = full_contract.audit_names(tmp_path, original, instances)
        assert not [error for error in errors if error[1] == "버전 및 공급자"], errors
        with TTFont(target) as font:
            if field == "revision":
                font["head"].fontRevision = 1.0
            else:
                name_id = 3 if field == "unique_name" else 5
                name = next(row for row in font["name"].names if row.nameID == name_id)
                font["name"].setName(name.toUnicode().replace("1.001", "1.000"), name_id,
                                     name.platformID, name.platEncID, name.langID)
            font.save(target)
        errors, _ = full_contract.audit_names(tmp_path, original, instances)
        assert any(error[1] == "버전 및 공급자" for error in errors), errors


def test_rounding_code_change_invalidates_saved_glyph(source):
    from full_cache import GlyphCache, code_hash
    with TTFont(source) as font:
        name = font.getBestCmap()[ord("A")]
        outline = font["glyf"][name].getCoordinates(font["glyf"])
    calls = []

    def compute():
        calls.append(name)
        return len(calls)

    directory = source.parent / "cache"
    code = source.parent / "rounding.py"
    code.write_text("before")
    assert GlyphCache(directory, code_hash([code])).get(name, outline, compute) == 1
    assert GlyphCache(directory, code_hash([code])).get(name, outline, compute) == 1
    code.write_text("after")
    assert GlyphCache(directory, code_hash([code])).get(name, outline, compute) == 2


def test_composite_is_rounded_or_repair_is_recorded(source, build):
    from pipe import glyph_points
    from fontTools.varLib.instancer import instantiateVariableFont

    with TTFont(build.path) as font:
        rounded = instantiateVariableFont(font, {"wght": 400, "ROND": 100})
        sharp = instantiateVariableFont(font, {"wght": 400, "ROND": 0})
    cmap = rounded.getBestCmap()
    name = cmap[ord("é")]
    glyph = rounded["glyf"][name]
    if glyph.isComposite():
        components = [part.glyphName for part in glyph.components]
        assert components == [cmap[ord("e")], "acute"]
        assert all(glyph_points(rounded, part) != glyph_points(sharp, part) for part in components)
    else:
        assert build.repairs[name]["deviation"] > 3


def test_distribution_stamp_includes_variable_and_all_static_files(tmp_path):
    from build_full import ROUNDNESS, stamped_distribution_files

    instances = [(style, weight) for style, weight in zip(
        ("Thin", "ExtraLight", "Light", "Regular", "Medium", "SemiBold", "Bold", "ExtraBold", "Black"),
        (45, 100, 200, 400, 500, 600, 700, 800, 930))]
    files = {path.name for path in stamped_distribution_files(tmp_path, instances)}
    expected = {f"MongdolVariable.{ext}" for ext in ("ttf", "woff2")}
    expected |= {f"Mongdol-{style}.{ext}" for style, _ in instances for ext in ("ttf", "woff2")}
    expected |= {f"Mongdol-R{rond}-{style}.ttf" for rond in ROUNDNESS[:-1] for style, _ in instances}
    assert files == expected
    assert len(files) == 92


@pytest.mark.parametrize("corruption", ["missing", "hash"])
def test_distribution_stamp_rejects_missing_or_changed_entry(tmp_path, monkeypatch, corruption):
    import json
    from contextlib import nullcontext
    import check_full
    from full_cache import code_hash

    instances = [("Regular", 400)]
    names = ["MongdolVariable.ttf", "MongdolVariable.woff2", "Mongdol-Regular.ttf", "Mongdol-Regular.woff2"]
    names += [f"Mongdol-R{rond}-Regular.ttf" for rond in (0, 13, 25, 38, 50, 63, 75, 88)]
    dist = tmp_path / "dist"
    dist.mkdir()
    for name in names:
        (dist / name).write_bytes(name.encode())
    files = {name: code_hash([dist / name]) for name in names}
    if corruption == "missing":
        del files[names[-1]]
    else:
        files[names[-1]] = "wrong hash"
    (tmp_path / "glyphs.json").write_text(json.dumps({"glyphs": {}}))
    (tmp_path / "distribution.json").write_text(json.dumps({"files": files}))
    monkeypatch.setattr(check_full, "source_workspace", lambda _: tmp_path)
    monkeypatch.setattr(check_full, "TTFont", lambda _: nullcontext(None))
    monkeypatch.setattr(check_full, "source_instances", lambda _: instances)
    with pytest.raises(ValueError, match="Distribution files differ"):
        check_full.check_distribution(dist, tmp_path / "check", tmp_path / "source.ttf")
