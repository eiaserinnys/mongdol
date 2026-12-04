import json
import pickle
from contextlib import ExitStack

import pathops
from fontTools.ttLib import TTFont

import pipe
from common import WEIGHTS
from fill_shape import FILL_TOLERANCE, FillComparison
from full_cache import GlyphCache, cached_glyph, rounding_revision
from outline_checks import MASTER_LOCATIONS
from seam_gvar import IntermediateOutlines


def read_glyph(path):
    return pickle.loads(path.read_bytes())


def origin(font, name):
    glyph = font["glyf"][name]
    _, lsb = font["hmtx"][name]
    return getattr(glyph, "xMin", 0) - lsb


def set_outline(font, name, location, record, left):
    pipe.set_glyph(font, name, record["out"][location], record["stage"] != "merged")
    update_lsb(font, name, left)


def update_lsb(font, name, left):
    glyphs = font["glyf"]
    glyph = glyphs[name]
    glyph.recalcBounds(glyphs)
    advance, _ = font["hmtx"][name]
    font["hmtx"][name] = advance, getattr(glyph, "xMin", 0) - left


def master_path(directory, weight, rond):
    return directory / f"master-{weight}-{rond}.ttf"


def write_masters(directory, paths):
    for weight, rond in MASTER_LOCATIONS:
        with TTFont(directory / f"pret-{weight}.ttf", recalcTimestamp=False) as font:
            for name, path in paths.items():
                record = read_glyph(path)
                if record["status"] == "ok" and not record.get("source_outline"):
                    set_outline(font, name, (weight, rond), record, origin(font, name))
            font.save(master_path(directory, weight, rond))


def composite_deviation(name, originals, masters):
    maximum = 0.0
    for weight, source in originals.items():
        before = pipe.glyph_points(source, name)
        if not before:
            continue
        comparison = FillComparison(before, weight)
        for rond in (50, 100):
            candidate = pipe.glyph_points(masters[weight, rond], name)
            try:
                maximum = max(maximum, comparison.deviation(candidate)[1])
            except pathops.PathOpsError as error:
                return {"error": str(error)}
    return {"deviation": maximum}


def repair_composites(source_path, directory, composites, paths):
    repairs = {}
    cache = GlyphCache(directory / "glyphs", rounding_revision())
    pipe.load_rounding_fonts(directory, source_path)
    originals = pipe._FONTS
    with ExitStack() as stack:
        masters = {loc: stack.enter_context(TTFont(master_path(directory, *loc), recalcTimestamp=False))
                   for loc in MASTER_LOCATIONS}
        glyphs = originals[400]["glyf"]
        composites.sort(key=lambda item: glyphs[item[1]].getCompositeMaxpValues(glyphs).maxComponentDepth)
        for item in composites:
            _, name, _ = item
            measured = composite_deviation(name, originals, masters)
            repair = "error" in measured or measured["deviation"] > FILL_TOLERANCE
            if repair:
                _, path = cached_glyph(cache, item)
                paths[name] = path
                record = read_glyph(path)
                repairs[name] = measured
            for loc, master in masters.items():
                weight, _ = loc
                left = origin(originals[weight], name)
                if repair and record["status"] == "ok":
                    set_outline(master, name, loc, record, left)
                else:
                    update_lsb(master, name, left)
        for loc, master in masters.items():
            master.save(master_path(directory, *loc))
    for font in originals.values():
        font.close()
    return repairs


def write_glyph_index(directory, paths, composites, repairs):
    rows = {}
    for name, path in paths.items():
        record = read_glyph(path)
        rows[name] = dict(path=str(path.relative_to(directory)), stage=record.get("stage", record["status"]),
                          source_outline=bool(record.get("source_outline")),
                          partial=bool(record.get("merged_with_overlaps")),
                          replaced_stage=record.get("replaced_stage"),
                          measurement_failed="original measurement" in record.get("failures", {}))
        if isinstance(record.get("out"), IntermediateOutlines):
            rows[name]["intermediate_weights"] = len(record["out"].corrections)
    rows.update({name: {"stage": "composite"} for _, name, _ in composites if name not in paths})
    (directory / "glyphs.json").write_text(json.dumps({"glyphs": rows, "repairs": repairs},
                                                     ensure_ascii=False), encoding="utf-8")
