"""Whether a finished page is whole and readable, from what measure.mjs saw in a browser: the boxes of its texts, and pictures with its letters as they are, clear, black and white.

It says pass or fail with a reason, never which page is better. What it cannot measure counts as a failure.

whole      every word, the sentence, the bar and the credits stand inside the page, uncut, and no text lies on another
readable   each text stands out from the pixels that are really behind its letters
picture    the parts of the photograph that somebody named are inside the window, and no letter lies on their hearts
first      the word, the sentence and the way to play stand on the first screen, but for a phone held sideways, which has no room for them
steady     the page came to rest, no script failed, and nothing makes the page wider than the window
clean      a press on the photograph leaves nothing of the word behind, and the next one brings the first page back
plays      the piece starts, its bar shows it, and the music controls are told what it is
light      what follows the piece is seen, burns nothing out, darkens nothing, stays off the page and the letters, and ends with the piece
carried    every file that the page names is there, and the night's icon reads at the size of a tab
"""
from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Sequence

import numpy as np
from PIL import Image, ImageFilter

from src.site_publish.lines import COLOURED, coloured
from src.sound.cast import _LUMINANCE, _linear
from src.sound.scene import SCENES
from src.sound.space import SHEET_H, SHEET_W, PhotoFacts
from src.sound.tab_icon import READS, reads

SIZES = ("phone", "phone-flat", "tablet", "tablet-flat", "wide", "large", "phone-dark", "wide-dark")
OFF_COLOUR, COVERED = 12, 0.03   # of 255: how far a letter of a drawing's word may lie from its colour, and how much of the word may lie further off
PICTURES = ("shown", "bare", "black", "white")
LOOKS = ("rest", "piece")   # what measure.mjs does one after the other: the page at rest, and how it arrives, plays, is touched and comes on a slow line
ALONG = "wide"      # the window in which it goes through the piece (measure.mjs, ARRIVES)
QUIET, LOUDEST = "a quiet place", "the loudest place"   # what it calls two of the moments there
CALM = "wide"       # the window in which measure.mjs also looks as a visitor who asked for less motion
CONTRAST, LARGE_CONTRAST = 4.5, 3.0     # WCAG 2.2, 1.4.3
LARGE, LARGE_BOLD = 24, 18.66
AMONG = 1.9         # what a drawing's word needs where the lines round it are hardest on it
WORST = 5           # the share of the pixels, in percent, that may be worse than the contrast that counts: a single bright leaf is no fault
LETTER = 24         # a pixel belongs to a letter when it changes by this much, of 255, between black letters and white ones
FEWEST = 12         # a text with fewer such pixels cannot be seen
SLACK = 1.5         # CSS pixels: rounding, and the side bearings of the letters
MARKED = 0.02       # a mark in the photograph is made by hand: so much of the photograph may be cut from it
TOUCH = 3           # two texts overlap when their lines share more than this, in both directions
SIGN = 9            # half the height of the play sign, which stands in the middle of what a finger presses
PRESS = 24          # the least height of what a finger presses
AIR, LEAST_AIR = 0.36, 8   # the least room between the letters of the word and of the sentence: in heights of the sentence's type, and in pixels
SAME, PATCH = 2, 8  # two pictures of the same thing may differ by this much, of 255, in any square of so many pixels
LINED = 0.5         # CSS pixels: the dot of the bar may lie this far off the middle of its line
WAITS = 7           # seconds: so long a phone on a slow line waits at most for the word and for the picture. The three nights take 2.6 to 4.9
SEEN = 10           # what follows the piece changes the brightest twentieth of its place by at least this much, of 255
UNLIKE, FOLLOWS = 20, 0.9   # where the piece's loudest place is this much louder than a quiet one, of 100, the light has at most this share of its strength at the quiet one
WHITE, PALE, BURNT = 250, 235, 0.02   # so much of the photograph may turn white that was not pale before
DARKER = 3          # and no more than one pixel in a hundred may lose this much
LASTS = {"strokes": "count", "light": "letters"}   # what a composed page keeps at the end of the piece, by what moves: a count that is complete, letters that were lit
FILLS = ("spine", "room")   # the layouts whose word takes a colour as the piece goes on
LIT = ("corner", "spine", "room", "aside", "facing", "across", "light")   # layouts with a light of their own

