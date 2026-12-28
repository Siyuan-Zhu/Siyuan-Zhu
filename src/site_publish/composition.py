"""The night's file: everything that a composed page is. One function builds the page from it and asks nobody; the same file gives the same page.

read() takes the file apart and says in one sentence what can't be, so that whoever composed it can mend it. repeats() says when a visitor would find that
it's the same page again. Places are [left, top, right, bottom] in shares of the photograph.
"""
from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Any, Iterable, Mapping, Sequence

from src.site_publish.answers import LINE, cut
from src.sound.edition import TEXT_CONTRAST, contrast
from src.sound.scene import LARGE_CONTRAST

PICTURES = ("photograph", "drawing")
FRAMES = ("window", "side", "small", "paper")   # fills the window; fades to one side; small, fades all round; full width over the page's ground
FADED = ("side", "small")   # the frames in which the photograph runs out into the ground
ON_IT, BESIDE_IT = "on it", {"foot": "at the photograph's foot", "head": "above the photograph"}   # where the word stands on an upright window
FEET = ("photograph", "ground")   # what bar and credits stand on where the photograph fills the window: on it, or on the ground, into which it fades there (legible.settle says; nobody is asked for it)
PLACES = ("sky", "wall", "table", "floor", "water", "cloth", "dark", "page")   # what the word lies on; page is the ground beside the photograph
MOVES = ("light", "color", "strokes", "shade", "nothing")   # a light that is lit in the photograph; the colours of a drawing; strokes that count; the ground that draws back from a photograph (src/sound/shade.py)
SENTENCES = ("word", "bar")   # where the sentence stands: under the word, or over the bar at the foot, on the word's left edge
BARS = ("line", "strokes", "loudness")
TOUCHES = ("press", "stay", "linger", "sense")   # the word goes; the ground draws back from the photograph where a hand rests; the light gathers while it is still; the sentence gives its place to what the word itself says
ARRIVALS = ("light", "word", "lines", "photograph")   # what comes first
DOERS = ("word", "bar", "ground", "place", "light", "color", "visitor")   # what on the page does the act
BY = ("director", "person", "nobody")
WHY = ("settled", "no_place", "no_idea", "eye_failed", "no_money", "no_time", "broken")
HAIR = 0.02      # of the photograph's width or height: nobody draws a box more exactly than that
FOOT = 0.74      # of the photograph's height: under it stand bar, credits and sentence, except in the frame that has a strip of its own for them
# What makes a visitor say "the same page again". How the picture stands on the page and where the words stand to it decide; typeface,
# colours, bar and credits hardly count, nor does the word's exact place on the picture. A drawing and a photograph that stand alike are close to each other.
# A frame that fades to one side fills the window too.
STANDS = {"window": "the picture fills the window", "side": "the picture fills the window", "small": "the picture stands small in the ground", "paper": "the picture runs over a strip of the ground"}
# For so many nights the same shape, the same thing that moves, and the same of both don't come back. A page on which nothing moves rests by its shape alone:
# with only three frames a director would be left without any page after four such nights.
SHAPE_RESTS, MOVE_RESTS, PAGE_RESTS = 2, 1, 5
SENSE = 60        # letters: it stands in one or two lines where the sentence stood
THINGS = 3        # that must be seen, at most: what a visitor would miss, and not all that is there
TOUCH_RESTS = 3   # nights for a touch of its own. The press on the word may stand every night

_COLOUR = re.compile(r"#[0-9a-f]{6}\Z")
_FILES = re.compile(r"[0-9a-f]{64}\Z")
Box = tuple[float, float, float, float]


@dataclass(frozen=True)
class Reason:
    """Why a page can't be, in one form whoever finds it: which part, in which window, what was found there and what is needed."""

    part: str
    found: str
    needed: str = ""
    window: str = ""   # in words (legible.WINDOWS); none is every window
    over: int = 0      # the number of a thing that must be seen: letters come to lie on it, and may when the file says why (word.over)

    @property
    def what(self) -> str:
        return " ".join(filter(None, (self.part, self.found))) + (f", and {self.needed} is needed" if self.needed else "")


