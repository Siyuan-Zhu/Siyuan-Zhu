"""Where on a photograph the night's word could lie, and at which edges the page could go on from it.

This finds and never chooses. It sees brightness and edges, not things: a smooth jug or a book's cover counts as quiet. So the places are shown to the art
director, who says what must be seen; a word that lies on it is refused (composition.py). "None tonight" is an answer.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from src.sound.cast import _LUMINANCE, _linear

LONG = 360               # the photograph is looked at with its longer side this many pixels long
WIDTHS = (0.8, 0.62, 0.5, 0.4, 0.32, 0.25)   # of the part that a window shows; a word that is smaller isn't the first thing on a page
AIR = 1.25               # the room a word needs in its height, with what hangs under its line
CALM = 0.02              # the mean step of brightness from pixel to pixel, on a scale from 0 to 1 about as an eye sees it
STEP, STEPS = 0.06, 0.03   # a step like this is an edge, and at most this share of a place may be one
CONTRAST, READ_ON = 4.5, 0.97   # so much of the place has to give the letters this contrast
LIGHT, DARK = 0.85, 0.012       # how bright a light and a dark letter are
MOST = 10
LETTERS, NUMBERS = "abcdefghij", "123456"   # by which the art director names a quiet place and a lit one
RIM, EVEN = 0.025, 0.06  # an edge of the photograph is this strip of it, and it's even when its brightness spreads by no more than this
BLACK, WHITE = 0.3, 0.85

Box = tuple[float, float, float, float]


@dataclass(frozen=True)
class Place:
    """A box in shares of the photograph in which the word fits, and the ink that can be read there."""

    box: Box
    ink: str      # "light" or "dark"
    calm: float   # 0 is a plain colour


def _brightness(photograph: Image.Image) -> tuple[np.ndarray, np.ndarray]:
    """The light of each pixel, and about how bright an eye finds it."""
    scale = LONG / max(photograph.size)
    small = photograph.convert("RGB").resize([max(1, round(side * scale)) for side in photograph.size], Image.BOX)
    light = _linear(np.asarray(small, float)) @ _LUMINANCE
    return light, np.cbrt(light)


def _sums(values: np.ndarray) -> np.ndarray:
    return np.pad(values, ((1, 0), (1, 0))).cumsum(0).cumsum(1)


def _mean(sums: np.ndarray, y: np.ndarray, x: np.ndarray, high: int, wide: int) -> np.ndarray:
    return (sums[y + high, x + wide] - sums[y, x + wide] - sums[y + high, x] + sums[y, x]) / (high * wide)


def places(photograph: Image.Image, shape: float, cut: Box = (0, 0, 1, 1), upright: bool = False, lit: Sequence[Box] = ()) -> list[Place]:
    """At most MOST places for a word whose letters are shape times as high as wide, the largest and calmest first. cut is the part of the photograph that the
    window shows. upright looks for a word that climbs. No word lies on what is lit."""
    light, tone = _brightness(photograph)
    down, across = np.gradient(tone)
    rough = np.hypot(across, down)
    steps, rough = _sums((rough > STEP).astype(float)), _sums(rough)
    reads = {"light": _sums(((LIGHT + 0.05) / (light + 0.05) >= CONTRAST).astype(float)), "dark": _sums(((light + 0.05) / (DARK + 0.05) >= CONTRAST).astype(float))}
    high, wide = light.shape
    left, top, right, bottom = round(cut[0] * wide), round(cut[1] * high), round(cut[2] * wide), round(cut[3] * high)
    air = max(3, round(0.03 * min(right - left, bottom - top)))   # letters keep off the edge of the window
    found: list[tuple[float, Place]] = []
    for share in WIDTHS:
        along = share * (bottom - top if upright else right - left)
        w, h = (max(6, round(along * shape * AIR)), round(along)) if upright else (round(along), max(6, round(along * shape * AIR)))
        ys, xs = np.mgrid[top + air:bottom - h - air + 1:3, left + air:right - w - air + 1:3]
        if not ys.size:
            continue
        dark = np.ones(ys.shape, bool)
        for box in lit:
            dark &= (xs >= box[2] * wide) | (xs + w <= box[0] * wide) | (ys >= box[3] * high) | (ys + h <= box[1] * high)
        calm, edges = _mean(rough, ys, xs, h, w), _mean(steps, ys, xs, h, w)
        for ink, readable in reads.items():
            fits = (_mean(readable, ys, xs, h, w) >= READ_ON) & (calm < CALM) & (edges <= STEPS) & dark
            score = np.where(fits, share * 1.2 - calm * 22, -np.inf)
            for _ in range(MOST):
                j, i = np.unravel_index(score.argmax(), score.shape)
                if score[j, i] == -np.inf:
                    break
                y, x = int(ys[j, i]), int(xs[j, i])
                box = tuple(round(value, 3) for value in (x / wide, y / high, (x + w) / wide, (y + h) / high))
                found.append((float(score[j, i]), Place(box, ink, round(float(calm[j, i]), 4))))
                score[(abs(ys - y) < h) & (abs(xs - x) < w)] = -np.inf
    best: list[Place] = []
    for _, place in sorted(found, key=lambda each: -each[0]):
        if all(_apart(place.box, other.box) for other in best):
            best.append(place)
    return best[:MOST]


def _apart(one: Box, other: Box) -> bool:
    """Whether a visitor would call them two places: two lines of the same empty wall are one, so half of the word's height is added above and below."""
    (left, top, right, bottom), (left_, top_, right_, bottom_) = ((box[0], box[1] - (box[3] - box[1]) / 2, box[2], box[3] + (box[3] - box[1]) / 2) for box in (one, other))
    across, down = min(right, right_) - max(left, left_), min(bottom, bottom_) - max(top, top_)
    return max(0, across) * max(0, down) < min((right - left) * (bottom - top), (right_ - left_) * (bottom_ - top_)) / 3


def goes_on(photograph: Image.Image) -> dict[str, str]:
    """The edges of the photograph from which the page could go on in one colour: each even edge, with "dark" or "light"."""
    tone = _brightness(photograph)[1]
    strip = max(2, round(RIM * max(tone.shape)))
    sides = {"left": tone[:, :strip], "right": tone[:, -strip:], "top": tone[:strip], "foot": tone[-strip:]}
    return {name: "dark" if side.mean() < BLACK else "light" for name, side in sides.items() if side.std() < EVEN and not BLACK <= side.mean() <= WHITE}


def marked(photograph: Image.Image, found: Sequence[Place], lit: Sequence[Box]) -> Image.Image:
    """The photograph as the art director sees it beside the plain one: each quiet place with its letter, each lit place with its number."""
    picture = photograph.convert("RGB")
    draw, wide = ImageDraw.Draw(picture), max(2, round(max(picture.size) / 500))
    font = ImageFont.load_default(max(14, round(max(picture.size) / 40)))
    for boxes, names, colour in (([place.box for place in found], LETTERS, "#ffffff"), (lit, NUMBERS, "#ffd000")):
        for name, box in zip(names, boxes):
            left, top, right, bottom = (side * whole for side, whole in zip(box, picture.size * 2))
            draw.rectangle((left, top, right, bottom), outline="#000000", width=2 * wide)
            draw.rectangle((left, top, right, bottom), outline=colour, width=wide)
            across, down = font.getbbox(name)[2:]
            draw.rectangle((left, top, left + across + 4 * wide, top + down + 2 * wide), fill="#000000")
            draw.text((left + 2 * wide, top), name, fill=colour, font=font)
    return picture
