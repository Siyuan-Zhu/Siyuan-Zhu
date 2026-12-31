"""Whether what is written on a photograph can be read there, before a page is built, and the nearest colour of the photograph that can.

A director chooses a colour by the thing it comes from and can't measure it. So it isn't sent back for a shade: the page takes the nearest colour that is in the
photograph, stands out from the ground and reads in every window. Only when there is none does the director hear of it, with the place that is in the way. Where a line stands is worked out
as composed-where.css lays it; the finished page is still measured (measure.py). A drawing makes its own ground for the word, so it is left to that.
"""
from __future__ import annotations

import copy
from dataclasses import dataclass
import math
from typing import Any, Iterator, Sequence

import numpy as np
from PIL import Image

from src.site_publish.composition import ON_IT, Composition, Impossible, Reason, read
from src.sound import engrave
from src.sound.cast import _LUMINANCE, _linear
from src.sound.composed_look import _least_lit, _mix
from src.sound.composed_where import credits_left, tall as _tall, toward
from src.sound.edition import TEXT_CONTRAST, contrast
from src.sound.scene import LARGE_CONTRAST

WINDOWS = {"a phone": (390, 844), "a phone on its side": (844, 390), "a tablet": (820, 1180), "a tablet on its side": (1194, 754), "a computer": (1440, 900), "a large screen": (1920, 1080)}
SPARE = 1.02             # so much more contrast than is needed, because a line may break elsewhere than here
MOST_OF_IT = 0.95        # of a place has to give the contrast
LOOKED_AT = 480, 320     # pixels: the photograph in which it is looked up
TRIED = 96, 64           # and in which another colour is looked for
HOME = 300, 200          # and in which one is looked up
PLACE = 2000             # one part in so many of the photograph is a place
FIRST = 1.7              # times as large as the sentence is the word on a computer at least, or nobody reads it first
ROOM = 160               # pixels: the play sign, the length of the piece and a stub of the bar between them
TABLET = 700             # pixels: from this width on an upright window has the word under the photograph, whatever place it has on a phone (composed.js)
LEADS = 0.55             # of a phone's width: less, and the word is hardly larger than its sentence
FOREIGN = 0.05           # in OKLab: the colours of three nights lie within .044 of a place in their own photograph, and those of another night mostly beyond this
RUNS, GONE = 0.58, 0.82  # of its width, in the frame side
RUNS_OPEN, GONE_OPEN = 0.45, 0.95  # and where a hand opens it: from the one on it has run out at rest, and to the other it comes back
ON_GROUND = "the bar", "the play sign", "the credits", "the sentence over the bar"  # what keeps the ground under it there, however far a hand opens the page
LETTER = 0.42            # of the size: how wide a letter of the sentence is, about

Box = tuple[float, float, float, float]


@dataclass(frozen=True)
class Line:
    """Something that is written on the photograph: where, in shares of it, and in which of the page's colours."""

    what: str
    colour: str
    least: float
    window: str
    box: Box
    fades: bool = False   # the photograph has begun to run out into the ground there, so it is read on both


def _held(value: float, least: float, most: float) -> float:
    return max(least, min(value, most))


def _margin(page: Composition, across: float, down: float) -> float:
    """How high the strip of ground under the photograph is."""
    if page.frame != "paper":
        return 0
    if across <= down:
        return _held(.38 * down, 300, 330) if across < 700 else 270
    return _held(.205 * down, 182, 208) if page.bar == "strokes" and page.sentence == "bar" else _held(.187 * down, 150, 190)


def _wide(page: Composition, across: float, down: float, shape: float) -> float:
    """How wide the photograph is, in pixels, with what the window cuts off."""
    return max(across, (max(down, 360) - _margin(page, across, down)) * shape)


