"""What stops a finished page and can be told before it is built: a drawing's word that can't be read among its lines, a drawing in which nobody sees the colour
come, and a thing that must be seen and stands outside a wide window.

legible.py does the same for what is written on a photograph. Here too a page is put right where that needs no idea: a drawn word that is lost among the lines
is cut out of them, in the ground's colour, or takes the nearest colour of the photograph that can be read there. For anything else the director hears what to change. Where things stand is worked out as composed.css and
composed.js lay them; the finished page is still measured, by the same limits (measure.py, composed_build.kept).
"""
from __future__ import annotations

import copy
from dataclasses import dataclass
import io
import math
from typing import Any, Iterator, Sequence

import numpy as np
from PIL import Image, ImageFilter

from src.site_publish import legible, lines
from src.site_publish.composed_build import SEEN, _picture, _share
from src.site_publish.composition import Box, Composition, Impossible, read
from src.site_publish.measure import AMONG, LETTER, WORST
from src.sound import engrave
from src.sound.artwork import Painter, hexrgb
from src.sound.cast import _LUMINANCE, _linear
from src.sound.composed import cut_out, seat, sheet
from src.sound.drawn import Layout, Lettering, _stamp, set_round_the_word
from src.sound.edition import Night
from src.sound.scene import LARGE_CONTRAST

KINDS = {"wide": ("a computer", "a tablet on its side", "a large screen"), "upright": ("a phone",)}   # a phone on its side has the words beside the drawing, and an upright tablet has them under it
PLACED = {"wide": "a computer", "upright": "a phone"}
THIN = 0.1            # of their strength: what the lines keep under the first line at the foot (composed.js, weight)
FALLS = 0.3           # of the window's height: over so much they grow thin
CLEAR = 0.9           # of the contrast that a drawn word needs: what is told here is off by up to a tenth, so a word nearer than that to the limit is left to the finished page


@dataclass(frozen=True)
class Sheet:
    """Where the sheet of a drawing lies in a window: CSS pixels to one of its units, its corner, the window's size and where the first line at its foot begins."""

    scale: float
    x: float
    y: float
    across: int
    down: int
    foot: float


def _contrast(one: float, other: float) -> float:
    return (max(one, other) + .05) / (min(one, other) + .05)


