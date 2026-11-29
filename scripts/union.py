"""Fixed-topology overlap removal.

The 400 master is merged with skia-pathops.  Every output on-point is traced back
to the original (overlapping, but master-compatible) outline: either an original
on/implied point, or the intersection of two original segments, or a point at a
fixed parameter of one segment.  The same recipe is replayed on the 45 and 930
masters, so all masters share one point structure.
"""
import math

import pathops
from fontTools.pens.recordingPen import RecordingPen


def segments(contours):
    """contours: [[x,y,on],...] TrueType. Returns per contour list of segments
    (P0, Q or None, P1) with implied on-points made explicit, plus a map
    from (contour, original on index) -> segment start index."""
    out = []
    for c in contours:
        n = len(c)
        # rotate so that we start at an on point
        start = next((i for i in range(n) if c[i][2]), None)
        pts = []
        if start is None:  # all off: implied points everywhere
            for i in range(n):
                a, b = c[i], c[(i + 1) % n]
                pts.append(((a[0] + b[0]) / 2, (a[1] + b[1]) / 2, 1))
                pts.append((b[0], b[1], 0))
            pts = pts[-1:] + pts[:-1]
        else:
            seq = c[start:] + c[:start]
            for i, p in enumerate(seq):
                q = seq[(i + 1) % n]
                pts.append((p[0], p[1], p[2]))
                if not p[2] and not q[2]:
                    pts.append(((p[0] + q[0]) / 2, (p[1] + q[1]) / 2, 1))
        segs = []
        m = len(pts)
        i = next(i for i in range(m) if pts[i][2])
        k = 0
        while k < m:
            p0 = pts[(i + k) % m]
            nx = pts[(i + k + 1) % m]
            if nx[2]:
                segs.append(((p0[0], p0[1]), None, (nx[0], nx[1])))
                k += 1
            else:
                p1 = pts[(i + k + 2) % m]
                segs.append(((p0[0], p0[1]), (nx[0], nx[1]), (p1[0], p1[1])))
                k += 2
        out.append(segs)
    return out


def ev(seg, t):
    p0, q, p1 = seg
    if q is None:
        return (p0[0] + (p1[0] - p0[0]) * t, p0[1] + (p1[1] - p0[1]) * t)
    mt = 1 - t
    return (mt * mt * p0[0] + 2 * mt * t * q[0] + t * t * p1[0],
            mt * mt * p0[1] + 2 * mt * t * q[1] + t * t * p1[1])


def deriv(seg, t):
    p0, q, p1 = seg
    if q is None:
        return (p1[0] - p0[0], p1[1] - p0[1])
    return (2 * (1 - t) * (q[0] - p0[0]) + 2 * t * (p1[0] - q[0]),
            2 * (1 - t) * (q[1] - p0[1]) + 2 * t * (p1[1] - q[1]))


def project(seg, pt, lo=0.0, hi=1.0):
    best = None
    for i in range(41):
        t = lo + (hi - lo) * i / 40
        d = math.dist(ev(seg, t), pt)
        if best is None or d < best[0]:
            best = (d, t)
    t = best[1]
    for _ in range(30):
        p = ev(seg, t)
        d = deriv(seg, t)
        dd = d[0] * d[0] + d[1] * d[1]
        if dd < 1e-12:
            break
        t2 = t + ((pt[0] - p[0]) * d[0] + (pt[1] - p[1]) * d[1]) / dd
        t2 = min(hi, max(lo, t2))
        if abs(t2 - t) < 1e-12:
            t = t2
            break
        t = t2
    return t, math.dist(ev(seg, t), pt)


def intersect(sa, sb, ta, tb):
    """Newton on F(ta,tb) = A(ta) - B(tb) = 0 from initial guess."""
    for _ in range(60):
        pa, pb = ev(sa, ta), ev(sb, tb)
        fx, fy = pa[0] - pb[0], pa[1] - pb[1]
        if abs(fx) + abs(fy) < 1e-9:
            break
        da, db = deriv(sa, ta), deriv(sb, tb)
        # J = [da, -db]
        det = da[0] * (-db[1]) - (-db[0]) * da[1]
        if abs(det) < 1e-12:
            return None
        dta = (fx * (-db[1]) - (-db[0]) * fy) / det
        dtb = (da[0] * fy - da[1] * fx) / det
        ta -= dta
        tb -= dtb
    pa, pb = ev(sa, ta), ev(sb, tb)
    if math.dist(pa, pb) > 0.01:
        return None
    return ta, tb, pa


