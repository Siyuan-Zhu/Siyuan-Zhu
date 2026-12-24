"""The night's file: everything that a composed page is. One function builds the page from it and asks nobody; the same file gives the same page.

read() takes the file apart and says in one sentence what can't be, so that whoever composed it can mend it. Places are [left, top, right, bottom] in shares
of the photograph.
"""
from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Any, Mapping, Sequence

from src.sound.edition import TEXT_CONTRAST, contrast
from src.sound.scene import LARGE_CONTRAST

PICTURES = ("photograph", "drawing")
FRAMES = ("window", "side", "small", "paper")   # fills the window; fades to one side; small, fades all round; full width over the page's ground
FADED = ("side", "small")   # the frames in which the photograph runs out into the ground
ON_IT, BESIDE_IT = "on it", {"foot": "at the photograph's foot", "head": "above the photograph"}   # where the word stands on an upright window
FEET = ("photograph", "ground")   # what bar and credits stand on where the photograph fills the window: on it, or on the ground, into which it fades there
PLACES = ("sky", "wall", "table", "floor", "water", "cloth", "dark", "page")   # what the word lies on; page is the ground beside the photograph
MOVES = ("light", "color", "strokes", "nothing")   # a light that is lit in the photograph; the colours of a drawing; strokes that count
SENTENCES = ("word", "bar")   # where the sentence stands: under the word, or over the bar at the foot, on the word's left edge
BARS = ("line", "strokes", "loudness")
TOUCHES = ("press", "stay", "linger", "again", "hour")   # the word goes; the whole photograph comes out of the dark while the hand rests; the light gathers while it rests; each press lets the light further in; a hand drawn across moves the piece
ARRIVALS = ("light", "word", "lines", "photograph")   # what comes first
DOERS = ("word", "bar", "ground", "place", "light", "color", "visitor")   # what on the page does the act
LINE = 200       # the most letters of one sentence
HAIR = 0.02      # of the photograph's width or height: nobody draws a box more exactly than that
FOOT = 0.74      # of the photograph's height: under it stand bar, credits and sentence, except in the frame that has a strip of its own for them

_COLOUR = re.compile(r"#[0-9a-f]{6}\Z")
Box = tuple[float, float, float, float]


class Impossible(ValueError):
    """What can't be built, in a sentence for whoever composed it."""


@dataclass(frozen=True)
class Composition:
    picture: str
    frame: str
    place: str
    moves: str
    bar: str
    arrival: str
    sentence: str
    verb: str
    by: str              # what on the page does the act
    says: str
    on: str              # the thing that the word lies on
    wide: Box | None     # where the word lies; None when it stands on the page's ground
    phone: Box | None
    focus: tuple[float, float]
    focus_phone: tuple[float, float]   # the same for an upright window
    shows: Box | None    # the part of the photograph that is seen where its edges fade; None is all of it
    keep: tuple[Box, ...]
    light: Box | None    # the light that follows the piece
    starts: Box | None   # where the colour of a drawing begins
    colours: Mapping[str, str]
    of: Mapping[str, str]        # the thing in the photograph that each colour comes from
    icon: Box
    finish: str
    foot: str = "photograph"
    touch: str = "press"
    touched: str = ""           # the thing under the hand, and what the touch has to do with this night
    because: str = ""
    at: Box | None = None       # where that thing is; None is the whole picture
    stands: str = ON_IT         # where the word stands on an upright window: in its place on the photograph, or above or under it as wide as the text, and then it has no place there


def _keys(value: Any, name: str, *keys: str) -> Mapping[str, Any]:
    if type(value) is not dict or set(value) != set(keys):
        raise Impossible(f"{name} needs exactly: {', '.join(keys)}")
    return value


def _one_of(value: Any, name: str, choices: Sequence[str]) -> str:
    if type(value) is not str or value not in choices:
        raise Impossible(f"{name} is one of: {', '.join(choices)}")
    return value


def _line(value: Any, name: str) -> str:
    if type(value) is not str or not value.strip() or len(value) > LINE or not value.isprintable():
        raise Impossible(f"{name} is one sentence of at most {LINE} letters, and never left out")
    return value.strip()


