import argparse
import json
import math
import pickle
import random
import subprocess
import sys
import tempfile
import unicodedata
from pathlib import Path

import numpy as np
from fontTools.ttLib import TTFont
from fontTools.varLib.instancer import instantiateVariableFont

import pipe
from common import PRET_VF, RONDS, WEIGHTS
from measure_helpers import curvature_changes, end_angle, outside_distance, sarea, self_intersects
from render import labeled, render_text, stack, to_img
from stroke_ends import is_stroke_end

FLAWS = "쌈짧쳇삶꿻뷁쀍깃놋깩롰샲곬쪬sea&P"
MIXED = "몽돌 Mongdol 다람쥐 헌 쳇바퀴에 타고파 2026!"
MIDPOINTS = ((200, 100), (650, 100), (400, 50), (650, 50), (200, 50), (930, 75), (45, 25))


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
    for name in names:
        rows = {(r["ci"], r["k"]): r for r in results[name]["records"] if r["w"] == w}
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
    return short30, short80, sum(ends) / len(ends) if ends else 0


def stroke_metrics(results, names, original):
    angles, increases, unjoined = [], [], []
    for name in sorted(names):
        result = results[name]
        rows = {(r["ci"], r["k"]): r for r in result["records"] if r["w"] == 930}
        for key, row in rows.items():
            partner = rows.get((key[0], row["next_k"]))
            if partner and is_stroke_end(row, partner):
                angles.append((name, end_angle(row["enter"], partner["exit"])))
                if row["skewed"] and not row["capped"]:
                    unjoined.append((name, row["v"]))
        before = curvature_changes(pipe.glyph_points(original, name))
        after = curvature_changes(result["out"][(930, 100)])
        if after > before:
            increases.append((name, before, after))
    bad = [(name, round(angle, 2)) for name, angle in angles if not 75 <= angle <= 105]
    return angles, bad, increases, unjoined


