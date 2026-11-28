import math
from itertools import combinations

from common import WEIGHTS
from measure_helpers import sarea, self_intersects
from round_geometry import explicit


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
