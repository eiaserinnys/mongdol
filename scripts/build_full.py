import argparse
import json
import time
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from itertools import repeat
from pathlib import Path

from fontTools import varLib
from fontTools.designspaceLib import AxisDescriptor, DesignSpaceDocument, SourceDescriptor
from fontTools.ttLib import TTFont

from common import PRET_VF, worker_count
from full_cache import code_hash, prepare_source, round_simple, rounding_revision, source_items, source_workspace
from full_masters import master_path, read_glyph, repair_composites, write_glyph_index, write_masters
from full_metadata import name_variable, source_instances, transplant_layout
from full_overlaps import export_static
from outline_checks import MASTER_LOCATIONS
from seam_gvar import install_variations

VARIABLE = "MongdolVariable.ttf"
ROUNDNESS = (0, 13, 25, 38, 50, 63, 75, 88, 100)


def distribution_names(instances):
    return [VARIABLE, *(f"Mongdol-{style}.ttf" for style, _ in instances)]


def distribution_files(out, instances):
    return [out / Path(name).with_suffix(ext) for name in distribution_names(instances)
            for ext in (".ttf", ".woff2")]


def stamped_distribution_files(out, instances):
    return distribution_files(out, instances) + [out / f"Mongdol-R{rond}-{style}.ttf"
                                                  for rond in ROUNDNESS[:-1] for style, _ in instances]


@dataclass
class VariableBuild:
    path: Path
    repairs: dict
    seconds: dict


def elapsed(seconds, name, start):
    seconds[name] = round(time.monotonic() - start, 2)
    print(f"{name} {seconds[name]:.2f}s", flush=True)


def interpolate_masters(source, directory):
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

    return varLib.build(design, exclude=["STAT"], optimize=False)[0]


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
        start = time.monotonic()
        variable = interpolate_masters(source, directory)
        glyph_index = json.loads((directory / "glyphs.json").read_text())["glyphs"]
        count = install_variations(variable, ((name, read_glyph(paths[name])["out"])
                                   for name, row in glyph_index.items() if row.get("intermediate_weights")))
        print(f"중간 굵기 보정 {count}자", flush=True)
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
    files = stamped_distribution_files(out, instances)
    stamp = directory / "distribution.json"
    revision = code_hash([Path(__file__), Path(__file__).with_name("seam_gvar.py"), Path(__file__).with_name("seam_midpoint.py"),
                          Path(__file__).with_name("seam_verify.py"), Path(__file__).with_name("full_masters.py"),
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

    with ProcessPoolExecutor(max_workers=worker_count()) as pool:
        start = time.monotonic()
        tasks = [(style, weight, rond) for rond in ROUNDNESS for style, weight in instances]
        list(pool.map(export_static, repeat(build.path), repeat(out), *zip(*tasks)))
        elapsed(build.seconds, "고정 굵기", start)

        start = time.monotonic()
        list(pool.map(export_woff2, (out / name for name in distribution_names(instances))))
        elapsed(build.seconds, "WOFF2", start)


def export_woff2(path):
    with TTFont(path, recalcTimestamp=False) as font:
        font.flavor = "woff2"
        font.save(path.with_suffix(".woff2"))


def main():
    parser = argparse.ArgumentParser(description="Build all Mongdol TTF and WOFF2 fonts")
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    build_distribution(Path(PRET_VF), args.out.resolve())


if __name__ == "__main__":
    main()
