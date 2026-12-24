"""Whether the photograph on a finished page is the photograph as it was taken.

A page may cut it, scale it and let its edge fade into the page's ground. Nothing else: no other colours, no shade over a part of it, nothing moved, added or
taken away. altered() looks at the page at rest, without its letters. While the piece plays a light that is lit in the photograph may grow, brighter and warmer.

A photograph hides much of what is laid over it. So the same page is also built once with a plain sheet in the place of the photograph: whatever is seen on
the sheet is ours. veiled() looks at what lies there at rest, a fade and nothing else, and glows() at what the piece adds, one light and nothing else.
"""
from __future__ import annotations

from typing import Sequence

import numpy as np
from PIL import Image

from src.site_publish.lit import spots

PATCH = 8        # pixels: a browser scales a little differently than we do, and over a square that evens out
OFF = 5.0        # how far, of 255, a square may lie from the mix of photograph and ground
FAINT = 0.93     # a square that shows less of the photograph than this belongs to a fade
ROOM = 24.0      # photograph and ground have to lie this far apart, of 255, before a share between them can be told
WHOLE = 0.25     # so much of what is seen has to be the photograph itself, or the fade is a veil
SPOT = 2         # squares that hang together and are off: a single one may be the rim of a letter that wasn't masked, two are a change
TINT = 1.0       # how far, of 255, the mean of a colour may lie from the photograph's where no fade is
FRONT = 3         # squares: so far before a fade the first ones of it stand by themselves, because each shows it a little earlier or later
SPECKS = 0.002   # so much of the photograph may look shaded away from its edge: dust in the scaling

SHEET = (64, 64, 64)     # the plain sheet: dark enough for a light to show, light enough for a shade
FINE = 4                 # pixels: on a plain sheet a small square shows an edge, and no grain is in the way
LEVELS = (0.25, 0.5, 0.75)
CLEAR = 0.96             # at least so much of the photograph shows where it shows most
CLIFF = 0.45             # a fade that changes by more than this share from one square to the next is an edge
COLD, DOWN = 1.0, 2.0    # how much more blue than red a light may gain in the mean, and how far any square may go down, of 255
JUMP = 0.3               # so much of the light's own strength from one square to the next, and it has an edge
SHADOW, MILKY = (18, 60), 15.0   # of 255: between these the photograph has its shadows, below them it's as black as a ground; and how much the middle one may brighten
FAR, REACH, FAINTER = 0.15, 0.25, 1 / 3   # farther from its place than this share of the sheet's longer side, and than this share of its own, a light has at most a third of its strength: it runs out over half its size

Box = tuple[float, float, float, float]


def sheet(ground: Sequence[float]) -> tuple[int, int, int]:
    """The plain sheet for a page with this ground. On a ground as gray as the sheet no fade could be seen, so there it is lighter. measure.mjs lays the same one."""
    return (128, 128, 128) if all(abs(value - of) < 40 for value, of in zip(ground, SHEET)) else SHEET


