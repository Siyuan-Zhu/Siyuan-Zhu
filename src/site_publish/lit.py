"""Which places of a photograph are lit, so that the art director can only choose among them what grows with the piece.

It goes from the brightest pixels down and lets each spot grow for as long as it stands out from what is round it (moves.refused). It tells bright from dark and
not a lamp from the sun on a wall. In a photograph that is bright as a whole nothing stands out: there it finds none.
"""
from __future__ import annotations

import io
from typing import Iterator

import numpy as np
from PIL import Image, ImageFilter

from src.sound.cast import _LUMINANCE, _linear
from src.sound.moves import SMALL, Move, refused

STAGES = (0.8, 0.6, 0.45, 0.34, 0.25, 0.19, 0.14)   # of luminance, from the core of a light to its surroundings
BY_DAY = 0.1             # the median light of a photograph in which nothing is lit
LEAST, LARGEST = 0.0008, 0.3   # of the photograph's area
LEAPS = 5                # a spot that becomes so many times larger at one stage has run into something else
SEAM = 5                 # pixels: a window's bars don't make four lights of it
MOST = 6

Box = tuple[float, float, float, float]
_Spot = tuple[int, int, int, int]


def spots(where: np.ndarray) -> Iterator[np.ndarray]:
    """The rows and columns of each connected spot. Corners count as touching. It goes row by row over whole runs: a page's sheet has a hundred thousand places."""
    high, wide = where.shape
    edges = np.diff(np.pad(np.asarray(where, dtype=np.int8), ((0, 0), (1, 1))), axis=1)
    rows, begins = np.nonzero(edges == 1)
    ends = np.nonzero(edges == -1)[1]
    belongs = list(range(len(rows)))   # each run to an earlier one of its spot, the first to itself

    def first(run: int) -> int:
        while belongs[run] != run:
            belongs[run] = run = belongs[belongs[run]]
        return run
    starts = np.searchsorted(rows, np.arange(high + 1)).tolist()
    left, right = begins.tolist(), ends.tolist()
    for row in range(1, high):
        above, here = starts[row - 1], starts[row]
        while above < starts[row] and here < starts[row + 1]:
            if left[above] <= right[here] and left[here] <= right[above]:
                one, other = sorted((first(above), first(here)))
                belongs[other] = one
            if right[above] < right[here]:
                above += 1
            else:
                here += 1
    found: dict[int, list[int]] = {}
    for run in range(len(rows)):
        found.setdefault(first(run), []).append(run)
    for runs in found.values():
        yield np.concatenate([np.column_stack((np.full(right[run] - left[run], rows[run]), np.arange(left[run], right[run]))) for run in runs])


def _closed(bright: np.ndarray) -> np.ndarray:
    picture = Image.fromarray(np.pad(bright, SEAM).astype("uint8") * 255)
    return np.asarray(picture.filter(ImageFilter.MaxFilter(SEAM)).filter(ImageFilter.MinFilter(SEAM)))[SEAM:-SEAM, SEAM:-SEAM] > 0


def _area(box: Box | _Spot) -> float:
    return (box[2] - box[0]) * (box[3] - box[1])


def _within(inner: _Spot, outer: _Spot) -> bool:
    return inner[0] >= outer[0] and inner[1] >= outer[1] and inner[2] <= outer[2] and inner[3] <= outer[3]


def _shared(one: Box, other: Box) -> float:
    return max(0.0, min(one[2], other[2]) - max(one[0], other[0])) * max(0.0, min(one[3], other[3]) - max(one[1], other[1]))


def _shares(spot: _Spot) -> Box:
    """With one pixel more on each side."""
    return tuple(round(min(1.0, max(0.0, (side + more) / whole)), 3) for side, more, whole in zip(spot, (-1, -1, 1, 1), SMALL * 2))


def lights(photograph: bytes) -> list[Box]:
    """At most MOST lit places in shares of the photograph, the largest first."""
    with Image.open(io.BytesIO(photograph)) as image:
        light = _linear(np.asarray(image.convert("RGB").resize(SMALL, Image.Resampling.BOX))) @ _LUMINANCE
    if np.median(light) > BY_DAY:
        return []
    found: list[_Spot] = []
    for stage in STAGES:
        grown: list[_Spot] = []
        for spot in spots(_closed(light >= stage)):
            (top, left), (bottom, right) = spot.min(axis=0), spot.max(axis=0) + 1
            now = int(left), int(top), int(right), int(bottom)
            before = [each for each in found if _within(each, now)]
            box = _shares(now)
            if LEAST <= _area(box) <= LARGEST and not (before and _area(now) > LEAPS * sum(map(_area, before))) and refused(photograph, Move("light", box)) is None:
                grown.append(now)
            else:
                grown += before
        found = grown + [each for each in found if not any(_within(each, other) for other in grown)]
    apart: list[Box] = []
    for box in map(_shares, sorted(set(found), key=lambda each: (-_area(each), each))):
        if all(_shared(box, other) < _area(box) / 2 for other in apart):
            apart.append(box)
    return apart[:MOST]
