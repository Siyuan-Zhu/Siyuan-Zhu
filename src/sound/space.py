"""The compositional pages: which of them a photograph and a word allow, and what each night's page needs to know for them.

whole   the whole photograph, larger than on the plate. It is the way back when nothing else is named, allowed or whole.
edge    the photograph from edge to edge of the window.
window  the photograph in the whole window, with a ground for the letters that grows out of it.
light   the whole photograph on the night's dark ground, with its own light on the page under it (cast.py). It is offered only when asked for.

The layouts off the middle, which an art director composes for one night, are in scene.py. They too are offered only when asked for.

A layout is ruled out only when something would be lost: a named part would leave the window, the letters would cover what must stay clear
of them, or the word would not fit. Nothing here says which of the allowed layouts is best.

No crop ever cuts what is named (keep). Where the letters stand on the photograph, the whole window keeps every named part clear of
them; the photograph from edge to edge with its words on it keeps only the heart of each part clear, and the letters may cover the rest.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
import math
import re
from typing import Mapping
import unicodedata

from src.sound.edition import TEXT_CONTRAST, Night, contrast
from src.sound.scene import LONGEST_PHRASE, SCENES, takes_scene, word_width

SPACES = ("whole", "edge", "window")
DEFAULT_SPACE = "whole"
LIGHT = "light"
Box = tuple[float, float, float, float]
# The narrowest and the widest shape, width over height, in which space.css shows the photograph, and the part of that frame's height
# which the letters leave clear.
FRAMES = {"edge": (0.8, 2.6), "edge, on": (0.51, 2.6), "window": (0.66, 2.6)}
CLEAR = {"edge": 1.0, "edge, on": 0.6, "window": 0.55}
# For each frame, the boxes that the letters must leave clear: the named parts themselves, or only their hearts. Every crop keeps the
# named parts whole. From edge to edge with the words under or above, no letter stands on the photograph, so its clear part is all of it.
WORDS_CLEAR_OF = {"edge": "keep", "edge, on": "heart", "window": "keep"}
# A crop that shows less than this of one side of a photograph is another picture.
SEEN_LEAST = 0.33
# Under a photograph that is hardly wider than high no width is left for the word in its light.
LIGHT_RATIO = 1.2
# The word shrinks to the photograph's width there. One of this length, in its own type size, still has 25 px on the smallest phone.
LIGHT_WORD = 12
# The words in a column beside the whole photograph, the same the other way round, and the word over the whole width with the photograph under it at
# the right. Nothing of the photograph is cut or covered, so nobody has to have looked at it.
BESIDE = ("aside", "facing")
ACROSS = "across"
APART = (*BESIDE, ACROSS)
# What must be one line there (longest_part) may be this wide: a small phone still shows it large enough.
APART_WORD = 13
OFF_MIDDLE = (*SCENES, *APART)
# The sheet that a photograph is drawn on: engrave.py cuts the photograph to this shape in its middle.
SHEET_W, SHEET_H = 1350, 900
# The longest word, in its own type size, that stays large on a phone's whole window, and the longest phrase under it.
WINDOW_WORD, WINDOW_PHRASE = 9.6, 90
# What a visitor would call a whole picture with the words under it, and what the pages are to them that are composed for their night, by their frame.
PLAIN_MIDDLE = "whole, words under it"
COMPOSED = {"window": "window, words in it", "side": "window, words in it", "small": "small, words in it", "paper": "over a strip, words in it"}
DARK = 0.4
# The widest that a letter is in any of the page's faces, in shares of the type size.
_WIDTHS = {letter: width for width, letters in {
    0.3: "ijl'’., ", 0.4: "ftIJ1", 0.5: "rsvz-", 0.6: "abcegpqxyFLS2357", 0.7: "dhknouBEPRTVYZ4689", 0.8: "wACKNUXß", 0.9: "DGHOQæØ0&", 1.0: "mœ—"}.items()
    for letter in letters}
_WIDEST = 1.1


BRIGHT = "bright"


@dataclass(frozen=True)
class PhotoFacts:
    """What somebody has seen in the photograph. The record does not hold it, so without it a night gets the whole photograph.

    Places are shares of the photograph, from its left and its top. keep holds what must be seen whole: each face, and the subject where
    it can be named. heart holds, for each box of keep, the part of it that matters most, inside it; without hearts each box is its own
    heart. home is another, far light in the photograph, to which a scene's own light goes with the piece (scene.py). tones are the darkest, the middle and the lightest grey of the part where letters may stand, as tones() gives them.
    moves says what in the photograph follows the piece: a Move of moves.py, or BRIGHT for whatever is bright. With None the layout keeps its own way.
    """

    focus: tuple[float, float] = (0.5, 0.5)
    keep: tuple[Box, ...] = ()
    tones: tuple[float, float, float] = (0.0, 0.5, 1.0)
    heart: tuple[Box, ...] = ()
    home: tuple[float, float] | None = None
    dark: bool = False   # mostly dark, as cast.is_night measures it; compose says it for the pages of APART and from edge to edge
    moves: object = None
    lift: float = 0.5    # how strong the glow of moves is, as moves.lift measures it

    def __post_init__(self) -> None:
        boxes = all(len(box) == 4 and 0 <= box[0] < box[2] <= 1 and 0 <= box[1] < box[3] <= 1 for box in (*self.keep, *self.heart))
        if not boxes or not all(0 <= value <= 1 for value in (*self.focus, *self.tones, *(self.home or ()))) or len(self.focus) != 2 or len(self.home or (0, 0)) != 2 or len(self.tones) != 3:
            raise ValueError("the facts of the photograph are not shares of it")
        if self.moves not in (None, BRIGHT) and not hasattr(self.moves, "kind"):
            raise ValueError("what moves in the photograph is a light, a field or whatever is bright")
        if not self.heart:
            object.__setattr__(self, "heart", self.keep)
        inside = len(self.heart) == len(self.keep) and all(
            outer[0] - 1e-9 <= inner[0] and outer[1] - 1e-9 <= inner[1] and inner[2] <= outer[2] + 1e-9 and inner[3] <= outer[3] + 1e-9
            for outer, inner in zip(self.keep, self.heart))
        if not inside:
            raise ValueError("each heart is one part of its own box of keep")


# Nobody has looked at the photograph: then all of it must be seen.
UNSEEN = PhotoFacts(keep=((0.0, 0.0, 1.0, 1.0),))


def tones(picture) -> tuple[float, float, float]:
    """The darkest, middle and lightest grey of a Pillow image's lower half, small details smoothed."""
    grey = picture.convert("L")
    lower = grey.crop((0, grey.height // 2, grey.width, grey.height)).resize((32, 16))
    values = sorted(lower.tobytes())
    return values[0] / 255, sum(values) / len(values) / 255, values[-1] / 255


def page_place(night: Night) -> str:
    """Where the plate has its word: under the photograph, above it, or on it."""
    return {"sleeve": "above", "photo": "on"}.get(night.layout, "under")


def page_side(night: Night) -> str:
    """The side of the plate's letters. "apart" is the band with the word at the left and the phrase at the right."""
    lines = (night.word_line, *night.phrase_lines)
    if night.layout == "plate" or (night.layout == "bleed" and night.centred) or (night.layout == "photo" and any(line.align == "center" for line in lines)):
        return "centre"
    return "apart" if night.layout == "bleed" and night.phrase_lines[0].align == "right" else "left"


def place_and_side(night: Night, space: object) -> tuple[str, str]:
    """Where a page in this space has its words. In the light they stand under the photograph and on its middle line, whatever the plate does. A
    scene is an arrangement of its own."""
    if space in SCENES:
        return str(space), "left"
    if space in APART:
        return {"aside": ("beside", "left"), "facing": ("beside", "right"), ACROSS: (ACROSS, "left")}[space]
    return ("under", "centre") if space == LIGHT else (page_place(night), page_side(night))


def arrangement(marks: Mapping[str, str]) -> str | None:
    """Where a reader finds the words of a page, from the page's own marks (drawing, place, side); None when it has none. A drawing with the word
    under it and a photograph with the word on its middle line are the same: how the picture is made does not count, nor its frame.
    The words beside the photograph are the same at its left and at its right."""
    drawing = marks.get("drawing")
    if drawing:
        return "under, centre" if drawing == "under" else f"in the drawing, {drawing}"
    if marks.get("place") == "beside":
        return "beside"
    return f"{marks['place']}, {marks['side']}" if "place" in marks and "side" in marks else None


def composition(marks: Mapping[str, str]) -> str | None:
    """What a visitor would call the same page again, from the page's own marks: how much of the window the picture takes and how the words meet it.
    A picture that stands whole in the middle with the words at its foot or its head is one composition, whether it is drawn or photographed, on a
    light or a dark ground, with its letters centred or not. A page that was composed for its night is told in the same words. None when the page has no marks."""
    if marks.get("layout") == "composed":
        return COMPOSED.get(marks.get("frame", ""))
    drawing, space = marks.get("drawing"), marks.get("space")
    if not drawing and not space:
        return None
    if not drawing and space not in (DEFAULT_SPACE, LIGHT, "edge", "window", *BESIDE):
        return str(space)   # a scene, or the word across the window
    if not drawing and space in BESIDE:
        return "beside"
    inside = drawing != "under" if drawing else marks.get("place") == "on" or space == "window"
    return f"{'whole' if drawing or space in (DEFAULT_SPACE, LIGHT) else 'window'}, words {'in it' if inside else 'under it'}"


def composition_of(page: str) -> str | None:
    """composition(), read from a finished page."""
    return composition(_marks(page))


def _marks(page: str) -> dict[str, str]:
    tag = re.search(r"<html\b[^>]*>", page)
    return dict(re.findall(r'\bdata-(\w+)="([a-z]+)"', tag[0])) if tag else {}


def arrangement_of(page: str) -> str | None:
    """arrangement(), read from a finished page."""
    return arrangement(_marks(page))


def ems(text: str, upper: bool, tracking: float) -> float:
    """A width, in shares of the type size, that the text does not pass in any of the page's faces."""
    letters = unicodedata.normalize("NFD", text.upper() if upper else text)
    return sum(_WIDTHS.get(letter, _WIDEST) + tracking for letter in letters if not unicodedata.combining(letter))


def _steered(want: float, seen: float, clear: float) -> float:
    return want if seen >= 1 else min(1.0, max(0.0, (want - seen * clear / 2) / (1 - seen)))


def _held(named: tuple[float, float], clear_of: tuple[float, float], want: float, seen: float, clear: float) -> float | None:
    """Where to hold one side of the photograph so that the named span (low, high) is in the frame and the span clear_of is in its clear
    part, whether the frame shows only the share seen of that side, all of it, or anything between. None when no place does it."""
    (low, high), (low_clear, high_clear) = named, clear_of
    if high_clear > clear + 1e-9 or max(high - seen, high_clear - seen * clear) > min(low, low_clear) + 1e-9:
        return None
    if seen >= 1:
        return want
    least = max((high - seen) / (1 - seen), (high_clear - seen * clear) / (1 - seen))
    most = min(low, low_clear) / (1 - seen)
    return min(1.0, max(least, min(most, _steered(want, seen, clear))))


def _span(boxes: tuple[Box, ...], side: int) -> tuple[float, float]:
    """From the least to the most of these boxes along one side: 0 across, 1 down."""
    return min(box[side] for box in boxes), max(box[side + 2] for box in boxes)


def hold(frame: str, ratio: float, facts: PhotoFacts) -> tuple[float, float] | None:
    """The object-position, as two shares, that keeps what must be seen at every shape of this frame; None when it would be lost."""
    (narrow, wide), clear = FRAMES[frame], CLEAR[frame]
    across, down = min(1.0, narrow / ratio), min(1.0, ratio / wide)
    if min(across, down) < SEEN_LEAST:
        return None
    if not facts.keep:
        # Nothing must be seen: the focus only steers, towards the middle of the clear part.
        return _steered(facts.focus[0], across, 1.0), _steered(facts.focus[1], down, clear)
    clear_of = facts.heart if WORDS_CLEAR_OF[frame] == "heart" else facts.keep
    # Across, the photograph is steered to the middle of what is named; down, to the middle of what the letters leave clear.
    (left, right), (top, bottom) = _span(facts.keep, 0), _span(clear_of, 1)
    place = (_held((left, right), _span(clear_of, 0), (left + right) / 2, across, 1.0),
             _held(_span(facts.keep, 1), (top, bottom), (top + bottom) / 2, down, clear))
    return None if None in place else place


def to_sheet(facts: PhotoFacts, size: tuple[float, float]) -> tuple[tuple[float, float], list[list[float]]]:
    """The focus and keep boxes (shares of the photograph) in units of the sheet. A box that the sheet cuts away whole is left out."""
    w, h = size
    if w / h > SHEET_W / SHEET_H:
        d = int((w - h * SHEET_W / SHEET_H) / 2)
        fx, fy = (lambda x: (x * w - d) / (w - 2 * d) * SHEET_W), (lambda y: y * SHEET_H)
    else:
        d = int((h - w * SHEET_H / SHEET_W) / 2)
        fx, fy = (lambda x: x * SHEET_W), (lambda y: (y * h - d) / (h - 2 * d) * SHEET_H)
    boxes = []
    for x0, y0, x1, y1 in facts.keep:
        b = [min(max(fx(x0), 0), SHEET_W), min(max(fy(y0), 0), SHEET_H), min(max(fx(x1), 0), SHEET_W), min(max(fy(y1), 0), SHEET_H)]
        if b[2] > b[0] and b[3] > b[1]:
            boxes.append(b)
    return (fx(facts.focus[0]), fy(facts.focus[1])), boxes


def photo_hold(night: Night, space: str, facts: PhotoFacts | None) -> tuple[float, float] | None:
    frame = "edge, on" if space == "edge" and page_place(night) == "on" else space
    return hold(frame, night.photo_width / night.photo_height, facts) if facts else None


def _short_words(night: Night, longest: float) -> bool:
    word = night.word_line
    return ems(word.text, word.upper, word.tracking) <= longest and len(night.phrase) <= WINDOW_PHRASE


def takes_light(night: Night) -> bool:
    """Whether the night can stand in its photograph's light. Nothing of the photograph is cut, so nobody has to have looked at it."""
    return _short_words(night, LIGHT_WORD) and night.photo_width / night.photo_height >= LIGHT_RATIO


def apart(night: Night) -> tuple[str, ...]:
    """The pages with the words apart from the photograph that this night can have."""
    if len(night.phrase) > LONGEST_PHRASE:
        return ()
    return tuple(space for space in APART if longest_part(night, space) <= APART_WORD)


def allowed(night: Night, facts: PhotoFacts | None) -> tuple[str, ...]:
    """The layouts in which nothing of this night is lost, always with the whole photograph. The order says nothing."""
    fits = {"edge": True, "window": _short_words(night, WINDOW_WORD)}
    return (DEFAULT_SPACE, *(space for space in SPACES[1:] if fits[space] and photo_hold(night, space, facts)))


def pick_space(night: Night, asked: object, facts: PhotoFacts | None) -> str:
    """The layout that was asked for when it is allowed. Else the whole photograph."""
    if asked == LIGHT and takes_light(night):
        return LIGHT
    if asked in apart(night):
        return str(asked)
    if asked in SCENES and takes_scene(night, asked, facts.heart if facts else None, facts.keep if facts else None):
        return asked
    return asked if isinstance(asked, str) and asked in allowed(night, facts) else DEFAULT_SPACE


def is_dark(night: Night, space: str, facts: PhotoFacts | None) -> bool:
    """Whether the page takes its dark colours for every reader, because its letters or its ground grow out of a dark photograph."""
    if space == LIGHT or space in SCENES:
        return True
    if space in APART or space == "edge":
        return facts is not None and facts.dark
    if page_place(night) == "on":
        # The edition measured the photograph under its letters: light ink stands on a dark place.
        return contrast(night.ink[1], "#000000") > contrast(night.ink[1], "#ffffff")
    return space == "window" and facts is not None and facts.tones[1] < DARK


def dress(night: Night, space: str, facts: PhotoFacts | None) -> Night:
    """The night in the colours of this page. The ground stays as it is when the piece plays: music takes no light away."""
    themes = {"light": "dark", "dark": "dark"} if is_dark(night, space, facts) else {"light": "light", "dark": "dark"}
    return replace(night, colours={name: {**night.colours[used], "bg_play": night.colours[used]["bg"]} for name, used in themes.items()})


def veil(ground: str, inks: list[str], tone: float) -> float:
    """The least share of the ground over a grey of this tone on which every ink can be read; a little more than the rule asks."""
    channels, grey = [int(ground[start:start + 2], 16) for start in (1, 3, 5)], tone * 255
    for step in range(100):
        mixed = "#" + "".join(f"{round(step / 100 * channel + (1 - step / 100) * grey):02x}" for channel in channels)
        if min(contrast(ink, mixed) for ink in inks) >= TEXT_CONTRAST + 0.1:
            return step / 100
    return 1.0


def veils(colours: dict, space: str, facts: PhotoFacts) -> tuple[float, float]:
    """The ground's share behind the word and the phrase, and at its foot, on the worst place of this photograph. The whole window has
    the small quiet lines at the foot; from edge to edge they stand under the photograph."""
    ground, worst = colours["bg"], facts.tones[2] if contrast(colours["bg"], "#ffffff") > contrast(colours["bg"], "#000000") else facts.tones[0]
    large = veil(ground, [colours["word"] or colours["ink"], colours["ink"]], worst)
    if space == "edge":
        return large, max(0.25, large)
    return max(0.6, large), max(0.6, large, veil(ground, [colours["quiet"], colours["accent"]], worst))


def longest_part(night: Night, space: str) -> float:
    """The width that must fit on one line: the whole word of the whole window, in the light, in a scene and across, elsewhere the longest of its parts. Off the
    middle it is the true width of the letters."""
    word = night.word_line
    if space in SCENES or space == ACROSS:
        return word_width(night)
    if space in BESIDE:
        return max(word_width(replace(night, word=part, word_line=replace(word, text=part))) for part in word.text.split())
    parts = [word.text] if space in ("window", LIGHT) else word.text.split()
    return math.ceil(max(ems(part, word.upper, word.tracking) for part in parts) * 100) / 100
