"""Shared geometry helpers: flattening, winding, ray casting."""
import math
from fontTools.pens.basePen import BasePen
from fontTools.pens.pointPen import PointToSegmentPen


class FlattenPen(BasePen):
    def __init__(self, n_cubic=16, n_quad=10):
        super().__init__(None)
        self.polys = []
        self.cur = None
        self.nc = n_cubic
        self.nq = n_quad

    def _moveTo(self, p):
        self.cur = [p]

    def _lineTo(self, p):
        self.cur.append(p)

    def _curveToOne(self, p1, p2, p3):
        p0 = self.cur[-1]
        for i in range(1, self.nc + 1):
            t = i / self.nc
            mt = 1 - t
            x = mt**3 * p0[0] + 3 * mt * mt * t * p1[0] + 3 * mt * t * t * p2[0] + t**3 * p3[0]
            y = mt**3 * p0[1] + 3 * mt * mt * t * p1[1] + 3 * mt * t * t * p2[1] + t**3 * p3[1]
            self.cur.append((x, y))

    def _qCurveToOne(self, p1, p2):
        p0 = self.cur[-1]
        for i in range(1, self.nq + 1):
            t = i / self.nq
            mt = 1 - t
            x = mt * mt * p0[0] + 2 * mt * t * p1[0] + t * t * p2[0]
            y = mt * mt * p0[1] + 2 * mt * t * p1[1] + t * t * p2[1]
            self.cur.append((x, y))

    def _closePath(self):
        if self.cur and len(self.cur) > 2:
            if self.cur[0] == self.cur[-1]:
                self.cur.pop()
            self.polys.append(self.cur)
        self.cur = None

    _endPath = _closePath


def flatten_points(contours, n_cubic=16, n_quad=10):
    """contours: list of list of (x, y, segType) UFO point-pen style
    (segType None for off-curve)."""
    pen = FlattenPen(n_cubic, n_quad)
    ppen = PointToSegmentPen(pen)
    for c in contours:
        ppen.beginPath()
        for x, y, st in c:
            ppen.addPoint((x, y), segmentType=st)
        ppen.endPath()
    return pen.polys


def ttf_to_points(coords, flags, ends):
    """glyf arrays -> UFO-style contours (qcurve/line/None)."""
    out = []
    start = 0
    for e in ends:
        pts = []
        n = e - start + 1
        for i in range(start, e + 1):
            on = flags[i] & 1
            prev_on = flags[start + (i - start - 1) % n] & 1
            if on:
                pts.append((coords[i][0], coords[i][1], "line" if prev_on else "qcurve"))
            else:
                pts.append((coords[i][0], coords[i][1], None))
        out.append(pts)
        start = e + 1
    return out


def winding(polys, x, y):
    w = 0
    for poly in polys:
        n = len(poly)
        for i in range(n):
            x0, y0 = poly[i]
            x1, y1 = poly[(i + 1) % n]
            if y0 <= y:
                if y1 > y and (x1 - x0) * (y - y0) - (x - x0) * (y1 - y0) > 0:
                    w += 1
            else:
                if y1 <= y and (x1 - x0) * (y - y0) - (x - x0) * (y1 - y0) < 0:
                    w -= 1
    return w


def ray_hits(polys, ox, oy, dx, dy):
    ts = []
    for poly in polys:
        n = len(poly)
        for i in range(n):
            ax, ay = poly[i]
            bx, by = poly[(i + 1) % n]
            ex, ey = bx - ax, by - ay
            den = dx * ey - dy * ex
            if abs(den) < 1e-12:
                continue
            t = ((ax - ox) * ey - (ay - oy) * ex) / den
            u = ((ax - ox) * dy - (ay - oy) * dx) / den
            if t > 1e-6 and -1e-9 <= u <= 1 + 1e-9:
                ts.append(t)
    return sorted(ts)


def ray_exit(polys, ox, oy, dx, dy, start_eps=1.0, max_t=5000):
    """Distance along unit ray from (ox,oy) until leaving filled (nonzero) area.
    Origin is assumed on the boundary; we start start_eps inside."""
    sx, sy = ox + dx * start_eps, oy + dy * start_eps
    if winding(polys, sx, sy) == 0:
        return None
    ts = [t for t in ray_hits(polys, sx, sy, dx, dy)]
    ts.append(max_t)
    prev = 0.0
    for t in ts:
        if t - prev < 1e-6:
            continue
        nxt_candidates = [u for u in ts if u > t + 1e-6]
        nxt = nxt_candidates[0] if nxt_candidates else t + 2
        mx = sx + dx * (t + nxt) / 2
        my = sy + dy * (t + nxt) / 2
        if winding(polys, mx, my) == 0:
            return t + start_eps
        prev = t
    return None


def signed_area(poly):
    a = 0
    n = len(poly)
    for i in range(n):
        x0, y0 = poly[i]
        x1, y1 = poly[(i + 1) % n]
        a += x0 * y1 - x1 * y0
    return a / 2


def unit(vx, vy):
    L = math.hypot(vx, vy)
    return (vx / L, vy / L) if L > 1e-12 else (0.0, 0.0)


def turn_angle(a, b):
    """Signed angle from direction a to b in degrees."""
    return math.degrees(math.atan2(a[0] * b[1] - a[1] * b[0], a[0] * b[0] + a[1] * b[1]))