class Impossible(ValueError):
    """What can't be built, for whoever composed it: every reason that was found, the same one in several windows said once. pictures shows the refused page, where it was built, way_out is a change that code
    has tried, and file is the page with everything put right that needed no word."""

    def __init__(self, *reasons: Reason | str, pictures: Sequence[bytes] = (), way_out: str = "", file: dict[str, Any] | None = None) -> None:
        self.reasons = tuple(dict.fromkeys(one if isinstance(one, Reason) else Reason("", one) for one in reasons))
        self.pictures, self.way_out, self.file = tuple(pictures), way_out, file
        windows: dict[str, list[str]] = {}
        for one in self.reasons:
            windows.setdefault(one.what, []).append(one.window)
        super().__init__("; ".join(f"{f'on {listed(where)}, ' if (where := list(filter(None, names))) else ''}{what}" for what, names in windows.items()))


def only_covers(reasons: Sequence[Reason | str]) -> bool:
    """Whether all that was found is letters on things that must be seen. Then the page can be built: whether anybody misses what they cover is for a fresh eye to say."""
    return bool(reasons) and all(isinstance(one, Reason) and one.over for one in reasons)


def listed(names: Sequence[str]) -> str:
    return " and ".join(filter(None, (", ".join(names[:-1]), names[-1])))


@dataclass(frozen=True)
class Composition:
    """picture, frame, place, moves, bar, arrival and touch are the parts by which two pages are compared."""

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
    sense: str = ""             # the word's own plain meaning, for the touch that shows it
    touched: str = ""           # the thing under the hand, and what the touch has to do with this night
    because: str = ""
    at: Box | None = None       # where that thing is; None is the whole picture
    over: tuple[int, ...] = ()  # the things that must be seen on which letters may come to lie, by number: the file says why
    on_phone: str = ""          # why the word stands where it does on a phone; on says it for a computer
    stands: str = ON_IT         # where the word stands on an upright window: in its place on the photograph, or above or under it as wide as the text, and then it has no place there

    @property
    def at_foot(self) -> bool:
        return self.stands == "foot"

    @property
    def on_a_phone(self) -> str:
        """How it looks there. A photograph that fades has its words on the ground beside it, whatever place they have on a computer: over it when their place ends above what must be seen in a small one, and else under it."""
        if self.stands != ON_IT or self.frame not in FADED:
            return self.stands
        return "head" if self.frame == "small" and self.keep and self.phone and self.phone[3] <= min(part[1] for part in self.keep) else "foot"

    @property
    def parts(self) -> tuple[str, ...]:
        return self.picture, self.frame, self.place, self.moves, self.bar, self.arrival, self.touch, self.on_a_phone


NAMES = ("picture", "frame", "place", "moves", "bar", "arrival", "touch", "on a phone")
EARLIER = {"touch": "press", "on a phone": "on it"}   # a page from before Dec 23, 2026 has the first six, and one from that day seven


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


def lies_on(word: Box, part: Box, hair: float = HAIR) -> bool:
    """Whether the word's place covers some of a part that must be seen. Both boxes were drawn by eye, so a hair of either side doesn't count."""
    across, down = (min(hair, (part[side + 2] - part[side]) / 4) for side in (0, 1))
    return min(word[2], part[2] - across) > max(word[0], part[0] + across) and min(word[3], part[3] - down) > max(word[1], part[1] + down)


def with_reasons(page: Any, things: int) -> Any:
    """An answer's page with those reasons in word.over that can be used. One that can't is no reason to refuse the page: it counts as not given."""
    if type(page) is not dict or type(word := page.get("word")) is not dict or word.get("over") is None:
        return page
    usable = {}
    for number, why in word["over"].items() if type(word["over"]) is dict else ():
        try:
            _over({number: cut(why) if type(why) is str else why}, things)   # as composer.file_of holds it
        except Impossible:
            continue
        usable[number] = why
    return {**page, "word": {**word, "over": usable or None}}


