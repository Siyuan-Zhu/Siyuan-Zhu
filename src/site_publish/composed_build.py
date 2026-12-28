"""The finished page of a composition, for composer.py: built as the night builds it, measured in a browser, and pictured.

A page that can't be, or that has a fault, raises Impossible with a sentence for whoever composed it. When the time is over it raises Stop. Anything else that
goes wrong is a fault of a machine or of our own, and passes through as it is.
"""
from __future__ import annotations

import hashlib
from html import unescape
import io
import json
import math
from pathlib import Path
import re
import time
from typing import Any, Callable, Iterator, Mapping, Sequence

import numpy as np
from PIL import Image

from src.site_publish import in_view, lines
from src.site_publish.composer import Built, Stop
from src.site_publish.composition import Box, Composition, Impossible, Reason
from src.site_publish.director_pages import MOST_BYTES, look, picture
from src.site_publish.legible import Palette
from src.site_publish.lit import spots
from src.site_publish.page_pictures import arrival, shown, still
from src.site_publish.measure import faults
from src.site_publish.untouched import altered, glows, veiled, washed
from src.sound import engrave
from src.sound.composed import ComposedPage, drawing_files, unbuilt
from src.sound.composed_look import _deep
from src.sound.composed_where import seat
from src.sound.drawn import Lettering
from src.sound.edition import Night
from src.sound.listen_page import accepted_nights, build_site
from src.sound.tab_icon import Icon, icons

WINDOWS = ("phone", "phone-flat", "tablet", "tablet-flat", "wide", "large")
KINDS = {"phone": "upright", "tablet": "upright", "tablet-flat": "wide", "wide": "wide", "large": "wide"}   # how each is asked for what must be seen; a phone on its side always has it in the clear
STILL = 2         # of 255: a photograph whose night names no light stays the same while the piece plays
TILE = 16         # pixels: in a square of this side a blur loses what a mix with the ground keeps
ADRIFT = 5        # of 255: how far such a square may lie from every mix of the ground and the finished picture, in the mean
TILES = 4         # so many of them that hang together are a change
ARRIVES = "wide"  # the window in which measure.mjs takes the arrival
NAMES = {"phone": "a phone", "phone-flat": "a phone on its side", "tablet": "a tablet", "tablet-flat": "a tablet on its side", "wide": "a computer", "large": "a large screen",
         "phone-dark": "a phone set to dark", "wide-dark": "a computer set to dark"}   # as legible.WINDOWS has them, so that a page hears the same before it is built and after


def fingerprint(folder: Path) -> str:
    """One name for everything in the night's folder. Its page names the shared files by their content, so they are in it as well."""
    whole = hashlib.sha256()
    for path in sorted(path for path in folder.rglob("*") if path.is_file()):
        whole.update(f"{path.relative_to(folder).as_posix()}\0{hashlib.sha256(path.read_bytes()).hexdigest()}\n".encode())
    return whole.hexdigest()


def kept(night: Night, page: Composition, sizes: Mapping[str, Any]) -> list[Reason]:
    """What must be seen and isn't: a window cuts too much of it."""
    place, found, lettering = seat(night, page, "wide") if page.picture == "drawing" else None, [], Lettering.of(night)
    _, width, cap = lettering.places(1)
    for size, kind in KINDS.items():
        picture, seen = sizes[size]["picture"], sizes[size]["figure"]
        if kind == "upright":
            laid, clear = in_view.upright(page, sizes[size]["width"], sizes[size]["height"], night.photo_width / night.photo_height, width, cap, _deep(lettering))
            seen = max(seen[0], clear[0]), max(seen[1], clear[1]), min(seen[2], clear[2]), min(seen[3], clear[3])
            picture = laid if place else picture
        elif place:
            picture = in_view.drawn(page, place, seen)
        found += in_view.cut_away(page, picture, seen, kind, NAMES[size])
    return found


