"""Audit intermediate contacts in serialized variable and sharp static fonts."""

from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
import os

import ots
from fontTools import subset
from fontTools.ttLib import TTFont

from apex import sharp_vertices
from common import WEIGHTS
from fill_shape import FILL_TOLERANCE
from full_overlaps import export_static
from full_quality import static_instance
from full_raster import glyph_raster, open_face, pixel_difference
from measure_helpers import outside_distance, self_intersects
from pipe import glyph_points
from seam_gvar import CHECK_WEIGHTS
from seam_notch import SeamComparison


def subset_font(path, names):
    font = TTFont(path, recalcTimestamp=False)
    options = subset.Options()
    options.glyph_names = True
    selection = subset.Subsetter(options=options)
    selection.populate(glyphs=names)
    selection.subset(font)
    return font


def audit_intermediates(variable_path, source_path, outlines, statics, control_path=None):
    report = {"glyphs": sorted(outlines), "weights": CHECK_WEIGHTS, "errors": [], "ots": {},
              "variable_sharp_max": 0, "static_sharp_max": 0, "variable_static_max": 0}
    if not outlines:
        return report
    errors = report["errors"]
    with TemporaryDirectory() as temporary, ExitStack() as stack:
        directory = Path(temporary)
        baseline_path = directory / "baseline.ttf"
        baseline = stack.enter_context(subset_font(variable_path, outlines))
        for name, out in outlines.items():
            terms = list(out.variations(100))
            found = baseline["gvar"].variations[name]
            if not terms or [x.axes for x in found[-len(terms):]] != [x.axes for x in terms]:
                errors.append((name, "missing gvar support"))
                return report
            del found[-len(terms):]
        if control_path is None:
            baseline.save(baseline_path)
        else:
            baseline_path = control_path
            baseline = stack.enter_context(subset_font(control_path, outlines))
        actual = stack.enter_context(subset_font(variable_path, outlines))
        source = stack.enter_context(subset_font(source_path, outlines))
        before, after = open_face(baseline_path), open_face(variable_path)
        with TTFont(variable_path) as complete, TTFont(baseline_path) as reference:
            ids = {name: complete.getGlyphID(name) for name in outlines}
            control_ids = {name: reference.getGlyphID(name) for name in outlines}
        for weight in CHECK_WEIGHTS:
            before.set_var_design_coords((weight, 0))
            after.set_var_design_coords((weight, 0))
            with static_instance(source, weight) as raw:
                original = {name: glyph_points(raw, name) for name in outlines}
            checks = {name: SeamComparison(cs, weight) for name, cs in original.items()}
            with static_instance(baseline, weight, 0) as previous, static_instance(actual, weight, 0) as sharp:
                for name in outlines:
                    pix = pixel_difference(glyph_raster(before, control_ids[name]), glyph_raster(after, ids[name]))
                    report["variable_sharp_max"] = max(report["variable_sharp_max"], pix[1])
                    if glyph_points(sharp, name) != glyph_points(previous, name) or pix[1]:
                        errors.append((name, weight, 0, "sharp outline or raster", pix))
            for rond in (50, 100):
                with static_instance(actual, weight, rond) as font:
                    for name in outlines:
                        cs = glyph_points(font, name)
                        notches, _ = checks[name].measure(cs, quantize=weight in WEIGHTS)
                        outside = outside_distance(original[name], cs)
                        if (notches or outside > FILL_TOLERANCE or any(map(self_intersects, cs))
                                or weight == 700 and rond == 100 and sharp_vertices(cs)):
                            errors.append((name, weight, rond, "outline", notches, outside))
        for style, weight, path in statics:
            export_static(baseline_path, directory, style, weight, 0)
            expected_path = directory / f"Mongdol-R0-{style}.ttf"
            fixed, expected = open_face(path), open_face(expected_path)
            after.set_var_design_coords((weight, 0))
            with TTFont(path) as output, TTFont(expected_path) as reference:
                for name in outlines:
                    fixed_image = glyph_raster(fixed, output.getGlyphID(name))
                    pixels = pixel_difference(fixed_image, glyph_raster(expected, reference.getGlyphID(name)))
                    cross = pixel_difference(fixed_image, glyph_raster(after, ids[name]))
                    report["static_sharp_max"] = max(report["static_sharp_max"], pixels[1])
                    report["variable_static_max"] = max(report["variable_static_max"], cross[1])
                    if cross[0]:
                        errors.append((name, weight, 0, "variable versus static raster", cross))
                    if glyph_points(output, name) != glyph_points(reference, name) or pixels[1]:
                        errors.append((name, weight, 0, "sharp static outline or raster", pixels))
        for path in [variable_path, *(path for _, _, path in statics)]:
            report["ots"][path.name] = ots.sanitize(str(path), os.devnull, capture_output=True).returncode
            if report["ots"][path.name]:
                errors.append((path.name, "OTS"))
    return report
