import os

import ots
import pathops
import uharfbuzz as hb
from fontTools.ttLib import TTFont

from build_full import VARIABLE, distribution_files
from full_metadata import MONGDOL_COPYRIGHT, OFL_TEXT, OFL_URL, STYLE_IDS, source_instances
from full_overlaps import has_overlap
from full_quality import static_instance
from full_raster import compare_glyphs, open_face
from pipe import glyph_points

SHAPING_CASES = (
    ("한글", "몽돌 다람쥐 헌 쳇바퀴에 타고파", "Hang", {}),
    ("커닝", "AVATAR To Ty LT Wa.", "Latn", {}),
    ("숫자", "(1/2) 10:30", "Latn", {"tnum": 1, "frac": 1, "case": 1}),
    ("가나 rlig", "ガポヂビボ", "Kana", {"rlig": 1}),
    ("위첨자와 분수", "x2 ½ 3/4", "Latn", {"sups": 1, "frac": 1}),
    ("라틴 표지", "e\u0301 q\u0301\u0308", "Latn", {}),
)


def shape(face, axes, sample, script, features):
    font = hb.Font(face)
    font.set_variations(axes)
    buffer = hb.Buffer()
    buffer.add_str(sample)
    buffer.guess_segment_properties()
    buffer.script = script
    hb.shape(font, buffer, features)
    return [(i.codepoint, p.x_advance, p.y_advance, p.x_offset, p.y_offset)
            for i, p in zip(buffer.glyph_infos, buffer.glyph_positions)]


def shaping_reports(dist, source):
    original = hb.Face(source.read_bytes())
    variable = hb.Face((dist / VARIABLE).read_bytes())
    mismatches = []
    kana = []
    for w in (100, 400, 650, 930):
        for label, sample, script, features in SHAPING_CASES:
            expected = shape(original, {"wght": w}, sample, script, features)
            if label == "가나 rlig":
                kana.append(tuple(glyph[0] for glyph in expected))
            for r in (0, 100):
                actual = shape(variable, {"wght": w, "ROND": r}, sample, script, features)
                if actual != expected:
                    mismatches.append(dict(case=label, weight=w, roundness=r, source=expected, mongdol=actual))
    if len(set(kana)) < 2:
        mismatches.append(dict(case="가나 rlig", problem="시험 문장에서 원본 굵기 대체가 일어나지 않음"))
    return mismatches


def cmap_tables(font):
    return [(t.platformID, t.platEncID, t.language, t.format,
             t.uvsDict if t.format == 14 else t.cmap) for t in font["cmap"].tables]


def inspect_files(dist, source, instances):
    expected_order = source.getGlyphOrder()
    expected_map = cmap_tables(source)
    problems, ots_errors, sizes = [], [], {}
    for path in distribution_files(dist, instances):
        sizes[path.name] = path.stat().st_size
        validation = ots.sanitize(str(path), os.devnull, capture_output=True)
        if validation.returncode:
            ots_errors.append((path.name, validation.stderr.decode("utf-8", errors="replace")))
        try:
            with TTFont(path) as font:
                font.ensureDecompiled()
                if path.stem == VARIABLE.removesuffix(".ttf"):
                    required = {"HVAR"} | ({"MVAR"} if "MVAR" in source else set())
                    missing = required.difference(font.keys())
                    if missing:
                        ots_errors.append((path.name, f"Missing variation tables: {', '.join(sorted(missing))}"))
                if font.getGlyphOrder() != expected_order:
                    problems.append((path.name, "glyph order"))
                if cmap_tables(font) != expected_map:
                    problems.append((path.name, "cmap"))
                with TTFont(path.with_suffix(".ttf")) as ttf:
                    if font["hmtx"].metrics != ttf["hmtx"].metrics:
                        problems.append((path.name, "WOFF2 horizontal metrics"))
        except Exception as error:
            ots_errors.append((path.name, f"fontTools: {error}"))
    return problems, ots_errors, sizes


def inspect_statics(dist, source, instances, glyph_ids):
    variable = open_face(dist / VARIABLE)
    widths, overlaps, render = [], [], {}
    for style, weight in instances:
        path = dist / f"Mongdol-{style}.ttf"
        with TTFont(path) as font, static_instance(source, weight) as original:
            for name in original.getGlyphOrder():
                expected = original["hmtx"][name][0]
                if font["hmtx"][name][0] != expected:
                    widths.append((name, weight, expected, font["hmtx"][name][0]))
                try:
                    if has_overlap(glyph_points(font, name)):
                        overlaps.append((name, weight))
                except pathops.PathOpsError as error:
                    overlaps.append((name, weight, str(error)))
        variable.set_var_design_coords((weight, 100))
        render[style] = compare_glyphs(variable, open_face(path), glyph_ids)
        print(f"고정판 검사 {style}", flush=True)
    return widths, overlaps, render