Box = tuple[float, float, float, float]


@dataclass(frozen=True)
class Fault:
    size: str
    check: str
    what: str

    def __str__(self) -> str:
        return f"{self.size}: {self.check}: {self.what}"


def shared(one: Box, other: Box) -> tuple[float, float]:
    """How far two boxes lie on each other, across and down. Nothing or less when they are apart."""
    return min(one[2], other[2]) - max(one[0], other[0]), min(one[3], other[3]) - max(one[1], other[1])


def inked(line: Box, upright: bool) -> Box:
    """The part of a line's box that letters fill: the box has room above and below them, and round a swash."""
    left, top, right, bottom = line
    air = 0.22 * (right - left if upright else bottom - top)
    return (left + air, top, right - air, bottom) if upright else (left, top + air, right, bottom - air)


def shown_at(part: Box, picture: Box, natural: tuple[float, float], place: str, fit: str) -> Box:
    """Where a part of the photograph, in shares of it, stands on the page. The browser fits the photograph into its box by object-fit and object-position."""
    left, top, right, bottom = picture
    wide, high = right - left, bottom - top
    if fit == "fill":
        across, down, x, y = wide, high, 0.0, 0.0
    else:
        scale = (max if fit == "cover" else min)(wide / natural[0], high / natural[1])
        across, down = natural[0] * scale, natural[1] * scale
        x, y = (float(value[:-1]) / 100 * room if value.endswith("%") else float(value.removesuffix("px"))
                for value, room in zip(place.split(), (wide - across, high - down)))
    return left + x + part[0] * across, top + y + part[1] * down, left + x + part[2] * across, top + y + part[3] * down


def contrast_behind(text: Mapping[str, Any], shown: Image.Image, bare: Image.Image, black: Image.Image, white: Image.Image) -> float | None:
    """The contrast of a text's colour with the pixels behind and close to its letters, at the worst WORST percent. None when no letter is there. Where
    the letters are is seen by making them black and then white: a letter in the colour of its ground is found too."""
    *ink, cover = text["colour"]
    clear = cover == 0   # the letters are cut out of a background: their colour is what the picture shows
    ink, cover, found, seen = np.array(ink, float), (1.0 if clear else cover) * text["seen"], [], []
    letters = 0
    for line in text["lines"]:
        box = (max(0, int(line[0]) - 3), max(0, int(line[1]) - 3), min(shown.width, int(line[2]) + 4), min(shown.height, int(line[3]) + 4))
        if box[0] >= box[2] or box[1] >= box[3]:
            continue
        with_letters, without, dark, light = (np.asarray(one.crop(box).convert("RGB"), float) for one in (shown, bare, black, white))
        drawn = np.abs(light - dark).max(axis=2) > LETTER * text["seen"]
        letters += int(drawn.sum())
        seen.append(with_letters[drawn])
        near = np.asarray(Image.fromarray(drawn.astype(np.uint8) * 255).filter(ImageFilter.MaxFilter(5))) > 0
        found.append(without[near])
    if letters < FEWEST:
        return None
    if clear:
        ink = np.median(np.concatenate(seen), axis=0)
    behind = np.concatenate(found)
    one, other = (_linear(pixels) @ _LUMINANCE for pixels in (ink * cover + behind * (1 - cover), behind))
    return float(np.percentile((np.maximum(one, other) + 0.05) / (np.minimum(one, other) + 0.05), WORST))


def ends(ink: float, around: np.ndarray) -> tuple[float, float]:
    """The contrast of a word this light where what lies round it is easiest on it and where it is hardest, but for WORST percent beyond either end. A word lighter than some of it and darker than the
    rest is worst in between. foretold.py asks this too, so the page and what was said beforehand can't differ here."""
    easiest, hardest = np.percentile((np.maximum(ink, around) + 0.05) / (np.minimum(ink, around) + 0.05), (100 - WORST, WORST))
    return float(easiest), float(hardest)


