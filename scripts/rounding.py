"""Corner rounding for TrueType contours with one point structure across masters.

Input: {w: [[ [x,y,on], ... ], ...]} for w in WEIGHTS (identical structure).
Output: {(w, rond): contours}, records (per corner per master) for metrics.
"""
import math
import statistics as st

from geom import flatten_points, ray_exit, ttf_to_points, unit, winding

# Allo measurements (opsz14 masters, ROND100), mapped to Pretendard weights
ALLO_CORNER_RATIO = {45: 0.709, 400: 0.768, 930: 0.885}   # outer 90deg corner extent / t
ALLO_END_RATIO = 0.5                                        # stroke end: semicircle
ALLO_R50 = 0.70                                             # extent at ROND50 / ROND100
SQUIRCLE_SCALE = 0.761
MIN_THICK = True  # off-point distance from tangent-line crossing vs circle (Allo k=0.739 cubic)


def explicit(c):
    """Insert implied on-points."""
    n = len(c)
    out = []
    for i in range(n):
        p, q = c[i], c[(i + 1) % n]
        out.append([p[0], p[1], p[2]])
        if not p[2] and not q[2]:
            out.append([(p[0] + q[0]) / 2, (p[1] + q[1]) / 2, 1])
    if not any(p[2] for p in out):
        raise RuntimeError("no on points")
    return out


def qev(p0, q, p1, t):
    mt = 1 - t
    return (mt * mt * p0[0] + 2 * mt * t * q[0] + t * t * p1[0],
            mt * mt * p0[1] + 2 * mt * t * q[1] + t * t * p1[1])


def qder(p0, q, p1, t):
    return (2 * (1 - t) * (q[0] - p0[0]) + 2 * t * (p1[0] - q[0]),
            2 * (1 - t) * (q[1] - p0[1]) + 2 * t * (p1[1] - q[1]))


def blossom(p0, q, p1, a, b):
    return tuple((1 - a) * (1 - b) * p0[i] + ((1 - a) * b + a * (1 - b)) * q[i] + a * b * p1[i] for i in range(2))


def param_at_chord(p0, q, p1, e, from_end):
    """Parameter u such that chord from the end (u=1 if from_end else u=0) is e."""
    end = p1 if from_end else p0
    lo, hi = (0.0, 1.0)
    # chord distance is monotone along a quad without inflection (always true)
    for _ in range(50):
        mid = (lo + hi) / 2
        d = math.dist(qev(p0, q, p1, mid), end)
        if from_end:
            # u near 1 -> small d
            if d > e:
                lo = mid
            else:
                hi = mid
        else:
            if d > e:
                hi = mid
            else:
                lo = mid
    return (lo + hi) / 2


class Contour:
    """Explicit-on contour; segments between consecutive on points."""

    def __init__(self, pts):
        self.pts = pts
        self.on_idx = [i for i, p in enumerate(pts) if p[2]]

    def seg_after(self, k):
        """segment from on point k (index into on_idx) to next on point."""
        n = len(self.pts)
        i = self.on_idx[k]
        j = (i + 1) % n
        if self.pts[j][2]:
            return (self.pts[i][:2], None, self.pts[j][:2])
        return (self.pts[i][:2], self.pts[j][:2], self.pts[(j + 1) % n][:2])

    def seg_before(self, k):
        return self.seg_after((k - 1) % len(self.on_idx))


def seg_len(s):
    p0, q, p1 = s
    if q is None:
        return math.dist(p0, p1)
    L = 0
    prev = p0
    for i in range(1, 11):
        p = qev(p0, q, p1, i / 10)
        L += math.dist(prev, p)
        prev = p
    return L


def tangent_in(s):
    p0, q, p1 = s
    return unit(p1[0] - (q or p0)[0], p1[1] - (q or p0)[1])


def tangent_out(s):
    p0, q, p1 = s
    t = q or p1
    return unit(t[0] - p0[0], t[1] - p0[1])


