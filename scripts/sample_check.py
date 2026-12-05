import argparse
import json
import math
import random
import shutil
import tempfile
import unicodedata
from pathlib import Path

import numpy as np
import pathops
from fontTools.ttLib import TTFont
from fontTools.varLib.instancer import instantiateVariableFont

import pipe
from common import worker_count, PRET_VF, RONDS, WEIGHTS
from measure_helpers import sarea, self_intersects
from stroke_checks import stroke_details
from fill_shape import FILL_TOLERANCE, FillComparison
from outline_checks import MIDPOINTS, SHARP_WEIGHTS, interpolation_reports, report_key
from render import instance_face, labeled, render_text, render_with_face, stack, to_img

FLAWS = "쌈짧쳇삶꿻뷁쀍깃놋깩롰샲곬쪬sea&P"
MIXED = "몽돌 Mongdol 다람쥐 헌 쳇바퀴에 타고파 2026!"


def select(run):
    pipe.cmd_select(run, 800, False)
    directory = Path(pipe.rdir(run))
    selection = directory / "sel.json"
    rows = json.loads(selection.read_text())
    cohorts = {kind: {gn for _, gn, k in rows["items"] if k == kind} for kind in ("hangul", "latin")}
    with TTFont(PRET_VF) as source:
        cmap = source.getBestCmap()
        glyf = source["glyf"]
        other = [
            (chr(cp), gn) for cp, gn in sorted(cmap.items())
            if gn not in cohorts["hangul"] and gn not in cohorts["latin"]
            and not glyf[gn].isComposite() and glyf[gn].numberOfContours
            and (
                unicodedata.name(chr(cp), "").startswith(
                    ("LATIN", "GREEK", "CYRILLIC", "KATAKANA", "HIRAGANA", "CJK")
                ) or unicodedata.category(chr(cp))[0] in "PSN"
            )
        ]
        others = random.Random(1969).sample(list({gn: (ch, gn) for ch, gn in other}.values()), 150)
        items = {row[1]: row for row in rows["items"]}

        def add_simple(ch, gn, kind):
            glyph = glyf[gn]
            if glyph.isComposite():
                for component in glyph.components:
                    add_simple("", component.glyphName, "component")
            else:
                items.setdefault(gn, (ch, gn, kind))

        extras = "".join(ch for ch, _ in rows["skipped"]) + FLAWS + MIXED
        for ch, gn in others:
            add_simple(ch, gn, "other")
        for ch in dict.fromkeys(extras):
            add_simple(ch, cmap[ord(ch)], "specimen")
    rows["items"] = list(items.values())
    rows["skipped"] += [(ch, "specimen character") for ch in dict.fromkeys(FLAWS + MIXED)]
    selection.write_text(json.dumps(rows, ensure_ascii=False))
    return directory, cohorts, others


def corner_metrics(results, names, w):
    short30, short80, ends = {}, {}, []
    moved_corners, moved_glyphs = 0, set()
    for name in names:
        rows = {(r["ci"], r["k"]): r for r in results[name]["records"] if r["w"] == w}
        moved_count = sum(row["moved_to_end"] for row in rows.values())
        if moved_count:
            moved_corners += moved_count
            moved_glyphs.add(name)
        for key, row in rows.items():
            if not row["convex"] or row["note"] == "hidden" or row["rt"] <= 0:
                continue
            ratio = row["r"] / row["rt"]
            if ratio < 0.3:
                short30[name] = min(short30.get(name, 1), ratio)
            if ratio < 0.8:
                short80[name] = min(short80.get(name, 1), ratio)
            partner = rows.get((key[0], row["next_k"]))
            if row["kind"] != "end" or not partner or partner["kind"] != "end":
                continue
            if not partner["convex"] or partner["note"] == "hidden":
                continue
            length = row["Lout"]
            if 1 <= length <= 1.3 * min(row["t"], partner["t"]):
                ends.append((row["e"] + partner["e"]) / length >= 0.75)
    return short30, short80, sum(ends) / len(ends) if ends else 0, (moved_corners, len(moved_glyphs))


def stroke_metrics(results, names, font):
    angles, failures, reversals, unjoined = [], [], [], []
    for name in sorted(names):
        measured, curves, missing = stroke_details(pipe.glyph_points(font, name), results[name]["records"])
        for ci, k, angle in measured:
            if angle is None:
                failures.append((name, ci, k))
            else:
                angles.append((name, angle))
        reversals.extend((name, ci, k) for ci, k in curves)
        unjoined.extend((name, ci, k) for ci, k in missing)
    bad = [(name, round(angle, 2)) for name, angle in angles if not 75 <= angle <= 105]
    return angles, bad, failures, reversals, unjoined


