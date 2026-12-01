import argparse
from pathlib import Path

from fontTools.pens.boundsPen import BoundsPen
from fontTools.pens.recordingPen import DecomposingRecordingPen, replayRecording
from fontTools.pens.svgPathPen import SVGPathPen
from fontTools.pens.transformPen import TransformPen
from fontTools.ttLib import TTFont

from common import PRET_VF

CHARACTER = '돌'
LABEL = "겹쳐 그린 획 조각, 한 덩어리로 합친 모양, 모서리를 둥글게 깎은 모양으로 이어지는 '돌' 자"
GAP = 380
ARROW_HALF_LENGTH, ARROW_HEAD_LENGTH, ARROW_HEAD_HALF, ARROW_SHAFT_HALF = 100, 90, 75, 18


def contours(font_path, location):
    with TTFont(font_path) as font:
        glyphs = font.getGlyphSet(location=location)
        recording = DecomposingRecordingPen(glyphs)
        glyphs[font.getBestCmap()[ord(CHARACTER)]].draw(recording)
    found, current = [], []
    for command in recording.value:
        current.append(command)
        if command[0] in ('closePath', 'endPath'):
            found.append(current)
            current = []
    return found


def bounds(commands):
    pen = BoundsPen(None)
    replayRecording(commands, pen)
    return pen.bounds


def number(value):
    return f'{round(value, 1) + 0.0:.1f}'


def path(name, commands, left, top):
    pen = SVGPathPen(None, ntos=number)
    replayRecording(commands, TransformPen(pen, (1, 0, 0, -1, left, top)))
    return f'<path class="{name}" d="{pen.getCommands()}"/>'


def arrow(center, middle):
    tail, tip = center - ARROW_HALF_LENGTH, center + ARROW_HALF_LENGTH
    neck = tip - ARROW_HEAD_LENGTH
    points = ((tail, middle - ARROW_SHAFT_HALF), (neck, middle - ARROW_SHAFT_HALF), (neck, middle - ARROW_HEAD_HALF), (tip, middle),
              (neck, middle + ARROW_HEAD_HALF), (neck, middle + ARROW_SHAFT_HALF), (tail, middle + ARROW_SHAFT_HALF))
    return f'<path class="making-arrow" d="M{"L".join(f"{number(x)} {number(y)}" for x, y in points)}Z"/>'


def figure(mongdol, pretendard):
    pieces = contours(pretendard, {'wght': 930})
    merged = contours(mongdol, {'wght': 930, 'ROND': 0})
    rounded = contours(mongdol, {'wght': 930, 'ROND': 100})
    panels = (('making-piece', pieces), ('making-merged', [sum(merged, [])]), ('making-round', [sum(rounded, [])]))
    boxes = [bounds(sum(shapes, [])) for _, shapes in panels]
    bottom, top = min(box[1] for box in boxes), max(box[3] for box in boxes)
    lines, left = [], 0
    for index, ((name, shapes), box) in enumerate(zip(panels, boxes)):
        if index:
            lines.append(arrow(left + GAP / 2, (top - bottom) / 2))
            left += GAP
        paths = ''.join(path(name, commands, left - box[0], top) for commands in shapes)
        lines.append(f'<g class="making-panel">{paths}</g>')
        left += box[2] - box[0]
    root = (f'<svg xmlns="http://www.w3.org/2000/svg" class="making-figure" viewBox="0 0 {number(left)} {number(top - bottom)}" '
            f'role="img" aria-label="{LABEL}">')
    return '\n'.join(('<?xml version="1.0" encoding="UTF-8"?>', root, *lines, '</svg>', ''))


def main():
    parser = argparse.ArgumentParser(description='Draw the three-step figure for the making section')
    parser.add_argument('--mongdol', required=True, type=Path)
    parser.add_argument('--out', required=True, type=Path)
    parser.add_argument('--pretendard', type=Path, default=Path(PRET_VF))
    args = parser.parse_args()
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_bytes(figure(args.mongdol, args.pretendard).encode('utf-8'))
    print(f'그림 생성: {args.out}')


if __name__ == '__main__':
    main()