def seg_point_normal(s, t):
    p0, q, p1 = s
    if q is None:
        p = (p0[0] + (p1[0] - p0[0]) * t, p0[1] + (p1[1] - p0[1]) * t)
        d = unit(p1[0] - p0[0], p1[1] - p0[1])
    else:
        p = qev(p0, q, p1, t)
        d = unit(*qder(p0, q, p1, t))
    return p, d


def thickness(s, polys):
    vals = []
    for t in (0.3, 0.5, 0.7):
        p, d = seg_point_normal(s, t)
        best = None
        for nx, ny in ((-d[1], d[0]), (d[1], -d[0])):
            r = ray_exit(polys, p[0], p[1], nx, ny)
            if r is not None:
                best = r if best is None else min(best, r)
        if best is not None:
            vals.append(best)
    return (min(vals) if MIN_THICK else st.median(vals)) if vals else None


def contour_polys(c):
    pts = [(p[0], p[1], ("line" if p[2] else None)) for p in c]
    # convert TrueType on/off into UFO style point types
    out = []
    n = len(c)
    for i, p in enumerate(c):
        prev = c[(i - 1) % n]
        if p[2]:
            out.append((p[0], p[1], "line" if prev[2] else "qcurve"))
        else:
            out.append((p[0], p[1], None))
    return flatten_points([out])


def all_polys(contours):
    polys = []
    for c in contours:
        polys += contour_polys(c)
    return polys


def analyse_master(contours, cfg, w):
    """Per corner data for one master. contours already explicit."""
    polys = all_polys(contours)
    cpolys = [contour_polys(c) for c in contours]
    info = []
    for ci, c in enumerate(contours):
        C = Contour(c)
        m = len(C.on_idx)
        rows = []
        segs_c = [C.seg_after(k) for k in range(m)]
        degen = [math.dist(sg[0], sg[2]) < 1e-6 and (sg[1] is None or math.dist(sg[0], sg[1]) < 1e-6) for sg in segs_c]
        # runs of coincident vertices joined by zero-length segments
        run_id = list(range(m))
        if not all(degen):
            start = next(k for k in range(m) if not degen[(k - 1) % m])
            cur = start
            for step in range(m):
                k = (start + step) % m
                if step > 0 and degen[(k - 1) % m]:
                    run_id[k] = cur
                else:
                    cur = k
                    run_id[k] = k
        for k in range(m):
            v = C.pts[C.on_idx[k]][:2]
            if all(degen):
                rows.append(None)
                continue
            kin = (k - 1) % m
            while degen[kin]:
                kin = (kin - 1) % m
            kout = k
            while degen[kout]:
                kout = (kout + 1) % m
            sin = segs_c[kin]
            sout = segs_c[kout]
            d1 = tangent_in(sin)
            d2 = tangent_out(sout)
            cosang = max(-1, min(1, d1[0] * d2[0] + d1[1] * d2[1]))
            ang = math.degrees(math.acos(cosang))
            bis = unit(-d1[0] + d2[0], -d1[1] + d2[1])
            if bis == (0.0, 0.0):
                bis = (-d1[1], d1[0])
            pin = (v[0] + 2 * bis[0], v[1] + 2 * bis[1])
            pout = (v[0] - 2 * bis[0], v[1] - 2 * bis[1])
            convex = winding(polys, *pin) != 0 and winding(polys, *pout) == 0
            # convex w.r.t. this contour's own fill (for kept overlaps)
            own_convex = winding(cpolys[ci], *pin) != 0
            rows.append(dict(k=k, v=v, ang=ang, d1=d1, d2=d2, convex=convex, own_convex=own_convex, run=run_id[k],
                             sin=sin, sout=sout, len_in=seg_len(sin), len_out=seg_len(sout)))
        for r in rows:
            if r is None or r["ang"] < cfg["min_angle"]:
                continue
            r["t_in"] = thickness(r["sin"], polys)
            r["t_out"] = thickness(r["sout"], polys)
        info.append(rows)
    return info, polys, cpolys


