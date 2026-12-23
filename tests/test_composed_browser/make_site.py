"""Builds the composed pages whose word stands over, under or on the photograph on a phone: photographs in three frames, a word that can be read on the photograph
alone, and three drawings. python -m tests.test_composed_browser.make_site FOLDER"""
from __future__ import annotations

import copy
import datetime
import hashlib
import json
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

from src.site_publish.composition import read
from src.sound.composed import ComposedPage, drawing_files
from src.sound.edition import read_night
from src.sound.listen_page import build_site
from tests import listen_records
from tests.test_composed import a_drawing
from tests.test_composition import GAUDETE, SOTTO_VOCE

SIZE = (1200, 800)
LIT = {"left": [.02, .2, .12, .6], "right": [.88, .2, .98, .6]}


def room(ground: tuple[int, int, int]) -> Image.Image:
    picture = Image.new("RGB", SIZE, ground)
    draw = ImageDraw.Draw(picture)
    for left, top, right, bottom in LIT.values():
        draw.rectangle((left * SIZE[0], top * SIZE[1], right * SIZE[0], bottom * SIZE[1]), fill=(240, 200, 140))
    return picture.filter(ImageFilter.GaussianBlur(4))


def night(base: dict, **parts) -> dict:
    file = copy.deepcopy(base)
    for name, more in parts.items():
        file[name] = {**file[name], **more} if type(file[name]) is dict else more
    return file


def on_photograph(kind: str, side: str, **parts) -> dict:
    lit = {"moves": {"light": LIT[side]}, "keep": []}
    return night(night(SOTTO_VOCE, frame={"kind": kind, "focus": [.5, .5], "shows": None}, **lit), **parts)


PAGES = {
    "on it": on_photograph("paper", "right", word={"wide": [.3, .4, .7, .5], "phone": [.36, .4, .64, .5]}),
    "foot": on_photograph("paper", "right", word={"wide": [.3, .4, .7, .5], "phone": "foot"}),
    "head": on_photograph("paper", "left", word={"wide": [.3, .4, .7, .5], "phone": "head"}),
    "foot, its own crop": on_photograph("paper", "left", word={"wide": [.3, .4, .7, .5], "phone": "foot"}, frame={"phone": [0, .5]}),
    "side": on_photograph("side", "left", word={"wide": [.6, .4, .9, .5], "phone": [.36, .4, .64, .5]}),
    "small, foot": on_photograph("small", "right", word={"wide": [.2, .66, .6, .72], "phone": "foot"}, colours={"word": {"is": "#9a8f80", "of": "the wall"}}),
    "dark on bright": night(on_photograph("paper", "right", word={"wide": [.3, .8, .7, .88], "phone": [.36, .8, .64, .88]}),
                            colours={"word": {"is": "#101010", "of": "the lamp's foot"}}, moves={"kind": "nothing", "light": None}, arrival="photograph", act={"by": "visitor"}),
    "drawing": night(GAUDETE, word={"phone": [.42, .18, .88, .35]}),
    "drawing, foot": night(GAUDETE, word={"phone": "foot"}),
    "drawing, head": night(GAUDETE, word={"phone": "head"}),
}


def main(folder: Path) -> None:
    plates = folder / "plates"
    plates.mkdir(parents=True, exist_ok=True)
    records, pages, names = [], {}, {}
    for step, (name, file) in enumerate(PAGES.items()):
        date = datetime.date(2030, 4, 1) + datetime.timedelta(days=step)
        record = listen_records.night("S1_BLEED", date.isoformat())
        record["photo_height"] = record["photo_width"] * SIZE[1] / SIZE[0]
        picture = room((206, 202, 190) if name == "dark on bright" else (20, 21, 28))
        picture.save(folder / f"{date}.jpg", quality=92)
        for theme, ending in (("light", ""), ("dark", "-dark")):
            plate = plates / f"{date}{ending}.webp"
            picture.save(plate)
            record["plates"][theme] = hashlib.sha256(plate.read_bytes()).hexdigest()
        at, page = read_night(record), read(file)
        pages[date.isoformat()] = ComposedPage(at, page, drawing_files(at, page, a_drawing()) if page.picture == "drawing" else {})
        names[date.isoformat()] = name
        records.append(record)
    build_site(records, plates, folder / "site", pages=pages)
    (folder / "nights.json").write_text(json.dumps(names), "utf-8")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