def inspect_fonts(directory, names, chars, results):
    outside = (0.0, None)
    fill = (0.0, None)
    fill_failures = []
    twists, flips, widths = [], [], []
    for w in WEIGHTS:
        with TTFont(directory / f"pret-{w}.ttf") as original:
            originals = {name: pipe.glyph_points(original, name) for name in names}
            metrics = original["hmtx"].metrics
            references = {name: FillComparison(outline, w) for name, outline in originals.items()}
        for rond in RONDS:
            with TTFont(directory / f"master-{w}-{rond}.ttf") as rounded:
                widths.extend((name, w, rond) for name, (advance, _) in metrics.items()
                              if advance != rounded["hmtx"][name][0])
                if not rond:
                    sharp_areas = {name: [sarea(c) for c in pipe.glyph_points(rounded, name)] for name in names}
                for name in names:
                    outlines = pipe.glyph_points(rounded, name)
                    if rond:
                        try:
                            distance, deviation = references[name].deviation(outlines)
                        except (pathops.PathOpsError, ValueError):
                            distance = deviation = math.inf
                        if distance > outside[0]:
                            outside = distance, (name, w, rond)
                        if deviation > fill[0]:
                            fill = deviation, (name, w, rond)
                        if deviation > FILL_TOLERANCE:
                            fill_failures.append((name, w, rond, deviation))
                        flips.extend((name, w, rond, i) for i, (area, contour) in
                                     enumerate(zip(sharp_areas[name], outlines))
                                     if abs(area) > 50 and area * sarea(contour) < 0)
                    twists.extend((name, w, rond, i) for i, c in enumerate(outlines) if self_intersects(c))
    vf = directory / "Test-VF.ttf"
    for w in sorted({w for w, _ in MIDPOINTS}):
        with TTFont(vf) as font:
            with instantiateVariableFont(font, {"wght": w, "ROND": 0}) as sharp:
                areas = {}
                for name in names:
                    outlines = pipe.glyph_points(sharp, name)
                    areas[name] = [sarea(c) for c in outlines]
                    twists.extend((name, w, 0, i) for i, c in enumerate(outlines) if self_intersects(c))
            for _, rond in (loc for loc in MIDPOINTS if loc[0] == w):
                with instantiateVariableFont(font, {"wght": w, "ROND": rond}) as rounded:
                    for name in names:
                        for i, (area, c) in enumerate(zip(areas[name], pipe.glyph_points(rounded, name))):
                            if abs(area) > 50 and area * sarea(c) < 0:
                                flips.append((name, w, rond, i))
                            if self_intersects(c):
                                twists.append((name, w, rond, i))
    pixels, max_diff, render_mismatches = compare_sharp_renders(vf, chars)
    original_twists = set()
    unrounded = {gn for gn, result in results.items() if result.get("source_outline")}
    if unrounded:
        with TTFont(directory / "sub-VF.ttf") as source:
            for w in {w for gn, w, _, _ in twists if gn in unrounded}:
                with instantiateVariableFont(source, {"wght": w}) as font:
                    original_twists.update((gn, w, i) for gn in unrounded for i, c in
                                           enumerate(pipe.glyph_points(font, gn)) if self_intersects(c))
    excluded_twists = sorted({hit for hit in twists if (hit[0], hit[1], hit[3]) in original_twists})
    return (outside, sorted(set(twists) - set(excluded_twists)), sorted(set(flips)), pixels, max_diff,
            widths, render_mismatches, fill, fill_failures, excluded_twists)


def compare_sharp_renders(vf, chars, weights=SHARP_WEIGHTS):
    pixels, max_diff = 0, 0
    render_mismatches = []
    for w in weights:
        original = instance_face(PRET_VF, 160, w)
        rounded = instance_face(str(vf), 160, w, 0)
        for ch in chars:
            orig = render_with_face(original, ch, 160).astype(np.int16)
            new = render_with_face(rounded, ch, 160).astype(np.int16)
            width = max(orig.shape[1], new.shape[1])
            diff = abs(np.pad(orig, ((0, 0), (0, width - orig.shape[1])))
                       - np.pad(new, ((0, 0), (0, width - new.shape[1]))))
            count = int(np.count_nonzero(diff > 128))
            if count:
                render_mismatches.append((ch, w, count))
            pixels += count
            max_diff = max(max_diff, int(diff.max()))
    return pixels, max_diff, render_mismatches