def others_winding(cpolys, ci, x, y):
    return sum(winding(p, x, y) for j, p in enumerate(cpolys) if j != ci)


def build_arc(r, e_in, e_out, square):
    """Return (A_in, K1, K2, A_out, u_in, u_out) for corner row r in one master."""
    sin, sout = r["sin"], r["sout"]
    v = r["v"]
    if sin[1] is None:
        d1 = r["d1"]
        A_in = (v[0] - d1[0] * e_in, v[1] - d1[1] * e_in)
        u_in = None
    else:
        u_in = param_at_chord(*sin, e_in, True)
        A_in = qev(*sin, u_in)
        d1 = unit(*qder(*sin, u_in))
    if sout[1] is None:
        d2 = r["d2"]
        A_out = (v[0] + d2[0] * e_out, v[1] + d2[1] * e_out)
        u_out = None
    else:
        u_out = param_at_chord(*sout, e_out, False)
        A_out = qev(*sout, u_out)
        d2 = unit(*qder(*sout, u_out))
    # crossing of tangent lines
    den = d1[0] * d2[1] - d1[1] * d2[0]
    X = v
    if abs(den) > 1e-6:
        s = ((A_out[0] - A_in[0]) * d2[1] - (A_out[1] - A_in[1]) * d2[0]) / den
        Xc = (A_in[0] + d1[0] * s, A_in[1] + d1[1] * s)
        if s > 0 and math.dist(Xc, v) < 3 * max(e_in, e_out, 1):
            X = Xc
    theta = math.radians(max(1e-3, min(179.0, math.degrees(math.acos(max(-1, min(1, d1[0] * d2[0] + d1[1] * d2[1])))))))
    f_c = math.tan(theta / 4) / math.tan(theta / 2)
    f = 1 - SQUIRCLE_SCALE * (1 - f_c) if square else f_c
    s1 = math.dist(A_in, X)
    s2 = math.dist(X, A_out)
    K1 = (A_in[0] + d1[0] * s1 * f, A_in[1] + d1[1] * s1 * f)
    K2 = (A_out[0] - d2[0] * s2 * f, A_out[1] - d2[1] * s2 * f)
    return A_in, K1, K2, A_out, u_in, u_out


def cut_samples(r, arc):
    """Points inside the region removed by the arc (between corner and arc)."""
    v = r["v"]
    A_in, K1, K2, A_out = arc[:4]
    M = ((K1[0] + K2[0]) / 2, (K1[1] + K2[1]) / 2)
    arcpts = [qev(A_in, K1, M, t) for t in (0.3, 0.6)] + [M] + [qev(M, K2, A_out, t) for t in (0.4, 0.7)]
    pts = []
    for a in arcpts:
        for fr in (0.3, 0.6, 0.9):
            pts.append((v[0] + (a[0] - v[0]) * fr, v[1] + (a[1] - v[1]) * fr))
    return pts


