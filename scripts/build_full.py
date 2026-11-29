import argparse
import json
import time
from dataclasses import dataclass
from pathlib import Path

from fontTools import varLib
from fontTools.designspaceLib import AxisDescriptor, DesignSpaceDocument, SourceDescriptor
from fontTools.ttLib import TTFont
from fontTools.ttLib.removeOverlaps import removeOverlaps
from fontTools.varLib.instancer import OverlapMode, instantiateVariableFont, setRibbiBits

from common import PRET_VF
from full_cache import code_hash, prepare_source, round_simple, rounding_revision, source_items, source_workspace
from full_masters import master_path, repair_composites, write_glyph_index, write_masters
from full_metadata import name_variable, set_style_names, source_instances, transplant_layout
from full_overlaps import overlapping_glyphs
from outline_checks import MASTER_LOCATIONS

VARIABLE = "MongdolVariable.ttf"


def distribution_names(instances):
    return [VARIABLE, *(f"Mongdol-{style}.ttf" for style, _ in instances)]


def distribution_files(out, instances):
    return [out / Path(name).with_suffix(ext) for name in distribution_names(instances)
            for ext in (".ttf", ".woff2")]


@dataclass
class VariableBuild:
    path: Path
    repairs: dict
    seconds: dict


def elapsed(seconds, name, start):
    seconds[name] = round(time.monotonic() - start, 2)
    print(f"{name} {seconds[name]:.2f}s", flush=True)


def build_variable(source_path, directory):
    seconds = {}
    start = time.monotonic()
    prepare_source(source_path, directory)
    simple, composites = source_items(source_path)
    elapsed(seconds, "원본 준비", start)

    start = time.monotonic()
    paths = round_simple(source_path, directory, simple)
    elapsed(seconds, "둥글리기", start)
    previous_round = directory / f"round-{rounding_revision()}.json"
    if previous_round.exists():
        seconds["둥글리기"] += round(json.loads(previous_round.read_text())["seconds"], 2)

    start = time.monotonic()
    write_masters(directory, paths)
    elapsed(seconds, "마스터 쓰기", start)

    start = time.monotonic()
    repairs = repair_composites(source_path, directory, composites, paths)
    write_glyph_index(directory, paths, composites, repairs)
    elapsed(seconds, "합성", start)

    with TTFont(source_path) as source:
        weight = source["fvar"].axes[0]
        design = DesignSpaceDocument()
        for tag, name, limits in (
            ("wght", "Weight", (weight.minValue, weight.defaultValue, weight.maxValue)),
            ("ROND", "Roundness", (0, 100, 100)),
        ):
            axis = AxisDescriptor()
            axis.tag, axis.name = tag, name
            axis.minimum, axis.default, axis.maximum = limits
            design.addAxis(axis)
        for w, rond in MASTER_LOCATIONS:
            master = SourceDescriptor()
            master.path = str(master_path(directory, w, rond))
            master.location = {"Weight": w, "Roundness": rond}
            design.addSource(master)

        start = time.monotonic()
        variable, _, _ = varLib.build(design, exclude=["STAT"], optimize=False)
        elapsed(seconds, "varLib", start)

        start = time.monotonic()
        transplant_layout(variable, source)
        name_variable(variable, source)
        path = directory / VARIABLE
        variable.recalcTimestamp = False
        variable.save(path)
        variable.close()
        elapsed(seconds, "레이아웃 이식 및 저장", start)

    return VariableBuild(path, repairs, seconds)


def build_distribution(source_path, out):
    directory = source_workspace(source_path)
    with TTFont(source_path) as source:
        instances = source_instances(source)
    files = distribution_files(out, instances)
    stamp = directory / "distribution.json"
    revision = code_hash([Path(__file__), Path(__file__).with_name("full_masters.py"),
                          Path(__file__).with_name("full_metadata.py"), Path(__file__).with_name("full_overlaps.py"),
                          Path(__file__).parents[1] / "OFL.txt"])
    revision += rounding_revision()
    cache_inputs = [directory / "glyphs.json", *(master_path(directory, *loc) for loc in MASTER_LOCATIONS)]
    if stamp.exists() and all(path.is_file() for path in [*files, *cache_inputs]):
        saved = json.loads(stamp.read_text())
        if saved["revision"] == revision and saved["files"] == {f.name: code_hash([f]) for f in files}:
            print("Reusing verified build inputs and distribution files", flush=True)
            return

    out.mkdir(parents=True, exist_ok=True)
    build = build_variable(source_path, directory)
    export_distribution(build, out, instances)
    stamp.write_text(json.dumps({"revision": revision, "files": {f.name: code_hash([f]) for f in files},
                                 "seconds": build.seconds}, ensure_ascii=False), encoding="utf-8")


def export_distribution(build, out, instances):
    (out / VARIABLE).write_bytes(build.path.read_bytes())

    start = time.monotonic()
    for style, weight in instances:
        path = out / f"Mongdol-{style}.ttf"
        with TTFont(build.path, recalcTimestamp=False) as font:
            instantiateVariableFont(font, {"wght": weight, "ROND": 100}, inplace=True,
                                    overlap=OverlapMode.KEEP_AND_DONT_SET_FLAGS)
            set_style_names(font, style)
            setRibbiBits(font)
            font.save(path)
        with TTFont(path, recalcTimestamp=False) as font:
            removeOverlaps(font)
            font.save(path)
        with TTFont(path, recalcTimestamp=False) as font:
            residual = overlapping_glyphs(font)
            if residual:
                removeOverlaps(font, glyphNames=residual)
                font.save(path)
        print(f"{path.name}: {len(residual)} glyphs cleaned after integer encoding", flush=True)
    elapsed(build.seconds, "고정 굵기", start)

    start = time.monotonic()
    for name in distribution_names(instances):
        path = out / name
        with TTFont(path, recalcTimestamp=False) as font:
            font.flavor = "woff2"
            font.save(path.with_suffix(".woff2"))
    elapsed(build.seconds, "WOFF2", start)


def main():
    parser = argparse.ArgumentParser(description="Build all Mongdol TTF and WOFF2 fonts")
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    build_distribution(Path(PRET_VF), args.out.resolve())


if __name__ == "__main__":
    main()