def contrast_around(text: Mapping[str, Any], bare: Image.Image, black: Image.Image, white: Image.Image) -> tuple[float, float] | None:
    """The contrast of a drawing's word with the lines round it, where they are easiest on it and where they are hardest. Right behind its letters is the ground,
    and what shows them is how light the lines round them are. That is counted over squares of a third of the type's size, those that a letter touches; WORST percent
    of them may lie beyond either end."""
    found, square = [], max(6, round(text["size"] / 3))
    for line in text["lines"]:
        box = (max(0, int(line[0]) - square), max(0, int(line[1]) - square), min(bare.width, int(line[2]) + square), min(bare.height, int(line[3]) + square))
        without, dark, light = (np.asarray(one.crop(box).convert("RGB"), float) for one in (bare, black, white))
        letter = np.abs(light - dark).max(axis=2) > LETTER * text["seen"]
        lines = ~(np.asarray(Image.fromarray(letter.astype(np.uint8) * 255).filter(ImageFilter.MaxFilter(5))) > 0)
        shine = _linear(without) @ _LUMINANCE
        for y in range(0, letter.shape[0], square):
            for x in range(0, letter.shape[1], square):
                part = np.s_[y:y + square, x:x + square]
                if letter[part].any() and lines[part].sum() > square * square / 5:
                    found.append(shine[part][lines[part]].mean())
    if not found:
        return None
    return ends(float(_linear(np.array(text["colour"][:3], float)) @ _LUMINANCE), np.array(found))


def covered(text: Mapping[str, Any], shown: Image.Image, black: Image.Image, white: Image.Image) -> float:
    """How much of a word's letters is not in its colour. The word of a drawing is cut out of the lines, so something of the page's own can lie over it."""
    off = []
    for line in text["lines"]:
        box = (max(0, int(line[0])), max(0, int(line[1])), min(shown.width, int(line[2]) + 1), min(shown.height, int(line[3]) + 1))
        seen, dark, light = (np.asarray(one.crop(box).convert("RGB"), float) for one in (shown, black, white))
        inside = np.abs(light - dark).max(axis=2) > 240   # no rim of a letter, which is half ground
        off.append(np.abs(seen - np.array(text["colour"][:3], float)).max(axis=2)[inside] > OFF_COLOUR)
    return float(np.concatenate(off).mean()) if any(map(len, off)) else 0.0


def _name(text: Mapping[str, Any]) -> str:
    return f'{text["part"]} "{text["text"][:24]}"'


def _lines(text: Mapping[str, Any]) -> list[Box]:
    return [inked(tuple(line), text["upright"]) for line in text["lines"]]


def _whole(seen: Mapping[str, Any]) -> list[str]:
    texts, faults = seen["texts"], []
    parts = {text["part"] for text in texts}
    missing = [part for part in ("word", "sentence", "credits", *(("bar",) if seen["music"] else ())) if part not in parts]
    faults += [f"no {part}" for part in missing]
    for text in texts:
        if text["cut"]:
            faults.append(f"{_name(text)} has a word on two lines")
        if text["shortened"]:
            faults.append(f"{_name(text)} is shortened")
        frame = text["holder"] or (0, 0, seen["width"], seen["page"][1])
        frame = max(0, frame[0]), max(0, frame[1]), min(seen["width"], frame[2]), min(seen["page"][1], frame[3])
        if any(line[0] < frame[0] - SLACK or line[1] < frame[1] - SLACK or line[2] > frame[2] + SLACK or line[3] > frame[3] + SLACK for line in _lines(text)):
            faults.append(f"{_name(text)} leaves its place")
    for number, one in enumerate(texts):
        for other in texts[number + 1:]:
            if one["part"] == other["part"] == "word":
                continue
            if any(min(shared(a, b)) > TOUCH for a in _lines(one) for b in _lines(other)):
                faults.append(f"{_name(one)} lies on {_name(other)}")
    if seen["music"] and not (seen["mark"] and seen["mark"][3] - seen["mark"][1] >= PRESS and seen["mark"][2] - seen["mark"][0] >= PRESS):
        faults.append("the play button is missing or too small for a finger")
    return faults