def to_path(contours):
    path = pathops.Path()
    pen = path.getPen()
    for c in contours:
        segs = segments([c])[0]
        pen.moveTo(segs[0][0])
        for p0, q, p1 in segs:
            if q is None:
                pen.lineTo(p1)
            else:
                pen.qCurveTo(q, p1)
        pen.closePath()
    return path


def pathops_union(contours):
    path = to_path(contours)
    path.simplify(fix_winding=True, keep_starting_points=False)
    rec = RecordingPen()
    path.draw(rec)
    out = []
    cur = None
    for op, args in rec.value:
        if op == "moveTo":
            cur = [("on", args[0])]
        elif op == "lineTo":
            cur.append(("on", args[0]))
        elif op == "qCurveTo":
            offs = list(args[:-1])
            last = args[-1]
            if last is None:  # all-off closed contour
                offs = list(args[:-1])
                cur = []
                k = len(offs)
                for i in range(k):
                    a, b = offs[i], offs[(i + 1) % k]
                    cur.append(("off", a))
                    cur.append(("on", ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)))
                continue
            for i, a in enumerate(offs):
                cur.append(("off", a))
                if i < len(offs) - 1:
                    b = offs[i + 1]
                    cur.append(("on", ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)))
            cur.append(("on", last))
        elif op == "curveTo":
            raise RuntimeError("cubic")
        elif op in ("closePath", "endPath"):
            if len(cur) > 1 and cur[-1][0] == "on" and math.dist(cur[-1][1], cur[0][1]) < 1e-6:
                cur.pop()
            out.append(cur)
            cur = None
    return out


def build_recipe(ref_contours, tol=0.05):
    """Trace a pathops union of ref_contours. Returns recipe or raises."""
    segs = segments(ref_contours)
    flat = [(ci, si, s) for ci, ss in enumerate(segs) for si, s in enumerate(ss)]
    out = pathops_union(ref_contours)
    recipe = []
    for oc in out:
        rc = []
        n = len(oc)
        for k, (kind, p) in enumerate(oc):
            if kind == "off":
                rc.append(("off",))
                continue
            # original segment start points
            hit = None
            for ci, si, s in flat:
                if math.dist(s[0], p) < tol:
                    hit = ("orig", ci, si)
                    break
            if hit is None:
                near = []
                for ci, si, s in flat:
                    t, d = project(s, p)
                    if d < 0.5:
                        near.append((d, ci, si, t))
                near.sort()
                found = None
                for a in range(len(near)):
                    for b in range(a + 1, len(near)):
                        _, ca, sa_i, ta = near[a]
                        _, cb, sb_i, tb = near[b]
                        sa, sb = segs[ca][sa_i], segs[cb][sb_i]
                        da, db = deriv(sa, ta), deriv(sb, tb)
                        cr = abs(da[0] * db[1] - da[1] * db[0]) / (math.hypot(*da) * math.hypot(*db) + 1e-12)
                        if cr < 0.02:
                            continue
                        r = intersect(sa, sb, ta, tb)
                        if r and math.dist(r[2], p) < 0.5:
                            found = ("x", ca, sa_i, cb, sb_i, r[0], r[1])
                            break
                    if found:
                        break
                if found is None and near:
                    _, ca, sa_i, ta = near[0]
                    found = ("t", ca, sa_i, ta)
                if found is None:
                    raise RuntimeError(f"untraceable point {p}")
                hit = found
            rc.append(hit)
        recipe.append(rc)
    return recipe, out


