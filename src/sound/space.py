"""The three compositional pages: which of them a photograph and a word allow, and what each night's page needs to know for them.

whole   the whole photograph, larger than on the plate. It is the way back when nothing else is named, allowed or whole.
edge    the photograph from edge to edge of the window.
window  the photograph in the whole window, with a ground for the letters that grows out of it.

A layout is ruled out only when something would be lost: a face or the subject would leave the window or lie under the letters, or the
word would not fit. Nothing here says which of the allowed layouts is best.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
import math
import unicodedata

from src.sound.edition import TEXT_CONTRAST, Night, contrast

SPACES = ("whole", "edge", "window")
DEFAULT_SPACE = "whole"
Box = tuple[float, float, float, float]
# The narrowest and the widest shape, width over height, in which space.css shows the photograph, and the part of that frame's height
# which the letters leave clear.
FRAMES = {"edge": (0.62, 2.6), "edge, on": (0.51, 2.6), "window": (0.66, 2.6)}
CLEAR = {"edge": 1.0, "edge, on": 0.6, "window": 0.55}
# A crop that shows less than this of one side of a photograph is another picture.
SEEN_LEAST = 0.33
# The longest word, in its own type size, that stays large on a phone's whole window, and the longest phrase under it.
WINDOW_WORD, WINDOW_PHRASE = 9.6, 90
DARK = 0.4
# The widest that a letter is in any of the page's faces, in shares of the type size.
_WIDTHS = {letter: width for width, letters in {
    0.3: "ijl'’., ", 0.4: "ftIJ1", 0.5: "rsvz-", 0.6: "abcegpqxyFLS2357", 0.7: "dhknouBEPRTVYZ4689", 0.8: "wACKNUXß", 0.9: "DGHOQæØ0&", 1.0: "mœ—"}.items()
    for letter in letters}
_WIDEST = 1.1


@dataclass(frozen=True)
class PhotoFacts:
    """What somebody has seen in the photograph. The record does not hold it, so without it a night gets the whole photograph.

    Places are shares of the photograph, from its left and its top. keep holds what must be seen whole: each face, and the subject where
    it can be named. tones are the darkest, the middle and the lightest grey of the part where letters may stand, as tones() gives them.
    """

    focus: tuple[float, float] = (0.5, 0.5)
    keep: tuple[Box, ...] = ()
    tones: tuple[float, float, float] = (0.0, 0.5, 1.0)

    def __post_init__(self) -> None:
        boxes = all(len(box) == 4 and 0 <= box[0] < box[2] <= 1 and 0 <= box[1] < box[3] <= 1 for box in self.keep)
        if not boxes or not all(0 <= value <= 1 for value in (*self.focus, *self.tones)) or len(self.focus) != 2 or len(self.tones) != 3:
            raise ValueError("the facts of the photograph are not shares of it")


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


def ems(text: str, upper: bool, tracking: float) -> float:
    """A width, in shares of the type size, that the text does not pass in any of the page's faces."""
    letters = unicodedata.normalize("NFD", text.upper() if upper else text)
    return sum(_WIDTHS.get(letter, _WIDEST) + tracking for letter in letters if not unicodedata.combining(letter))


def _steered(want: float, seen: float, clear: float) -> float:
    return want if seen >= 1 else min(1.0, max(0.0, (want - seen * clear / 2) / (1 - seen)))


def _held(low: float, high: float, want: float, seen: float, clear: float) -> float | None:
    """Where to hold one side of the photograph so that low to high is in the clear part of the frame, whether the frame shows
    only the share seen of that side, all of it, or anything between. None when no place does it."""
    if high > clear + 1e-9 or high - low > seen * clear + 1e-9:
        return None
    if seen >= 1:
        return want
    least, most = (high - seen * clear) / (1 - seen), low / (1 - seen)
    return min(1.0, max(least, min(most, _steered(want, seen, clear))))


def hold(frame: str, ratio: float, facts: PhotoFacts) -> tuple[float, float] | None:
    """The object-position, as two shares, that keeps what must be seen at every shape of this frame; None when it would be lost."""
    (narrow, wide), clear = FRAMES[frame], CLEAR[frame]
    across, down = min(1.0, narrow / ratio), min(1.0, ratio / wide)
    if min(across, down) < SEEN_LEAST:
        return None
    if not facts.keep:
        # Nothing must be seen: the focus only steers, towards the middle of the clear part.
        return _steered(facts.focus[0], across, 1.0), _steered(facts.focus[1], down, clear)
    left, top, right, bottom = (pick(box[side] for box in facts.keep) for side, pick in enumerate((min, min, max, max)))
    place = (_held(left, right, (left + right) / 2, across, 1.0), _held(top, bottom, (top + bottom) / 2, down, clear))
    return None if None in place else place


def photo_hold(night: Night, space: str, facts: PhotoFacts | None) -> tuple[float, float] | None:
    frame = "edge, on" if space == "edge" and page_place(night) == "on" else space
    return hold(frame, night.photo_width / night.photo_height, facts) if facts else None


def allowed(night: Night, facts: PhotoFacts | None) -> tuple[str, ...]:
    """The layouts in which nothing of this night is lost, always with the whole photograph. The order says nothing."""
    word = night.word_line
    fits = {"edge": True, "window": ems(word.text, word.upper, word.tracking) <= WINDOW_WORD and len(night.phrase) <= WINDOW_PHRASE}
    return (DEFAULT_SPACE, *(space for space in SPACES[1:] if fits[space] and photo_hold(night, space, facts)))


def pick_space(night: Night, asked: object, facts: PhotoFacts | None) -> str:
    """The layout that was asked for when it is allowed. Else the whole photograph."""
    return asked if isinstance(asked, str) and asked in allowed(night, facts) else DEFAULT_SPACE


def is_dark(night: Night, space: str, facts: PhotoFacts | None) -> bool:
    """Whether the page takes its dark colours for every reader, because its letters or its ground grow out of a dark photograph."""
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
    """The width that must fit on one line: the whole word of the whole window, elsewhere the longest of its parts."""
    word = night.word_line
    parts = [word.text] if space == "window" else word.text.split()
    return math.ceil(max(ems(part, word.upper, word.tracking) for part in parts) * 100) / 100