def without_reasons(page: Any) -> Any:
    """The same page to a visitor, whatever is said in word.over."""
    word = page.get("word") if type(page) is dict else None
    return {**page, "word": {name: value for name, value in word.items() if name != "over"}} if type(word) is dict else page


def _over(data: Any, things: int) -> tuple[int, ...]:
    """The numbers of the things that letters may come to lie on, each with a reason in the file."""
    if data is None:
        return ()
    if type(data) is not dict or any(number not in map(str, range(1, things + 1)) for number in data):
        raise Impossible("word.over holds the numbers of things that must be seen, each with the reason why letters may lie there")
    return tuple(int(number) for number, why in data.items() if _line(why, "why letters may lie there"))


def read(data: Any) -> Composition:
    """The composition of a night's file without its last line, settled. Raises Impossible."""
    if type(data) is dict:   # a file from before there was a choice has the press on the word
        data = {"touch": {"kind": "press", "on": None, "at": None, "says": None}, **data}
        sense = data.get("sense")
        data = {name: value for name, value in data.items() if name not in ("serves", "sense")}   # why each part was chosen changes nothing on the page (principles.served)
    data = _keys(data, "the file", "act", "picture", "frame", "word", "sentence", "moves", "bar", "arrival", "touch", "keep", "colours", "icon")
    act = _keys(data["act"], "act", "verb", "by", "says")
    picture = _keys(data["picture"], "picture", "kind", "starts")
    foot = _one_of(data["frame"]["foot"], "the foot", FEET) if type(data["frame"]) is dict and "foot" in data["frame"] else "photograph"
    frame = _keys({"phone": None} | {key: value for key, value in data["frame"].items() if key != "foot"} if type(data["frame"]) is dict else data["frame"], "frame", "kind", "focus", "phone", "shows")
    word = _keys({"over": None} | data["word"] if type(data["word"]) is dict else data["word"], "word", "place", "on", "wide", "phone", "over")
    on = _keys({"wide": word["on"], "phone": None} if type(word["on"]) is str else word["on"], "word.on", "wide", "phone")   # a file from before there were two holds one line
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
    if moved == "shade" and drawn:
        raise Impossible("a shade lies over a photograph; in a drawing the colour moves")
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
    if type(data["keep"]) is not list or len(data["keep"]) > THINGS:
        raise Impossible(f"keep holds at most {THINGS} boxes")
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
    if type(word["on"]) is dict and on["phone"] is None and stands == ON_IT:
        raise Impossible("on a phone the word has a place on the photograph, and word.on.phone says why there")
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
    if own and moved == "shade":
        raise Impossible("a hand that rests on the photograph opens the shade there, so touch has to be press")
    if touched == "stay" and (drawn or framed not in FADED and foot != "ground"):
        raise Impossible(f"a hand that rests opens what the page hides: that needs a photograph that fades (the frame {' or '.join(FADED)}, or a foot on the ground)")
    if touched == "linger" and moved != "light":
        raise Impossible(f"{touched} lets in the light that moves names, so moves has to be light")
    if (touched == "sense") != (sense is not None):
        raise Impossible("sense is the line that the touch sense shows, and stands only with it: the word's own plain meaning, true and short")
    if touched == "sense" and (drawn or type(sense) is not str or len(sense) > SENSE):
        raise Impossible(f"what the word itself says is one line of at most {SENSE} letters, over a photograph")
    at = None if touch["at"] is None else _shares(touch["at"], "the place of what is touched", 4)
    if at and shows and (at[0] < shows[0] or at[1] < shows[1] or at[2] > shows[2] or at[3] > shows[3]):
        raise Impossible("what is touched lies outside the part that shows")
    colours = _keys(data["colours"], "colours", "ground", "ink", "accent", "word")
    given = {name: _keys(colour, f"the {name}'s colour", "is", "of") for name, colour in colours.items()}
    for name, colour in given.items():
        if type(colour["is"]) is not str or not _COLOUR.match(colour["is"]):
            raise Impossible(f"the {name}'s colour is not of the form #rrggbb")
    ground = given["ground"]["is"]
    for name, least in (("ink", TEXT_CONTRAST), ("accent", LARGE_CONTRAST), *((("word", LARGE_CONTRAST),) if place == "page" else ())):   # on the photograph the finished page is measured
        if contrast(given[name]["is"], ground) < least:
            raise Impossible(f"the {name} can't be read on the ground: it needs {least} to 1")
    return Composition(
        picture=kind, frame=framed, place=place, moves=moved, bar=bar, arrival=arrival, sentence=_one_of(data["sentence"], "the sentence's place", SENTENCES),
        verb=_line(act["verb"], "the act's verb"), by=by, says=_line(act["says"], "what happens"), on=_line(on["wide"], "the reason for the word's place on a computer"),
        on_phone="" if on["phone"] is None else _line(on["phone"], "the reason for the word's place on a phone"),
        wide=where[0], phone=where[1], focus=_shares(frame["focus"], "focus", 2), focus_phone=_shares(frame["focus"] if frame["phone"] is None else frame["phone"], "focus on a phone", 2), shows=shows, keep=keep,
        light=light,
        starts=_box(picture["starts"], "where the colour starts", moved == "color", "only colour that moves has one"),
        colours={name: colour["is"] for name, colour in given.items()}, of={name: _line(colour["of"], f"what the {name}'s colour comes from") for name, colour in given.items()},
        icon=_shares(icon["of"], "icon", 4), finish=_one_of(icon["finish"], "the icon's finish", ("color", "ink")),
        touch=touched, sense=_line(sense, "what the word itself says") if touched == "sense" else "", touched=_line(touch["on"], "what is touched") if own else "", because=_line(touch["says"], "what the touch has to do with this night") if own else "", at=at, foot=foot, stands=stands, over=_over(word["over"], len(keep)))


