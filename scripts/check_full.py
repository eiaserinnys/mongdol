import argparse
import json
import time
from collections import Counter
from pathlib import Path

from fontTools.ttLib import TTFont

from build_full import VARIABLE, elapsed, stamped_distribution_files
from common import PRET_VF
from full_cache import code_hash, source_workspace
from full_contract import audit_names, inspect_files, inspect_statics, shaping_reports, source_instances
from full_masters import read_glyph
from full_quality import (cohorts, hangul_apex_reports, hangul_seam_reports, inspect_outlines, interpolation_reports,
                          ks_hangul, measure_shape, stage_counts)
from full_raster import seam_sheets, sharp_raster, specimens
from seam_zoom import seam_stubborn, seam_zoom
from seam_verify import audit_intermediates


def write_report(out, source, data, results, seconds):
    stages = results["stages"]
    size = len(source.getGlyphOrder())
    counts = {stage: sum(row.get(stage, 0) for row in stages.values()) for stage in
              ("original", "reduced", "reduced corners", "측정 실패")}
    original = counts["original"]
    korean_original = stages["한글"]["original"]
    fallback = results["fallback"]
    ks_original = len(results["ks_fallback"])
    reduced = sum(counts[stage] for stage in ("reduced", "reduced corners", "original"))
    failures = counts["측정 실패"]
    glyphs = data["glyphs"]
    geometry = results["geometry"]
    shape = results["shape"]
    masters = len(geometry["widths"])
    statics = len(results["static_widths"])
    sharp_pixels = sum(x["pixels"] for x in results["sharp_raster"].values())
    sharp_max = max(x["maximum"] for x in results["sharp_raster"].values())
    static_pixels = sum(x["pixels"] for x in results["static_raster"].values())
    static_max = max(x["maximum"] for x in results["static_raster"].values())
    short30, short80, regular, thin, latin = (len(shape[k]) for k in ("short30", "short80", "regular", "thin", "short_latin"))
    angles = len(shape["bad_angles"])
    missing = len(shape["missing_angles"])
    reversals, unjoined, fill = (len(shape[k]) for k in ("reversals", "unjoined", "fill"))
    total_composites = sum(source["glyf"][name].isComposite() for name in source.getGlyphOrder())
    apex = results["apex"]
    ks_apex = len(set(ks_hangul()).intersection(apex))
    smaller = sum(stages["한글"][stage] for stage in ("reduced", "corners", "reduced corners", "original"))
    recovered = results["recovered"]
    recovered_stages = " · ".join(f"{stage} {count}" for stage, count in sorted(Counter(recovered.values()).items()))
    seams = results["seams"]
    natural = seams["natural_separations"]
    seam_values = (f"마스터 홈 {seams['count']}자 / 중간 위치 홈 {seams['intermediate_count']}자 / "
                   f"점접촉 자연 분리 {len(natural)}자")
    worse = seams.get("worse", {})
    intermediate = results["intermediate_arcs"]
    seam_values += f" / 글자별 중간 보정 {len(intermediate['glyphs'])}자·배포본 검증 오류 {len(intermediate['errors'])}건"
    if "worse" in seams:
        seam_values += (f" / 기준 글꼴 {seams['reference_count']}자 / 새로 생기거나 깊어진 {len(worse)}자 "
                        f"(윤곽이 다른 한글 {seams['changed']}자)")
    rows = [
        ("글리프·cmap·advance", f"{size:,}자 / cmap {len(source.getBestCmap()):,} / 구성 차이 {len(results['identity'])} / "
         f"폭 차이 가변 {masters}·고정 {statics}", "14,757자, 원본과 구성·폭 일치",
         size == 14757 and not (results["identity"] or masters or statics)),
        ("안전망", f"원본 {original}자({original/size:.2%}) / 한글 {korean_original}자({korean_original/11172:.2%}) / "
         f"KS {ks_original}자 / 원본 모양 한글 {fallback or '없음'} / 반지름 축소 {reduced}자({reduced/size:.2%}) / 측정 실패 {failures} / 합성 {total_composites:,}자 검사, "
         f"독립 윤곽 {len(data['repairs'])}자 / 한글 덜 깎인 글자 {smaller}자 / "
         f"합집합 모서리 채택 한글 {len(recovered)}자({recovered_stages or '없음'})",
         "전체 ≤1%, KS 0자, 한글 ≤5자, 축소 ≤3%, 예외 0, 한글 덜 깎인 글자 0자",
         len(glyphs) == size and original/size <= .01 and korean_original <= 5 and ks_original == 0 and reduced/size <= .03 and not failures
         and smaller == 0),
        ("꼬임·방향", f"꼬임 {len(geometry['twists'])} / 방향 {len(geometry['flips'])} / "
         f"원본 동일 꼬임 제외 {len(geometry['excluded_twists'])} / 측정 오류 {len(geometry['errors'])}", "0·0·0",
         not (geometry["twists"] or geometry["flips"] or geometry["errors"])),
        ("보간", f"보고 {len(results['interpolation'])} / 원본 동일 제외 {len(results['excluded_interpolation'])}",
         "0건", not results["interpolation"]),
        ("ROND 0 렌더", f"128 초과 {sharp_pixels}픽셀 (최대 차이 {sharp_max})", "0픽셀", sharp_pixels == 0),
        ("모양", f"한글 930 30% 미만 {short30}자({short30/2000:.2%})·80% 미만 {short80}자({short80/2000:.2%}) / "
         f"400 {regular}자({regular/2000:.2%})·45 {thin}자({thin/2000:.2%}) / 반원 {shape['ends']:.2%} / "
         f"라틴 {latin}자 / 각도 초과 {angles}·측정 실패 {missing}·미합침 {unjoined}·곡률 반전 {reversals} / "
         f"모서리 밖 {fill} (최대 {shape['max_deviation']:.3f})",
         "≤6%·≤20%·≤3%·≤7%, ≥97%, ≤5자, 각도 75–105°, 실패 0, 모서리 밖 ≤3단위",
         short30 <= 120 and short80 <= 400 and regular <= 60 and thin <= 140 and shape["ends"] >= .97
         and latin <= 5 and bool(shape["angles"]) and not (angles or missing or unjoined or reversals or fill)),
        ("HarfBuzz 셰이핑", f"글리프 ID·위치 불일치 {len(results['shaping'])}건", "0건", not results["shaping"]),
        ("OTS·fontTools", f"{len(results['sizes'])}개 / 오류 {len(results['ots'])}건 / {results['variation_tables']}",
         "20개 통과, 가변 HVAR와 원본 MVAR 보존", not results["ots"]),
        ("고정 굵기", f"겹침·측정 오류 {len(results['static_overlap'])} / "
         f"128 초과 {static_pixels}픽셀 (최대 차이 {static_max})", "0건·0픽셀",
         not results["static_overlap"] and static_pixels == 0),
        ("이름 표", f"오류 {len(results['name_errors'])}건", "0건", not results["name_errors"]),
        ("파일 크기·처리 시간", f"{len(results['sizes'])}개, {sum(results['sizes'].values()):,}바이트 / "
         f"{sum(seconds.values()):,.2f}초", "한도 없음", True),
        ("합친 한글 윤곽의 직각", f"KS {ks_apex}자 / 전체 {len(apex)}자({len(apex)/11172:.2%})",
         "KS 0자, 전체 ≤1%", ks_apex == 0 and len(apex) <= 111),
        ("이음매 홈", seam_values, "마스터·중간 위치 홈 0자, 새로 생기거나 깊어진 홈 0자",
         seams["count"] == seams["intermediate_count"] == len(worse) == 0 and not intermediate["errors"]),
    ]
    lines = ["| 기준 | 값 | 한도 | 판정 |", "|---|---|---|---|"]
    for i, (criterion, actual, limit, passed) in enumerate(rows, 1):
        line = f"| {i}. {criterion} | {actual} | {limit} | {'통과' if passed else '미달'} |"
        print(line, flush=True)
        lines.append(line)
    lines.extend(["", "## 안전망", "", "| 갈래 | " + " | ".join(next(iter(stages.values()))) + " |",
                  "|---|" + "---:|" * len(next(iter(stages.values())))])
    lines.extend("| " + kind + " | " + " | ".join(str(value) for value in counts.values()) + " |"
                 for kind, counts in stages.items())
    ks = shape["ks"]
    ks_counts = " · ".join(f"{label} {len(ks[key])}자({len(ks[key])/2350:.2%})"
                           for label, key in (("930 30% 미만", "short30"), ("930 80% 미만", "short80"),
                                              ("400 80% 미만", "regular"), ("45 80% 미만", "thin")))
    ks_shape = f"{ks_counts} · 반원 {ks['ends']:.2%}"
    ks_fill = f"모서리 밖 실패 {len(ks['fill'])}곳, 최대 {ks['max_deviation']:.3f}단위"
    print(f"KS X 1001 한글 2,350자 | {ks_shape} | {ks_fill}", flush=True)
    lines.extend(["", "## KS X 1001 한글 2,350자", "", f"- {ks_shape}", f"- {ks_fill}"])
    if apex:
        lines.extend(["", "## 합친 윤곽에서 날카로운 꼭짓점이 있는 한글", ""])
        for ch, weights in sorted(apex.items())[:200]:
            findings = " · ".join(f"{weight} {points}" for weight, points in weights.items())
            line = f"- {ch} {findings}"
            print(line, flush=True)
            lines.append(line)
    if worse:
        lines.extend(["", "## 홈이 새로 생기거나 깊어진 한글", ""])
        for ch, row in worse.items():
            findings = " · ".join(f"wght/ROND {location} {depth:.1f} {point}"
                                  for location, notches in row["locations"].items() for depth, point in notches)
            line = f"- {ch} {row['before']} → {row['after']}: {findings}"
            print(line, flush=True)
            lines.append(line)
    if natural:
        lines.extend(["", "## 점접촉한 획 끝의 자연 분리", ""])
        for ch, findings in natural.items():
            lines.append(f"- {ch} " + " · ".join(f"{loc} {depth:.1f}" for loc, hits in findings.items()
                                                   for depth, _ in hits))
    lines.extend(["", "## 처리 시간", "", *[f"- {name} {value:,.2f}초" for name, value in seconds.items()],
                  "", "## 파일 크기", "", *[f"- {name} {value:,}바이트" for name, value in results["sizes"].items()],
                  "", "## 원본과 같은 보고", "",
                  f"- 꼬임 {len(geometry['excluded_twists'])}건, 보간 {len(results['excluded_interpolation'])}건. 전문 details.json.",
                  "", "## 이름 표", ""])
    lines.extend(f"- ID {key} `{value.replace(chr(10), ' / ')}`"
                 for key, value in results["names"][VARIABLE].items())
    (out / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return all(row[-1] for row in rows)


def check_distribution(dist, out, source_path, reference=None):
    start = time.monotonic()
    directory = source_workspace(source_path)
    index = json.loads((directory / "glyphs.json").read_text())
    stamp = json.loads((directory / "distribution.json").read_text())
    out.mkdir(parents=True, exist_ok=True)
    glyphs = index["glyphs"]
    with TTFont(source_path) as source:
        instances = source_instances(source)
        files = stamped_distribution_files(dist, instances)
        if stamp["files"] != {path.name: code_hash([path]) for path in files}:
            raise ValueError("Distribution files differ from the cached build. Rebuild with scripts/build_full.py.")
        groups = cohorts(source)
        glyph_ids = sorted({source.getGlyphID(name) for group in ("한글", "라틴 기본") for name in groups[group]})
        ks = ks_hangul()
        cmap = source.getBestCmap()
        groups["KS"] = [cmap[ord(ch)] for ch in ks]
        fallback = "".join(chr(cp) for cp, name in sorted(cmap.items())
                           if 0xAC00 <= cp <= 0xD7A3 and glyphs[name]["stage"] == "original")
        ks_fallback = "".join(ch for ch in ks if glyphs[cmap[ord(ch)]]["stage"] == "original")
        specimens(dist, out, instances, fallback[:60], ks)
        stages = stage_counts(source, glyphs)
        identity, ots, sizes = inspect_files(dist, source, instances)
        table_counts = dict.fromkeys(("HVAR", "MVAR"), 0)
        for extension in (".ttf", ".woff2"):
            with TTFont((dist / VARIABLE).with_suffix(extension)) as font:
                for tag in table_counts:
                    table_counts[tag] += tag in font
        variation_tables = f"HVAR {table_counts['HVAR']}/2, MVAR {table_counts['MVAR']}/2"
        if "MVAR" not in source:
            variation_tables += " (원본 MVAR 없음)"
        name_errors, names = audit_names(dist, source, instances)
        shaping = shaping_reports(dist, source_path)
        sharp = sharp_raster(dist, source_path, len(source.getGlyphOrder()))
        static_widths, overlaps, static_raster = inspect_statics(dist, source, instances, glyph_ids)
        fallback_names = {name for name, row in glyphs.items() if row["stage"] == "original"}
        geometry = inspect_outlines(dist, directory, source_path, fallback_names)
        interpolation, excluded = interpolation_reports(directory)
        shape = measure_shape(dist, directory, groups, glyphs)
        apex = hangul_apex_reports(dist, source)
        recovered = {chr(cp): glyphs[name]["replaced_stage"] for cp, name in sorted(cmap.items())
                     if 0xAC00 <= cp <= 0xD7A3 and glyphs[name].get("replaced_stage")}
        seams, before, after = hangul_seam_reports(dist, directory, source_path, reference)
        if reference:
            seam_sheets(dist, out, reference, recovered, seams["worse"])
            seam_zoom(out / "seam-zoom.png", reference, dist / VARIABLE, recovered, before, after)
            seam_stubborn(out / "seam-stubborn.png", reference, dist / VARIABLE, recovered, before, after)
        seconds = stamp["seconds"]
        corrected = {name: read_glyph(directory / row["path"])["out"] for name, row in glyphs.items()
                     if row.get("intermediate_weights")}
        middle = audit_intermediates(dist / VARIABLE, source_path, corrected,
                                     [(style, w, dist / f"Mongdol-R0-{style}.ttf") for style, w in instances])
        elapsed(seconds, "검사", start)
        results = dict(stages=stages, intermediate_arcs=middle, identity=identity, ots=ots, sizes=sizes, names=names, variation_tables=variation_tables,
                       name_errors=name_errors, shaping=shaping, sharp_raster=sharp, static_widths=static_widths,
                       static_overlap=overlaps, static_raster=static_raster, geometry=geometry,
                       interpolation=interpolation, excluded_interpolation=excluded, shape=shape,
                       composite_repairs=index["repairs"], fallback=fallback, ks_fallback=ks_fallback, apex=apex,
                       recovered=recovered, seams=seams)
        (out / "details.json").write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
        return write_report(out, source, index, results, seconds)


def main():
    parser = argparse.ArgumentParser(description="Check the complete Mongdol font distribution")
    parser.add_argument("--dist", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--reference", type=Path, help="released variable TTF to compare seam notches against")
    args = parser.parse_args()
    reference = args.reference.resolve() if args.reference else None
    return 0 if check_distribution(args.dist.resolve(), args.out.resolve(), Path(PRET_VF), reference) else 1


if __name__ == "__main__":
    raise SystemExit(main())
