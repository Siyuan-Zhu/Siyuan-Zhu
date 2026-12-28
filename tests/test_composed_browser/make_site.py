"""Builds the composed pages whose word stands over, under or on the photograph on a phone: photographs in three frames, a word that can be read on the photograph
alone, and drawings; on a wide window a word in a corner; and pages without their piece. python -m tests.test_composed_browser.make_site FOLDER"""
from __future__ import annotations

import copy
import datetime
import hashlib
import json
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

from src.site_publish.composition import Composition, read
from src.site_publish.in_view import upright
from src.sound.composed import ComposedPage, drawing_files
from src.sound.composed_look import _deep
from src.sound.composed_where import WINDOWS, seat, sheet
from src.sound.drawn import Lettering, _stamp
from src.sound.edition import Night, read_night
from src.sound.engrave import H, W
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
        file[name] = {**file[name], **more} if type(file.get(name)) is dict else more
    return file


def on_photograph(kind: str, side: str, **parts) -> dict:
    lit = {"moves": {"light": LIT[side]}, "keep": []}
    return night(night(SOTTO_VOCE, frame={"kind": kind, "focus": [.5, .5], "shows": None}, **lit), **parts)


PAGES = {
    "on it": on_photograph("paper", "right", word={"wide": [.3, .4, .7, .5], "phone": [.36, .4, .64, .5]}),
    "on it, sentence over the bar": on_photograph("paper", "right", word={"wide": [.3, .4, .7, .5], "phone": [.36, .4, .64, .5]}, sentence="bar"),
    "foot": on_photograph("paper", "right", word={"wide": [.3, .4, .7, .5], "phone": "foot"}),
    "head": on_photograph("paper", "left", word={"wide": [.3, .4, .7, .5], "phone": "head"}),
    "foot, its own crop": on_photograph("paper", "left", word={"wide": [.3, .4, .7, .5], "phone": "foot"}, frame={"phone": [0, .5]}),
    "side": on_photograph("side", "left", word={"wide": [.6, .4, .9, .5], "phone": [.36, .4, .64, .5]}),
    "small, foot": on_photograph("small", "right", word={"wide": [.2, .66, .6, .72], "phone": "foot"}, colours={"word": {"is": "#9a8f80", "of": "the wall"}}),
    "small, on it": on_photograph("small", "left", word={"wide": [.6, .66, .9, .72], "phone": [.36, .74, .64, .8]}),
    "small, over": on_photograph("small", "right", word={"wide": [.2, .66, .6, .72], "phone": [.36, .05, .64, .12]}, keep=[[.4, .2, .6, .6]]),
    "dark on bright": night(on_photograph("paper", "right", word={"wide": [.3, .8, .7, .88], "phone": [.36, .8, .64, .88]}),
                            colours={"word": {"is": "#101010", "of": "the lamp's foot"}}, moves={"kind": "nothing", "light": None}, arrival="photograph", act={"by": "visitor"}),
    "drawing": night(GAUDETE, word={"phone": [.42, .18, .88, .35]}),
    "drawing over a strip": night(GAUDETE, frame={"kind": "paper"}, word={"phone": [.42, .18, .88, .35]}, colours={"word": GAUDETE["colours"]["ink"]}),
    "drawing over a strip, head": night(GAUDETE, frame={"kind": "paper"}, sentence="bar", word={"phone": "head"}, colours={"word": GAUDETE["colours"]["ink"]}),
    "drawing, foot": night(GAUDETE, word={"phone": "foot"}),
    "drawing, head": night(GAUDETE, word={"phone": "head"}),
    "drawing, far right": night(GAUDETE, word={"wide": [.728, .029, .978, .142]}, keep=[]),
    "drawing, low left": night(GAUDETE, word={"wide": [.019, .62, .419, .73]}, frame={"focus": [.5, 0]}, keep=[]),
    "drawing low over a strip": night(GAUDETE, word={"wide": [.728, .829, .978, .912]}, frame={"kind": "paper", "focus": [.5, 0]}, colours={"word": GAUDETE["colours"]["ink"]}, keep=[]),
    "dark word low over a strip": night(GAUDETE, word={"wide": [.728, .829, .978, .912], "phone": [.36, .86, .72, .96]}, frame={"kind": "paper", "focus": [.5, 0]}, colours={"word": GAUDETE["colours"]["ground"]}, keep=[]),
    "side, high": on_photograph("side", "right", word={"wide": [.019, .079, .419, .271], "phone": "foot"}),
    "far right": on_photograph("window", "left", word={"wide": [.72, .4, .97, .5], "phone": [.36, .4, .64, .5]}),
    "far right, sentence over the bar": on_photograph("window", "left", word={"wide": [.6, .4, .95, .5], "phone": "foot"}, sentence="bar"),
    "side, opened by a hand": on_photograph("side", "left", word={"wide": [.8, .12, .98, .24], "phone": "foot"}, touch={"kind": "stay", "on": "the room", "at": [.5, .1, 1, .7], "says": "Whoever stays sees more."}),
}