def _letters(saw: Mapping[str, Any]) -> list[list[float]]:
    """The boxes in which letters and the bar stand. A slanted letter reaches out of its line at the sides, by a share of its size."""
    boxes = [(line, max(4, (line[3] - line[1]) / 20)) for text in saw["texts"] for line in text["lines"]] + [(saw["sound"], 4)] * bool(saw["sound"])
    return [[left - out, top - 4, right + out, bottom + 4] for (left, top, right, bottom), out in boxes]


def _windows(sizes: Mapping[str, Any], seen: Path) -> Iterator[tuple[str, Mapping[str, Any], Callable, Callable, list[list[float]]]]:
    """Each window by its name, what was seen in it, how a box of the page stands in the photograph's frame, its pictures cut to that frame, and where letters stand there."""
    for size in WINDOWS:
        saw = sizes[size]
        left, top, *_ = figure = [round(side) for side in saw["figure"]]
        inside = lambda box: [math.floor(value + 0.5) - (left, top)[side % 2] for side, value in enumerate(box)]   # whole pixels, as the browser paints an image: a half goes up, also below zero

        def shot(kind: str) -> Image.Image:
            with Image.open(seen / f"{size}-{kind}.png") as opened:
                return opened.convert("RGB").crop(figure)
        yield size, saw, inside, shot, [inside(box) for box in _letters(saw)]


def changed(page: Composition, sizes: Mapping[str, Any], photograph: Image.Image, seen: Path) -> list[str]:
    """What the page at rest does to its photograph beyond what untouched.py allows. A drawing is a picture of its own."""
    if page.picture == "drawing":
        return []
    ground, found = [int(page.colours["ground"][at:at + 2], 16) for at in (1, 3, 5)], []
    for size, saw, inside, shot, letters in _windows(sizes, seen):
        placed, rest = inside(saw["picture"]), shot("sheet")
        between = [side - round(saw["figure"][number % 2]) for number, side in enumerate(saw["picture"])]   # a side between two pixels is painted in one of three ways, and a real change shows in all
        what = min((altered(shot("shown"), photograph, place, ground, rest, letters) for place in (placed, between, placed[:2] + between[2:])), key=len) + veiled(rest, placed, ground, letters)
        found += [Reason("", one, window=NAMES[size]) for one in what]
    return found


def played(page: Composition, sizes: Mapping[str, Any], seen: Path) -> list[Reason]:
    """What the piece does to the photograph beyond the light that the night's file names."""
    if page.picture == "drawing":
        return []
    found = []
    for size, saw, inside, shot, letters in _windows(sizes, seen):
        if not saw["music"]:
            continue
        placed, rest, loud = inside(saw["picture"]), shot("sheet"), shot("loud-sheet")
        if page.light:
            light = _on_the_sheet(page.light, placed, rest.size)
            what = glows(rest, loud, placed, light, letters) + washed(shot("shown"), shot("loud"), placed, light, letters)
        else:
            step = _most(rest, loud, letters)
            what = [f"the photograph changes with the piece, by {step:.0f} of 255, and the night's file names no light"] if step > STILL else []
        found += [Reason("", one, window=NAMES[size]) for one in what]
    return found


