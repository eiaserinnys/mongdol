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
    small = ImageFont.truetype(str(args.font), 30)
    small.set_variation_by_axes([650, 100])
    large = ImageFont.truetype(str(args.font), 210)
    large.set_variation_by_axes([650, 100])
    sharp = ImageFont.truetype(str(args.font), 64)
    sharp.set_variation_by_axes([650, 0])
    round_font = ImageFont.truetype(str(args.font), 64)
    round_font.set_variation_by_axes([650, 100])
    draw.text((72, 48), 'MONGDOL / VARIABLE TYPEFACE', font=small, fill='#506157')
    draw.text((64, 108), '몽돌', font=large, fill='#202d27')
    draw.text((75, 424), '뾰족', font=sharp, fill='#a84728')
    draw.text((360, 424), '→', font=small, fill='#506157')
    draw.text((450, 424), '둥글', font=round_font, fill='#202d27')
    draw.text((75, 546), '뾰족함과 둥글음 사이', font=small, fill='#506157')
    args.out.parent.mkdir(parents=True, exist_ok=True)
    image.save(args.out)


if __name__ == '__main__':
    main()
