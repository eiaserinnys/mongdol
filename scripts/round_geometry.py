import math
import statistics as st

from geom import flatten_points, ray_exit, unit, winding
from union import to_path

MIN_THICK = True
SQUIRCLE_SCALE = 0.761


def corner_arc(enter, exit, vertex, extent, square):
    start, d1 = enter
    end, d2 = exit
    cross = d1[0] * d2[1] - d1[1] * d2[0]
    intersection = vertex
    if abs(cross) > 1e-6:
        reach = ((end[0] - start[0]) * d2[1] - (end[1] - start[1]) * d2[0]) / cross
        candidate = tuple(a + b * reach for a, b in zip(start, d1))
        if reach > 0 and math.dist(candidate, vertex) < 3 * max(extent, 1):
            intersection = candidate
    dot = max(-1, min(1, d1[0] * d2[0] + d1[1] * d2[1]))
    theta = max(1e-3, min(math.radians(179), math.acos(dot)))
    fraction = math.tan(theta / 4) / math.tan(theta / 2)
    if square:
        fraction = 1 - SQUIRCLE_SCALE * (1 - fraction)
    first = math.dist(start, intersection)
    second = math.dist(intersection, end)
    return (start, tuple(x + d * first * fraction for x, d in zip(start, d1)),
            tuple(x - d * second * fraction for x, d in zip(end, d2)), end)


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


def analyse_master(contours, cfg):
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


def prepare_rounding(masters, cfg):
    contours = {w: [explicit(c) for c in masters[w]] for w in sorted(masters)}
    analyses = {w: analyse_master(cs, cfg) for w, cs in contours.items()}
    return contours, analyses, {w: to_path(cs) for w, cs in contours.items()}


def others_winding(cpolys, ci, x, y):
    return sum(winding(p, x, y) for j, p in enumerate(cpolys) if j != ci)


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


def corner_slots(contours, corners):
    slots = {}
    for ci, (contour, active) in enumerate(zip(contours, corners)):
        outline = Contour(contour)
        start = 0
        for k, corner in enumerate(active):
            if corner:
                slots[ci, k] = start, start + 4
            start += (4 if corner else 1) + (outline.seg_after(k)[1] is not None)
    return slots


def emit_contour(c, corners, arcs):
    C = Contour(c)
    m = len(C.on_idx)
    segs = [C.seg_after(k) for k in range(m)]
    vpos = {k: segs[k][0] for k in range(m)}
    rng = {k: [0.0, 1.0] for k in range(m)}
    coll = {}
    for k in range(m):
        a = arcs.get(k)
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
        if corners[k]:
            a = arcs.get(k, (None, 0))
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
    return pts



def arc_inside(arc, path, polys):
    p, c, d, q = arc["pts"]
    midpoint = ((c[0] + d[0]) / 2, (c[1] + d[1]) / 2)
    for segment in ((p, c, midpoint), (midpoint, d, q)):
        for t in (0.12, 0.25, 0.5, 0.75, 0.88):
            x, y = qev(*segment, t)
            if path.contains((x, y)):
                continue
            if not any(
                point_near_edge(x, y, a, b)
                for poly in polys for a, b in zip(poly, poly[1:] + poly[:1])
            ):
                return False
    return True


def point_near_edge(x, y, a, b):
    dx, dy = b[0] - a[0], b[1] - a[1]
    length = dx * dx + dy * dy
    if not length:
        return False
    t = min(1, max(0, ((x - a[0]) * dx + (y - a[1]) * dy) / length))
    return (x - a[0] - dx * t) ** 2 + (y - a[1] - dy * t) ** 2 <= 2.25