class Drawn:
    """A page whose picture is a drawing."""

    def __init__(self, night: Night, page: Composition, drawing: engrave.Drawing) -> None:
        self.night, self.page, self.drawing, self.lettering = night, page, drawing, Lettering.of(night)
        self.shape = night.photo_width / night.photo_height
        self.kinds = tuple(KINDS) if page.phone else ("wide",)   # without a place of its own the word stands beside the drawing on a phone, on the ground
        self.seats: dict[str, Layout] = {}
        self.painters: dict[tuple[str, bool], Painter] = {}

    def _painter(self, kind: str, cut: bool) -> tuple[Layout, Painter]:
        if (kind, cut) not in self.painters:
            self.seats[kind] = seat(self.night, self.page, kind)
            raw = set_round_the_word(self.drawing.raw, self.lettering, self.seats[kind], calm=not cut)
            self.painters[kind, cut] = Painter(raw, "#000000", "#ffffff", self.drawing.ground == "night", loose=False, fade=False)
        return self.seats[kind], self.painters[kind, cut]

    def _sheet(self, window: str, kind: str, word: Layout) -> Sheet:
        """As composed.js, place."""
        across, down = legible.WINDOWS[window]
        _, width, cap = self.lettering.places(1)
        high = down - legible._margin(self.page, across, down)
        if kind == "wide":
            x, y, scale = sheet(word, self.page, across, high)
        else:
            scale, focus = max(across / engrave.W, high / engrave.H), self.page.focus_phone
            x, y = (across - engrave.W * scale) * focus[0], (high - engrave.H * scale) * focus[1]
        foot = self._strip(across, down) if self.page.frame == "paper" else self._window(across, down, width, cap)
        return Sheet(scale, x, y, round(across), round(high), foot)

    def _window(self, across: float, down: float, width: float, cap: float) -> float:
        """Where the first line begins that stands on the foot of a drawing which fills the window."""
        low = "the sentence over the bar" if self.page.sentence == "bar" else "the bar" if self.night.piece else "the credits"
        return min((box[1] for what, _, _, box in legible._in_the_window(self.page, across, down, self.shape, width, cap, len(self.night.phrase)) if what == low), default=math.inf)

    def _strip(self, across: float, down: float) -> float:
        """Where it begins on the strip of ground under a drawing (composed.css, paper)."""
        margin = legible._margin(self.page, across, down)
        if across <= down:
            return down - margin + 18
        if self.page.sentence == "bar":
            return down - .89 * margin
        small = legible._held(.0094 * across, 15, 19)
        return down - legible._held(.024 * down, 14, 28) - ((40 + 1.55 * small) if self.night.piece else 7.2 * small)

    def _lines(self, painter: Painter, sheet: Sheet, box: tuple[int, int, int, int], finer: int = 2) -> np.ndarray:
        """How much of each pixel of a part of the window a line covers."""
        left, top, right, bottom = box
        covered = painter.ink_state(sheet.scale, sheet.x - left, sheet.y - top, right - left, bottom - top, finer)[..., :1] / 255
        above = np.clip((sheet.foot + .01 * sheet.down - np.arange(top, bottom)) / (FALLS * sheet.down), 0, 1)[:, None, None]
        return covered * (THIN + (1 - THIN) * above * above * (3 - 2 * above))

    def _shine(self, kind: str, cut: bool) -> Iterator[np.ndarray]:
        """Round a word that is cut out of the lines, or that lies over them, for each window how bright the lines are round the letters, in the squares in which measure.contrast_around counts them."""
        ground, ink = (np.array(hexrgb(self.page.colours[name]), float) for name in ("ground", "ink"))
        word, painter = self._painter(kind, cut)
        for window in KINDS[kind]:
            sheet = self._sheet(window, kind, word)
            size, square = word.size * sheet.scale, max(6, round(word.size * sheet.scale / 3))
            x, base = sheet.x + word.x * sheet.scale, sheet.y + word.base * sheet.scale
            box = (max(0, int(x) - square), max(0, int(base - size) - square), min(sheet.across, int(x + word.width * sheet.scale) + square), min(sheet.down, int(base + .4 * size) + square))
            across, down = box[2] - box[0], box[3] - box[1]
            stamped = _stamp(self.lettering, size, x - box[0], base - box[1], (across, down), 2).resize((across, down), Image.Resampling.BOX)
            letters = np.asarray(stamped) > LETTER
            between = np.asarray(Image.fromarray(letters.astype(np.uint8) * 255).filter(ImageFilter.MaxFilter(5))) == 0
            covered = self._lines(painter, sheet, box)
            shine = _linear(ground * (1 - covered) + ink * covered) @ _LUMINANCE
            parts = [np.s_[top:top + square, left:left + square] for top in range(0, down, square) for left in range(0, across, square)]
            yield np.array([shine[part][between[part]].mean() for part in parts if letters[part].any() and between[part].sum() > square * square / 5])

    def word(self, palette: legible.Palette) -> str:
        """The colour in which the word can be read in every window: its own; or else the ground's, in which it is cut out of the lines; or else the nearest one in the
        photograph. The limits are the finished page's (measure.contrast_around), where the lines are easiest on it and where they are hardest. A colour that nobody chose has to read among the
        brightest ones as well. Raises Impossible when none can."""
        own, ground = self.page.colours["word"], self.page.colours["ground"]
        looked: dict[tuple[str, bool], list[float]] = {}

        def behind(kind: str, colour: str) -> list[float]:
            """The dark end and the bright one of each window in turn. The lines are strong round a word that is cut out of them and thin round every other one."""
            if (kind, cut := cut_out({"word": colour, "ground": ground})) not in looked:
                looked[kind, cut] = [float(np.percentile(found, share)) for found in self._shine(kind, cut) if len(found) for share in (WORST, 100 - WORST)]
            return looked[kind, cut]

        def is_lost(kind: str) -> bool:
            found = [_contrast(legible._light(own), light) for light in behind(kind, own)]
            return any(max(ends) < LARGE_CONTRAST * CLEAR or min(ends) < AMONG * CLEAR for ends in zip(found[::2], found[1::2]))

        def reads(colour: str, *kinds: str) -> bool:
            return all(_contrast(legible._light(colour), light) >= LARGE_CONTRAST * legible.SPARE for kind in kinds for light in behind(kind, colour))

        lost = [kind for kind in self.kinds if is_lost(kind)]
        if not lost:
            return own
        if reads(ground, *self.kinds):
            return ground
        if found := next((colour for colour in palette.near(own) if reads(colour, *self.kinds) and palette.has(colour)), None):
            return found
        raise Impossible(f"in this drawing no color of the photograph lets the word be read where it stands on {' and on '.join(PLACED[kind] for kind in lost)}: take a place there with fewer lines, or the photograph itself")