def specimens(vf, out, worst, others):
    def sheet(filename, entries):
        rows = [labeled(to_img(render_text(str(font), content, size, w, rond)), label)
                for font, content, size, w, rond, label in entries]
        stack(rows).save(out / filename)

    sheet("worst930.png", [(vf, line, 105, 930, rond, f"930 / {rond}")
                          for line in (worst[:12], worst[12:]) if line for rond in (0, 100)])
    sheet("flaws.png", [(vf, FLAWS[:14], 128, 930, 100, "한글 930 / 100"),
                       (vf, FLAWS[14:], 200, 930, 100, "라틴 930 / 100")])
    latin = ("ABCDEFGHIJKLMNOPQRSTUVWXYZ", "abcdefghijklmnopqrstuvwxyz", "0123456789 &@#$%?!*+=/(){}[]<>")
    sheet("latin.png", [(font, line, 78, w, rond, f"{label} {w}")
                       for w in (400, 930) for line in latin
                       for font, rond, label in ((PRET_VF, None, "원본"), (vf, 100, "몽돌"))])
    sheet("others.png", [(vf, "".join(ch for ch, _ in others[i:i+20]), 82, w, 100, f"{w} / 100")
                         for w in (400, 930) for i in (0, 20)])
    sheet("mixed.png", [(vf, MIXED, 78, w, rond, f"{w} / {rond}")
                         for w in (100, 400, 700, 930) for rond in RONDS])


