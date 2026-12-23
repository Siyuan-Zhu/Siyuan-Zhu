"""Builds one night for each layout off the middle, on a drawn dark photograph with a lamp, a wall that it lights and a far window, and says where they are;
then one plain night for each other way to draw the bar's line.
python -m tests.test_moves_browser.make_site FOLDER"""
from __future__ import annotations

import datetime
import hashlib
import json
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

from src.sound.listen_page import build_site
from src.sound.scene import SCENES, read_dress
from src.sound.space import APART, PhotoFacts
from tests import listen_records

SIZE = (1200, 800)
# Shares of the photograph: left, top, right, bottom.
PARTS = {"lamp": (.68, .1, .8, .3), "wall": (.82, .08, .98, .5), "far": (.3, .5, .42, .62), "dark": (.02, .1, .14, .45)}
LINES = (("whole", "S1_SLEEVE", None), ("whole", "S1_ENTRY", "frame"), ("whole", "S1_ENTRY", "track"))
FACTS = PhotoFacts((.74, .2), (PARTS["lamp"],), (.04, .1, .3), (), (.36, .56), True)
DRESS = {"bg": "#120c0a", "ink": "#efe6d6", "quiet": "#a3988a", "accent": "#d9a441", "word": "#f3e3bd", "font": "instr_i", "tracking": -.015}
FILLS = {"spine": {"accent": "#ffe2a0"}}   # there the accent fills the word, so it has to be brighter


def photograph() -> Image.Image:
    picture = Image.new("RGB", SIZE, (20, 21, 28))
    draw = ImageDraw.Draw(picture)
    for name, colour in (("wall", (104, 48, 34)), ("lamp", (176, 132, 70)), ("far", (118, 92, 50))):
        left, top, right, bottom = PARTS[name]
        draw.rectangle((left * SIZE[0], top * SIZE[1], right * SIZE[0], bottom * SIZE[1]), fill=colour)
    return picture.filter(ImageFilter.GaussianBlur(6))


if __name__ == "__main__":
    folder = Path(sys.argv[1])
    plates = folder / "plates"
    plates.mkdir(parents=True, exist_ok=True)
    picture = photograph()
    picture.save(folder / "photo.jpg", quality=92)
    records, spaces, lines = [], {}, {}
    for step, (space, template, line) in enumerate([*((space, "S1_BLEED", None) for space in (*SCENES, *APART)), *LINES]):
        date = (datetime.date(2030, 3, 1) + datetime.timedelta(days=step)).isoformat()
        record = listen_records.night(template, date)
        if space == "whole":
            record["bar_style"], lines[date] = line, f"{template} {line or ''}".strip()
        else:
            record["photo_height"] = record["photo_width"] * SIZE[1] / SIZE[0]
        for theme, ending in (("light", ""), ("dark", "-dark")):
            plate = plates / f"{date}{ending}.webp"
            picture.save(plate)
            record["plates"][theme] = hashlib.sha256(plate.read_bytes()).hexdigest()
        records.append(record)
        spaces[date] = space
    report = build_site(records, plates, folder / "site", spaces=spaces, facts={date: FACTS for date in spaces},
                        dresses={date: read_dress(DRESS | FILLS.get(space, {})) for date, space in spaces.items() if space in SCENES})
    assert not report.left_out, report.left_out
    built = {date: report.pictures[date]["space"] for date in spaces}
    assert built == spaces, built
    (folder / "nights.json").write_text(json.dumps({"nights": {date: space for date, space in spaces.items() if date not in lines}, "lines": lines, "parts": PARTS}))
