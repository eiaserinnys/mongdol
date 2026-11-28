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
import traceback
import unicodedata

from fontTools import subset
from fontTools.ttLib import TTFont
from fontTools.varLib import instancer

from common import PRET_VF, WEIGHTS, RONDS, WORK

V9_47 = "닭뷁쀍쌈쐐굵욺값쳇짧시삶꿻다람쥐헌바퀴에타고파한글둥근폰트몸꽃잎밟넋앉않읊핥왜외의흙볶됐뀄훑묶"
LATIN_EXTRA = "ÀÉÑÖÜßàéñöüçÇæÆøØœŒŁłđĐðÐþÞħıŋ€£¥©®°±×÷¶§•…–—‘’“”«»¿¡"
CFG = dict(mode="v7", source="merged", min_angle=30, square=True, r50=0.70, share="prop2",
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
_HANGUL_GLYPHS = None


def _init(run):
    global _FONTS, _HANGUL_GLYPHS
    d = rdir(run)
    _FONTS = {w: TTFont(f"{d}/pret-{w}.ttf") for w in WEIGHTS}
    with TTFont(PRET_VF) as source:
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
    from measure_helpers import curvature_changes
    from merge_fn import merge_glyph
    import rounding
    from round_safety import preserve_curvature, preserve_supported_contours
    ch, gn, kind = item
    rec = dict(ch=ch, gn=gn, kind=kind)
    preserve_turns = gn not in _HANGUL_GLYPHS
    try:
        orig = {w: glyph_points(_FONTS[w], gn) for w in WEIGHTS}
        rec["n_contours"] = len(orig[400])
        rec["n_points"] = sum(len(c) for c in orig[400])
        t0 = time.process_time()
        if len(orig[400]) == 0:
            rec.update(status="empty", t_merge=0, t_round=0)
            return rec
        m, status = merge_glyph(ch, orig, preserve_turns=preserve_turns)
        t1 = time.process_time()
        rec.update(t_merge=t1 - t0, merge_status=status, kept=m["kept"], unstable=m["unstable"],
                   final_err=m["final_err"], notes=[n for n in m["notes"] if n[0] != "xor"])
        masters = {w: m["contours"][w] for w in WEIGHTS}
        try:
            out, records, _ = rounding.round_glyph(masters, CFG)
            preserve_supported_contours(orig, out, records)
            if preserve_turns and curvature_changes(out[930, 100]) > curvature_changes(orig[930]):
                alternate, alternate_records, _ = rounding.round_glyph(masters, dict(CFG, only_skew_caps=True))
                preserve_supported_contours(orig, alternate, alternate_records)
                if curvature_changes(alternate[930, 100]) < curvature_changes(out[930, 100]):
                    out, records = alternate, alternate_records
                preserve_curvature(orig, out, records)
            rec.update(out=out, records=records, status="ok")
        except Exception as e:  # noqa
            rec.update(status="round_error", error=repr(e)[:300], tb=traceback.format_exc()[-800:])
        rec["t_round"] = time.process_time() - t1
    except Exception as e:  # noqa
        rec.update(status="merge_error", error=repr(e)[:300], tb=traceback.format_exc()[-800:])
    return rec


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


def set_glyph(font, gn, contours):
    from fontTools.ttLib.tables._g_l_y_f import Glyph, GlyphCoordinates
    from fontTools.ttLib.tables import ttProgram
    g = Glyph()
    g.numberOfContours = len(contours)
    coords, flags, ends = [], [], []
    for c in contours:
        for p in c:
            coords.append((int(round(p[0])), int(round(p[1]))))
            flags.append(1 if p[2] else 0)
        ends.append(len(coords) - 1)
    g.coordinates = GlyphCoordinates(coords)
    g.flags = bytearray(flags)
    g.endPtsOfContours = ends
    g.program = ttProgram.Program()
    g.program.fromBytecode(b"")
    font["glyf"][gn] = g
    g.recalcBounds(font["glyf"])
    adv, _ = font["hmtx"][gn]
    font["hmtx"][gn] = (adv, g.xMin if contours else 0)


def cmd_build(run):
    from fontTools import varLib
    from fontTools.designspaceLib import AxisDescriptor, DesignSpaceDocument, SourceDescriptor
    d = rdir(run)
    done = pickle.load(open(f"{d}/work.pkl", "rb"))
    t0 = time.time()
    ds = DesignSpaceDocument()
    for tag, name, mn, df, mx in (("wght", "Weight", 45, 400, 930), ("ROND", "Roundness", 0, 0, 100)):
        a = AxisDescriptor()
        a.tag, a.name, a.minimum, a.default, a.maximum = tag, name, mn, df, mx
        ds.addAxis(a)
    for w in WEIGHTS:
        for rond in RONDS:
            f = TTFont(f"{d}/pret-{w}.ttf")
            for t in ("STAT", "GPOS", "GSUB", "GDEF", "hdmx", "LTSH", "VDMX", "kern"):
                if t in f:
                    del f[t]
            for gn, rec in done.items():
                if rec.get("status") == "ok":
                    set_glyph(f, gn, rec["out"][(w, rond)])
            path = f"{d}/master-{w}-{rond}.ttf"
            f.save(path)
            s = SourceDescriptor()
            s.path = path
            s.location = {"Weight": w, "Roundness": rond}
            ds.addSource(s)
    ds.write(f"{d}/build.designspace")
    t1 = time.time()
    vf, _, _ = varLib.build(ds)
    vf["fvar"].instances = []
    vf.save(f"{d}/Test-VF.ttf")
    t2 = time.time()
    print("build masters sec", round(t1 - t0, 1), "varLib sec", round(t2 - t1, 1), "size", os.path.getsize(f"{d}/Test-VF.ttf"))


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