def read_settled(data: Any) -> dict[str, str | None]:
    """Who settled the page and why, and the fingerprint of the files that were judged. by and why are the only words of a night's file that may be printed."""
    data = _keys(data, "settled", "by", "why", "files")
    by, why = _one_of(data["by"], "by", BY), _one_of(data["why"], "why", WHY)
    if (by == "nobody") != (why != "settled"):
        raise Impossible("a page is settled by somebody, or it isn't settled")
    if (data["files"] is None) == (why == "settled") or data["files"] is not None and (type(data["files"]) is not str or not _FILES.match(data["files"])):
        raise Impossible("a settled page has the fingerprint of its files, and only that one")
    return {"by": by, "why": why, "files": data["files"]}


def _seen(parts: Sequence[str]) -> dict[str, str]:
    """What a visitor remembers of a page, from its parts: its shape at first glance, what moved, and what a hand could do. The press on the word is nothing new to anybody."""
    if len(NAMES) - len(EARLIER) > len(parts) or len(parts) > len(NAMES):
        raise ValueError("not the parts of a page")
    page = EARLIER | dict(zip(NAMES, parts))
    moved = "" if page["moves"] == "nothing" else f"{page['moves']} moves"
    beside = page["place"] == "page" and page["frame"] not in ("window", "side")   # a word in the dark beside a photograph that fades is taken for one on it
    return {"shape": f"{STANDS[page['frame']]}, with the word {'beside' if beside else 'on'} it", "moves": moved, "picture": page["picture"], "touch": page["touch"].replace("press", ""), "phone": BESIDE_IT.get(page["on a phone"], "")}