def _shares(value: Any, name: str, count: int) -> tuple[float, ...]:
    if type(value) not in (list, tuple) or len(value) != count or any(type(share) not in (int, float) or not 0 <= share <= 1 for share in value):
        raise Impossible(f"{name} needs {count} numbers from 0 to 1")
    if count == 4 and not (value[0] < value[2] and value[1] < value[3]):
        raise Impossible(f"{name} is not a box: left, top, right, bottom")
    return tuple(float(share) for share in value)


def _box(value: Any, name: str, wanted: bool, why: str) -> Box | None:
    if (value is not None) != wanted:
        raise Impossible(f"{name} {'is missing' if wanted else 'has to be empty'}: {why}")
    return _shares(value, name, 4) if wanted else None


def lies_on(word: Box, part: Box) -> bool:
    """Whether the word's place covers some of a part that must be seen. Both boxes were drawn by eye, so a hair of either side doesn't count."""
    across, down = (min(HAIR, (part[side + 2] - part[side]) / 4) for side in (0, 1))
    return min(word[2], part[2] - across) > max(word[0], part[0] + across) and min(word[3], part[3] - down) > max(word[1], part[1] + down)


def read(data: Any) -> Composition:
    """The composition of a night's file without its last line, settled. Raises Impossible."""
    if type(data) is dict:   # a file from before there was a choice has the press on the word
        data = {"touch": {"kind": "press", "on": None, "at": None, "says": None}, **data}
        data = {name: value for name, value in data.items() if name != "serves"}   # why each part was chosen changes nothing on the page
    data = _keys(data, "the file", "act", "picture", "frame", "word", "sentence", "moves", "bar", "arrival", "touch", "keep", "colours", "icon")
    act = _keys(data["act"], "act", "verb", "by", "says")
    picture = _keys(data["picture"], "picture", "kind", "starts")
    foot = _one_of(data["frame"]["foot"], "the foot", FEET) if type(data["frame"]) is dict and "foot" in data["frame"] else "photograph"
    frame = _keys({"phone": None} | {key: value for key, value in data["frame"].items() if key != "foot"} if type(data["frame"]) is dict else data["frame"], "frame", "kind", "focus", "phone", "shows")
    word = _keys(data["word"], "word", "place", "on", "wide", "phone")
    moves = _keys(data["moves"], "moves", "kind", "light")
    icon = _keys(data["icon"], "icon", "of", "finish")
    touch = _keys(data["touch"], "touch", "kind", "on", "at", "says")
    kind, place, moved = _one_of(picture["kind"], "picture", PICTURES), _one_of(word["place"], "the word's place", PLACES), _one_of(moves["kind"], "moves", MOVES)
    bar, arrival, by = _one_of(data["bar"], "bar", BARS), _one_of(data["arrival"], "arrival", ARRIVALS), _one_of(act["by"], "what does the act", DOERS)
    drawn = kind == "drawing"
    if moved == "color" and not drawn:
        raise Impossible("the photograph stays as it was taken: colour can only come into a drawing")
    if moved == "light" and drawn:
        raise Impossible("a light that grows belongs to the photograph; in a drawing the colour moves")
    if (moved == "strokes") != (bar == "strokes"):
        raise Impossible("strokes that count are the bar and what moves, both or neither")
    if arrival == "lines" and not drawn or arrival == "photograph" and drawn:
        raise Impossible("lines come first in a drawing, the photograph comes first where there is one")
    if arrival == "light" and moved != "light":
        raise Impossible("the light comes first only where a light is named that moves")
    if by in ("light", "color") and moved != by:
        raise Impossible(f"the act is done by the {by}, so the {by} has to move")
    if foot == "ground" and (drawn or frame["kind"] != "window"):
        raise Impossible("only a photograph that fills the window fades into the ground at its foot")
    if type(data["keep"]) is not list or len(data["keep"]) > 4:
        raise Impossible("keep holds at most four boxes")
    keep = tuple(_shares(part, "what must be seen", 4) for part in data["keep"])
    framed = _one_of(frame["kind"], "frame", FRAMES)
    if drawn and framed in FADED:
        raise Impossible("a drawing needs room, and its lines grow thin where words stand: it fills the window or runs over a strip, and never fades to one side, and never stands small")
    shows = None if frame["shows"] is None else _shares(frame["shows"], "the part that shows", 4)
    if shows and framed not in FADED:
        raise Impossible(f"only a frame that fades ({' or '.join(FADED)}) can show a part of the photograph")
    if type(word["phone"]) is str and word["phone"] not in BESIDE_IT:
        raise Impossible("on a phone the word has a place on the photograph, or it is " + " or ".join(f"{name} ({where})" for name, where in BESIDE_IT.items()))
    stands = word["phone"] if type(word["phone"]) is str else ON_IT
    if stands != ON_IT and place == "page":
        raise Impossible("on a phone the word stands above or under a picture that runs out into the ground there: a word on the page's ground has no place beside it")
    where = [None if stands != ON_IT and window == "phone" else _box(word[window], f"the word's place on a {window} window", place != "page", "the word lies on the photograph unless its place is the page") for window in ("wide", "phone")]
    for window, box in zip(("wide", "phone"), where):
        if box and any(lies_on(box, part) for part in keep):
            raise Impossible(f"on a {window} window the word lies on something that must be seen")
        if box and box[3] > FOOT and (framed == "window" or framed in FADED and window == "wide"):   # on a phone a photograph that fades has the word under it anyway
            raise Impossible(f"on a {window} window the word lies so low that the bar has no room: over {FOOT:.0%} of the photograph's height, or in the frame paper, which has a strip for the bar")
    light = _box(moves["light"], "the light's place", moved == "light", "only a light that moves has one")
    seen = (*keep, light) if light else keep
    if shows and any(part[0] < shows[0] or part[1] < shows[1] or part[2] > shows[2] or part[3] > shows[3] for part in seen):
        raise Impossible("something that must be seen lies outside the part that shows")
    touched, own = _one_of(touch["kind"], "touch", TOUCHES), touch["kind"] != "press"
    if not own and any(touch[name] is not None for name in ("on", "at", "says")):
        raise Impossible("the press on the word is on every page and needs no reason: on, at and says are null")
    if touched == "stay" and (drawn or framed not in FADED and foot != "ground"):
        raise Impossible(f"a hand that rests opens what the page hides: that needs a photograph that fades (the frame {' or '.join(FADED)}, or a foot on the ground)")
    if touched in ("linger", "again", "hour") and moved != "light":
        raise Impossible(f"{touched} lets in the light that moves names, so moves has to be light")
    at = None if touch["at"] is None else _shares(touch["at"], "the place of what is touched", 4)
    if at and shows and (at[0] < shows[0] or at[1] < shows[1] or at[2] > shows[2] or at[3] > shows[3]):
        raise Impossible("what is touched lies outside the part that shows")
    colours = _keys(data["colours"], "colours", "ground", "ink", "accent", "word")
    given = {name: _keys(colour, f"the {name}'s colour", "is", "of") for name, colour in colours.items()}
    for name, colour in given.items():
        if type(colour["is"]) is not str or not _COLOUR.match(colour["is"]):
            raise Impossible(f"the {name}'s colour is not of the form #rrggbb")
    ground = given["ground"]["is"]
    for name, least in (("ink", TEXT_CONTRAST), ("accent", LARGE_CONTRAST), *((("word", LARGE_CONTRAST),) if place == "page" else ())):   # on the photograph nobody can say it from the file: whoever composed the page looks at it in a browser before the file is committed
        if contrast(given[name]["is"], ground) < least:
            raise Impossible(f"the {name} can't be read on the ground: it needs {least} to 1")
    return Composition(
        picture=kind, frame=framed, place=place, moves=moved, bar=bar, arrival=arrival, sentence=_one_of(data["sentence"], "the sentence's place", SENTENCES),
        verb=_line(act["verb"], "the act's verb"), by=by, says=_line(act["says"], "what happens"), on=_line(word["on"], "what the word lies on"),
        wide=where[0], phone=where[1], focus=_shares(frame["focus"], "focus", 2), focus_phone=_shares(frame["focus"] if frame["phone"] is None else frame["phone"], "focus on a phone", 2), shows=shows, keep=keep,
        light=light,
        starts=_box(picture["starts"], "where the colour starts", moved == "color", "only colour that moves has one"),
        colours={name: colour["is"] for name, colour in given.items()}, of={name: _line(colour["of"], f"what the {name}'s colour comes from") for name, colour in given.items()},
        icon=_shares(icon["of"], "icon", 4), finish=_one_of(icon["finish"], "the icon's finish", ("color", "ink")),
        touch=touched, touched=_line(touch["on"], "what is touched") if own else "", because=_line(touch["says"], "what the touch has to do with this night") if own else "", at=at, foot=foot, stands=stands)