def _in_the_window(page: Composition, across: float, down: float, shape: float, width: float, cap: float, letters: int) -> Iterator[tuple[str, str, float, Box]]:
    """Each line and its place in pixels, then "photograph" with the photograph's own. width and cap are the word's at size 1."""
    upright, strip = across <= down, page.frame == "paper"
    edge = _held(.032 * across, 22, 64)
    say = _held(.06 * across, 22, 34) if upright else _held(.0195 * across, 20, 34)
    small = 17 if upright else _held(.0094 * across, 15, 19)
    foot = 24 if upright else _held(.044 * down, 20, 48)
    stage = max(down, 360)
    high = stage - _margin(page, across, down)
    wide = _wide(page, across, down, shape)
    tall = wide / shape
    focus = page.focus_phone if upright else page.focus
    x, y = (across - wide) * focus[0], (high - tall) * focus[1]
    side = None if page.frame != "side" else "left" if page.wide[0] + page.wide[2] <= 1 else "right"
    x += {"left": .115, "right": -.115, None: 0}[side] * wide
    left, top, right, bottom = page.phone if upright else page.wide
    begin, end = max(x + wide * left, edge), min(x + wide * right, across - edge)   # what the window shows of the word's place
    size = max(min((end - begin) / width, tall * (bottom - top) / 1.06), min(34, (across - 2 * edge) / width))
    begin = _held(begin, edge, across - edge - size * width)
    if strip and upright:
        say = _held(min(say, size / 1.7), 18, 34)
    spare, middle = across - edge - size * width - begin, (across - size * width) / 2 - begin
    begin += middle if strip and upright and abs(middle) < across / 20 else spare if spare < across / 20 else edge - begin if begin - edge < across / 20 else 0   # near the line that date, credits or bar stand on it stands on it, and near the middle of a phone in the middle
    if side:   # the word has a column of its own there, from its place to the edge
        begin, end = (edge, x + wide * right) if side == "left" else (x + wide * left, across - edge)
        size = max(1, min((end - begin) / width, .11 * across, .2 * high))
        say, small = max(say, .21 * size), max(small, .105 * size)
    if page.frame == "small":   # what the word looks at stands beside the middle of the window, and the word at the edge of its place that is next to the light
        tall = stage * _tall(page, "wide")
        wide, leftward, at = tall * shape, toward(page) == "left", .32 if toward(page) == "left" else .68
        x, y = across * at - wide * page.focus[0], .7 * stage - tall * bottom
        say, size = _held(.0215 * across, 20, 38), min(_held(.053 * across, 34, 106), (.68 * across - edge) / width)
        begin = min(across - edge - size * width, x + wide * left if leftward else max(edge, x + wide * right - size * width))
    under = (.6 * size if page.sentence == "bar" else 3.4 * say + .1 * size) if strip else foot + 1.7 * small + 3.4 * say + 34
    base = max(edge + size * cap, min(y + tall * (top + bottom) / 2 + size * cap / 2, high - under))   # as far from the top as from the side, and over the sentence and the bar
    yield "photograph", "", (5 / 6 if upright else .72) * high if strip else math.inf, (x, y, x + wide, y + tall)   # and from what height it runs out into the ground
    yield "the word", "word", LARGE_CONTRAST, (begin, base - size * cap, begin + size * width, base)
    column = max(size * width, 300)
    room = column if side else max(10.6 * say, 1.12 * size * width) if page.frame == "small" else min(across - begin - edge, max(7 * say, wide * (right - left)))
    long, row_high = letters * LETTER * say, 1.16 * say

    def sentence(what: str, left: float, first: float, inside: float) -> Iterator[tuple[str, str, float, Box]]:   # each of its lines by itself: one that lies on a thing isn't outweighed by the others
        rows = math.ceil(long / inside)
        for row in range(rows):   # the page breaks a sentence into lines of about one length
            yield what, "ink", TEXT_CONTRAST, (left, first + row * row_high, left + min(inside, long if rows == 1 else 1.12 * long / rows), first + (row + 1) * row_high)

    if page.sentence == "word":
        under = base + .95 * say   # and a little lower where a letter of the word goes below its line
        yield from sentence("the sentence under the word", begin, under, room)
    if strip or page.foot == "ground":
        return
    at = edge if upright else begin
    end = across - edge if upright else at + column if side else min(at + column, across - edge - (0 if credits_left(page) else 20.8 * small))
    floor = stage - foot
    over = floor - 40 - 1.55 * small
    yield "the bar", "ink", TEXT_CONTRAST, (at, over, end, floor)
    sign = 1.14 * small if upright or down <= 480 else max(1.14 * small, .9 * say)   # composed.css, --sign
    yield "the play sign", "accent", LARGE_CONTRAST, (at, floor - 13 - sign / 2, at + sign, floor - 13 + sign / 2)
    if page.sentence == "bar":
        room = across - 2 * edge if upright else column if side else min(across - at - edge - (0 if credits_left(page) else 20 * small), 30 * say)
        yield from sentence("the sentence over the bar", at, over - .9 * say - math.ceil(long / room) * row_high, room)
    if not upright and not side:   # on an upright window the credits stand under the photograph, and beside a word with a column of its own on the ground
        begin = edge if credits_left(page) else across - edge - 16 * small
        yield "the credits", "ink", TEXT_CONTRAST, (begin, floor - 7.2 * small, begin + 16 * small, floor)