def outside(page: Composition, shape: float, width: float, cap: float, letters: int, place: Layout | None = None) -> str | None:
    """Which thing that must be seen stands outside a wide window, as composed_build.kept finds it on the finished page. width and cap are the word's at size 1,
    and place is where it stands on a drawing's sheet."""
    if not page.wide:
        return None
    for window in KINDS["wide"]:
        across, down = legible.WINDOWS[window]
        _, _, _, picture = next(legible._in_the_window(page, across, down, shape, width, cap, letters))
        figure = 0, 0, across, down - legible._margin(page, across, down)
        for number, part in enumerate(page.keep, 1):
            if (share := _share(part, _picture(page, {"picture": picture, "figure": figure}, place), figure)) < SEEN:
                why = "the frame side moves the photograph away from the word: take another frame, or a place for the word on the other side" if page.frame == "side" else "move the focus toward it, or take another frame"
                return f"on {window} only {share:.0%} of thing {number} that must be seen is in the window; {why}"
    return None


class Foretold:
    """What can be told of the pages of one night. drawings holds those that are made, by the colour of their lines: the builder shares it, so that none is made twice."""

    def __init__(self, night: Night, photograph: bytes, drawings: dict[str, engrave.Drawing] | None = None) -> None:
        self.night, self.photograph, self.drawings = night, photograph, {} if drawings is None else drawings
        self.failed: set[str] = set()
        with Image.open(io.BytesIO(photograph)) as opened:
            self.drawable, self.palette = lines.drawable(*opened.size), legible.Palette(opened)

    def _drawing(self, ink: str) -> engrave.Drawing | None:
        if self.drawable and ink not in self.drawings and ink not in self.failed:
            try:
                self.drawings[ink] = engrave.draw_photograph(self.photograph, own=ink)
            except engrave.NoDrawing:
                self.failed.add(ink)
        return self.drawings.get(ink)

    def settle(self, file: dict[str, Any]) -> dict[str, Any]:
        """The night's file with a word that can be read. Raises Impossible with a sentence for the director. What the builder refuses by itself is left to it."""
        page = read(file)
        _, width, cap = Lettering.of(self.night).places(1)
        if why := outside(page, self.night.photo_width / self.night.photo_height, width, cap, len(self.night.phrase), seat(self.night, page, "wide") if page.picture == "drawing" and page.wide else None):
            raise Impossible(why)
        if page.picture != "drawing" or not page.wide:
            return file
        if self.night.piece and page.moves != "color":
            raise Impossible("in a drawing the color comes with the piece: let moves be color, or take the photograph itself")
        ground, ink = page.colours["ground"], page.colours["ink"]
        drawing = self._drawing(ink)
        if drawing is None or lines.upside_down(drawing, ground, ink):
            return file
        drawn = Drawn(self.night, page, drawing)
        colour = drawn.word(self.palette)
        if self.night.piece and (why := lines.colourless(drawing, ground, ink)):
            raise Impossible(why)
        if colour == page.colours["word"]:
            return file
        file = copy.deepcopy(file)
        file["colours"]["word"] = dict(file["colours"]["ground"]) if colour == ground else {**file["colours"]["word"], "is": colour}
        return file