def on_point(step, segs):
    if step[0] == "orig":
        return segs[step[1]][step[2]][0], ()
    if step[0] == "t":
        return ev(segs[step[1]][step[2]], step[3]), ()
    _, ca, sa_i, cb, sb_i, ta, tb = step
    r = intersect(segs[ca][sa_i], segs[cb][sb_i], ta, tb)
    inr = lambda r: r is not None and -1e-6 <= r[0] <= 1 + 1e-6 and -1e-6 <= r[1] <= 1 + 1e-6
    if inr(r):
        return r[2], ()
    na, nb = len(segs[ca]), len(segs[cb])
    guess = r[2] if r is not None else ev(segs[ca][sa_i], ta)
    best = None
    for da in range(-2, 3):
        for db in range(-2, 3):
            sa = segs[ca][(sa_i + da) % na]
            sb = segs[cb][(sb_i + db) % nb]
            for t0a in (0.1, 0.5, 0.9):
                for t0b in (0.1, 0.5, 0.9):
                    rr = intersect(sa, sb, t0a, t0b)
                    if inr(rr):
                        d = math.dist(rr[2], guess)
                        if best is None or d < best[0]:
                            best = (d, rr[2], da, db)
    if best is not None:
        _, point, da, db = best
        return point, tuple((c, s, shift) for c, s, shift in ((ca, sa_i, da), (cb, sb_i, db)) if shift)
    if r is not None and -0.6 <= r[0] <= 1.6 and -0.6 <= r[1] <= 1.6:
        return r[2], ()
    raise RuntimeError("intersection lost")


def collapse_passed(recipe_contour, ons, k, slides, segs):
    n = len(recipe_contour)
    collapsed = False
    for contour, segment, shift in slides:
        count = len(segs[contour])
        passed = ({(segment + j) % count for j in range(1, shift + 1)} if shift > 0
                  else {(segment - j) % count for j in range(-shift)})
        for direction in (1, -1):
            for offset in range(1, n):
                j = (k + direction * offset) % n
                step = recipe_contour[j]
                if step[0] == "off":
                    continue
                if step[0] != "orig" or step[1] != contour or step[2] not in passed:
                    break
                ons[j] = ons[k]
                collapsed = True
    return collapsed


def carrier(a, b, segs_list, pa, pb):
    """Find which original segment (in this master) carries the quad from pa to pb."""
    best = None
    for ci, ss in enumerate(segs_list):
        for si, s in enumerate(ss):
            if s[1] is None:
                continue
            ta, da = project(s, pa)
            tb, db = project(s, pb)
            if da + db < (best[0] if best else 1.0):
                best = (da + db, s, ta, tb)
    return best


def replay(recipe, ref_out, contours, ref_segs=None):
    """Apply recipe to another master's contours. Returns [[x,y,on],...]."""
    segs = segments(contours)
    rsegs = ref_segs
    res = []
    collapsed = False
    for rc, ro in zip(recipe, ref_out):
        n = len(rc)
        ons, slid = {}, {}
        for k, step in enumerate(rc):
            if step[0] != "off":
                ons[k], slides = on_point(step, segs)
                if slides:
                    slid[k] = slides
        for k, slides in slid.items():
            collapsed |= collapse_passed(rc, ons, k, slides, segs)
        pts = []
        for k, step in enumerate(rc):
            if step[0] != "off":
                pts.append([ons[k][0], ons[k][1], 1])
            elif ons[(k - 1) % n] == ons[(k + 1) % n]:
                pts.append([*ons[(k - 1) % n], 0])
            else:
                # quad control: find carrier segment in ref master, use same indices here
                kp = (k - 1) % n
                kn = (k + 1) % n
                ref_pa, ref_pb = ro[kp][1], ro[kn][1]
                best = None
                for ci, ss in enumerate(rsegs):
                    for si, s in enumerate(ss):
                        if s[1] is None:
                            continue
                        ta, da = project(s, ref_pa)
                        tb, db = project(s, ref_pb)
                        # also control must match
                        if best is None or da + db < best[0]:
                            best = (da + db, ci, si)
                if best is None or best[0] > 1.0:
                    raise RuntimeError("quad carrier not found")
                s = segs[best[1]][best[2]]
                pa, pb = ons[kp], ons[kn]
                t0, _ = project(s, pa, -0.6, 1.6)
                t1, _ = project(s, pb, -0.6, 1.6)
                p0, q, p1 = s
                c = tuple((1 - t0) * (1 - t1) * p0[i] + ((1 - t0) * t1 + t0 * (1 - t1)) * q[i] + t0 * t1 * p1[i] for i in range(2))
                pts.append([c[0], c[1], 0])
        res.append(pts)
    return res, collapsed


def ref_points(ref_out):
    return [[[p[0], p[1], 1 if kind == "on" else 0] for kind, p in oc] for oc in ref_out]
