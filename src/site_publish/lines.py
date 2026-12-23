"""Whether a photograph can be drawn, and on which ground: its lines are what a pale photograph has of dark and a dark one of light."""
from __future__ import annotations

from src.sound import engrave
from src.sound.edition import contrast

SHAPE = 0.03     # a photograph's sides may differ by this much from the 3 to 2 of a drawing's sheet


def drawable(across: int, down: int) -> bool:
    return abs(across / down / (engrave.W / engrave.H) - 1) <= SHAPE


def upside_down(drawing: engrave.Drawing, ground: str, ink: str) -> str | None:
    """Why the lines can't stand on this ground in this ink: light and dark would change places, as in a negative."""
    pale = contrast(ground, "#000000") > contrast(ink, "#000000")
    if pale == (drawing.ground == "paper"):
        return None
    return "the drawing would be a negative of its photograph: " + (
        "this one is pale, so its lines are the dark of it, and the ground is a light color and the ink a dark one" if drawing.ground == "paper" else
        "this one is dark, so its lines are the light of it, and the ground is a dark color and the ink a light one")
