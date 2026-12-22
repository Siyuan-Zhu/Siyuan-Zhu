"""plates.py OUT [--word WORD]: every photo layout, light and dark, on two photographs that this script draws itself."""

import argparse
from pathlib import Path
import sys

from PIL import Image, ImageDraw, ImageFilter

from src.zeitgeist.plate import art_director as director
from src.zeitgeist.plate import edition_look as look

NIGHT = {"gloss": "A lamp kept on for someone still out", "date_iso": "2026-12-20", "credit": "Made-up Photographer"}


def ball() -> Image.Image:
    """One dark ball on pale ground. The layout S1_CAESURA takes only a photograph as empty as this."""
    photo = Image.new("RGB", (1800, 1200), (222, 220, 214))
    ImageDraw.Draw(photo).ellipse((820, 900, 980, 1060), fill=(40, 40, 44))
    return photo


def field() -> Image.Image:
    """An evening field with one lit window: large quiet areas, one warm colour, some grain."""
    size = (1800, 1200)
    sky = Image.linear_gradient("L").resize(size)
    photo = Image.merge("RGB", [sky.point(lambda v, a=a, b=b: int(a + (b - a) * v / 255)) for a, b in ((24, 92), (34, 88), (58, 96))])
    draw = ImageDraw.Draw(photo)
    draw.rectangle((0, 900, 1800, 1200), fill=(18, 24, 30))
    draw.rectangle((1180, 690, 1480, 930), fill=(12, 15, 20))
    draw.polygon(((1150, 700), (1330, 580), (1510, 700)), fill=(12, 15, 20))
    draw.rectangle((1285, 765, 1365, 850), fill=(245, 184, 92))
    noise = Image.effect_noise(size, 18).convert("RGB")
    return Image.blend(photo.filter(ImageFilter.GaussianBlur(2)), noise, 0.05)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--word", default="Vigil")
    parser.add_argument("--need", choices=look.TEMPLATES, help="end with an error when this layout cannot hold the word")
    args = parser.parse_args()
    found = {}
    for photo in (ball(), field()):
        with look.use_lettering("v2+rotate"):
            options, _ = director.build_options(photo, word=args.word, history=(), **NIGHT)
        for option in reversed(options):
            found[option.template] = (photo, option)
    if not found or (args.need and args.need not in found):
        sys.exit(f"{args.need or 'every layout'} cannot hold this word")
    args.out.mkdir(parents=True)
    rows = []
    for template in look.TEMPLATES:
        if template not in found:
            print(f"{template}: not offered for this word")
            continue
        photo, option = found[template]
        pair = look.render_edition_pair(photo, word=args.word, plan=director.to_plan(option, colour_on=False, device="none"), **NIGHT)
        pair[0].convert("RGB").save(args.out / f"{template}.webp")
        rows.append([plate.convert("RGB").resize((600, round(600 * plate.height / plate.width))) for plate in pair])
        print(f"{template}: {option.id}")
    sheet = Image.new("RGB", (1230, sum(row[0].height + 20 for row in rows)), (128, 128, 128))
    top = 10
    for light, dark in rows:
        sheet.paste(light, (10, top))
        sheet.paste(dark, (620, top))
        top += light.height + 20
    sheet.save(args.out / "sheet.png")
    print(f"{len(rows)} of {len(look.TEMPLATES)} layouts drawn, see sheet.png")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