def audit_names(dist, source, instances):
    errors, all_names, styles = [], {}, []
    source_names = source["name"]
    copyright_names = {(n.platformID, n.platEncID, n.langID): n.toUnicode()
                       for n in source_names.names if n.nameID == 0}
    id_list = (1, 2, 4, 6, 16, 17)
    for path in distribution_files(dist, instances):
        with TTFont(path) as font:
            names = font["name"]
            stat = font["STAT"].table
            axes = stat.DesignAxisRecord.Axis
            values = stat.AxisValueArray.AxisValue
            stat_ids = {stat.ElidedFallbackNameID, *(axis.AxisNameID for axis in axes),
                        *(v.ValueNameID for v in values)}
            fvar = font.get("fvar")
            fvar_ids = set()
            if fvar:
                fvar_ids = {axis.axisNameID for axis in fvar.axes}
                fvar_ids.update(id_ for i in fvar.instances for id_ in (i.subfamilyNameID, i.postscriptNameID))
                expected_weight = source["fvar"].axes[0]
                weight_limits = expected_weight.minValue, expected_weight.defaultValue, expected_weight.maxValue
                got = [(a.axisTag, a.minValue, a.defaultValue, a.maxValue) for a in fvar.axes]
                expected = [("wght", *weight_limits), ("ROND", 0, 100, 100)]
                if got != expected:
                    errors.append((path.name, "fvar 축"))
                expected_instances = [(style, {"wght": weight, "ROND": 100})
                                      for style, weight in source_instances(source)]
                if [(names.getDebugName(i.subfamilyNameID), i.coordinates) for i in fvar.instances] != expected_instances:
                    errors.append((path.name, "fvar 인스턴스"))
                if [a.AxisTag for a in axes] != ["wght", "ROND"]:
                    errors.append((path.name, "STAT 축"))
                weight_values = {v.Value: names.getDebugName(v.ValueNameID) for v in values
                                 if getattr(v, "AxisIndex", None) == 0}
                round_values = {(v.Value, v.Flags & 2): names.getDebugName(v.ValueNameID) for v in values
                                if getattr(v, "AxisIndex", None) == 1}
                if weight_values != {weight: style for style, weight in instances} or round_values != {
                    (0, 0): "Sharp", (50, 0): "Soft", (100, 2): "Round"
                }:
                    errors.append((path.name, "STAT 축 값"))
            elif path.stem == VARIABLE.removesuffix(".ttf"):
                errors.append((path.name, "fvar 없음"))
            if any("pretendard" in n.toUnicode().casefold() for n in names.names
                   if n.nameID in set(STYLE_IDS) | fvar_ids | stat_ids):
                errors.append((path.name, "예약 이름"))
            korean = names.getName(16, 3, 1, 0x0412)
            if korean is None or korean.toUnicode() != "몽돌":
                errors.append((path.name, "한국어 패밀리 이름"))
            for key, text in copyright_names.items():
                entry = names.getName(0, *key)
                if not entry or text not in entry.toUnicode() or MONGDOL_COPYRIGHT not in entry.toUnicode():
                    errors.append((path.name, "ID 0", key))
            description = names.getName(10, 3, 1, 0x0412)
            if not description or description.toUnicode() != "Pretendard를 바탕으로 모서리를 둥글린 글꼴":
                errors.append((path.name, "한국어 설명"))
            if names.getDebugName(13) != OFL_TEXT or names.getDebugName(14) != OFL_URL:
                errors.append((path.name, "OFL"))
            unique_names = [n.toUnicode() for n in names.names if n.nameID == 3]
            versions = [n.toUnicode() for n in names.names if n.nameID == 5]
            if (abs(font["head"].fontRevision - 1.001) > 1e-4
                    or not unique_names or any(not value.startswith("1.001;MGDL;") for value in unique_names)
                    or not versions or any(value != "Version 1.001" for value in versions)
                    or font["OS/2"].achVendID == source["OS/2"].achVendID):
                errors.append((path.name, "버전 및 공급자"))
            readable = {i: names.getDebugName(i) for i in (*id_list, 0, 10)}
            all_names[path.name] = readable
            if path.suffix == ".ttf" and not fvar:
                styles.append(tuple(readable[i] for i in id_list))
            if path.suffix == ".woff2" and readable != all_names[path.with_suffix(".ttf").name]:
                errors.append((path.name, "TTF와 다른 WOFF2 이름"))
    for indices in ((0, 1), (2,), (3,), (4, 5)):
        if len({tuple(style[i] for i in indices) for style in styles}) != len(instances):
            errors.append(("고정 굵기", f"중복 이름 ID {[id_list[i] for i in indices]}"))
    return errors, all_names
