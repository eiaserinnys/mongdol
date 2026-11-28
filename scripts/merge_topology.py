import math
from itertools import combinations

from fontTools.misc.bezierTools import segmentSegmentIntersections

from common import WEIGHTS
from measure_helpers import sarea, self_intersects
from round_geometry import blossom, explicit
from union import ev, intersect, segments


def interpolated_outline(a, b, fraction):
    return [[x + (u - x) * fraction, y + (v - y) * fraction, on]
            for (x, y, on), (u, v, _) in zip(a, b)]


def twist_count(contours):
    instances = list(contours.values())
    for lo, hi in zip(WEIGHTS, WEIGHTS[1:]):
        instances.append(interpolated_outline(contours[lo], contours[hi], 0.5))
    return sum(self_intersects(contour) for contour in instances)


def split_overlapping(contours):
    contours = {w: explicit(c) for w, c in contours.items()}
    if not (twists := twist_count(contours)):
        return [contours]
    regular = contours[400]
    nodes = [i for i, point in enumerate(regular) if point[2]]
    chords = sorted(
        (math.dist(regular[i][:2], regular[j][:2]), i, j)
        for i, j in combinations(nodes, 2)
        if 3 <= j - i <= len(regular) - 3
    )
    best = None
    for _, i, j in chords:
        left = {w: c[i:j + 1] for w, c in contours.items()}
        right = {w: c[j:] + c[:i + 1] for w, c in contours.items()}
        areas = [tuple(sarea(c) for c in part.values()) for part in (left, right)]
        if any(min(abs(a) for a in part) < 200 or min(part) * max(part) <= 0 for part in areas):
            continue
        l_twists = twist_count(left)
        r_twists = twist_count(right)
        total = l_twists + r_twists
        if max(l_twists, r_twists) >= twists and min(l_twists, r_twists) != 0:
            continue
        if total > twists:
            continue
        if not total:
            return [left, right]
        rank = bool(l_twists and r_twists), total
        if best is None or rank < best[0]:
            best = rank, (left, right)
    if best is None:
        return None
    left, right = (split_overlapping(part) for part in best[1])
    return [*left, *right] if left and right else None


def split_at_crossing(contours):
    outlines = {w: segments([contour])[0] for w, contour in contours.items()}
    twists = twist_count(contours)
    for weight in (400, 45, 930):
        outline = outlines[weight]
        for i, j in combinations(range(len(outline)), 2):
            if j - i in (1, len(outline) - 1):
                continue
            first, second = outline[i], outline[j]
            if any(max(a) < min(b) or max(b) < min(a)
                   for a, b in zip(zip(*(p for p in first if p)), zip(*(p for p in second if p)))):
                continue
            hits = segmentSegmentIntersections([p for p in first if p], [p for p in second if p])
            for hit in hits:
                cross = intersect(first, second, hit.t1, hit.t2)
                if cross is None:
                    continue
                t, u, _ = cross
                if not (1e-4 < t < 1 - 1e-4 and 1e-4 < u < 1 - 1e-4):
                    continue
                left, right = {}, {}
                for w, segs in outlines.items():
                    left[w] = loop_slice(segs, i, t, j, u)
                    right[w] = loop_slice(segs, j, u, i, t)
                left_twists, right_twists = twist_count(left), twist_count(right)
                if not (left_twists or right_twists):
                    return [left, right]
                smaller_simple_cut = max(left_twists, right_twists) == twists and (
                    (not left_twists and len(right[400]) < len(contours[400]))
                    or (not right_twists and len(left[400]) < len(contours[400]))
                )
                if (left_twists + right_twists < twists or smaller_simple_cut) and all(
                    min(abs(sarea(c)) for c in part.values()) >= 200 for part in (left, right)
                ):
                    a = split_at_crossing(left) if left_twists else [left]
                    b = split_at_crossing(right) if right_twists else [right]
                    if a and b:
                        return [*a, *b]
    return None


def loop_slice(segs, first, start, last, end):
    points = []
    for offset in range((last - first) % len(segs) + 1):
        k = (first + offset) % len(segs)
        leg = segs[k]
        lo, hi = start if k == first else 0, end if k == last else 1
        points.append([*ev(leg, lo), 1])
        if leg[1] is not None:
            points.append([*blossom(*leg, lo, hi), 0])
    points.append([*ev(segs[last], end), 1])
    return points
