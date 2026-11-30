import argparse
import shutil
import time
import zipfile
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from fontTools.ttLib import TTFont
from fontTools.varLib.instancer import OverlapMode, instantiateVariableFont

from full_metadata import set_style_names, source_instances
from full_overlaps import export_static

ROOT = Path(__file__).resolve().parents[1]
ROUNDNESS = (0, 13, 25, 38, 50, 63, 75, 88)


def export_variable(variable, out, rond):
    with TTFont(variable, recalcTimestamp=False) as font:
        for instance in font['fvar'].instances:
            instance.coordinates['ROND'] = rond
        instantiateVariableFont(font, {'ROND': rond}, inplace=True, overlap=OverlapMode.KEEP_AND_SET_FLAGS)
        set_style_names(font, 'Regular', rond, variable=True)
        for instance in font['fvar'].instances:
            style = font['name'].getDebugName(instance.subfamilyNameID)
            instance.postscriptNameID = font['name'].addName(f'MongdolR{rond}Variable-{style}')
        font.save(out / f'MongdolVariable-R{rond}.ttf')


def main():
    parser = argparse.ArgumentParser(description='Export roundness-specific static Mongdol fonts')
    parser.add_argument('--dist', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--jobs', type=int, required=True)
    args = parser.parse_args()
    start = time.monotonic()
    args.out.mkdir(parents=True, exist_ok=True)
    for path in args.dist.iterdir():
        if path.is_file():
            shutil.copy2(path, args.out / path.name)
    variable = args.dist / 'MongdolVariable.ttf'
    with TTFont(variable) as font:
        instances = source_instances(font)
    with ProcessPoolExecutor(max_workers=args.jobs) as pool:
        futures = [pool.submit(export_static, variable, args.out, style, weight, rond)
                   for rond in ROUNDNESS for style, weight in instances]
        for future in futures:
            future.result()
        futures = [pool.submit(export_variable, variable, args.out, rond) for rond in (*ROUNDNESS, 100)]
        for future in futures:
            future.result()
    with zipfile.ZipFile(args.out / 'Mongdol-All.zip', 'w', compression=zipfile.ZIP_DEFLATED) as archive:
        archive.write(variable, variable.name)
        for rond in (*ROUNDNESS, 100):
            path = args.out / f'MongdolVariable-R{rond}.ttf'
            archive.write(path, path.name)
        for rond in (*ROUNDNESS, 100):
            for style, _ in instances:
                name = f'Mongdol-{style}.ttf' if rond == 100 else f'Mongdol-R{rond}-{style}.ttf'
                archive.write(args.out / name, name)
        archive.write(ROOT / 'OFL.txt', 'OFL.txt')
    print(f'고정 글꼴 생성 및 압축: {time.monotonic() - start:.2f}초', flush=True)


if __name__ == '__main__':
    main()