def _first(size: str, seen: Mapping[str, Any]) -> list[str]:
    if size == "phone-flat":
        return []
    faults = [f"{_name(text)} is below the first screen" for text in seen["texts"] if text["part"] in ("word", "sentence") and any(line[3] > seen["height"] + SLACK for line in _lines(text))]
    if seen["mark"] and (seen["mark"][1] + seen["mark"][3]) / 2 + SIGN > seen["height"]:
        return faults + ["the play button is below the first screen"]
    under = [text for text in seen["texts"] if text["part"] == "bar" and any(line[1] < seen["height"] < line[3] - SLACK for line in _lines(text))]
    return faults + [f"{_name(text)} is cut by the edge of the first screen" for text in under]


def _room(seen: Mapping[str, Any], black: Image.Image, white: Image.Image, word: Image.Image) -> list[str]:
    """The least height between the ink of the word and the ink of the sentence, where one stands over the other. A box can't say it: the tail of a g leaves its line."""
    lines = {part: [line for text in seen["texts"] if text["part"] == part for line in text["lines"]] for part in ("word", "sentence")}
    if not all(lines.values()):
        return []
    dark, light, only = (np.asarray(one.convert("L"), int) for one in (black, white, word))
    inks = {"word": only - dark > LETTER, "sentence": light - only > LETTER}
    left, top, right, bottom = (int(pick(line[side] for line in (*lines["word"], *lines["sentence"]))) for side, pick in enumerate((min, min, max, max)))
    reach = max(1, round(max(text["size"] for text in seen["texts"] if text["part"] == "sentence") / 2))
    around = np.s_[max(0, top - 2 * reach):bottom + 2 * reach, max(0, left):right + 1]
    of_word, of_sentence = (ink[around] for ink in inks.values())
    inside = np.zeros_like(of_sentence)   # the white letters are the bar's and the credits' too
    for line in lines["sentence"]:
        inside[max(0, int(line[1]) - around[0].start - reach):int(line[3]) - around[0].start + reach, max(0, int(line[0]) - around[1].start):int(line[2]) - around[1].start + 1] = True
    of_sentence = of_sentence & inside
    if not of_word.any() or not of_sentence.any():
        return []
    wide = lambda ink: np.array([ink[:, max(0, x - reach):x + reach + 1].any(axis=1) for x in range(ink.shape[1])]).T   # a letter beside a tail is near it as well
    near, height = wide(of_sentence), of_word.shape[0]
    gaps = []
    for x in np.flatnonzero(of_word.any(axis=0) & near.any(axis=0)):
        mine, theirs = np.flatnonzero(of_word[:, x]), np.flatnonzero(near[:, x])
        after = np.searchsorted(theirs, mine)
        gaps.append(min(np.append(theirs, height * 2)[after] - mine) - 1)
        gaps.append(min(mine - np.insert(theirs, 0, -height)[after]) - 1)
    least = max(LEAST_AIR, AIR * max(text["size"] for text in seen["texts"] if text["part"] == "sentence"))
    return [f"only {max(0, min(gaps))} pixels between the word and the sentence, {least:.0f} are needed"] if gaps and min(gaps) < least else []


def _readable(seen: Mapping[str, Any], pictures: Sequence[Image.Image]) -> list[str]:
    faults = []
    for text in seen["texts"]:
        least = LARGE_CONTRAST if text["size"] >= LARGE or (text["size"] >= LARGE_BOLD and text["weight"] >= 700) else CONTRAST
        on_the_ground = "phone" in seen["marks"] and seen["width"] <= seen["height"]   # there the word stands over or under the drawing, as letters on a page
        cut = text["part"] == "word" and seen["marks"].get("layout") == "composed" and seen["marks"].get("picture") == "drawing" and not on_the_ground
        contrast, hardest = (contrast_around(text, *pictures[1:]) or (None, None)) if cut else (contrast_behind(text, *pictures), None)
        if cut and (lost := covered(text, pictures[0], *pictures[2:])) > COVERED:
            faults.append(f"something lies over {_name(text)}: {lost:.0%} of its letters are not in its color")
        if contrast is None:
            if any(sign.isalnum() for sign in text["text"]):   # a dot between two credits is too small to count
                faults.append(f"{_name(text)} cannot be seen")
        elif contrast < least - 0.05:
            faults.append(f"{_name(text)} has {contrast:.1f} to 1 where {least} is needed")
        elif hardest and hardest < AMONG:
            faults.append(f"{_name(text)} has {hardest:.1f} to 1 at its hardest place among the lines, where {AMONG} is needed")
    return faults