def round_glyph(masters, cfg):
    """masters: {w: contours (TrueType [x,y,on])}. Returns outputs, records."""
    W = sorted(masters)
    ex = {w: [explicit(c) for c in masters[w]] for w in W}
    n_on = [[sum(1 for p in c if p[2]) for c in ex[w]] for w in W]
    assert all(x == n_on[0] for x in n_on), "structure mismatch"
    A = {}
    for w in W:
        A[w] = analyse_master(ex[w], cfg, w)
    # global corner decision: corner in any master
    # candidates per master; within a run of coincident vertices only one index is the corner
    cand = {w: [[(r is not None and r["ang"] >= cfg["min_angle"] and r["ang"] < cfg.get("max_angle", 181) and (r["convex"] or r["own_convex"]))
                 for r in A[w][0][ci]] for ci in range(len(ex[w]))] for w in W}
    active = {w: [[False] * n_on[0][ci] for ci in range(len(ex[w]))] for w in W}
    corner = []
    for ci in range(len(ex[W[0]])):
        cnt = [sum(cand[w][ci][k] for w in W) for k in range(n_on[0][ci])]
        for w in W:
            runs = {}
            for k, r in enumerate(A[w][0][ci]):
                if r is not None and cand[w][ci][k]:
                    runs.setdefault(r["run"], []).append(k)
            for rid, ks in runs.items():
                best = max(ks, key=lambda k: (cnt[k], k))
                active[w][ci][best] = True
        corner.append([any(active[w][ci][k] for w in W) for k in range(n_on[0][ci])])
    # 1st-round method: global radius per weight from median stem
    if cfg["mode"] == "v6":
        med = {}
        for w in W:
            ts = []
            for rows in A[w][0]:
                for r in rows:
                    if r and "t_in" in r:
                        for t in (r["t_in"], r["t_out"]):
                            if t:
                                ts.append(t)
            med[w] = st.median(ts)
    out = {}
    records = []
    for w in W:
        info, polys, cpolys = A[w]
        for rond in cfg["ronds"]:
            scale = 0 if rond == 0 else (1.0 if rond == 100 else cfg["r50"] if rond == 50 else rond / 100)
            # desired extents
            want = {}
            for ci, rows in enumerate(info):
                for k, r in enumerate(rows):
                    if not corner[ci][k] or r is None or not active[w][ci][k]:
                        continue
                    if r["ang"] < 1:
                        want[(ci, k)] = dict(e=0.0, kind="flat", t=None, rt=0.0)
                        continue
                    ts = [t for t in (r.get("t_in"), r.get("t_out")) if t]
                    t = min(ts) if ts else None
                    tan_half = math.tan(math.radians(min(r["ang"], 170)) / 2)
                    if cfg["mode"] == "v6":
                        rt = med[w] / 2 * cfg["v6_coef"]
                        kind = "v6"
                    else:
                        # end-type: an adjacent edge shared with another convex corner, length <= 1.3 t
                        kind = "corner"
                        if t:
                            for side, L in (("in", r["len_in"]), ("out", r["len_out"])):
                                nk = (k - 1) % len(rows) if side == "in" else (k + 1) % len(rows)
                                nr = rows[nk]
                                if nr is not None and corner[ci][nk] and L <= 1.3 * t:
                                    kind = "end"
                        ratio = ALLO_END_RATIO if kind == "end" else ALLO_CORNER_RATIO[w]
                        rt = ratio * t if t else 0.0
                        if kind == "end":
                            # a semicircle needs e = L/2 of the end edge; allow up to it
                            pass
                    want[(ci, k)] = dict(e=rt * tan_half * scale, kind=kind, t=t, rt=rt * scale, tan_half=tan_half)
            # paths along the contour from each corner to the next stop vertex
            paths = {}
            for ci, rows in enumerate(info):
                m = len(rows)
                C = Contour(ex[w][ci])
                segs = [C.seg_after(k) for k in range(m)]
                lens = [seg_len(s) if s[1] is not None else math.dist(s[0], s[2]) for s in segs]

                active_runs = {rows[j]["run"] for j in range(m) if rows[j] is not None and active[w][ci][j]}

                def is_stop(k):
                    r = rows[k]
                    if corner[ci][k] and active[w][ci][k]:
                        return True
                    if r is None or r["run"] in active_runs:
                        return False
                    return r["ang"] >= cfg["min_angle"]
                maxseg = cfg.get("max_walk", 8)
                for k in range(m):
                    if (ci, k) not in want:
                        continue
                    pin, L, j = [], 0.0, k
                    for _ in range(maxseg):
                        j = (j - 1) % m
                        pin.append(j)
                        L += lens[j]
                        if is_stop(j) or j == k:
                            break
                    in_stop = j
                    Lin = L
                    pout, L, j = [], 0.0, k
                    for _ in range(maxseg):
                        pout.append(j)
                        L += lens[j]
                        j = (j + 1) % m
                        if is_stop(j) or j == k:
                            break
                    out_stop = j
                    paths[(ci, k)] = dict(pin=pin, Lin=Lin, in_stop=in_stop, pout=pout, Lout=L, out_stop=out_stop,
                                          segs=segs, lens=lens)
            # end-type correction using path lengths
            if cfg["mode"] != "v6":
                for key, d in want.items():
                    if d["kind"] == "flat" or not d["t"]:
                        continue
                    ci, k = key
                    P = paths[key]
                    kind = "corner"
                    if (ci, P["in_stop"]) in want and P["Lin"] <= 1.3 * d["t"]:
                        kind = "end"
                    if (ci, P["out_stop"]) in want and P["Lout"] <= 1.3 * d["t"]:
                        kind = "end"
                    ratio = ALLO_END_RATIO if kind == "end" else ALLO_CORNER_RATIO[w]
                    d["kind"] = kind
                    tt = d["t"]
                    if kind == "end" and cfg.get("end_edge_t"):
                        ends_L = [P["Lin"]] if (ci, P["in_stop"]) in want and P["Lin"] <= 1.3 * d["t"] else []
                        ends_L += [P["Lout"]] if (ci, P["out_stop"]) in want and P["Lout"] <= 1.3 * d["t"] else []
                        tt = min([d["t"]] + ends_L)
                    d["rt"] = ratio * tt * scale
                    d["e"] = d["rt"] * d["tan_half"]
            def junction_geom(key, e, side):
                """Arc end where the full circle meets the segment beyond a concave stop."""
                if not cfg.get("junction"):
                    return None
                ci, k = key
                P = paths[key]
                rows = info[ci]
                m = len(rows)
                stop = P["in_stop"] if side == "in" else P["out_stop"]
                L = P["Lin"] if side == "in" else P["Lout"]
                if e <= 0.95 * L:
                    return None
                rs = rows[stop]
                if rs is None or corner[ci][stop] or rs["convex"] or rs["ang"] < cfg["min_angle"]:
                    return None
                segs = P["segs"]
                # segment beyond the stop, oriented away from the corner
                if side == "out":
                    sb = segs[stop]
                    if sb[1] is not None:
                        return None
                    J, far = sb[0], sb[2]
                else:
                    sb = segs[(stop - 1) % m]
                    if sb[1] is not None:
                        return None
                    J, far = sb[2], sb[0]
                dJ = unit(far[0] - J[0], far[1] - J[1])
                r = rows[k]
                v = r["v"]
                d1, d2 = r["d1"], r["d2"]
                A_in = (v[0] - d1[0] * e, v[1] - d1[1] * e)
                A_out = (v[0] + d2[0] * e, v[1] + d2[1] * e)
                # centre: intersection of normals at A_in and A_out
                n1 = (-d1[1], d1[0])
                n2 = (-d2[1], d2[0])
                den = n1[0] * n2[1] - n1[1] * n2[0]
                if abs(den) < 1e-6:
                    return None
                t1 = ((A_out[0] - A_in[0]) * n2[1] - (A_out[1] - A_in[1]) * n2[0]) / den
                Cc = (A_in[0] + n1[0] * t1, A_in[1] + n1[1] * t1)
                rad = math.dist(Cc, A_in)
                # circle / line J + dJ*s
                fx, fy = J[0] - Cc[0], J[1] - Cc[1]
                b_ = fx * dJ[0] + fy * dJ[1]
                c_ = fx * fx + fy * fy - rad * rad
                disc = b_ * b_ - c_
                if disc < 0:
                    return None
                target = A_in if side == "in" else A_out
                sols = [-b_ - math.sqrt(disc), -b_ + math.sqrt(disc)]
                sol = min(sols, key=lambda s_: math.dist((J[0] + dJ[0] * s_, J[1] + dJ[1] * s_), target))
                lenJ = math.dist(J, far)
                if sol > 0.9 * lenJ or sol < -e:
                    return None
                Pp = (J[0] + dJ[0] * sol, J[1] + dJ[1] * sol)
                # the meeting point must lie on the arc between the two tangent points
                cr = lambda a, b: a[0] * b[1] - a[1] * b[0]
                va = (A_in[0] - Cc[0], A_in[1] - Cc[1])
                vb = (A_out[0] - Cc[0], A_out[1] - Cc[1])
                vp = (Pp[0] - Cc[0], Pp[1] - Cc[1])
                if not (cr(va, vp) * cr(va, vb) >= 0 and cr(vp, vb) * cr(va, vb) >= 0):
                    return None
                # travel tangent at Pp
                tng = (-vp[1], vp[0]) if cr(va, vb) > 0 else (vp[1], -vp[0])
                tng = unit(*tng)
                seq = P["pin"] if side == "in" else P["pout"]
                cons_v = [j if side == "in" else (j + 1) % m for j in seq]
                return dict(P=Pp, d=tng, cons_v=cons_v, cons_s=list(seq))

            def junction_ok(key, side, e):
                return junction_geom(key, e, side) is not None

            # budgets
            lim = {key: dict(e_in=d["e"], e_out=d["e"]) for key, d in want.items()}
            for key, d in want.items():
                ci, k = key
                P = paths[key]
                b = (ci, P["out_stop"])
                L = P["Lout"]
                ea = d["e"]
                if b in want and b != key:
                    eb = want[b]["e"]
                    if ea + eb > 0.98 * L:
                        if cfg.get("share") == "prop2" and min(ea, eb) <= 0.49 * L:
                            if ea <= eb:
                                eb = 0.98 * L - ea
                            else:
                                ea = 0.98 * L - eb
                        elif cfg.get("share") in ("prop", "prop2"):
                            sc = 0.98 * L / (ea + eb)
                            ea, eb = ea * sc, eb * sc
                        elif min(ea, eb) <= 0.49 * L:
                            if ea <= eb:
                                eb = 0.98 * L - ea
                            else:
                                ea = 0.98 * L - eb
                        else:
                            ea = eb = 0.49 * L
                    lim[key]["e_out"] = min(lim[key]["e_out"], ea)
                    lim[b]["e_in"] = min(lim[b]["e_in"], eb)
                else:
                    if not junction_ok(key, "out", d["e"]):
                        lim[key]["e_out"] = min(lim[key]["e_out"], 0.95 * L)
                a = (ci, P["in_stop"])
                if not (a in want and a != key):
                    if not junction_ok(key, "in", d["e"]):
                        lim[key]["e_in"] = min(lim[key]["e_in"], 0.95 * P["Lin"])
            if cfg.get("sym_ends"):
                # both corners of a stroke end get the same extent
                for key, d in want.items():
                    if d["kind"] != "end":
                        continue
                    ci, k = key
                    P = paths[key]
                    b = (ci, P["out_stop"])
                    if b in want and b != key and want[b]["kind"] == "end" and d["t"] and P["Lout"] <= 1.3 * d["t"]:
                        ea = min(lim[key]["e_in"], lim[key]["e_out"])
                        eb = min(lim[b]["e_in"], lim[b]["e_out"])
                        m_ = min(ea, eb)
                        for kk in (key, b):
                            lim[kk]["e_in"] = min(lim[kk]["e_in"], m_)
                            lim[kk]["e_out"] = min(lim[kk]["e_out"], m_)

            def walk(key, e, side):
                P = paths[key]
                segs, lens = P["segs"], P["lens"]
                rem = e
                consumed_v, consumed_s = [], []
                seq = P["pin"] if side == "in" else P["pout"]
                for idx, j in enumerate(seq):
                    s = segs[j]
                    last = idx == len(seq) - 1
                    if rem <= lens[j] + 1e-9 or last:
                        rem = min(rem, lens[j])
                        if s[1] is None:
                            L = max(lens[j], 1e-9)
                            u = 1 - rem / L if side == "in" else rem / L
                            A = (s[0][0] + (s[2][0] - s[0][0]) * u, s[0][1] + (s[2][1] - s[0][1]) * u)
                            dvec = unit(s[2][0] - s[0][0], s[2][1] - s[0][1])
                        else:
                            u = param_at_chord(*s, rem, side == "in")
                            A = qev(*s, u)
                            dvec = unit(*qder(*s, u))
                            if dvec == (0.0, 0.0):
                                dvec = unit(s[2][0] - s[0][0], s[2][1] - s[0][1])
                        return A, dvec, (j, u), consumed_v, consumed_s
                    rem -= lens[j]
                    consumed_s.append(j)
                    consumed_v.append(j if side == "in" else (j + 1) % len(segs))
                raise RuntimeError("walk")

            def make_arc(key, e, square):
                r = info[key[0]][key[1]]
                jg_in = junction_geom(key, e, "in")
                jg_out = junction_geom(key, e, "out")
                if jg_in:
                    A_in, d1, land_in, cv_in, cs_in = jg_in["P"], jg_in["d"], None, jg_in["cons_v"], jg_in["cons_s"]
                else:
                    A_in, d1, land_in, cv_in, cs_in = walk(key, e, "in")
                if jg_out:
                    A_out, d2, land_out, cv_out, cs_out = jg_out["P"], jg_out["d"], None, jg_out["cons_v"], jg_out["cons_s"]
                else:
                    A_out, d2, land_out, cv_out, cs_out = walk(key, e, "out")
                v = r["v"]
                den = d1[0] * d2[1] - d1[1] * d2[0]
                X = v
                if abs(den) > 1e-6:
                    s_ = ((A_out[0] - A_in[0]) * d2[1] - (A_out[1] - A_in[1]) * d2[0]) / den
                    Xc = (A_in[0] + d1[0] * s_, A_in[1] + d1[1] * s_)
                    if s_ > 0 and math.dist(Xc, v) < 3 * max(e, 1):
                        X = Xc
                cth = max(-1, min(1, d1[0] * d2[0] + d1[1] * d2[1]))
                theta = max(1e-3, min(math.radians(179), math.acos(cth)))
                f_c = math.tan(theta / 4) / math.tan(theta / 2)
                f = 1 - SQUIRCLE_SCALE * (1 - f_c) if square else f_c
                s1, s2 = math.dist(A_in, X), math.dist(X, A_out)
                K1 = (A_in[0] + d1[0] * s1 * f, A_in[1] + d1[1] * s1 * f)
                K2 = (A_out[0] - d2[0] * s2 * f, A_out[1] - d2[1] * s2 * f)
                return dict(pts=(A_in, K1, K2, A_out), land_in=land_in, land_out=land_out,
                            cv_in=cv_in, cs_in=cs_in, cv_out=cv_out, cs_out=cs_out)

            arcs = {}
            for key, d in want.items():
                ci, k = key
                r = info[ci][k]
                e = min(lim[key]["e_in"], lim[key]["e_out"])
                note = ""
                sq = d["kind"] == "corner" and cfg.get("square", True)
                if cfg["mode"] == "v6" and e > 0:
                    v = r["v"]
                    near = others_winding(cpolys, ci, *v) != 0
                    if not near:
                        for j, p in enumerate(cpolys):
                            if j == ci:
                                continue
                            for poly in p:
                                for q in poly:
                                    if math.dist(q, v) < 12:
                                        near = True
                                        break
                    if near:
                        e = 0.0
                        note = "skipped"
                if cfg["mode"] != "v6" and e > 0:
                    bis = unit(-r["d1"][0] + r["d2"][0], -r["d1"][1] + r["d2"][1])
                    outside = (r["v"][0] - 2 * bis[0], r["v"][1] - 2 * bis[1])
                    wq = winding(cpolys[ci], *outside)
                    ok_e = None
                    for fr in (1.0, 0.7, 0.5, 0.35, 0.25, 0.15):
                        arc = make_arc(key, e * fr, sq)
                        A_in, K1, K2, A_out = arc["pts"]
                        samples = cut_samples(r, (A_in, K1, K2, A_out))
                        states = []
                        for p in samples:
                            wo = others_winding(cpolys, ci, *p)
                            wa = winding(cpolys[ci], *p)
                            states.append(((wo + wa) != 0, (wo + wq) != 0))
                        if cfg.get("vis_inside_only"):
                            filled = [af for bf, af in states if bf]
                            okv = len(filled) >= 3 and not any(filled)
                        else:
                            okv = all(bf and not af for bf, af in states)
                        if okv:
                            ok_e = e * fr
                            note = "" if fr == 1.0 else f"shrunk{fr}"
                            break
                        if fr == 1.0 and all(bf == af for bf, af in states):
                            ok_e = e
                            note = "hidden"
                            break
                    if ok_e is None:
                        ok_e = 0.0
                        note = "partly_covered"
                    e = ok_e
                arcs[key] = (make_arc(key, e, sq) if e > 0 else None, e)
                if rond == 100:
                    th = d.get("tan_half", 1) or 1
                    records.append(dict(w=w, ci=ci, k=k, kind=d["kind"], t=d["t"], ang=r["ang"],
                                        convex=r["convex"], e=e, rt=d["rt"], tan_half=th, r=e / th,
                                        Lin=paths[key]["Lin"], Lout=paths[key]["Lout"],
                                        in_corner=(ci, paths[key]["in_stop"]) in want,
                                        out_corner=(ci, paths[key]["out_stop"]) in want,
                                        len_in=r["len_in"], len_out=r["len_out"], note=note, v=r["v"]))
            # emit
            res = []
            for ci, c in enumerate(ex[w]):
                C = Contour(c)
                m = len(C.on_idx)
                segs = [C.seg_after(k) for k in range(m)]
                vpos = {k: segs[k][0] for k in range(m)}
                rng = {k: [0.0, 1.0] for k in range(m)}
                coll = {}
                for k in range(m):
                    a = arcs.get((ci, k))
                    if not a or a[0] is None:
                        continue
                    arc = a[0]
                    A_in, _, _, A_out = arc["pts"]
                    for v in arc["cv_in"]:
                        vpos[v] = A_in
                    for s in arc["cs_in"]:
                        coll[s] = A_in
                    if arc["land_in"] is not None:
                        j, u = arc["land_in"]
                        rng[j][1] = u
                    for v in arc["cv_out"]:
                        vpos[v] = A_out
                    for s in arc["cs_out"]:
                        coll[s] = A_out
                    if arc["land_out"] is not None:
                        j, u = arc["land_out"]
                        rng[j][0] = u
                pts = []
                for k in range(m):
                    v = segs[k][0]
                    if corner[ci][k]:
                        a = arcs.get((ci, k), (None, 0))
                        if a[0] is None:
                            v = vpos[k]
                            pts += [[v[0], v[1], 1], [v[0], v[1], 0], [v[0], v[1], 0], [v[0], v[1], 1]]
                        else:
                            A_in, K1, K2, A_out = a[0]["pts"]
                            pts += [[*A_in, 1], [*K1, 0], [*K2, 0], [*A_out, 1]]
                    else:
                        p = vpos[k]
                        pts.append([p[0], p[1], 1])
                    s = segs[k]
                    if s[1] is not None:
                        if k in coll:
                            cpt = coll[k]
                        else:
                            cpt = blossom(*s, rng[k][0], rng[k][1])
                        pts.append([cpt[0], cpt[1], 0])
                res.append(pts)
            out[(w, rond)] = res
    return out, records, corner
