import argparse
import re
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont


def light_colors():
    css = (Path(__file__).resolve().parents[1] / "site/style.css").read_text(encoding="utf-8")
    return dict(re.findall(r"--([\w-]+):\s*(#[0-9a-fA-F]{6})", css.split("@media (prefers-color-scheme: dark)")[0]))


def main():
    parser = argparse.ArgumentParser(description='Draw the Mongdol specimen')
    parser.add_argument('--font', required=True, type=Path)
    parser.add_argument('--out', required=True, type=Path)
    args = parser.parse_args()
    colors = light_colors()
    width, height = 1200, 630
    image = Image.new('RGB', (width, height), colors['bg'])
    draw = ImageDraw.Draw(image)
    label = ImageFont.truetype(str(args.font), 52)
    label.set_variation_by_axes([650, 100])
    sharp = ImageFont.truetype(str(args.font), 240)
    sharp.set_variation_by_axes([650, 0])
    rounded = ImageFont.truetype(str(args.font), 240)
    rounded.set_variation_by_axes([650, 100])
    labels = ('ROND 0', 'ROND 100')
    fonts = (sharp, rounded)
    label_boxes = [draw.textbbox((0, 0), text, font=label) for text in labels]
    glyph_boxes = [draw.textbbox((0, 0), '몽돌', font=font) for font in fonts]
    glyph_widths = [box[2] - box[0] for box in glyph_boxes]
    label_height = max(box[3] - box[1] for box in label_boxes)
    glyph_height = max(box[3] - box[1] for box in glyph_boxes)
    group_gap, label_gap = 120, 72
    left = (width - sum(glyph_widths) - group_gap) // 2
    top = (height - label_height - label_gap - glyph_height) // 2
    for index, (name, font, color) in enumerate(zip(labels, fonts, (colors['accent'], colors['ink']))):
        x = left if index == 0 else left + glyph_widths[0] + group_gap
        label_box, glyph_box = label_boxes[index], glyph_boxes[index]
        draw.text((x - label_box[0], top - label_box[1]), name, font=label, fill=colors['muted'])
        draw.text((x - glyph_box[0], top + label_height + label_gap - glyph_box[1]), '몽돌', font=font, fill=color)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    image.save(args.out)


if __name__ == '__main__':
    main()
