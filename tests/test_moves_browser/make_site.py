"""Builds one night for each layout off the middle, on a drawn dark photograph with a lamp, a wall that it lights and a far window, and says where they are;
then one plain night for each other way to draw the bar's line, and one night for each thing that can follow the piece in a photograph (moves.py).
python -m tests.test_moves_browser.make_site FOLDER"""
from __future__ import annotations

import datetime
import hashlib
import io
import json
import sys
from dataclasses import replace
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

from src.sound.cast import cast
from src.sound.edition import read_night
from src.sound.listen_page import build_site
from src.sound.moves import Move, lift
from src.sound.scene import SCENES, read_dress
from src.sound.space import APART, BRIGHT, LIGHT, PhotoFacts
from tests import listen_records

SIZE = (1200, 800)
# Shares of the photograph: left, top, right, bottom.
PARTS = {"lamp": (.68, .1, .8, .3), "wall": (.82, .08, .98, .5), "far": (.3, .5, .42, .62), "dark": (.02, .1, .14, .45)}
LINES = (("whole", "S1_SLEEVE", None), ("whole", "S1_ENTRY", "frame"), ("whole", "S1_ENTRY", "track"))
FACTS = PhotoFacts((.74, .2), (PARTS["lamp"],), (.04, .1, .3), (), (.36, .56), True)
DRESS = {"bg": "#120c0a", "ink": "#efe6d6", "quiet": "#a3988a", "accent": "#d9a441", "word": "#f3e3bd", "font": "instr_i", "tracking": -.015}
FILLS = {"spine": {"accent": "#ffe2a0"}}   # there the accent fills the word, so it has to be brighter


# The layout, the template, the picture, what moves in it, and the box that was named.
SONGS = (("whole", "S1_BLEED", "dark", "light"), ("edge", "S1_FRAME", "dark", "light"), ("aside", "S1_BLEED", "dark", None), ("whole", "S1_FRAME", "day", "field"), ("whole", "S1_PLATE", "day", "field"),
         ("across", "S1_BLEED", "day", None), ("corner", "S1_BLEED", "dark", "light"), ("window", "S1_PLATE", "dark", "light"),
         ("light", "S1_PLATE", "dark", "light"), ("window", "S1_PLATE", "day", None), ("window", "S1_BLEED", "dark", None))
BOXES = {"light": PARTS["lamp"], "field": (0, 0, 1, .55)}


def daylight() -> Image.Image:
    """A pale sky with a white cloud over a darker shore."""
    picture = Image.new("RGB", SIZE, (112, 104, 92))
    draw = ImageDraw.Draw(picture)
    for y in range(round(SIZE[1] * .6)):
        draw.line((0, y, SIZE[0], y), fill=(140 + y // 9, 158 + y // 11, 184 + y // 14))
    draw.ellipse((300, 90, 640, 190), fill=(250, 250, 248))
    return picture.filter(ImageFilter.GaussianBlur(6))


def encoded(picture: Image.Image) -> bytes:
    stream = io.BytesIO()
    picture.save(stream, "PNG")
    return stream.getvalue()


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
    pictures = {"dark": photograph(), "day": daylight()}
    records, spaces, lines, songs, facts, casts = [], {}, {}, {}, {}, {}
    plain = [*((space, "S1_BLEED", None) for space in (*SCENES, *APART)), *LINES]
    for step, (space, template, line, light, *song) in enumerate([*((*each, "dark") for each in plain), *((space, template, None, *more) for space, template, *more in SONGS)]):
        picture = pictures[light]
        date = (datetime.date(2030, 3, 1) + datetime.timedelta(days=step)).isoformat()
        record = listen_records.night(template, date)
        facts[date] = FACTS
        if song:
            facts[date] = replace(FACTS, keep=(), heart=(), tones=FACTS.tones if light == "dark" else (.4, .5, .9), moves=Move(song[0], BOXES[song[0]]) if song[0] else BRIGHT, lift=lift(encoded(picture)))
            songs[date] = {"space": space, "light": light, "kind": song[0] or BRIGHT, "box": BOXES.get(song[0], (0, 0, 1, 1))}
        if song and space not in (*SCENES, *APART):
            picture = picture.resize((SIZE[0], round(SIZE[0] * record["photo_height"] / record["photo_width"])))
        elif space == "whole":
            record["bar_style"], lines[date] = line, f"{template} {line or ''}".strip()
        else:
            record["photo_height"] = record["photo_width"] * SIZE[1] / SIZE[0]
        picture.save(folder / f"{date}.jpg", quality=92)
        for theme, ending in (("light", ""), ("dark", "-dark")):
            plate = plates / f"{date}{ending}.webp"
            picture.save(plate)
            record["plates"][theme] = hashlib.sha256(plate.read_bytes()).hexdigest()
        if space == LIGHT:
            casts[date] = cast(encoded(picture), read_night(record).colours["dark"])
        records.append(record)
        spaces[date] = space
    report = build_site(records, plates, folder / "site", spaces=spaces, facts=facts, casts=casts,
                        dresses={date: read_dress(DRESS | FILLS.get(space, {})) for date, space in spaces.items() if space in SCENES})
    assert not report.left_out, report.left_out
    built = {date: report.pictures[date]["space"] for date in spaces}
    assert built == spaces, built
    (folder / "nights.json").write_text(json.dumps({"nights": {date: space for date, space in spaces.items() if date not in {**lines, **songs}}, "lines": lines, "songs": songs, "parts": PARTS}))