def _cut(placed: Sequence[float], seen: Mapping[str, Any]) -> bool:
    """Whether a part of the picture leaves the frame or the side of the window, by more than a mark made by hand may be off."""
    frame, picture = seen["figure"], seen["picture"]
    window = max(0, frame[0]), max(0, frame[1]), min(seen["width"], frame[2]), frame[3]
    slack = MARKED * max(picture[2] - picture[0], picture[3] - picture[1])
    return placed[0] < window[0] - slack or placed[1] < window[1] - slack or placed[2] > window[2] + slack or placed[3] > window[3] + slack


def _picture(seen: Mapping[str, Any], facts: PhotoFacts | None, photograph: tuple[int, int] | None) -> list[str]:
    if facts is None or not facts.keep:
        return []
    if seen["marks"].get("layout") == "drawn":   # a drawing shows the middle of the photograph, and template.py put the word on a calm part of it
        return _drawing(seen, facts, photograph or (3, 2))
    faults = []
    for number, (keep, heart) in enumerate(zip(facts.keep, facts.heart), 1):
        placed, inner = (shown_at(part, seen["picture"], seen["natural"], seen["place"], seen["fit"]) for part in (keep, heart))
        if _cut(placed, seen):
            faults.append(f"part {number} of the photograph is cut")
        for text in seen["texts"]:
            if any(min(shared(line, inner)) > TOUCH for line in _lines(text)):
                faults.append(f"{_name(text)} lies on part {number} of the photograph")
    return faults


def _drawing(seen: Mapping[str, Any], facts: PhotoFacts, photograph: tuple[int, int]) -> list[str]:
    wide, high = photograph
    shape = SHEET_W / SHEET_H
    across, down = max(1.0, wide / high / shape), max(1.0, shape * high / wide)   # the photograph in shares of the sheet that is cut from its middle
    left, top, right, bottom = seen["picture"]
    faults = []
    for number, keep in enumerate(facts.keep, 1):
        x0, x1 = ((edge - 0.5) * across + 0.5 for edge in (keep[0], keep[2]))
        y0, y1 = ((edge - 0.5) * down + 0.5 for edge in (keep[1], keep[3]))
        placed = [left + x0 * (right - left), top + y0 * (bottom - top), left + x1 * (right - left), top + y1 * (bottom - top)]
        if min(x0, y0) < -MARKED or max(x1, y1) > 1 + MARKED or _cut(placed, seen):
            faults.append(f"part {number} of the photograph is cut")
    return faults


def _steady(seen: Mapping[str, Any]) -> list[str]:
    faults = [] if seen["still"] else ["the page does not come to rest"]
    faults += [f"a script failed: {line}" for line in seen["said"]]
    if seen["page"][0] > seen["width"]:
        faults.append(f"the page is {seen['page'][0]} wide in a window of {seen['width']}")
    if "fallback" in seen["marks"] and (seen["marks"].get("picture") == "template" or seen["marks"].get("layout") == "composed"):
        faults.append("the drawing gave way to the photograph")
    return faults


def _pixels(picture: Image.Image) -> np.ndarray:
    return np.asarray(picture.convert("RGB"), int)