def report(out, directory, cohorts, others, results):
    vf = directory / "Test-VF.ttf"
    hangul = cohorts["hangul"]
    short30, short80, ends, moved = corner_metrics(results, hangul, 930)
    _, thin, _, thin_moved = corner_metrics(results, hangul, 45)
    _, regular, _, regular_moved = corner_metrics(results, hangul, 400)
    _, latin, _, latin_moved = corner_metrics(results, cohorts["latin"], 930)
    def count_stages(glyphs):
        return {stage: sum(result.get("stage") == stage for result in glyphs)
                for stage in ("merged", "overlap", "reduced", "corners", "reduced corners", "original")}

    stages = count_stages(results.values())
    hangul_stages = count_stages([result for result in results.values() if result.get("hangul")])
    shrunk = stages["reduced"] + stages["reduced corners"] + stages["original"]
    kept = stages["overlap"] + stages["corners"] + shrunk
    partial_merges = sum(result.get("stage") == "merged" and result.get("merged_with_overlaps", False)
                         for result in results.values())
    original_count = stages["original"]
    original_hangul = hangul_stages["original"]
    unmeasured = sum("original measurement" in result.get("failures", {}) for result in results.values())

    def moved_text(count):
        return f"end 이동 {count[0]}모서리·{count[1]}자"
    minima = {name: short80.get(name, 1) for name in hangul}
    worst = "".join(results[gn]["ch"] for gn in sorted(minima, key=lambda gn: (minima[gn], gn))[:24])
    specimens(vf, out, worst, others)
    master_reports = interpolation_reports(directory, "master")
    source_keys = {report_key(name, problem) for name, problem in interpolation_reports(directory, "pret")}
    excluded_reports = [(name, problem) for name, problem in master_reports if report_key(name, problem) in source_keys]
    remaining_reports = [(name, problem) for name, problem in master_reports if report_key(name, problem) not in source_keys]
    (out / "interpolatable.txt").write_text(json.dumps(
        {"remaining": remaining_reports, "source": excluded_reports}, ensure_ascii=False, indent=2
    ))
    with TTFont(directory / "master-930-100.ttf") as rounded:
        angles, bad_angles, angle_failures, increases, unjoined = stroke_metrics(
            results, cohorts["latin"] | {gn for _, gn in others}, rounded
        )
    with TTFont(vf) as font:
        cmap = font.getBestCmap()
        chars = sorted({chr(cp) for cp, gn in cmap.items() if gn in results or font["glyf"][gn].isComposite()})
        names = sorted(set(results) | {cmap[ord(ch)] for ch in chars})
    (outside, twists, flips, pixels, max_diff, widths, render_mismatches, fill, fill_failures,
     excluded_twists) = inspect_fonts(directory, names, chars, results)
    min_angle = min((angle for _, angle in angles), default=math.nan)
    max_angle = max((angle for _, angle in angles), default=math.nan)
    rows = [
        ("한글 30% 미만", "182자", f"{len(short30)}자", "≤40자", len(short30) <= 40),
        ("한글 80% 미만", "285자", f"{len(short80)}자 ({moved_text(moved)})", "≤160자", len(short80) <= 160),
        ("한글 45·400", "50·24자", f"{len(thin)}·{len(regular)}자 ({moved_text(thin_moved)} / {moved_text(regular_moved)})",
         "≤50·24자", len(thin) <= 50 and len(regular) <= 24),
        ("한글 반원", "96.2%", f"{ends:.2%}", "≥97%", ends >= 0.97),
        ("라틴 80% 미만", "19자", f"{len(latin)}자 ({moved_text(latin_moved)})", "≤5자", len(latin) <= 5),
        ("원본 밖 거리", "s 0.155 / e 0.037단위", f"{outside[0]:.3f}단위", "≤3단위", outside[0] <= 3),
        ("꼬임·뒤집힘", "중간 인스턴스 28·0건", f"{len(twists)}·{len(flips)}건 / 원본 꼬임 제외 {len(excluded_twists)}건", "0·0건", not (twists or flips)),
        ("보간 보고", "1건", f"{len(remaining_reports)}건 / 원본 보고 제외 {len(excluded_reports)}건",
         "0건", not remaining_reports),
        ("ROND 0 화소·글자 폭", "0개 (최대 127)", f"{pixels}개 (최대 {max_diff}) / 폭 차이 {len(widths)}개",
         "차이 >128인 화소 0개 / 폭 차이 0개", pixels == 0 and not widths),
        ("라틴·그 밖 접점과 곡률", "s 137–138° / e 49.57° / a 42.87°",
         f"{min_angle:.2f}–{max_angle:.2f}° / 각도 초과 {len(bad_angles)}곳 / 측정 실패 {len(angle_failures)}곳 / "
         f"미합침 {len(unjoined)}곳 / 곡률 반전 {len(increases)}곳",
         "모두 75–105° / 측정 실패·미합침·곡률 반전 0곳",
         bool(angles) and not (bad_angles or angle_failures or increases or unjoined)),
        ("글자별 안전망", "—",
         f"겹침 유지 {kept}자 / 반지름 축소 {shrunk}자 / 원본 모양 {original_count}자(한글 {original_hangul}자) "
         f"(겹침·축소·모서리만·모서리만 축소·원본 "
         f"{stages['overlap']}·{stages['reduced']}·{stages['corners']}·{stages['reduced corners']}·{original_count}) / "
         f"첫 단계의 부분 합치기 {partial_merges}자 / 측정 실패 {unmeasured}자",
         "반지름 축소 ≤22자 / 원본 모양 ≤5자(한글 ≤2자) / 측정 실패 0자",
         shrunk <= 22 and original_count <= 5 and original_hangul <= 2 and not unmeasured),
        ("모서리 구역 밖 모양", "—", f"{fill[0]:.3f}단위 / 실패 {len(fill_failures)}곳",
         "≤3단위", not fill_failures),
    ]
    lines = ["| 기준 | 조사 값 | 지금 값 | 한도 | 판정 |", "|---|---|---|---|---|"]
    for i, (label, baseline, actual, limit, passed) in enumerate(rows, 1):
        line = f"| {i}. {label} | {baseline} | {actual} | {limit} | {'통과' if passed else '미달'} |"
        print(line, flush=True)
        lines.append(line)
    (out / "summary.md").write_text("\n".join(lines) + "\n")
    glyphs = {gn: {"char": rec["ch"], "hangul": rec.get("hangul", False),
                   "stage": rec.get("stage", rec["status"]), "reasons": rec.get("failures", {}),
                   "fill_witnesses": rec.get("fill_witnesses", {}),
                   "reduced_weights": rec.get("reduced_weights", [])}
              for gn, rec in sorted(results.items())}
    regular_corners = {
        gn: [{key: row[key] for key in ("ci", "k", "v", "r", "rt", "kind", "note")}
             for row in results[gn]["records"]
             if row["w"] == 400 and row["convex"] and row["note"] != "hidden" and row["r"] < 0.8 * row["rt"]]
        for gn in sorted(regular)
    }
    (out / "details.json").write_text(json.dumps(dict(outside=outside, twists=twists, flips=flips,
                                                      widths=widths, render_mismatches=render_mismatches,
                                                      fill=fill, fill_failures=fill_failures,
                                                      excluded_twists=excluded_twists, excluded_reports=excluded_reports,
                                                      latin_short=latin, regular_short=regular, regular_corners=regular_corners,
                                                      stages=stages, hangul_stages=hangul_stages,
                                                      glyphs=glyphs,
                                                      fallback={gn: info for gn, info in glyphs.items() if info["reasons"]},
                                                      bad_angles=bad_angles, angle_failures=angle_failures,
                                                      curve_reversals=increases, unjoined=unjoined),
                                                 indent=2, ensure_ascii=False))
    return all(row[-1] for row in rows)


def main():
    parser = argparse.ArgumentParser(description="몽돌 9마스터 표본 빌드와 합격 기준 검사")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="mongdol-", dir=args.out) as scratch:
        pipe.WORK = scratch
        run = "sample"
        directory, cohorts, others = select(run)
        pipe.cmd_prep(run)
        pipe.cmd_work(run, math.inf, worker_count())
        results = pipe.cmd_build(run)
        errors = [r for r in results.values() if r["status"] not in ("ok", "empty")]
        if errors:
            raise RuntimeError(f"{len(errors)} glyph builds failed: {errors[:8]}")
        shutil.copyfile(directory / "Test-VF.ttf", args.out / "mongdol-sample.ttf")
        return 0 if report(args.out, directory, cohorts, others, results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