def arriving(page: Composition, sizes: Mapping[str, Any], seen: Path) -> list[Reason]:
    """What happens to the photograph while the page arrives, beyond coming out of the ground: a blur, colours of another kind, a push or a zoom. Each small
    square may be on its way by its own share, so a light may spread. A drawing is left out: its lines are its arrival."""
    if page.picture == "drawing":
        return []
    saw, ground, found = sizes[ARRIVES], np.array([int(page.colours["ground"][at:at + 2], 16) for at in (1, 3, 5)], float), []
    seconds = json.loads((seen / "measured.json").read_text("utf-8"))["arrival"]
    left, top, right, bottom = (round(side) for side in saw["figure"])

    def tiles(number: int) -> np.ndarray:
        with Image.open(seen / f"{ARRIVES}-arrival-{number}.png") as opened:
            whole = np.asarray(opened.convert("RGB"), float)[max(0, top):bottom, max(0, left):right] - ground
        for box in (*(line for text in saw["texts"] for line in text["lines"]), *([saw["sound"]] if saw["sound"] else [])):   # letters come at a time of their own
            across, down = (slice(max(0, int(box[side]) - max(0, start) - 6), max(0, int(box[side + 2]) - max(0, start) + 7)) for side, start in enumerate((left, top)))
            whole[down, across] = 0
        high, wide = (length // TILE for length in whole.shape[:2])
        return whole[:high * TILE, :wide * TILE].reshape(high, TILE, wide, TILE, 3).swapaxes(1, 2).reshape(high, wide, -1)
    last = tiles(len(seconds))
    for number, second in enumerate(seconds[:-1], 1):
        now = tiles(number)
        share = np.clip((now * last).sum(axis=2) / np.maximum((last * last).sum(axis=2), 1), 0, 1)
        adrift = np.abs(now - share[..., None] * last).mean(axis=2) > ADRIFT
        if max(map(len, spots(adrift)), default=0) >= TILES:
            found.append(Reason("the photograph", f"is blurred, moved or in other colours in {adrift.mean():.0%} of it after {second:.1f} seconds", "that it only comes out of the ground", NAMES[ARRIVES]))
    return found


def foreign(page: Composition, photograph: Image.Image) -> list[str]:
    """The page's colours that are nowhere in its photograph, each with the nearest one that is."""
    there = Palette(photograph)
    return [f"the {name}'s colour {colour} is nowhere in the photograph; the nearest there is {there.nearest(colour)}" for name, colour in page.colours.items() if not there.has(colour)]


def other_piece(html: str, address: str | None) -> list[str]:
    """Whether the page plays another file than the one that was chosen for the night. address is None on a night without a piece."""
    played = [unescape(one) for one in re.findall(r"<(?:audio|video|source)\b[^>]*?\bsrc=\"([^\"]*)\"", html)]
    return [] if played == ([address] if address else []) else ["the page doesn't play the file that was chosen for the night, or not that alone"]


def _on_the_sheet(part: Box, placed: Sequence[float], page: tuple[int, int]) -> Box:
    """A part of the photograph in shares of what the window shows of it."""
    left, top, right, bottom = placed
    seen = max(0, left), max(0, top), min(page[0], right), min(page[1], bottom)
    at = lambda share, side: ((left, top)[side] + share * (right - left, bottom - top)[side] - seen[side]) / (seen[side + 2] - seen[side])
    return at(part[0], 0), at(part[1], 1), at(part[2], 0), at(part[3], 1)


def _most(one: Image.Image, other: Image.Image, letters: Sequence[Sequence[float]]) -> float:
    """The largest difference of two pictures away from the letters, of 255."""
    apart = np.abs(np.asarray(one, float) - np.asarray(other, float)).max(axis=2)
    for left, top, right, bottom in letters:
        apart[max(0, int(top)):max(0, int(bottom) + 1), max(0, int(left)):max(0, int(right) + 1)] = 0
    return float(apart.max(initial=0))


class Builder:
    """Builds and measures the pages of one night. record is the night's private record, plates the folder with its two plates, work a folder that is not there
    yet, and until the time.monotonic() at which nothing more is begun."""

    def __init__(self, record: Mapping[str, Any], plates: Path, photograph: bytes, work: Path, until: float) -> None:
        self.night = next(iter(accepted_nights([record], plates)[0].values()), None)
        if self.night is None:
            raise ValueError("the record or its plates are not right")
        self.record, self.plates, self.photograph, self.work, self.until = record, plates, photograph, work, until
        work.mkdir(parents=True)
        (work / "photograph.jpg").write_bytes(photograph)
        with Image.open(io.BytesIO(photograph)) as opened:
            self.image = opened.convert("RGB")
        self.drawings: dict[str, engrave.Drawing] = {}   # by the colour of their lines: a changed page draws the same ones
        self.made = 0

    def composed(self, page: Composition) -> ComposedPage:
        if why := unbuilt(page):
            raise Impossible(why)
        if page.moves == "shade":
            raise Impossible("no measure knows yet that a photograph may come out of a shade, so somebody has to look at such a page")
        if page.picture != "drawing":
            return ComposedPage(self.night, page)
        if not lines.drawable(*self.image.size):
            raise Impossible(lines.NOT_SHAPED)
        ink = page.colours["ink"]
        if ink not in self.drawings:
            try:
                self.drawings[ink] = engrave.draw_photograph(self.photograph, own=ink)
            except engrave.NoDrawing:
                raise Impossible(lines.NO_LINES) from None
        if why := lines.upside_down(self.drawings[ink], page.colours["ground"], ink):
            raise Impossible(why)
        if page.moves == "color" and (why := lines.colourless(self.drawings[ink], page.colours["ground"], ink)):
            raise Impossible(why)
        return ComposedPage(self.night, page, drawing_files(self.night, page, self.drawings[ink]))

    def site(self, page: Composition, out: Path) -> Path:
        """The whole site with this page as its night; the night's own folder is given back."""
        date = str(self.night.date)
        icon = icons(self.photograph, Icon(page.finish, page.icon), None, (page.colours["ground"], page.colours["accent"]))
        report = build_site([self.record], self.plates, out, pages={date: self.composed(page)}, icons={date: icon} if icon else None)
        if (weight := report.pictures[date]["disk_bytes"]) > MOST_BYTES:
            raise Impossible(f"the page weighs {weight / 1000:.0f} kB, and {MOST_BYTES / 1000:.0f} is the most")
        return out / date

    def __call__(self, page: Composition) -> Built:
        """The finished page, looked at twice: at rest first, and as it arrives and plays only when nothing is wrong at rest, because that takes longer."""
        if self.until <= time.monotonic():
            raise Stop("no_time")
        if strange := foreign(page, self.image):
            raise Impossible("; ".join(strange))
        self.made += 1
        work = self.work / str(self.made)
        folder = self.site(page, work / "site")
        seen = work / "seen"
        sizes = self._look(work, "rest")
        other = [Reason("", one) for one in other_piece((folder / "index.html").read_text("utf-8"), self.night.audio if self.night.piece else None)]
        self._pass(work, "rest", other + kept(self.night, page, sizes) + changed(page, sizes, self.image, seen))
        sizes = self._look(work, "piece")
        late = arriving(page, sizes, seen)
        self._pass(work, "piece", played(page, sizes, seen) + late, bool(late))
        return Built({"loud": picture(seen), **shown(seen)}, fingerprint(folder))

    def _look(self, work: Path, which: str) -> dict[str, Any]:
        if (seconds := self.until - time.monotonic()) <= 0:
            raise Stop("no_time")
        return look(work, str(self.night.date), self.work / "photograph.jpg", seconds, which)

    def _pass(self, work: Path, which: str, more: Sequence[Reason], comes_wrong: bool = False) -> None:
        """Stops at a page in which this look found a fault, and shows the page as this look saw it."""
        seen = work / "seen"
        found = [*(Reason("", fault.what, window=NAMES.get(fault.size, "")) for fault in faults(seen, None, self.image.size, work / "site", (which,))), *more]
        if not found:
            return
        if comes_wrong:
            view = arrival(seen, json.loads((seen / "measured.json").read_text("utf-8"))["arrival"])
        elif which == "piece":
            view = picture(seen)
        else:
            view = still(seen, "phone" if found[0].window in (NAMES["phone"], NAMES["tablet"], NAMES["phone-dark"]) else "wide")
        raise Impossible(*found, pictures=[view])