def inspect_fonts(directory, names, chars):
    outside = (0.0, None)
    twists, flips = [], []
    for w in WEIGHTS:
        with TTFont(directory / f"pret-{w}.ttf") as original:
            originals = {name: pipe.glyph_points(original, name) for name in names}
        for rond in RONDS:
            with TTFont(directory / f"master-{w}-{rond}.ttf") as rounded:
                for name in names:
                    outlines = pipe.glyph_points(rounded, name)
                    if rond:
                        distance = outside_distance(originals[name], outlines)
                        if distance > outside[0]:
                            outside = (distance, (name, w, rond))
                    twists.extend((name, w, rond, i) for i, c in enumerate(outlines) if self_intersects(c))
    vf = directory / "Test-VF.ttf"
    for w, rond in MIDPOINTS:
        before = instantiateVariableFont(TTFont(vf), {"wght": w, "ROND": 0})
        after = instantiateVariableFont(TTFont(vf), {"wght": w, "ROND": rond})
        try:
            for name in names:
                for i, (a, b) in enumerate(zip(pipe.glyph_points(before, name), pipe.glyph_points(after, name))):
                    area = sarea(a)
                    if abs(area) > 50 and area * sarea(b) < 0:
                        flips.append((name, w, rond, i))
                    if self_intersects(b):
                        twists.append((name, w, rond, i))
        finally:
            before.close()
            after.close()
    pixels, max_diff = 0, 0
    for w in WEIGHTS:
        for ch in chars:
            orig = render_text(PRET_VF, ch, 160, w).astype(np.int16)
            new = render_text(str(vf), ch, 160, w, 0).astype(np.int16)
            width = max(orig.shape[1], new.shape[1])
            diff = abs(np.pad(orig, ((0, 0), (0, width - orig.shape[1])))
                       - np.pad(new, ((0, 0), (0, width - new.shape[1]))))
            pixels += np.count_nonzero(diff > 128)
            max_diff = max(max_diff, int(diff.max()))
    return outside, twists, flips, pixels, max_diff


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
    short30, short80, ends = corner_metrics(results, hangul, 930)
    thin = len(corner_metrics(results, hangul, 45)[1])
    regular = len(corner_metrics(results, hangul, 400)[1])
    latin = len(corner_metrics(results, cohorts["latin"], 930)[1])
    minima = {name: short80.get(name, 1) for name in hangul}
    worst = "".join(results[gn]["ch"] for gn in sorted(minima, key=lambda gn: (minima[gn], gn))[:24])
    specimens(vf, out, worst, others)
    command = [sys.executable, "-m", "fontTools.varLib.interpolatable", "--json"]
    command.extend(str(directory / f"master-{w}-{r}.ttf") for w in WEIGHTS for r in RONDS)
    interpolatable = subprocess.run(command, capture_output=True, text=True, timeout=300)
    (out / "interpolatable.txt").write_text(interpolatable.stdout + interpolatable.stderr)
    try:
        problems = json.loads(interpolatable.stdout)
        warnings = sum(len(entries) for entries in problems.values())
    except (ValueError, AttributeError):
        warnings = None
    with TTFont(directory / "pret-930.ttf") as original:
        angles, bad_angles, increases, unjoined = stroke_metrics(results, cohorts["latin"], original)
    with TTFont(vf) as font:
        cmap = font.getBestCmap()
        chars = sorted({chr(cp) for cp, gn in cmap.items() if gn in results or font["glyf"][gn].isComposite()})
        names = sorted(set(results) | {cmap[ord(ch)] for ch in chars})
    outside, twists, flips, pixels, max_diff = inspect_fonts(directory, names, chars)
    min_angle = min((angle for _, angle in angles), default=math.nan)
    max_angle = max((angle for _, angle in angles), default=math.nan)
    rows = [
        ("한글 30% 미만", "182자", f"{len(short30)}자", "≤40자", len(short30) <= 40),
        ("한글 80% 미만", "285자", f"{len(short80)}자", "≤160자", len(short80) <= 160),
        ("한글 45·400", "50·24자", f"{thin}·{regular}자", "≤50·24자", thin <= 50 and regular <= 24),
        ("한글 반원", "96.2%", f"{ends:.2%}", "≥97%", ends >= 0.97),
        ("라틴 80% 미만", "19자", f"{latin}자", "≤5자", latin <= 5),
        ("원본 밖 거리", "s 0.155 / e 0.037단위", f"{outside[0]:.3f}단위", "≤3단위", outside[0] <= 3),
        ("꼬임·뒤집힘", "중간 인스턴스 28·0건", f"{len(twists)}·{len(flips)}건", "0·0건", not (twists or flips)),
        ("보간 보고", "1건", f"{warnings if warnings is not None else '집계 실패'} (종료 {interpolatable.returncode})", "0건",
         warnings == 0 and interpolatable.returncode == 0 and not interpolatable.stderr.strip()),
        ("ROND 0 화소", "0개 (최대 127)", f"{pixels}개 (최대 {max_diff})", "차이 >128인 화소 0개", pixels == 0),
        ("라틴 접점·곡률", "s 137–138° / e 49.57° / a 42.87°",
         f"{min_angle:.2f}–{max_angle:.2f}° / 각도 초과 {len(bad_angles)}곳 / 미합침 {len(unjoined)}곳 / 곡률 증가 {len(increases)}자",
         "모두 75–105° / 미합침 0곳 / 곡률 증가 0자", bool(angles) and not (bad_angles or increases or unjoined)),
    ]
    lines = ["| 기준 | 조사 값 | 지금 값 | 한도 | 판정 |", "|---|---|---|---|---|"]
    for i, (label, baseline, actual, limit, passed) in enumerate(rows, 1):
        line = f"| {i}. {label} | {baseline} | {actual} | {limit} | {'통과' if passed else '미달'} |"
        print(line, flush=True)
        lines.append(line)
    (out / "summary.md").write_text("\n".join(lines) + "\n")
    (out / "details.json").write_text(json.dumps(dict(outside=outside, twists=twists, flips=flips,
                                                      bad_angles=bad_angles, curvature_increases=increases, unjoined=unjoined),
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
        pipe.cmd_work(run, math.inf, 2)
        with (directory / "work.pkl").open("rb") as data:
            results = pickle.load(data)
        errors = [r for r in results.values() if r["status"] not in ("ok", "empty")]
        if errors:
            raise RuntimeError(f"{len(errors)} glyph builds failed: {errors[:8]}")
        pipe.cmd_build(run)
        return 0 if report(args.out, directory, cohorts, others, results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
