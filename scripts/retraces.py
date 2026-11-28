import math

from union import deriv, project, segments


def trim_retraces(contour):
    edges = segments([contour])[0]
    starts = [edge[0] for edge in edges]
    controls = [edge[1] for edge in edges]
    for i, (a, control, b) in enumerate(edges):
        if control is not None or not 0 < math.dist(a, b) <= 16:
            continue
        previous, following = (i - 1) % len(edges), (i + 1) % len(edges)
        backwards = (a[0] - b[0], a[1] - b[1])
        for j, dest, t0 in ((previous, b, 1), (following, a, 0)):
            edge = edges[j]
            if edge[1] is None:
                continue
            dx, dy = deriv(edge, t0)
            dot = dx * backwards[0] + dy * backwards[1]
            cross = dx * backwards[1] - dy * backwards[0]
            if dot <= 0 or abs(cross) > 0.001 * dot:
                continue
            t, dist = project(edge, dest)
            if dist > 0.2 or not 0 < t < 1:
                continue
            p, q, r = edge
            fixed = p if t0 == 1 else r
            parameter = t if t0 == 1 else 1 - t
            controls[j] = tuple(x + parameter * (y - x) for x, y in zip(fixed, q))
            starts[i if t0 == 1 else following] = dest
            break
    if starts == [edge[0] for edge in edges]:
        return contour
    points = []
    for a, control in zip(starts, controls):
        points.append([*a, 1])
        if control is not None:
            points.append([*control, 0])
    return points
