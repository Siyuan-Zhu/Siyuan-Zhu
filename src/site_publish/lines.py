"""What tonight's drawing looks like, before anybody chooses it, and which way up it is: its lines are what a pale photograph has of dark and a dark one of light."""
from __future__ import annotations

import io

import numpy as np
from PIL import Image

from src.sound import engrave
from src.sound.artwork import Painter, hexrgb
from src.sound.edition import contrast

ACROSS = 800     # pixels: each of the two states
SHAPE = 0.03     # a photograph's sides may differ by this much from the 3 to 2 of a drawing's sheet
COLOURED = 4, 20, 0.01   # a drawing's color sits on its lines: over squares of so many pixels it changes them by this much, of 255, in this share of the drawing at least
STANDS_ON = {"paper": "pale", "night": "dark"}   # the ground that engrave.py has drawn for


def drawable(across: int, down: int) -> bool:
    return abs(across / down / (engrave.W / engrave.H) - 1) <= SHAPE


NOT_SHAPED = "this photograph can't be drawn: it isn't three wide by two high"
NO_LINES = "this photograph can't be drawn: its light and dark make no lines"


def upside_down(drawing: engrave.Drawing, ground: str, ink: str) -> str | None:
    """Why the lines can't stand on this ground in this ink: light and dark would change places, as in a negative."""
    pale = contrast(ground, "#000000") > contrast(ink, "#000000")
    if pale == (drawing.ground == "paper"):
        return None
    return "the drawing would be a negative of its photograph: " + (
        "this one is pale, so its lines are the dark of it, and the ground is a light color and the ink a dark one" if drawing.ground == "paper" else
        "this one is dark, so its lines are the light of it, and the ground is a dark color and the ink a light one")


def coloured(change: np.ndarray, where: np.ndarray) -> float:
    """How much of a drawing takes on a color, as a share of it. A line and the gap beside it count together, as an eye sees them."""
    side, most, _ = COLOURED
    high, wide = (length // side * side for length in where.shape)
    squares = lambda values: values[:high, :wide].reshape(high // side, side, wide // side, side, -1).mean(axis=(1, 3))
    inside = squares(where.astype(float))[..., 0] > 0.5
    return float((np.abs(squares(change)).max(axis=2)[inside] > most).mean()) if inside.any() else 0.0


def _states(drawing: engrave.Drawing, ground: np.ndarray, ink: np.ndarray) -> list[np.ndarray]:
    """The drawing on its ground, once with every line in the ink and once in the photograph's colours."""
    down = round(engrave.H * ACROSS / engrave.W)
    lines = Painter(drawing.raw, "#000000", "#ffffff", drawing.ground == "night", loose=False, fade=False).ink_state(ACROSS / engrave.W, 0, 0, ACROSS, down)[..., :1] / 255
    return [ground * (1 - lines) + state * lines for state in (ink, np.asarray(drawing.ink.resize((ACROSS, down)), float))]


def colourless(drawing: engrave.Drawing, ground: str, ink: str) -> str | None:
    """Why colour can't be what follows the piece: the photograph has hardly any, so nobody would see it come."""
    before, after = _states(drawing, hexrgb(ground), hexrgb(ink))
    if coloured(after - before, np.ones(before.shape[:2], bool)) >= COLOURED[2]:
        return None
    return "in tonight's drawing nobody would see the color come: this photograph has hardly any, and its lines look the same with it"


def seen(photograph: bytes) -> tuple[str, bytes] | None:
    """The ground that a drawing of this photograph needs, "pale" or "dark", and a picture of it: at the left as it arrives, at the right with all its color.
    None when it can't be drawn, or has no color that could come into it."""
    with Image.open(io.BytesIO(photograph)) as opened:
        if not drawable(*opened.size):
            return None
    try:
        drawing = engrave.draw_photograph(photograph)
    except engrave.NoDrawing:
        return None
    if colourless(drawing, *engrave.GROUND[drawing.ground]):
        return None
    out = io.BytesIO()
    Image.fromarray(np.hstack(_states(drawing, *map(hexrgb, engrave.GROUND[drawing.ground]))).clip(0, 255).astype(np.uint8)).save(out, "JPEG", quality=88)
    return STANDS_ON[drawing.ground], out.getvalue()