def _squares(pixels: np.ndarray, side: int = PATCH) -> np.ndarray:
    high, wide = (length // side for length in pixels.shape[:2])
    return pixels[:high * side, :wide * side].reshape(high, side, wide, side, -1).mean(axis=(1, 3))


def _from_the_edge(faint: np.ndarray, open_: np.ndarray) -> np.ndarray:
    """The faint squares that hang together with a side of the picture. Squares under letters (not open_) are passed through."""
    way, reached = faint | ~open_, np.zeros_like(faint)
    for side in (np.s_[0], np.s_[-1], np.s_[:, 0], np.s_[:, -1]):
        reached[side] = way[side]
    while True:
        grown = reached.copy()
        grown[1:] |= reached[:-1]
        grown[:-1] |= reached[1:]
        grown[:, 1:] |= reached[:, :-1]
        grown[:, :-1] |= reached[:, 1:]
        grown &= way
        if (grown == reached).all():
            return grown
        reached = grown


def _near(where: np.ndarray, far: int) -> np.ndarray:
    """These squares and every one that lies no further than so many from one of them."""
    wide = np.pad(where, far)
    return np.any([wide[down:down + where.shape[0], across:across + where.shape[1]] for down in range(2 * far + 1) for across in range(2 * far + 1)], axis=0)


def altered(page: Image.Image, photograph: Image.Image, placed: Box, ground: Sequence[float], plain: Image.Image, letters: Sequence[Box] = ()) -> list[str]:
    """What was done to the photograph beyond cutting, scaling and a fade at its edge; nothing when it is as it was taken. page is a picture of the page at rest,
    placed is where the whole photograph stands in it, in pixels, ground is the page's colour, plain is the same page with the plain sheet, and letters are
    boxes that aren't looked at."""
    left, top, right, bottom = placed
    seen, ground = (max(0, round(left)), max(0, round(top)), min(page.width, round(right)), min(page.height, round(bottom))), np.asarray(ground, float)
    if seen[2] - seen[0] < 4 * PATCH or seen[3] - seen[1] < 4 * PATCH:
        return ["the photograph is not on the page"]
    scale = photograph.width / (right - left), photograph.height / (bottom - top)
    part = [min(max(0.0, (side - start) * by), whole) for side, start, by, whole in zip(seen, (left, top) * 2, scale * 2, photograph.size * 2)]   # its edge may lie between two pixels
    taken = photograph.convert("RGB").resize((seen[2] - seen[0], seen[3] - seen[1]), Image.LANCZOS, box=part)
    there, was = (_squares(np.asarray(one, float)) for one in (page.convert("RGB").crop(seen), taken))
    wider = np.pad(np.asarray(taken, float), ((1, 1), (1, 1), (0, 0)), "edge")     # the browser scales in its own way, and thin bars before a bright sky show it: a square may be what it is one pixel further
    near = np.stack([_squares(wider[down:down + taken.height, across:across + taken.width]) for down in range(3) for across in range(3)])
    least, most = near.min(axis=0), near.max(axis=0)
    covered = np.zeros((seen[3] - seen[1], seen[2] - seen[0], 1))
    for box in letters:
        covered[max(0, int(box[1]) - seen[1] - 2):max(0, int(box[3]) - seen[1] + 3), max(0, int(box[0]) - seen[0] - 2):max(0, int(box[2]) - seen[0] + 3)] = 1
    open_ = _squares(covered)[..., 0] == 0
    if not open_.any():
        return ["letters cover the whole photograph"]
    to_ground = was - ground
    apart = (to_ground ** 2).sum(axis=2)
    share = np.clip(((there - ground) * to_ground).sum(axis=2) / np.maximum(apart, 1), 0, 1)
    tell = apart > ROOM ** 2     # where photograph and ground are alike, a fade can't be told from the photograph
    beyond = lambda part: np.maximum(ground + (least - ground) * part - there, there - ground - (most - ground) * part).max(axis=2)   # how far a square lies outside of that
    off = beyond(share[..., None])
    faults = []
    if (spot := max(map(len, spots((off > OFF) & open_)), default=0)) >= SPOT:
        faults.append(f"a part of the photograph is not as it was taken: {spot * PATCH * PATCH} pixels that hang together")
    clear = open_ & tell & (share >= FAINT)
    blank = _squares(np.asarray(plain.convert("RGB").crop(seen), float))
    whole = np.abs(blank - sheet(ground)).max(axis=2) < 1
    clear = clear & whole if (clear & whole).any() else clear   # what a fade takes from its first squares is no colour of its own: only squares count in which the plain sheet is whole
    shift = (there - was)[clear]
    chance = 2 * shift.std(axis=0) / max(1, len(shift)) ** 0.5 if clear.any() else 0   # a few bright squares in the dark lie off by the scaling alone
    if clear.any() and (tint := float((np.abs(shift.mean(axis=0)) - chance).max())) > TINT:
        faults.append(f"the photograph's colours lie {tint:.1f} of 255 off on the whole")
    faint = (share < FAINT) & ((1 - share) * np.sqrt(apart) > OFF) & (beyond(1) > 0) & open_ & tell   # in a dark that is nearly the ground's own, the scaling alone moves the share
    if (whole := float((~faint)[open_ & tell].mean()) if (open_ & tell).any() else 1) < WHOLE:
        faults.append(f"only {whole:.0%} of the photograph is seen without a veil")
    # Where the fade lies is read off the sheet. In the photograph it comes in pieces: a lamp shows it at once, the dark beside it only further down.
    fade = _shown(blank, ground) < CLEAR
    alone = faint & ~_near(fade & _from_the_edge(fade, open_), FRONT)
    if (much := float(alone[open_].mean())) > SPECKS:
        faults.append(f"a shade lies over {much:.1%} of the photograph, away from its edge")
    return faults


def _shown(blank: np.ndarray, ground: Sequence[float]) -> np.ndarray:
    """How much of the plain sheet is seen in each square, as a share."""
    to_ground = np.asarray(sheet(ground), float) - np.asarray(ground, float)
    return np.clip((blank - ground) @ to_ground / max(float(to_ground @ to_ground), 1), 0, 1)


def _sheet(page: Image.Image, placed: Box, letters: Sequence[Box]) -> tuple[np.ndarray, np.ndarray]:
    """The sheet's squares, and which of them no letter touches."""
    left, top, right, bottom = max(0, round(placed[0])), max(0, round(placed[1])), min(page.width, round(placed[2])), min(page.height, round(placed[3]))
    if right - left < 4 * FINE or bottom - top < 4 * FINE:
        return np.zeros((1, 1, 3)), np.zeros((1, 1), bool)
    pixels, covered = np.asarray(page.convert("RGB"), float)[top:bottom, left:right], np.zeros((bottom - top, right - left, 1))
    for box in letters:
        covered[max(0, int(box[1]) - top - 2):max(0, int(box[3]) - top + 3), max(0, int(box[0]) - left - 2):max(0, int(box[2]) - left + 3)] = 1
    return _squares(pixels, FINE), _squares(covered, FINE)[..., 0] == 0


def _steps(values: np.ndarray, open_: np.ndarray) -> float:
    """The largest step between two squares side by side."""
    return max((float(np.abs(np.diff(values, axis=axis))[np.logical_and(*pair)].max(initial=0))
                for axis, pair in ((0, (open_[1:], open_[:-1])), (1, (open_[:, 1:], open_[:, :-1])))), default=0.0)


def _apart(where: np.ndarray, open_: np.ndarray) -> int:
    """How many places these are. Squares under letters join what they touch and are no place of their own."""
    return sum(1 for spot in spots(where | ~open_) if where[spot[:, 0], spot[:, 1]].sum() >= SPOT)


def veiled(rest: Image.Image, placed: Box, ground: Sequence[float], letters: Sequence[Box] = ()) -> list[str]:
    """What lies over the photograph at rest and is no fade at its edge. rest is the page with the plain sheet, placed is the part of the sheet that the page shows."""
    there, open_ = _sheet(rest, placed, letters)
    if not open_.any():
        return ["the photograph is not on the page"]
    to_ground = np.asarray(sheet(ground), float) - np.asarray(ground, float)
    share = _shown(there, ground)
    faults = []
    if (whole := float(np.percentile(share[open_], 95))) < CLEAR:
        faults.append(f"a veil lies over the whole photograph: at most {whole:.0%} of it is seen")
    if (np.abs(there - (ground + share[..., None] * to_ground)).max(axis=2) > OFF)[open_].sum() >= SPOT:
        faults.append("something that isn't the page's ground lies over the photograph")
    if (step := _steps(share, open_)) > CLIFF:
        faults.append(f"the fade has an edge: {step:.0%} from one place to the next")
    for level in LEVELS:
        hidden = (share < level) & open_
        if _apart(~hidden & open_, open_) > 1 or _apart(hidden & ~_from_the_edge(hidden, open_), open_):
            faults.append("the fade isn't one: a part of the photograph is hidden, or seen, by itself")
            break
    return faults


def glows(rest: Image.Image, loud: Image.Image, placed: Box, light: Box, letters: Sequence[Box] = ()) -> list[str]:
    """What the piece adds to the photograph beyond one light that grows where it is lit. Both are pages with the plain sheet, at rest and at the loudest place;
    light is its place in shares of the sheet that the page shows."""
    (dark, open_), (bright, _) = _sheet(rest, placed, letters), _sheet(loud, placed, letters)
    gain = bright - dark
    more = gain @ (0.2126, 0.7152, 0.0722)
    high, wide = more.shape
    y, x = np.mgrid[:high, :wide]
    across, down = np.maximum(np.maximum(light[0] * wide - x - 1, x - light[2] * wide), 0), np.maximum(np.maximum(light[1] * high - y - 1, y - light[3] * high), 0)
    away = np.hypot(across, down)
    reach = max(FAR * max(high, wide), REACH * max((light[2] - light[0]) * wide, (light[3] - light[1]) * high))
    inside, far = (away == 0) & open_, (away > reach) & open_
    if not inside.any():
        return ["the light is not on the page"]
    faults, strength = [], max(float(np.percentile(more[inside], 95)), 1)
    red, _, blue = gain[inside].mean(axis=0)
    if blue - red > COLD:
        faults.append(f"the light turns cold: it gains {blue - red:.0f} more blue than red")
    if (least := float(more[open_].min())) < -DOWN:
        faults.append(f"a part goes down by {-least:.0f} of 255 while the piece is loud")
    if far.any() and (much := float(np.percentile(more[far], 95))) > max(DOWN, strength * FAINTER):
        faults.append(f"more than its light brightens: far from it {much:.0f} of 255, in it {strength:.0f}")
    if (step := _steps(more, open_)) > strength * JUMP + DOWN:
        faults.append("the light has an edge, as a painted thing has")
    if any(_apart((more > strength * level + DOWN) & open_, open_) > 1 for level in LEVELS):
        faults.append("it grows in more than one place")
    return faults


def washed(rest: Image.Image, loud: Image.Image, placed: Box, light: Box, letters: Sequence[Box] = ()) -> list[str]:
    """Whether the light takes the photograph's shadows away beside its own place. Both are the page itself, with its photograph: on the plain sheet a shadow can't be told from the rest."""
    (dark, open_), (bright, _) = _sheet(rest, placed, letters), _sheet(loud, placed, letters)
    high, wide = open_.shape
    y, x = np.mgrid[:high, :wide]
    lit = (x >= light[0] * wide) & (x < light[2] * wide) & (y >= light[1] * high) & (y < light[3] * high)
    shadow = (dark.max(axis=2) > SHADOW[0]) & (dark.max(axis=2) < SHADOW[1]) & open_ & ~lit
    if not shadow.any() or (much := float(np.median((bright - dark).mean(axis=2)[shadow]))) <= MILKY:
        return []
    return [f"the light takes the photograph's shadows away: they brighten by {much:.0f} of 255"]
