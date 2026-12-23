"""What in a photograph follows the piece while it plays, and the check that it is really there.

"light" is a light of its own, which grows with the loudness. "field" is a wide bright surface, over which light travels with the piece.
None is neither: then whatever is bright in the photograph follows the loudness, and nobody has to have looked. Whoever names a place, the
pixels decide: a light must stand out from what is round it. The check catches a wrong place and a lamp that is not lit. It
cannot tell the sun on a wall from a lamp.
"""

from __future__ import annotations

from dataclasses import dataclass
import io
from typing import Any, Mapping

import numpy as np
from PIL import Image

from src.sound.cast import _LUMINANCE, _linear

KINDS = ("light", "field")
SMALL = (300, 200)
# The brightest tenth of a light against the middle of the ring round it, in luminance. On 24 past nights the lights had 4.8 or more, unlit
# candles, china and linen 2.3 or less. FLOOR keeps a dim spot in a black picture from counting as a light.
STANDS_OUT, FLOOR, LEAST_LIGHT = 4.5, 0.02, 0.2
LARGEST_LIGHT = 0.5
# How far the photograph rises at the loudest place, on average, and the most that the glow may do for it: a black picture hardly rises.
RISE, MOST = 0.087, 1.0
FIELD_WIDTH, FIELD_HEIGHT, LEAST_FIELD = 0.6, 0.15, 0.05


@dataclass(frozen=True)
class Move:
    """One thing that moves: its kind and its box, left, top, right and bottom as shares of the photograph."""

    kind: str
    box: tuple[float, float, float, float]

    def __post_init__(self) -> None:
        left, top, right, bottom = self.box
        if self.kind not in KINDS or not (0 <= left < right <= 1 and 0 <= top < bottom <= 1):
            raise ValueError("not a light or a field with a box inside the photograph")


def read_move(given: Any) -> Move | None:
    """The move of a choice file: {"kind", "box"}, or None when it names none. Raises ValueError for anything else."""
    if given is None or given == {"kind": "none"}:
        return None
    if not isinstance(given, Mapping) or set(given) != {"kind", "box"} or not isinstance(given["box"], list) or len(given["box"]) != 4:
        raise ValueError("a move has a kind and a box of four numbers")
    if any(type(edge) not in (int, float) for edge in given["box"]):
        raise ValueError("a move has a kind and a box of four numbers")
    return Move(given["kind"], tuple(float(edge) for edge in given["box"]))


def refused(photograph: bytes, move: Move) -> str | None:
    """Why the photograph does not bear this move out, in a word for the log; None when it does."""
    with Image.open(io.BytesIO(photograph)) as image:
        light = _linear(np.asarray(image.convert("RGB").resize(SMALL, Image.Resampling.BOX))) @ _LUMINANCE
    (left, top, right, bottom), (across, down) = move.box, SMALL
    x0, y0 = min(int(left * across), across - 1), min(int(top * down), down - 1)
    x1, y1 = max(x0 + 1, round(right * across)), max(y0 + 1, round(bottom * down))
    inside = light[y0:y1, x0:x1]
    if move.kind == "field":
        if right - left < FIELD_WIDTH or bottom - top < FIELD_HEIGHT:
            return "field_too_small"
        return "field_too_dark" if float(np.median(inside)) < LEAST_FIELD else None
    if (right - left) * (bottom - top) > LARGEST_LIGHT:
        return "light_too_large"
    ring, wide, high = np.zeros(light.shape, bool), max((x1 - x0) // 2, 9), max((y1 - y0) // 2, 9)
    ring[max(0, y0 - high):y1 + high, max(0, x0 - wide):x1 + wide] = True
    ring[y0:y1, x0:x1] = False
    brightest = float(np.sort(inside, axis=None)[-max(1, inside.size // 10):].mean())
    if brightest < LEAST_LIGHT:
        return "light_too_dark"
    return None if (brightest + FLOOR) / (float(np.median(light[ring])) + FLOOR) >= STANDS_OUT else "light_not_brighter"


def lift(photograph: bytes) -> float:
    """How strong the glow over the whole photograph is, from 0 to 1. The glow raises a tone by its distance to black or to white, whichever is nearer
    (overlay), so a pale sky needs less of it than a street at night to rise by the same amount."""
    with Image.open(io.BytesIO(photograph)) as image:
        grey = np.asarray(image.convert("L").resize(SMALL, Image.Resampling.BOX)) / 255
    return min(MOST, RISE / max(float(np.minimum(grey, 1 - grey).mean()), 0.01))
