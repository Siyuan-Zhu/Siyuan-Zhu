"""Builds a site of generated nights for check.mjs: every template on the whole-photograph page, each with a tall, a wide and a square photograph.
python -m tests.test_whole_fold_browser.make_site FOLDER"""
from __future__ import annotations

import hashlib
import io
import json
import sys
from pathlib import Path

from PIL import Image, ImageDraw

from src.sound.listen_page import build_site
from tests import listen_records

# In units of the edition's 1200 grid, as a record holds them.
SHAPES = {"tall": (600, 900), "wide": (1200, 675), "square": (800, 800)}


def picture(width: int, height: int) -> Image.Image:
    """A photograph of the given shape: a soft gradient with a frame, so that a crop would show."""
    image = Image.new("RGB", (width, height), "#6d7a80")
    draw = ImageDraw.Draw(image)
    for row in range(0, height, 8):
        tone = 70 + row * 90 // height
        draw.rectangle((0, row, width, row + 8), fill=(tone, tone + 10, tone + 20))
    draw.rectangle((0, 0, width - 1, height - 1), outline="#f2c14e", width=12)
    return image


if __name__ == "__main__":
    folder = Path(sys.argv[1])
    plates, records, nights = folder / "plates", [], {}
    plates.mkdir(parents=True, exist_ok=True)
    day = 1
    for template in listen_records.TEMPLATES:
        for shape, (width, height) in SHAPES.items():
            date = f"2030-05-{day:02d}"
            day += 1
            record = listen_records.night(template, date) | {"photo_width": width, "photo_height": height}
            for theme, ending in (("light", ""), ("dark", "-dark")):
                plate = plates / f"{date}{ending}.webp"
                picture(600, 400).save(plate)
                record["plates"][theme] = hashlib.sha256(plate.read_bytes()).hexdigest()
            data = io.BytesIO()
            picture(width * 2, height * 2).save(data, "JPEG", quality=70)
            (folder / f"{date}.jpg").write_bytes(data.getvalue())
            records.append(record)
            nights[date] = [template, shape]
    report = build_site(records, plates, folder / "site")
    assert not report.left_out, report.left_out
    (folder / "nights.json").write_text(json.dumps(nights))