def resting_frames(lately: Sequence[Sequence[str]], shapes_rest: int) -> set[str]:
    """The frames in which a page with its word on the picture would have the shape of one of the last pages."""
    shapes = {_seen(parts)["shape"] for parts in lately[:shapes_rest]}
    return {frame for frame, stands in STANDS.items() if f"{stands}, with the word on it" in shapes}


def resting(lately: Sequence[Sequence[str]], shapes_rest: int = SHAPE_RESTS) -> dict[str, list[str]]:
    """What may not come back tonight, in words for whoever composes. lately holds the parts of the last pages, the newest first. shapes_rest is less on a night
    whose photograph leaves only one frame."""
    seen = [_seen(parts) for parts in lately[:PAGE_RESTS]]
    frames = {stands: " or ".join(frame for frame in FRAMES if STANDS[frame] == stands) for stands in STANDS.values()}
    shapes = [page["shape"] for page in seen[:shapes_rest]]
    return {"shapes": [f"{shape} (frame {frames[shape.rsplit(', with the word', 1)[0]]})" if shape.endswith("on it") else shape for shape in dict.fromkeys(shapes)], "what moves": [page["moves"] for page in seen[:MOVE_RESTS] if page["moves"]], "touches": [page["touch"] for page in seen[:TOUCH_RESTS] if page["touch"]],
            **({"on a phone": f"the word {seen[0]['phone']}"} if seen and seen[0]["phone"] else {}),
            "shape, picture and what moves together": [", ".join((page["shape"], f"a {page['picture']}", page["moves"])) for page in seen[shapes_rest:] if page["moves"]]}


def repeats(page: Composition, lately: Sequence[Sequence[str]], shapes_rest: int = SHAPE_RESTS) -> str | None:
    """Why a visitor would say that it's the same page again, or None."""
    return _again(page.parts, lately, shapes_rest)


def resting_on_a_phone(lately: Sequence[Sequence[str]]) -> str | None:
    """Where the word stood last night on a phone, when it was foot or head."""
    return next((name for name, where in BESIDE_IT.items() if lately and _seen(lately[0])["phone"] == where), None)


def not_seen(ideas: Iterable[tuple[str, str, str]], lately: Sequence[Sequence[str]], shapes_rest: int) -> set[tuple[str, str, str]]:
    """Which of these ideas, each a picture, a frame and what moves, no visitor has just seen."""
    return {(picture, frame, moves) for picture, frame, moves in ideas if not _again((picture, frame, "", moves, "", "", "press", ON_IT), lately, shapes_rest)}


def _again(parts: Sequence[str], lately: Sequence[Sequence[str]], shapes_rest: int) -> str | None:
    mine, seen = _seen(parts), [_seen(parts) for parts in lately[:PAGE_RESTS]]
    for ago, theirs in enumerate(seen, 1):
        when = f"the page of {ago} night{'s' if ago > 1 else ''} ago"
        if ago <= shapes_rest and mine["shape"] == theirs["shape"]:
            return f"at first glance it's {when} again: {mine['shape']}. Another picture, word or color doesn't change that; another frame does, or a word that leaves the picture"
        if ago == 1 and mine["phone"] and mine["phone"] == theirs["phone"]:
            return f"on a phone it's {when} again, with the word {mine['phone']}: {' or '.join(name for name, where in BESIDE_IT.items() if where != mine['phone'])}, or a wide place on the photograph in the frame window or paper"
        if ago <= TOUCH_RESTS and mine["touch"] and mine["touch"] == theirs["touch"]:
            return f"the visitor's hand does the same as on {when}: another touch, or the press on the word"
        if not mine["moves"]:
            continue
        if ago <= MOVE_RESTS and mine["moves"] == theirs["moves"]:
            return f"{mine['moves']}, as on {when}: something else has to happen"
        if all(mine[name] == theirs[name] for name in ("shape", "moves", "picture")):
            return f"it's {when} again, in all that a visitor remembers: {mine['shape']}, a {mine['picture']}, and {mine['moves']}"
    return None
