"""A photograph that comes out of the page's shade while the piece plays (moves: shade).

The page's ground lies over the photograph as a thin layer. It is open from the start where light falls in the photograph, and where the photograph is darker than the
ground, so nothing on the page ever gets darker. It opens further with the piece, most of all where the piece suddenly rises, and is gone before the last sound. The
photograph itself is never touched. cover() makes the layer's mask and course() says how far it is open at each place of the piece; assets/shade.css and shade.js use both.
"""
from __future__ import annotations

import io
from typing import Sequence

import numpy as np
from PIL import Image, ImageFilter

NAME = "shade.webp"
REST = 0.33                    # how much of what lies in the shade is seen before Play: enough to tell what the picture shows
WIDE = 1200                    # pixels: the photograph is read at this width, whatever its size
SOFT = 2.2                     # pixels: the mask is softer than the photograph, so a bright thread in the dark makes no hole
LIT = 0.36, 0.62               # of full brightness: from here on light falls on a place, and from there on all of it is open
NEAR = 8                       # of 255: so far above the ground's own brightness a dark place begins to be covered
LEAST, MOST = 0.02, 0.4        # so much of the photograph light may fall on: under it there is nothing to see at first, over it nothing is left to come
THICK = 0.2                    # so much of the photograph the shade has to cover, or the page would stand still
CLEAR = np.array((0.2126, 0.7152, 0.0722))

RISE, STEP = 0.14, 0.10        # of full loudness: how much louder the three figures after a rise are than the three before it, and the rise itself from one to the next
APART = 20.0                   # seconds between two rises
RISES = 3                      # so many count, the largest ones
TAKES = 2.6                    # seconds in which the photograph comes out at a rise
SHARE = 0.9                    # of the whole way that the rises bring together; the rest comes evenly between them
GROWS = 1.7                    # each rise brings so many times as much as the one before it, so that the last one brings the most
WHOLE = 0.92                   # of the piece: here the shade is gone


class NoShade(ValueError):
    """This photograph can't come out of a shade. The words say why."""


def cover(photograph: bytes, ground: str) -> bytes:
    """Where the shade lies, as the alpha of a small picture in the photograph's own shape."""
    with Image.open(io.BytesIO(photograph)) as opened:
        read = opened.convert("RGB")
        read = read.resize((WIDE, round(WIDE * read.height / read.width)), Image.LANCZOS)
    bright = np.asarray(read.filter(ImageFilter.GaussianBlur(SOFT)), float) @ CLEAR / 255
    lit = _soft((bright - LIT[0]) / (LIT[1] - LIT[0]))
    if not LEAST <= (much := float(lit.mean())) <= MOST:
        raise NoShade(f"light falls on {much:.0%} of the photograph, and between {LEAST:.0%} and {MOST:.0%} is needed")
    dark = 1 - _soft((np.asarray(read, float) @ CLEAR - np.array([int(ground[at:at + 2], 16) for at in (1, 3, 5)]) @ CLEAR) / NEAR)
    covers = 1 - np.maximum(lit, dark)
    if (much := float(covers.mean())) < THICK:
        raise NoShade(f"the shade covers {much:.0%} of the photograph, and {THICK:.0%} is needed")
    alpha = Image.fromarray(np.round(255 * covers).astype("uint8"))
    out, whole = io.BytesIO(), Image.new("RGBA", read.size, (0, 0, 0, 0))
    whole.putalpha(alpha)
    whole.save(out, "WEBP", quality=0, alpha_quality=50, method=6)
    return out.getvalue()


def rises(shape: Sequence[float], seconds: float) -> list[float]:
    """The seconds at which a louder passage suddenly begins and lasts, at most RISES of them, in their order. shape is the piece's loudness, 0 to 1, evenly over its length."""
    mean, each = (lambda values: sum(values) / len(values)), seconds / max(1, len(shape))
    found = [(mean(shape[at + 1:at + 4]) - mean(shape[at - 2:at + 1]), at) for at in range(2, len(shape) - 3)
             if shape[at + 1] - shape[at] >= STEP and (at + 1) * each < WHOLE * seconds - 2 * TAKES]
    kept: list[int] = []
    for more, at in sorted(found, reverse=True):
        if more >= RISE and len(kept) < RISES and all(abs(at - other) * each >= APART for other in kept):
            kept.append(at)
    return [(at + 1) * each for at in sorted(kept)]


def course(shape: Sequence[float], seconds: float) -> list[tuple[float, float]]:
    """How far the shade is open, as corners of a line: the place in the piece and the share of the way, both from 0 to 1. Without a rise it opens evenly."""
    starts = rises(shape, seconds)
    parts = [GROWS ** number for number in range(len(starts))]
    steps = [SHARE * part / sum(parts) for part in parts]
    even, still = 1 - sum(steps), WHOLE * seconds - TAKES * len(starts)   # what comes between the rises, and the seconds it has
    line, second, way = [(0.0, 0.0)], 0.0, 0.0
    for start, step in zip(starts, steps):
        way += even * (start - second) / still
        line.append((start / seconds, way))
        second, way = start + TAKES, way + step
        line.append((second / seconds, way))
    return [(round(place, 4), round(share, 4)) for place, share in (*line, (WHOLE, 1.0))]


def _soft(value: np.ndarray) -> np.ndarray:
    value = np.clip(value, 0, 1)
    return value * value * (3 - 2 * value)
