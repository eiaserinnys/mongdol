"""Scale test of the #1959 v9 method on many glyphs (Pretendard latin rounded too).

usage:
  pipe.py select <run> <n_hangul> [--v9]     choose glyphs (seed 1969) -> build/<run>/sel.json
  pipe.py prep <run>                         subset + static instances 45/400/930
  pipe.py work <run> <budget_sec> [procs]    overlap merge + rounding, resumable, <= procs workers
  pipe.py build <run>                        9 masters + varLib VF
"""
import json
import os
import pickle
import random
import sys
import time
import unicodedata

from fontTools import subset
from fontTools.ttLib import TTFont
from fontTools.varLib import instancer

from common import AXIS_LIMITS, MIN_CORNER_ANGLE, PRET_VF, WEIGHTS, RONDS, WORK

V9_47 = "닭뷁쀍쌈쐐굵욺값쳇짧시삶꿻다람쥐헌바퀴에타고파한글둥근폰트몸꽃잎밟넋앉않읊핥왜외의흙볶됐뀄훑묶"
LATIN_EXTRA = "ÀÉÑÖÜßàéñöüçÇæÆøØœŒŁłđĐðÐþÞħıŋ€£¥©®°±×÷¶§•…–—‘’“”«»¿¡"
CFG = dict(mode="v7", source="merged", min_angle=MIN_CORNER_ANGLE, square=True, r50=0.70, share="prop2",
           junction=True, vis_inside_only=True, end_edge_t=True, ronds=RONDS)


def rdir(run):
    d = f"{WORK}/build/{run}"
    os.makedirs(d, exist_ok=True)
    return d


def glyph_points(font, gn):
    g = font["glyf"][gn]
    coords, ends, flags = g.getCoordinates(font["glyf"])
    out, s = [], 0
    for e in ends:
        out.append([[coords[i][0], coords[i][1], flags[i] & 1] for i in range(s, e + 1)])
        s = e + 1
    return out


def cmd_select(run, n, v9):
    f = TTFont(PRET_VF)
    cmap = f.getBestCmap()
    glyf = f["glyf"]
    if v9:
        hangul = list(dict.fromkeys(ch for ch in V9_47 if "가" <= ch <= "힣"))
    else:
        rng = random.Random(1969)
        hangul = [chr(c) for c in sorted(rng.sample(range(0xAC00, 0xD7A4), n))]
    latin = [chr(c) for c in range(0x21, 0x7F)] + list(LATIN_EXTRA)
    items, skipped = [], []
    for ch in hangul + latin:
        gn = cmap.get(ord(ch))
        if gn is None:
            skipped.append((ch, "no cmap"))
            continue
        if glyf[gn].isComposite():
            skipped.append((ch, "composite " + "+".join(c.glyphName for c in glyf[gn].components)))
            continue
        items.append((ch, gn, "hangul" if "가" <= ch <= "힣" else "latin"))
    json.dump(dict(items=items, skipped=skipped), open(f"{rdir(run)}/sel.json", "w"), ensure_ascii=False)
    print("selected", len(items), "hangul", sum(1 for i in items if i[2] == "hangul"),
          "latin", sum(1 for i in items if i[2] == "latin"), "skipped", skipped)


def cmd_prep(run):
    d = rdir(run)
    sel = json.load(open(f"{d}/sel.json"))
    t0 = time.time()
    base = TTFont(PRET_VF)
    opts = subset.Options()
    opts.layout_features = []
    opts.name_IDs = ["*"]
    opts.notdef_outline = True
    opts.glyph_names = True
    sub = subset.Subsetter(opts)
    sub.populate(glyphs=[i[1] for i in sel["items"]] + ["space"], text="".join(c for c, _ in sel["skipped"]))
    sub.subset(base)
    for t in ("GPOS", "GSUB", "GDEF"):
        if t in base:
            del base[t]
    base.save(f"{d}/sub-VF.ttf")
    for w in WEIGHTS:
        inst = instancer.instantiateVariableFont(TTFont(f"{d}/sub-VF.ttf"), {"wght": w})
        inst.save(f"{d}/pret-{w}.ttf")
    print("prep sec", round(time.time() - t0, 1))


_FONTS = None
_SHARP_RASTER = None
_HANGUL_GLYPHS = None


def _init(run):
    load_rounding_fonts(rdir(run), PRET_VF)


def load_rounding_fonts(directory, source_path):
    global _FONTS, _SHARP_RASTER, _HANGUL_GLYPHS
    from render import SharpRaster

    _FONTS = {w: TTFont(f"{directory}/pret-{w}.ttf") for w in WEIGHTS}
    _SHARP_RASTER = SharpRaster(str(source_path))

    with TTFont(source_path) as source:
        cmap = source.getBestCmap()
        glyf = source["glyf"]
        hangul = {name for cp, name in cmap.items() if unicodedata.name(chr(cp), "").startswith("HANGUL ")}
        other = set(cmap.values()) - hangul

        def components(names):
            found = set()
            pending = list(names)
            while pending:
                name = pending.pop()
                if name not in found:
                    found.add(name)
                    if glyf[name].isComposite():
                        pending.extend(part.glyphName for part in glyf[name].components)
            return found

        _HANGUL_GLYPHS = hangul | (components(hangul) - components(other))