def _apart(one: np.ndarray, other: np.ndarray, where: np.ndarray | None = None) -> int:
    """How far two pictures of the same page lie apart in the worst square of PATCH pixels. A browser may draw the edge of a letter a little differently
    each time; over a square that evens out, and a spot that was left behind does not."""
    if one.shape != other.shape:
        return 255
    change = (other - one) * (1 if where is None else where[..., None])
    high, wide = (-(-side // PATCH) for side in change.shape[:2])
    squares = np.pad(change, ((0, high * PATCH - change.shape[0]), (0, wide * PATCH - change.shape[1]), (0, 0))).reshape(high, PATCH, wide, PATCH, 3)
    return round(float(np.abs(squares.mean(axis=(1, 3))).max()))


def _clean(seen: Mapping[str, Any], picture: Callable[[str], Image.Image]) -> list[str]:
    if seen["alone"] is None:   # on these the word always lies on the photograph
        return ["the photograph does not answer a press"] if seen["marks"].get("space") in SCENES or seen["marks"].get("layout") == "composed" else []
    faults = [] if ".word" in seen["alone"] else ["a press on the photograph does not take the word away"]
    alone = _pixels(picture("alone"))
    beside = ~_filled(alone.shape[:2], [seen["figure"]])   # in the photograph a shade behind the word may go with it
    if (left := max(_apart(_pixels(picture("without")), alone), _apart(_pixels(picture("wordless")), alone, beside))) > SAME:
        faults.append(f"something of the word is left after a press: {left} of 255")
    if (back := _apart(_pixels(picture("shown")), _pixels(picture("again")))) > SAME:
        faults.append(f"the next press does not bring the page back: {back} of 255")
    return faults


def _filled(shape: tuple[int, int], boxes: Iterable[Box], more: float = 0) -> np.ndarray:
    found = np.zeros(shape, bool)
    for left, top, right, bottom in boxes:
        found[max(0, int(top - more)):max(0, int(bottom + more) + 1), max(0, int(left - more)):max(0, int(right + more) + 1)] = True
    return found


def _plays(seen: Mapping[str, Any], picture: Callable[[str], Image.Image]) -> list[str]:
    if not seen["music"] or (plays := seen["plays"]) is None:
        return []
    faults = [] if plays["free"] else ["something lies on the play button"]
    if not plays["played"]:
        return faults + ["the piece does not play"]
    # the light grows with the piece, also behind the letters; what is hard to read at rest is named already
    said = {one.split(" has ")[0] for one in _readable(seen, [picture(kind) for kind in PICTURES])}
    faults += [f"{one} while it plays" for one in _readable(seen, [picture(kind) for kind in ("loud", "loud-bare", *PICTURES[2:])]) if one.split(" has ")[0] not in said]
    if not (plays["said"] or "").startswith("Pause"):
        faults.append("the play button does not say that it pauses")
    for when, dot in (("at rest", seen["dot"]), ("while it plays", plays["dot"])):
        if dot and abs(dot["off"]) > LINED:
            faults.append(f"the dot of the bar stands {dot['off']} pixels off its line {when}")
    shown, loud = _pixels(picture("shown")), _pixels(picture("loud"))
    bar = _filled(shown.shape[:2], [seen["sound"]])
    if (np.abs(loud - shown).max(axis=2)[bar] > LETTER).sum() < FEWEST:
        faults.append("the bar does not show that the piece plays")
    heard = plays["heard"]
    if heard["volume"] != 1:
        faults.append(f"the piece is played at {heard['volume']:.0%} of its loudness")
    if heard["speed"] != 1:
        faults.append(f"the piece is played at {heard['speed']:.0%} of its speed")
    if heard["worked"] or heard["sounds"] != 1:
        faults.append("the page works on the piece's sound" if heard["worked"] else f"the page starts {heard['sounds']} sounds, and the piece is one")
    told = plays["told"] or {}
    if not (told.get("title") and told.get("artist")):
        faults.append("the music controls are not told the title and the maker")
    return faults + [f"the picture for the music controls is not there: {Path(address).suffix}" for address in plays["lost"]]


def _light(size: str, seen: Mapping[str, Any], facts: PhotoFacts | None, picture: Callable[[str], Image.Image]) -> list[str]:
    if not seen["music"] or seen["plays"] is None or not seen["plays"]["played"]:
        return []
    faults, shown, loud = [], _pixels(picture("shown")), _pixels(picture("loud"))
    shape, change = shown.shape[:2], loud - shown
    figure = _filled(shape, [seen["figure"]])
    texts = _filled(shape, [line for text in seen["texts"] for line in text["lines"]], 3) | _filled(shape, [seen["sound"]], 3)
    marks, photograph = seen["marks"], figure & ~texts
    space = marks.get("space")
    drawn = marks.get("layout") == "drawn" or marks.get("picture") == "drawing"   # its lines take the photograph's colours with the piece, also for less motion (drawn.js), and keep them at the end
    follows = marks.get("layout") == "drawn" or marks.get("moves", "nothing") not in ("nothing", "strokes") or space in LIT   # strokes that count stand in the bar
    place = photograph
    if marks.get("moves") == "light" and facts is not None and facts.moves is not None:
        place = photograph & _filled(shape, [shown_at(facts.moves.box, seen["picture"], seen["natural"], seen["place"], seen["fit"])])
    elif seen.get("light"):   # a composed page names its light itself
        place = photograph & _filled(shape, [seen["light"]])
    if drawn and follows and photograph.any():
        if (much := coloured(change, photograph)) < COLOURED[2]:
            faults.append(f"what follows the piece cannot be seen: color comes to {much:.1%} of the drawing")
    elif follows and place.any() and (most := float(np.percentile(np.abs(change).max(axis=2)[place], 95))) < SEEN:
        faults.append(f"what follows the piece cannot be seen: {most:.0f} of 255")
    if photograph.any() and not drawn:
        burnt = float(((loud.min(axis=2) > WHITE) & (shown.min(axis=2) < PALE))[photograph].mean())
        if burnt > BURNT:
            faults.append(f"{burnt:.1%} of the photograph turns white")
        if (darker := -float(np.percentile(change.mean(axis=2)[photograph], 1))) >= DARKER:
            faults.append(f"a part of the photograph goes darker by {darker:.0f} of 255")
    word = _filled(shape, [line for text in seen["texts"] if text["part"] == "word" for line in text["lines"]] if space in FILLS or marks.get("layout") == "composed" and marks.get("moves") == "light" else [], 3)
    page = ~figure & ~word & ~_filled(shape, [seen["sound"]], 3)
    if space != "light" and (most := _apart(shown, loud, page)) > SAME:
        faults.append(f"the page beside the photograph changes with the piece: {most} of 255")
    if "ended" in seen["plays"]:
        if not seen["plays"]["ended"]:
            faults.append("the piece does not end")
        else:
            after = _pixels(picture("after"))
            bar, kept = _filled(shape, [seen["sound"]], 3), LASTS.get(marks.get("moves", "")) if marks.get("layout") == "composed" else None
            if (left := _apart(shown, after, ~word & ~(figure & drawn) & ~(bar & (kept == "count")))) > SAME:
                faults.append(f"the page is not the first one again after the piece: {left} of 255")
            if kept and (np.abs(after - shown).max(axis=2)[bar if kept == "count" else word] > LETTER).sum() < FEWEST:
                faults.append(f"at the end of the piece the page has lost its {kept}")
            if drawn and follows and coloured(after - shown, photograph) < COLOURED[2]:
                faults.append("the drawing has no colour at the end of the piece")
    if size == CALM and not drawn:
        if (most := _apart(_pixels(picture("quiet")), _pixels(picture("calm")), photograph)) > SAME:
            faults.append(f"the photograph changes for a visitor who asked for less motion: {most} of 255")
    return faults


def _along(seen: Mapping[str, Any], piece: Sequence[Mapping[str, Any]], picture: Callable[[str], Image.Image]) -> list[str]:
    """Whether the light of a composed page is weaker at a quiet place of the piece than at the loudest one."""
    at = {moment["what"]: number for number, moment in enumerate(piece, 1)}
    if seen["marks"].get("moves") != "light" or not seen.get("light") or not {"at rest", QUIET, LOUDEST} <= set(at):
        return []
    quiet, loud = (piece[at[what] - 1]["loudness"] for what in (QUIET, LOUDEST))
    if quiet is None or loud is None or loud - quiet < UNLIKE:   # a piece without a shape has no loudness
        return []
    rest = _pixels(picture("piece-1"))
    texts = _filled(rest.shape[:2], [line for text in seen["texts"] for line in text["lines"]], 3) | _filled(rest.shape[:2], [seen["sound"]], 3)   # letters are lit by another measure
    place = _filled(rest.shape[:2], [seen["light"]]) & _filled(rest.shape[:2], [seen["figure"]]) & ~texts
    if not place.any():
        return []
    quiet, loud = (float(np.percentile((_pixels(picture(f"piece-{at[what]}")) - rest).mean(axis=2)[place], 95)) for what in (QUIET, LOUDEST))
    return [f"the light goes against the loudness of the piece: {quiet:.0f} of 255 at a quiet place, {loud:.0f} at the loudest"] if quiet > loud * FOLLOWS else []


def _carried(measured: Mapping[str, Any], site: Path | None) -> list[str]:
    """Every file that the page names, and the icon. The host may pack an icon again, so what counts is the picture that opens."""
    faults = [f"a file that the page names is not there: {Path(address).suffix or 'a page'}" for address in measured["not_there"]]
    for icon in measured["icons"] if site else ():
        name = f"the icon of {icon['size']} pixels"
        try:
            with Image.open(site / icon["address"].lstrip("/")) as opened:
                image = opened.convert("RGBA")
        except (OSError, ValueError, SyntaxError):
            faults.append(f"{name} does not open")
            continue
        if image.size != (icon["size"], icon["size"]):
            faults.append(f"{name} is {image.width} by {image.height}")
            continue
        corner = image.getpixel((0, 0))[3]
        if icon["use"] == "icon" and corner > 0 or icon["use"] != "icon" and corner < 255:
            faults.append(f"{name} has the wrong corners")   # a circle in the tab, a square on a home screen
        if icon["use"] == "icon" and (well := reads(image.convert("RGB"))) < READS:
            faults.append(f"{name} does not read at 16 pixels: {well:.0f}, {READS} are needed")
    return faults


def _slow(waited: Mapping[str, float | None] | None) -> list[str]:
    """What a phone on a slow line waits for too long. Only composed pages are timed."""
    return [f"on a slow line the {what} is not there after {WAITS} seconds" if seconds is None or seconds > 2 * WAITS else f"on a slow line the {what} comes after {seconds:.1f} seconds, {WAITS} is the most"
            for what, seconds in (waited or {}).items() if seconds is None or seconds > WAITS]


def faults(folder: Path, facts: PhotoFacts | None = None, photograph: tuple[int, int] | None = None, site: Path | None = None, looks: Sequence[str] = LOOKS) -> list[Fault]:
    """What is wrong with the page that measure.mjs looked at; nothing when it is whole and readable. facts are the marks in its photograph, if somebody made any,
    photograph is its width and height, which a drawing needs, and site is the folder that measure.mjs opened: without it the icon is not looked at. looks names
    the looks to judge; whoever judges them one by one has to judge both before the page may go up, and one that was not taken is a fault."""
    measured = json.loads((folder / "measured.json").read_text("utf-8"))
    found = [Fault("page", "steady", f"not looked at: {look}") for look in looks if look not in measured.get("looks", ())]
    found += [Fault("page", "carried", one) for one in _carried(measured, site)]
    if "piece" in looks:
        found += [Fault("phone", "slow", one) for one in _slow(measured.get("slow"))]
    for size in SIZES:
        if (seen := measured["sizes"].get(size)) is None:
            found.append(Fault(size, "steady", "not measured"))
            continue
        opened: dict[str, Image.Image] = {}

        def picture(kind: str) -> Image.Image:
            if kind not in opened:
                opened[kind] = Image.open(folder / f"{size}-{kind}.png")
            return opened[kind]
        if "rest" in looks:
            whole = _whole(seen)
            if not any(" lies on " in one for one in whole):
                whole += _room(seen, *map(picture, ("black", "white", "word")))
            if (says := seen.get("says")) is not None:   # the line that takes the sentence's place when the word is asked
                asked = {**seen, "texts": [text for text in seen["texts"] if text["part"] != "sentence"] + says}
                own = [one for one in _whole(asked) + _first(size, asked) if one not in whole] + _readable({**seen, "texts": says}, [picture(f"says-{kind}") for kind in PICTURES])
                found += [Fault(size, "asked", one) for one in own]
            for check, what in (("whole", whole), ("first", _first(size, seen)), ("readable", _readable(seen, [picture(kind) for kind in PICTURES])),
                                ("picture", _picture(seen, facts, photograph)), ("clean", _clean(seen, picture))):
                found += [Fault(size, check, one) for one in what]
        found += [Fault(size, "steady", one) for one in _steady(seen)]   # a script can fail in either look
        if "piece" in looks:
            along = _along(seen, measured["piece"], picture) if size == ALONG and measured.get("piece") else []
            for check, what in (("plays", _plays(seen, picture)), ("light", _light(size, seen, facts, picture) + along)):
                found += [Fault(size, check, one) for one in what]
        for one in opened.values():
            one.close()
    return found