def written(page: Composition, shape: float, width: float, cap: float, letters: int) -> list[Line]:
    """Every line that stands on the photograph, in every window. A small photograph has most of them round it, on the ground, and on a phone all of them."""
    found = []
    if page.picture == "photograph" and page.wide and (page.phone or page.stands != ON_IT):
        for window, (across, down) in WINDOWS.items():
            if down <= 480 and across >= 1.5 * down or (page.frame in ("side", "small") or page.stands != ON_IT or across >= TABLET) and across <= down:   # there every line stands on the ground, beside the photograph or under it
                continue
            (_, _, fade, whole), *lines = _in_the_window(page, across, down, shape, width, cap, letters)
            leftward = page.wide[0] + page.wide[2] <= 1
            for what, colour, least, box in lines:
                left, top, right, bottom = (_held((side - whole[at % 2]) / (whole[at % 2 + 2] - whole[at % 2]), 0, 1) for at, side in enumerate(box))
                fades = box[3] > fade
                opens = page.frame == "side" and page.touch == "stay"
                if opens and what in ON_GROUND:
                    continue
                if page.frame == "side":   # it runs out into the ground to the side of the word: from RUNS on it does, and from GONE on hardly anything of it is left
                    runs, gone = (RUNS_OPEN, GONE_OPEN) if opens else (RUNS, GONE)
                    fades = left < 1 - runs if leftward else right > runs
                    left, right = (max(left, 1 - gone), right) if leftward else (left, min(right, gone))
                if page.frame == "small":   # only a part of it may show, and that runs out into the ground on every side
                    shown = page.shows or (0, 0, 1, 1)
                    soft = [share * (shown[side % 2 + 2] - shown[side % 2]) * (1 if side < 2 else -1) for side, share in enumerate((.16, .12, .16, .12))]
                    fades = left < shown[0] + soft[0] or top < shown[1] + soft[1] or right > shown[2] + soft[2] or bottom > shown[3] + soft[3]
                    left, top, right, bottom = max(left, shown[0] + soft[0] / 2), max(top, shown[1] + soft[1] / 2), min(right, shown[2] + soft[2] / 2), min(bottom, shown[3] + soft[3] / 2)
                if left < right and top < bottom:
                    found.append(Line(what, colour, least, window, (left, top, right, bottom), fades))
    return found


def _lab(colour: str) -> np.ndarray:
    return engrave.oklab(np.array([int(colour[at:at + 2], 16) for at in (1, 3, 5)]) / 255)


def _hex(colour: np.ndarray) -> str:
    return "#" + "".join(f"{round(value):02x}" for value in colour)


