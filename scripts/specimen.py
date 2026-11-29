import argparse
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont


def main():
    parser = argparse.ArgumentParser(description='Draw the Mongdol specimen')
    parser.add_argument('--font', required=True, type=Path)
    parser.add_argument('--out', required=True, type=Path)
    args = parser.parse_args()
    image = Image.new('RGB', (1200, 630), '#f4f1e9')
    draw = ImageDraw.Draw(image)
    label = ImageFont.truetype(str(args.font), 52)
    label.set_variation_by_axes([650, 100])
    sharp = ImageFont.truetype(str(args.font), 240)
    sharp.set_variation_by_axes([650, 0])
    rounded = ImageFont.truetype(str(args.font), 240)
    rounded.set_variation_by_axes([650, 100])
    draw.text((66, 100), 'ROND 0', font=label, fill='#506157')
    draw.text((650, 100), 'ROND 100', font=label, fill='#506157')
    draw.text((55, 205), '몽돌', font=sharp, fill='#a84728')
    draw.text((630, 205), '몽돌', font=rounded, fill='#202d27')
    args.out.parent.mkdir(parents=True, exist_ok=True)
    image.save(args.out)


if __name__ == '__main__':
    main()
