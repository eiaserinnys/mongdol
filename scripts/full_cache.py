import hashlib
import pickle
from functools import partial
from multiprocessing import get_context
from pathlib import Path

import shapely
from fontTools.ttLib import TTFont
from fontTools.varLib.instancer import OverlapMode, instantiateVariableFont

import pipe
from common import worker_count, ROOT, WEIGHTS

LAYOUT_TABLES = ("GSUB", "GPOS", "GDEF")
ROUNDING_FILES = (
    "apex", "common", "compat", "fill_shape", "full_cache", "geom", "measure_helpers",
    "merge_fn", "merge_topology", "outline_checks", "pipe", "render", "retraces",
    "round_geometry", "round_safety", "rounding", "sample_check", "seam_arcs", "seam_components",
    "seam_contacts", "seam_ends", "seam_gvar", "seam_interpolation", "seam_join", "seam_judge", "seam_midpoint", "seam_model",
    "seam_notch", "seam_polish", "seam_repair", "seam_sections", "seam_support", "seam_tangents",
    "seam_verify", "stroke_checks", "stroke_ends", "union",
)


def code_hash(files):
    digest = hashlib.sha256()
    for file in files:
        digest.update(hashlib.sha256(file.read_bytes()).digest())
    return digest.hexdigest()


def rounding_revision():
    code = code_hash([ROOT / "requirements.txt", *(ROOT / "scripts" / f"{name}.py" for name in ROUNDING_FILES)])
    return hashlib.sha256(f"{code}:{shapely.__version__}:{shapely.geos_version_string}".encode()).hexdigest()


class GlyphCache:
    def __init__(self, directory, revision):
        self.directory = directory / revision
        self.directory.mkdir(parents=True, exist_ok=True)

    def save(self, glyph, outline, compute):
        digest = hashlib.sha256(pickle.dumps((glyph, outline))).hexdigest()
        path = self.directory / f"{digest}.pkl"
        if path.exists():
            return path
        result = compute()
        temporary = path.with_suffix(".tmp")
        temporary.write_bytes(pickle.dumps(result))
        temporary.replace(path)
        return path

    def get(self, glyph, outline, compute):
        return pickle.loads(self.save(glyph, outline, compute).read_bytes())


def glyph_categories(font):
    cmap = font.getBestCmap()
    hangul = {name for cp, name in cmap.items() if 0xAC00 <= cp <= 0xD7A3}
    latin = {name for cp, name in cmap.items() if 0x21 <= cp <= 0x7E}
    return {"한글": hangul, "라틴 기본": latin, "그 밖": set(font.getGlyphOrder()) - hangul - latin}


def prepare_source(path, directory):
    directory.mkdir(parents=True, exist_ok=True)
    for weight in WEIGHTS:
        target = directory / f"pret-{weight}.ttf"
        if target.exists():
            continue
        with TTFont(path, recalcTimestamp=False) as font:
            for tag in (*LAYOUT_TABLES, "STAT"):
                if tag in font:
                    del font[tag]
            instantiateVariableFont(font, {"wght": weight}, inplace=True,
                                    overlap=OverlapMode.KEEP_AND_DONT_SET_FLAGS)
            temporary = target.with_suffix(".tmp")
            font.save(temporary)
            temporary.replace(target)


def cached_glyph(cache, item):
    char, name, kind = item
    inputs = [(pipe.glyph_points(font, name), font["hmtx"][name])
              for font in pipe._FONTS.values()]
    return name, cache.save(name, (char, kind, inputs), partial(pipe._one, item))


def rounded_glyphs(source_path, directory, cache, items):
    with get_context("spawn").Pool(worker_count(), initializer=pipe.load_rounding_fonts,
                                   initargs=(directory, source_path)) as pool:
        yield from pool.imap_unordered(partial(cached_glyph, cache), items, chunksize=1)


def source_workspace(path):
    return ROOT / "cache" / "mongdol-build" / code_hash([path])


def source_items(path):
    with TTFont(path) as font:
        order = font.getGlyphOrder()
        by_name = {name: chr(cp) for cp, name in reversed(list(font.getBestCmap().items()))}
        categories = {name: kind for kind, names in glyph_categories(font).items() for name in names}
        glyphs = font["glyf"]
        simple, composites = [], []
        for name in order:
            item = (by_name.get(name, ""), name, categories[name])
            (composites if glyphs[name].isComposite() else simple).append(item)
        return simple, composites


def round_simple(source, directory, simple):
    cache = GlyphCache(directory / "glyphs", rounding_revision())
    paths = {}
    for i, (name, path) in enumerate(rounded_glyphs(source, directory, cache, simple), 1):
        paths[name] = path
        if i % 500 == 0 or i == len(simple):
            print(f"Rounded {i}/{len(simple)} simple glyphs", flush=True)
    return paths