# Pages whose colour or light comes with the piece, and there is none: the night was built without one, or its recording doesn't load.
SILENT = {f"{name}, {why}": file for why in ("no piece", "its recording gone") for name, file in {
    "drawing": PAGES["drawing"], "light": PAGES["on it"],
    "light, gathered by a hand": night(PAGES["on it"], touch={"kind": "linger", "on": "the lamp", "at": LIT["right"], "says": "Whoever stays sees more light."})}.items()}

WORDS = {"drawing, far right": "Orison", "drawing, low left": "Vigil", "drawing low over a strip": "Avent", "dark word low over a strip": "Vigil"}   # the first letter begins right of its place, and left of it

NAMED = {"on it": "Valentino Gemelas-Krawczyk", "drawing": "Valentino Gemelas-Krawczyk"}   # too long to stand beside its label and its source


UPRIGHT = (390, 844), (360, 640), (820, 1180)
WIDE = (1001, 1000), (1024, 768), (1440, 900), (1920, 500), (2560, 1080)


def cut(at: Night, page: Composition) -> dict[str, list[float]]:
    """Where the lines of a drawing make way for the first letter in each kind of window, and the word's baseline, in units of the sheet; and for each wide
    window where composed.py says that the sheet lies."""
    places = {window: seat(at, page, window) for window in WINDOWS if window == "wide" or page.phone}
    strip = lambda high: min(190, max(150, .187 * high)) if page.frame == "paper" else 0
    return {f"{across}x{high}": sheet(places["wide"], page, across, high - strip(high)) for across, high in WIDE} | {window: [_stamp(Lettering.of(at), place.size, place.x, place.base, (W, H)).getbbox()[0], place.base] for window, place in places.items()}


def laid(at: Night, page: Composition) -> dict[str, list[list[float]]]:
    """For each upright window where in_view.py says that the whole photograph lies, or a drawing's sheet, and in which part of the window it is seen."""
    lettering = Lettering.of(at)
    _, width, cap = lettering.places(1)
    return {f"{across}x{high}": [list(box) for box in upright(page, across, high, at.photo_width / at.photo_height, width, cap, _deep(lettering))] for across, high in UPRIGHT}


def main(folder: Path) -> None:
    plates = folder / "plates"
    plates.mkdir(parents=True, exist_ok=True)
    records, pages, names, silent = [], {}, {}, {}
    for step, (name, file) in enumerate((PAGES | SILENT).items()):
        date = datetime.date(2030, 4, 1) + datetime.timedelta(days=step)
        record = listen_records.night("S1_BLEED", date.isoformat())
        record = json.loads(json.dumps(record).replace('"Lantern"', json.dumps(WORDS.get(name, "Lantern"))))
        record["photo"]["name"] = NAMED.get(name, record["photo"]["name"])
        if name.endswith("no piece"):
            record |= {"piece": None, "recording": None}
        record["photo_height"] = record["photo_width"] * SIZE[1] / SIZE[0]
        picture = room((206, 202, 190) if name in ("dark on bright", "side, opened by a hand") else (20, 21, 28))
        picture.save(folder / f"{date}.jpg", quality=92)
        for theme, ending in (("light", ""), ("dark", "-dark")):
            plate = plates / f"{date}{ending}.webp"
            picture.save(plate)
            record["plates"][theme] = hashlib.sha256(plate.read_bytes()).hexdigest()
        at, page = read_night(record), read(file)
        pages[date.isoformat()] = ComposedPage(at, page, drawing_files(at, page, a_drawing()) if page.picture == "drawing" else {})
        if name in SILENT:
            silent[date.isoformat()] = name
        else:
            names[date.isoformat()] = [name, cut(at, page) if page.picture == "drawing" else None, laid(at, page)]
        records.append(record)
    build_site(records, plates, folder / "site", pages=pages)
    (folder / "nights.json").write_text(json.dumps(names), "utf-8")
    (folder / "silent.json").write_text(json.dumps(silent), "utf-8")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