def _one(item):
    from merge_fn import merge_glyph
    from outline_checks import SHARP_WEIGHTS
    from round_safety import round_with_safety

    ch, gn, kind = item
    source = {w: glyph_points(font, gn) for w, font in _FONTS.items()}
    if not source[400]:
        return dict(ch=ch, gn=gn, kind=kind, status="empty", records=[])
    preserve_turns = gn not in _HANGUL_GLYPHS
    t0 = time.process_time()
    upem = _FONTS[400]["head"].unitsPerEm
    advances = {w: font["hmtx"][gn][0] for w, font in _FONTS.items()}
    matches = _SHARP_RASTER.glyph_check(gn, advances, upem, SHARP_WEIGHTS)
    out, rows, stage, failures, metadata = round_with_safety(
        source, lambda: merge_glyph(ch, gn, source, preserve_turns=preserve_turns),
        CFG, upem, preserve_turns, matches,
    )
    return dict(ch=ch, gn=gn, kind=kind, status="ok", out=out, records=rows,
                hangul=not preserve_turns, stage=stage, failures=failures,
                seconds=time.process_time() - t0, **metadata)


def cmd_work(run, budget, procs):
    from multiprocessing import Pool
    d = rdir(run)
    sel = json.load(open(f"{d}/sel.json"))
    done_path = f"{d}/work.pkl"
    done = pickle.load(open(done_path, "rb")) if os.path.exists(done_path) else {}
    todo = [tuple(i) for i in sel["items"] if i[1] not in done]
    print("todo", len(todo), "done", len(done))
    t0 = time.time()
    with Pool(procs, initializer=_init, initargs=(run,)) as pool:
        for rec in pool.imap_unordered(_one, todo):
            rec["wall_order"] = time.time() - t0
            done[rec["gn"]] = rec
            if time.time() - t0 > budget:
                print("budget reached")
                pool.terminate()
                break
    pickle.dump(done, open(done_path, "wb"))
    left = sum(1 for i in sel["items"] if i[1] not in done)
    print("done", len(done), "left", len(left) if isinstance(left, list) else left, "wall", round(time.time() - t0, 1))


def set_glyph(font, gn, contours, overlap):
    from outline_checks import outline_glyph

    g = outline_glyph(contours, overlap)
    font["glyf"][gn] = g
    g.recalcBounds(font["glyf"])
    adv, _ = font["hmtx"][gn]
    font["hmtx"][gn] = (adv, g.xMin if contours else 0)


def repair_composites(run, masters, results):
    from fill_shape import FILL_TOLERANCE, FillComparison
    from pathops import PathOpsError

    glyphs = masters[400, 0]["glyf"]
    composites = sorted(
        (name for name in glyphs.keys() if glyphs[name].isComposite()),
        key=lambda name: glyphs[name].getCompositeMaxpValues(glyphs).maxComponentDepth,
    )
    if not composites:
        return
    _init(run)
    chars = {name: chr(cp) for cp, name in _FONTS[400].getBestCmap().items()}

    def needs_own_outline(name):
        for weight in WEIGHTS:
            source = glyph_points(_FONTS[weight], name)
            if not source:
                continue
            comparison = FillComparison(source, weight)
            for rond in RONDS:
                if rond and comparison.deviation(glyph_points(masters[weight, rond], name))[1] > FILL_TOLERANCE:
                    return True
        return False

    for name in composites:
        try:
            needs_repair = needs_own_outline(name)
        except PathOpsError:
            needs_repair = True
        if needs_repair:
            record = _one((chars.get(name, ""), name, "component"))
            if record["status"] == "ok":
                results[name] = record
                for loc, font in masters.items():
                    set_glyph(font, name, record["out"][loc], record["stage"] != "merged")


def cmd_build(run):
    from fontTools import varLib
    from fontTools.designspaceLib import AxisDescriptor, DesignSpaceDocument, SourceDescriptor
    d = rdir(run)
    done = pickle.load(open(f"{d}/work.pkl", "rb"))
    t0 = time.time()
    ds = DesignSpaceDocument()
    for tag, name in (("wght", "Weight"), ("ROND", "Roundness")):
        mn, df, mx = AXIS_LIMITS[tag]
        a = AxisDescriptor()
        a.tag, a.name, a.minimum, a.default, a.maximum = tag, name, mn, df, mx
        ds.addAxis(a)
    masters = {(w, rond): TTFont(f"{d}/pret-{w}.ttf") for w in WEIGHTS for rond in RONDS}
    for (w, rond), font in masters.items():
        for table in ("STAT", "GPOS", "GSUB", "GDEF", "hdmx", "LTSH", "VDMX", "kern"):
            if table in font:
                del font[table]
        for gn, rec in done.items():
            if rec.get("status") == "ok":
                set_glyph(font, gn, rec["out"][w, rond], rec["stage"] != "merged")

    repair_composites(run, masters, done)
    for (w, rond), font in masters.items():
        path = f"{d}/master-{w}-{rond}.ttf"
        font.save(path)
        font.close()
        source = SourceDescriptor()
        source.path = path
        source.location = {"Weight": w, "Roundness": rond}
        ds.addSource(source)
    ds.write(f"{d}/build.designspace")
    t1 = time.time()
    vf, _, _ = varLib.build(ds)
    from seam_gvar import install_variations
    install_variations(vf, ((gn, rec.get("out")) for gn, rec in done.items()))
    vf["fvar"].instances = []
    vf.save(f"{d}/Test-VF.ttf")
    t2 = time.time()
    print("build masters sec", round(t1 - t0, 1), "varLib sec", round(t2 - t1, 1), "size", os.path.getsize(f"{d}/Test-VF.ttf"))
    return done


if __name__ == "__main__":
    c = sys.argv[1]
    run = sys.argv[2]
    if c == "select":
        cmd_select(run, int(sys.argv[3]) if len(sys.argv) > 3 and sys.argv[3] != "--v9" else 0, "--v9" in sys.argv)
    elif c == "prep":
        cmd_prep(run)
    elif c == "work":
        cmd_work(run, float(sys.argv[3]), int(sys.argv[4]) if len(sys.argv) > 4 else 2)
    elif c == "build":
        cmd_build(run)
