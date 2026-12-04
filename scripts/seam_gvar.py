"""Per-glyph weight knots with zero displacement on the sharp axis."""

import numpy as np
from fontTools.misc.fixedTools import floatToFixedToFloat
from fontTools.ttLib.tables.TupleVariation import TupleVariation
from fontTools.varLib.models import normalizeValue, supportScalar


CHECK_WEIGHTS = (45, *range(50, 931, 10))


def weight_coordinate(w):
    return floatToFixedToFloat(normalizeValue(w, (45, 400, 930)), 14)


class IntermediateOutlines(dict):
    def __init__(self, masters, corrections):
        super().__init__(masters)
        self.corrections = corrections

    def displacement(self, weight, rond):
        if not rond:
            return 0
        w = weight_coordinate(weight)
        r = floatToFixedToFloat(rond / 100, 14)
        result = 0
        for support, half, full in self.corrections:
            scale = supportScalar({"wght": w}, {"wght": support})
            if scale:
                result = result + scale * (half * (1 - abs(2*r - 1)) + full * max(0, 2*r - 1))
        return result

    def variations(self, rond_default):
        """Encode integer deltas at half and full roundness on either published axis origin."""
        for support, half, full in self.corrections:
            weight = {"wght": support}
            if rond_default == 100:
                terms = (({}, full), ({"ROND": (-1., -1., -.5)}, -full),
                         ({"ROND": (-1., -.5, 0.)}, half - full))
            elif rond_default == 0:
                terms = (({"ROND": (.5, 1., 1.)}, full), ({"ROND": (0., .5, 1.)}, half))
            else:
                raise ValueError(f"Unexpected ROND default {rond_default}")
            for axis, delta in terms:
                if delta.any():
                    coords = [tuple(map(int, point)) for point in delta] + [(0, 0)] * 4
                    yield TupleVariation(weight | axis, coords)


def install_variations(font, glyphs):
    default = next(axis.defaultValue for axis in font["fvar"].axes if axis.axisTag == "ROND")
    count = 0
    for name, out in glyphs:
        if isinstance(out, IntermediateOutlines):
            font["gvar"].variations[name].extend(out.variations(default))
            count += 1
    return count


def displaced_contours(out, weight, rond, contours):
    delta = out.displacement(weight, rond)
    if np.isscalar(delta):
        return contours
    points = iter(delta)
    return [[[x + dx, y + dy, on] for (x, y, on), (dx, dy) in zip(curve, points)]
            for curve in contours]