class Palette:
    """The colours of a photograph."""

    def __init__(self, photograph: Image.Image) -> None:
        self.every, self.few = (np.asarray(photograph.convert("RGB").resize(size, Image.Resampling.BOX), float).reshape(-1, 3) for size in (HOME, TRIED))
        self.seen, self.tried = engrave.oklab(self.every / 255), engrave.oklab(self.few / 255)

    def _place(self, colour: str) -> tuple[np.ndarray, float]:
        """The place that is most like it, and how far off its farthest part is."""
        away = np.linalg.norm(self.seen - _lab(colour), axis=1)
        nearest = np.argsort(away)[:len(away) // PLACE]
        return nearest, float(away[nearest[-1]])

    def has(self, colour: str) -> bool:
        return self._place(colour)[1] <= FOREIGN

    def nearest(self, colour: str) -> str:
        return _hex(np.median(self.every[self._place(colour)[0]], axis=0))

    def near(self, colour: str) -> Iterator[str]:
        """Its colours, from the one that is most like this one to the one that is least."""
        yield self.nearest(colour)
        yield from (_hex(self.few[one]) for one in np.argsort(np.linalg.norm(self.tried - _lab(colour), axis=1)))


def _light(colour: str) -> float:
    return float(_linear(np.array([int(colour[at:at + 2], 16) for at in (1, 3, 5)], float)) @ _LUMINANCE)


def _behind(lines: Sequence[Line], light: np.ndarray) -> list[tuple[Line, float, float]]:
    """Each line with the darkest and the brightest of what lies behind most of it."""
    found = []
    for line in lines:
        (left, right), (top, bottom) = ((math.floor(line.box[side] * whole), math.ceil(line.box[side + 2] * whole)) for side, whole in enumerate(LOOKED_AT))
        low, high = np.quantile(light[top:bottom, left:right], (1 - MOST_OF_IT, MOST_OF_IT))
        found.append((line, float(low), float(high)))
    return found


def _reads(tone: Any, line: Line, low: float, high: float) -> Any:
    return ((tone + .05) / (high + .05) >= line.least * SPARE) | ((low + .05) / (tone + .05) >= line.least * SPARE)


def settle(file: dict[str, Any], photograph: Image.Image, width: float, cap: float, letters: int) -> dict[str, Any]:
    """The night's file with colours that are in its photograph and can be read on it. Where a window's foot has none, the photograph runs out into the ground
    there. Raises Impossible when the photograph has none for some other line."""
    palette = Palette(photograph)
    file = _on_the_ground(file, palette)
    page = read(file)
    if page.frame == "window" and page.picture == "photograph" and page.foot == "photograph":
        try:
            return _settle(file, page, photograph, palette, width, cap, letters)
        except Impossible:
            file = {**file, "frame": {**file["frame"], "foot": "ground"}}
            page = read(file)
    return _settle(file, page, photograph, palette, width, cap, letters)


def _on_the_ground(file: dict[str, Any], palette: Palette) -> dict[str, Any]:
    """With four colours of the photograph, and ink and accent far enough from the ground. What isn't a colour is left for read() to refuse."""
    file = copy.deepcopy(file)
    try:
        given = {name: file["colours"][name] for name in ("ground", "ink", "accent", "word")}
        for name, least in (("ground", 0), ("ink", TEXT_CONTRAST), ("accent", LARGE_CONTRAST), ("word", 0)):
            asked, ground = given[name]["is"], given["ground"]["is"]
            stands = lambda colour: contrast(colour, ground) >= least and palette.has(colour)
            if not stands(asked):
                given[name]["is"] = next(filter(stands, palette.near(asked)), asked)
    except (KeyError, TypeError, ValueError):
        pass
    return file


def _leads(lines: Sequence[Line], page: Composition, shape: float, width: float) -> bool:
    """Whether the word on a phone is large enough to be the first thing that is read there. width is the word's at size 1."""
    across, down = WINDOWS["a phone"]
    if page.picture == "drawing" and page.phone:   # the word is a part of the sheet, which fills its frame
        left, top, right, bottom = page.phone
        size = min(engrave.W * (right - left) / width, engrave.H * (bottom - top) / 1.06)
        return size * width * max(across / engrave.W, (down - _margin(page, across, down)) / engrave.H) >= LEADS * across
    word = next((line.box for line in lines if line.what == "the word" and line.window == "a phone"), None)
    return not word or (word[2] - word[0]) * _wide(page, across, down, shape) >= LEADS * across


def on_a_line(lines: Sequence[Line], page: Composition, shape: float) -> bool:
    """Whether the word on a phone begins or ends where the other text does, or stands in the middle. Anywhere else it looks adrift: every line under it begins at the left edge."""
    across, down = WINDOWS["a phone"]
    word = next((line.box for line in lines if line.what == "the word" and line.window == "a phone"), None)
    if not word or page.picture == "drawing":
        return True
    wide, edge = _wide(page, across, down, shape), _held(.032 * across, 22, 64)
    begin, end = ((side * wide + (across - wide) * page.focus_phone[0]) for side in (word[0], word[2]))
    return min(abs(begin - edge), abs(across - edge - end), abs(begin + end - across) / 2) < 1


def comes_first(page: Composition, shape: float, width: float, cap: float, letters: int) -> bool:
    """Whether the word on a computer is clearly larger than its sentence. The word of a drawing is a part of the sheet and as large as its place there."""
    if page.picture == "drawing" or not page.wide:
        return True
    across, down = WINDOWS["a computer"]
    word = next(box for what, _, _, box in _in_the_window(page, across, down, shape, width, cap, letters) if what == "the word")
    return (word[2] - word[0]) / width >= FIRST * _held((.0215 if page.frame == "small" else .0195) * across, 20, 38)


def crowded(page: Composition, shape: float, width: float, cap: float, letters: int) -> str | None:
    """The first wide window in which the bar, which begins under the word, has no room before the credits, so that the two lie over each other. On a drawing the word is a part of the sheet."""
    if page.picture == "drawing" or not page.wide:
        return None
    for window, (across, down) in WINDOWS.items():
        if across > down > 480 and any(what == "the bar" and right - left < ROOM for what, _, _, (left, _, right, _) in _in_the_window(page, across, down, shape, width, cap, letters)):
            return window
    return None


def _settle(file: dict[str, Any], page: Composition, photograph: Image.Image, palette: Palette, width: float, cap: float, letters: int) -> dict[str, Any]:
    shape = photograph.width / photograph.height
    lines, wrong = written(page, shape, width, cap, letters), []
    if not _leads(lines, page, shape, width):
        wrong.append(Reason("the word", "is hardly larger than its sentence", f"{LEADS:.0%} of the window's width", "a phone"))
    if not on_a_line(lines, page, shape):
        wrong.append(Reason("the word", "stands between the edge of the text and the middle, on neither", "one of them", "a phone"))
    if not comes_first(page, shape, width, cap, letters):
        wrong.append(Reason("the word", "is hardly larger than its sentence", "a larger place", "a computer"))
    if window := crowded(page, shape, width, cap, letters):
        wrong.append(Reason("the bar", "lies over the credits", "a place for the word further to the left" + (" or a moving light to the left of the word" if page.frame == "small" else ""), window))
    if not lines:
        if wrong:
            raise Impossible(*wrong)
        return file
    file = copy.deepcopy(file)
    ground = file["colours"]["ground"]["is"]
    behind = _behind(lines, _linear(np.asarray(photograph.convert("RGB").resize(LOOKED_AT, Image.Resampling.BOX), float)) @ _LUMINANCE)
    for name, least in (("ink", TEXT_CONTRAST), ("accent", LARGE_CONTRAST), ("word", 0)):
        mine = [(line, low, high) for line, low, high in behind if line.colour == name]
        least = max([least, *(line.least for line, _, _ in mine if line.fades)])

        def stands(colour: str) -> bool:
            shown = [colour, *([_mix(colour, ground, _least_lit(colour, ground) / 100)] if name == "word" and page.moves == "light" else [])]   # and as it is before the light has come
            return contrast(colour, ground) >= least and all(_reads(_light(one), *each) for one in shown for each in mine)

        given = file["colours"][name]
        if mine and not stands(given["is"]):
            found = next((colour for colour in palette.near(given["is"]) if stands(colour) and palette.has(colour)), None)
            if not found:
                dim = name == "word" and page.moves == "light" and any(all(_reads(_light(colour), *each) for each in mine) for colour in palette.near(given["is"]))
                wrong.append(Reason("the word", "is dim until its light has come, and dim it can't be read where it stands", "a darker place") if dim else Reason(f"the {name}", _why(name, mine, _light(ground))))
                continue
            given["is"] = found
    if wrong:
        raise Impossible(*wrong)
    return file


def _why(name: str, mine: list[tuple[Line, float, float]], ground: float) -> str:
    """Which lines are in each other's way, the ground among them, on which the same color stands. Named once each, with the window where it is worst."""
    wants: dict[str, str] = {}
    for line, low, high in mine:
        dark, pale = (low + .05) / .05 >= line.least * SPARE, 1.05 / (high + .05) >= line.least * SPARE
        ink = "any" if dark and pale else "a dark one" if dark else "a light one" if pale else "none"
        if ink != "any" and wants.get(line.what, ("", ""))[0] != "none":
            wants[line.what] = (ink, line.window)
    def say(what: str, ink: str, window: str) -> str:
        several = what.endswith("credits")
        return f"no color can be read where {what} {'stand' if several else 'stands'} on {window}" if ink == "none" else f"{what} {'need' if several else 'needs'} {ink} on {window}"
    if name != "word" and wants and "none" not in [ink for ink, _ in wants.values()]:
        wants["the page's ground"] = ("a light one" if ground < .18 else "a dark one", "every window")
    told = "; ".join(say(what, *how) for what, how in wants.items())
    return f"has no color in the photograph that reads everywhere: {told or 'they are all too close to the ground'}"
