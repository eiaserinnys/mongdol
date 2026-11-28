from union import segments
import pathops
def contour_list(font, gn):
    g = font["glyf"][gn]
    coords, ends, flags = g.getCoordinates(font["glyf"])
    out, s = [], 0
    for e in ends:
        out.append([[coords[i][0], coords[i][1], flags[i] & 1] for i in range(s, e + 1)]); s = e + 1
    return out
def path_of(c):
    path = pathops.Path(); pen = path.getPen(); sg = segments([c])[0]
    pen.moveTo(sg[0][0])
    for p0, q, p1 in sg:
        pen.lineTo(p1) if q is None else pen.qCurveTo(q, p1)
    pen.closePath(); return path
def sarea(c):
    pts = []
    for p0, q, p1 in segments([c])[0]:
        if q is None: pts.append(p0)
        else:
            for i in range(8):
                t = i/8; mt = 1-t
                pts.append((mt*mt*p0[0]+2*mt*t*q[0]+t*t*p1[0], mt*mt*p0[1]+2*mt*t*q[1]+t*t*p1[1]))
    return sum(pts[i][0]*pts[(i+1)%len(pts)][1]-pts[(i+1)%len(pts)][0]*pts[i][1] for i in range(len(pts)))/2
