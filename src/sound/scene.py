"""Pages that an art director composes for one night: a layout off the middle, and with it a dress, the night's own colours and lettering.

corner  the whole photograph runs off the top right corner of the window. The word starts in the ground at the left and runs over the
        photograph's lower left part; the sentence and the bar stand under it, the credits at the top left. On a phone the photograph is as wide
        as the screen and the word stands on its foot.

spine   the photograph is as high as the window, and the word stands upright in its dark side, from the foot up. The sentence, the bar and the
        credits lie on its calm lower right part. In a wider window every size and every distance stays, all of it moves in as one, and the
        photograph runs out into the ground at both sides. On a phone the photograph is wider than the window, the word stands upright in it beside what
        it is about, and the rest follows under it.

room    the photograph is the room: it fills the window from the top left and has no edge. Its light runs out to the right, and where it has run out the
        words stand in a column. While the piece plays the light comes further in, and at the end it reaches them. On a phone the light runs out
        downwards, and the word stands at the foot of the photograph.

A scene has one ground for every reader. Only the room and the spine cut the photograph, never a named part of it. The word lies on a part of it, so somebody must have looked: no heart
of the photograph (space.PhotoFacts) may lie under the letters. The focus of the facts is the light in the photograph: the page
comes up from there. A scene is taken only by name.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
import io
import math
import re
from typing import Mapping

from src.sound.edition import FONTS, TEXT_CONTRAST, Night, contrast

SCENES = ("corner", "spine", "room")
# The photograph must be wide, or it leaves no room for the sentence under it in a low window.
LEAST_RATIO = 1.3
# The widest word, in its own type size, that is still 32 px high on the smallest phone, and the longest sentence.
LONGEST_WORD, LONGEST_PHRASE = 9.0, 90
# Where the letters of each scene lie on the photograph, as shares of it: left, top, right, bottom, first on a wide window, then on a phone;
# of the spine first the word, then the sentence and all that is small.
LETTERS = {"corner": ((0.0, 0.78, 0.62, 1.0), (0.0, 0.86, 1.0, 1.0)), "spine": ((0.0, 0.05, 0.14, 1.0), (0.47, 0.4, 0.965, 1.0)),
           "room": ((0.795, 0.5, 1.0, 1.0), (0.0, 0.86, 1.0, 1.0))}
# What a wide window and a phone show of the photograph of a room, in shares of its width, so far as every window of their kind shows it; and how far down a very wide window,
# which cuts the foot, and a phone, where the light runs out there, both show it.
ROOM, ROOM_PHONE, ROOM_DOWN = (0.12, 0.82), 0.42, 0.87
# How the light of the room runs out, as the mask in space.css has it: the middle of its ellipse, its two half axes, how much of the way out it fades over, and at each part
# of that how much of the photograph is left; and where a wide window cuts the foot.
ROOM_MIDDLE, ROOM_AXES, ROOM_FADE, ROOM_FOOT = (0.41, 0.24), (0.58, 1.5), 0.47, 0.9
ROOM_LEFT = ((0, 0), (0.04, 0.003), (0.09, 0.014), (0.16, 0.04), (0.23, 0.09), (0.32, 0.18), (0.41, 0.3), (0.5, 0.45), (0.6, 0.62), (0.7, 0.78), (0.8, 0.9), (0.9, 0.97), (1, 1))
# So much light, as relative luminance, may the dark take from the right side of the photograph on the mean. More, and it looks like a hole in the picture.
ROOM_LOSS = 0.025
# Nothing with a shape of its own may go in the dark, however small its light: a window or a tower in daylight is missed. On all but a twentieth of the part from here outwards the
# photograph is at most so much lighter than what lies around it (in steps of CIE L*, softened over a share of its height so that the grain of a wall doesn't count).
ROOM_OUT, ROOM_SHAPE, ROOM_GRAIN, ROOM_AROUND = 0.75, 12, 0.01, 0.09
# So wide, in heights of the photograph, may what it is about be on a phone, where the upright word stands beside it.
SPINE_PHONE = 0.48
# What every window shows clearly of the spine's photograph: on a tablet its right side runs past the window, and on a phone its foot runs out into the ground.
SPINE_SHOWN = (0.82, 0.9)
# So much of its width stays clear at the right of what must be seen, where the photograph runs out into the ground.
AIR_BESIDE = 0.04
# In a wide window its left side runs out into the ground. What begins further left than this would be lost there.
SPINE_LEFT = 0.1
# Upright phones, in px: from a tall one to a low one between the browser's own bars.
PHONES = ((390, 844), (430, 740), (375, 553))
# The share of that part on which the word must stand out, measured on the photograph without the shade that the page lays under the letters.
READ_ON = 0.9
LARGE_CONTRAST = 3.0  # what the rule asks of large letters and of the line of the bar
_COLOUR = re.compile(r"#[0-9a-f]{6}\Z")
_INKS = {"ink": TEXT_CONTRAST, "quiet": TEXT_CONTRAST, "word": LARGE_CONTRAST, "accent": LARGE_CONTRAST}


@dataclass(frozen=True)
class Dress:
    """The ground, the inks and the lettering of the word for one night. font is a key of edition.FONTS."""

    bg: str
    ink: str
    quiet: str
    accent: str
    word: str
    font: str
    tracking: float = 0.0
    upper: bool = False

    def __post_init__(self) -> None:
        if not all(isinstance(colour, str) and _COLOUR.match(colour) for colour in (self.bg, self.ink, self.quiet, self.accent, self.word)):
            raise ValueError("a colour of the dress is not of the form #rrggbb")
        if dim := [name for name, least in _INKS.items() if contrast(getattr(self, name), self.bg) < least]:
            raise ValueError(f"the dress cannot be read: {', '.join(dim)} on its ground")
        if self.font not in FONTS or type(self.upper) is not bool or type(self.tracking) not in (int, float) or not -0.05 <= self.tracking <= 0.3:
            raise ValueError("the lettering of the dress is not one of the edition's")


def read_dress(given: Mapping[str, object] | None) -> Dress | None:
    """The dress as a choice file holds it; None without one. Raises ValueError for one that is not right."""
    if given is None:
        return None
    try:
        return Dress(**given)
    except TypeError:
        raise ValueError("the dress does not have the fields that it needs") from None


def worn(night: Night, dress: Dress | None) -> Night:
    """The night in its dress. Without one it keeps its own lettering, and the scene has its dark colours."""
    if dress is None:
        return night
    colours = {"bg": dress.bg, "bg_play": dress.bg, "ink": dress.ink, "quiet": dress.quiet, "accent": dress.accent, "word": dress.word}
    word = replace(night.word_line, font=dress.font, weight=night.word_line.weight if dress.font == night.word_line.font else 400, upper=dress.upper,
                   tracking=dress.tracking)
    return replace(night, word_line=word, colours={"light": colours, "dark": dict(colours)})


def warmed(word: str, accent: str) -> str:
    """The colour of the word in the room when all of the light has reached it: a quarter of the way to the accent, and as bright as the word is at rest,
    because nothing on the page may get darker while the piece plays."""
    first, other = ([int(colour[at:at + 2], 16) for at in (1, 3, 5)] for colour in (word, accent))
    brightness = lambda colour: 0.2126 * colour[0] + 0.7152 * colour[1] + 0.0722 * colour[2]
    warm = [one + (two - one) / 4 for one, two in zip(first, other)]
    scale = min(max(1.0, brightness(first) / max(brightness(warm), 1)), 255 / max(*warm, 1))
    warm = [value * scale for value in warm]
    white = max(0.0, brightness(first) - brightness(warm)) / max(255 - brightness(warm), 1)   # what a full channel could not give
    return "#" + "".join(f"{min(255, math.ceil(value + white * (255 - value))):02x}" for value in warm)


def word_width(night: Night) -> float:
    """How wide the word is in its own type size, measured in its own face, with a little air for the lean of its last letter."""
    from src.sound.drawn import Lettering  # it draws with the page's own files, so it reads listen_page
    return round(Lettering.of(night).places(1)[1] + 0.06, 2)


def phone_letters(night: Night, seen: tuple) -> tuple[tuple[float, float, float, float], ...]:
    """Where the upright word lies on the photograph on each of PHONES, as shares of it: space.css moves the photograph there until the middle of what
    must be seen stands beside the word."""
    ratio, found = night.photo_width / night.photo_height, []
    middle = (min(box[0] for box in seen) + max(box[2] for box in seen)) / 2 if seen else 0.5
    for width, height in PHONES:
        across = max(min(1.42 * width, 0.62 * height), width / ratio) * ratio
        left = -min(0.0, max(width - across, 0.62 * width - across * middle))
        found.append(((left + 14) / across, 0.04, (left + 14 + 0.21 * width) / across, 0.95))
    return tuple(found)


def reads_on(photograph: bytes, scene: str, word: str, small: tuple[str, ...] = (),
             phone: tuple[tuple[float, float, float, float], ...] = ()) -> bool:
    """Whether large letters of this colour stand out from nearly all of the photograph that lies under them in a wide window, and in the spine the
    small colours from the part that the sentence and the credits lie on. phone are the places of the letters on a phone, where they are others."""
    from PIL import Image
    with Image.open(io.BytesIO(photograph)) as opened:
        whole = opened.convert("RGB")

    def stand_out(box: tuple[float, float, float, float], colours: tuple[str, ...], least: float) -> bool:
        left, top, right, bottom = box
        under = whole.crop((int(left * whole.width), int(top * whole.height), int(right * whole.width), int(bottom * whole.height)))
        ground = under.resize((48, 24), Image.Resampling.BOX).tobytes()
        clear = [min(contrast(colour, f"#{ground[at:at + 3].hex()}") for colour in colours) >= least for at in range(0, len(ground), 3)]
        return sum(clear) >= READ_ON * len(clear)

    return all(stand_out(box, (word,), LARGE_CONTRAST) for box in (LETTERS[scene][0], *phone)) and (scene != "spine" or not small or stand_out(LETTERS[scene][1], small, TEXT_CONTRAST))


def runs_out_in_the_dark(photograph: bytes) -> bool:
    """Whether the dark of the room takes nothing with it that a visitor would miss: little light, all of it together, and no thing that stands out from its surroundings."""
    import numpy as np
    from PIL import Image, ImageFilter
    with Image.open(io.BytesIO(photograph)) as opened:
        shares = np.asarray(opened.convert("RGB").resize((240, 160), Image.Resampling.BOX), float) / 255
    across, down = np.meshgrid((np.arange(240) + 0.5) / 240, (np.arange(160) + 0.5) / 160)
    way = np.hypot((across - ROOM_MIDDLE[0]) / ROOM_AXES[0], (down - ROOM_MIDDLE[1]) / ROOM_AXES[1])
    seen = (across > ROOM_MIDDLE[0]) & (down < ROOM_FOOT)
    light = np.where(shares <= 0.04045, shares / 12.92, ((shares + 0.055) / 1.055) ** 2.4) @ (0.2126, 0.7152, 0.0722)
    lost = light * (1 - np.interp((1 - way) / ROOM_FADE, *zip(*ROOM_LEFT)))
    tone = Image.fromarray(np.uint8(np.where(light > 0.008856, 116 * np.cbrt(light) - 16, 903.3 * light) * 2.55))
    near, around = (np.asarray(tone.filter(ImageFilter.GaussianBlur(share * 160)), float) / 2.55 for share in (ROOM_GRAIN, ROOM_AROUND))
    return bool(np.mean(lost[seen]) <= ROOM_LOSS and np.quantile((near - around)[seen & (way > ROOM_OUT)], 0.95) <= ROOM_SHAPE)


def takes_scene(night: Night, scene: str, hearts: tuple | None, keep: tuple | None = None) -> bool:
    """Whether nothing of this night is lost in the scene. hearts are the boxes that no letter may cover; None when nobody has looked. keep are the
    boxes that must be seen whole: only the room can lose one, and the spine takes none that would be cut or run out into the ground."""
    if hearts is None or night.photo_width / night.photo_height < LEAST_RATIO or len(night.phrase) > LONGEST_PHRASE:
        return False
    if scene == "spine" and (parts := keep or hearts):
        right, bottom = max(box[2] for box in parts), max(box[3] for box in parts)
        if min(box[0] for box in parts) < SPINE_LEFT or right > SPINE_SHOWN[0] or bottom > SPINE_SHOWN[1] or (right - min(box[0] for box in parts)) * night.photo_width / night.photo_height > SPINE_PHONE:
            return False
    if scene == "room":
        left, right = min((box[0] for box in hearts), default=0.5), max((box[2] for box in hearts), default=0.5)
        if right - left > ROOM_PHONE or any(box[0] < ROOM[0] or box[2] > ROOM[1] or box[3] > ROOM_DOWN for box in keep or hearts):
            return False
    covered = any(box[0] < right and box[2] > left and box[1] < bottom and box[3] > top
                  for left, top, right, bottom in (*LETTERS[scene], *(phone_letters(night, keep or hearts) if scene == "spine" else ())) for box in hearts)
    # The upright word fills with the accent while the piece plays, and nothing on the page may get darker then.
    colours = night.colours["dark"]
    word = colours["word"] or colours["ink"]
    dims = scene == "spine" and night.piece is not None and contrast(colours["accent"], colours["bg"]) < contrast(word, colours["bg"])
    return not covered and not dims and word_width(night) <= LONGEST_WORD
