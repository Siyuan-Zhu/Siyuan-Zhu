"""How much of what must be seen stands in a window: one limit for each kind of window and one way to reckon. The page is asked before it is built (foretold.outside) and when it is finished
(composed_build.kept), so the two can't say different things.

A wide window shows what must be seen. An upright one has no room for all of it, but less than a quarter of a thing is no thing any more. More than the least proves nothing: whether somebody
knows the thing again is for eyes to say. So is whether it is lost where the photograph runs out into the ground: that part counts as seen here.
"""
from __future__ import annotations

import math
from typing import Sequence

from src.site_publish.composition import Box, Composition, Reason
from src.site_publish.legible import _held, _margin
from src.sound import engrave
from src.sound.composed_where import beside_the_word, over, sheet, tall, toward
from src.sound.drawn import Layout

LEAST = {"wide": .6, "upright": .25}     # so much of a part that must be seen stands in the window


def share(part: Box, picture: Sequence[float], window: Sequence[float]) -> float:
    """How much of a part of the photograph stands inside the window."""
    left, top, right, bottom = picture
    placed = left + part[0] * (right - left), top + part[1] * (bottom - top), left + part[2] * (right - left), top + part[3] * (bottom - top)
    across, down = (max(0, min(placed[side + 2], window[side + 2]) - max(placed[side], window[side])) for side in (0, 1))
    return across * down / ((placed[2] - placed[0]) * (placed[3] - placed[1]))


def cut_away(page: Composition, picture: Sequence[float], window: Sequence[float], kind: str, name: str) -> list[Reason]:
    """What must be seen and isn't in this window, of a kind in LEAST."""
    return [Reason(f"thing {number} that must be seen", f"is only {math.floor(100 * found)}% in the window", f"{LEAST[kind]:.0%}", name) for number, part in enumerate(page.keep, 1) if (found := share(part, picture, window)) < LEAST[kind]]


def drawn(page: Composition, place: Layout, frame: Sequence[float]) -> Box:
    """Where the sheet of a drawing lies in its frame on a wide window. The photograph behind it is hidden and has no box."""
    left, top, right, bottom = frame
    x, y, scale = sheet(place, page, right - left, bottom - top)
    return left + x, top + y, left + x + engrave.W * scale, top + y + engrave.H * scale


def upright(page: Composition, across: float, down: float, shape: float, width: float, cap: float, deep: float) -> tuple[Box, Box]:
    """Where the whole photograph, or the sheet of its drawing, lies on an upright window, and the part of the window in which it is seen, as composed-where.css lays them. width and cap are the word's at size 1,
    and deep is how far its letters hang below the line."""
    stage, stands = max(down, 360), beside_the_word(page, tablet=across >= 700)
    if page.frame == "small" and not stands:
        high = stage * tall(page, "upright")
        x = (.3 if toward(page) == "left" else .7) * across - high * shape * page.focus_phone[0]
        y = stage * .37 - high * min(part[1] for part in page.keep) if over(page) else stage * .64 - high * page.wide[3]
        return (x, y, x + high * shape, y + high), (0, 0, across, stage)
    top, high = _beside(page, stands, across, stage, width, cap, deep) if stands else (0, stage - _margin(page, across, down))
    wide = max(across, high * shape)
    x, y = (across - wide) * page.focus_phone[0], top + (high - wide / shape) * page.focus_phone[1]
    return (x, y, x + wide, y + wide / shape), (0, top, across, top + high)


def _beside(page: Composition, stands: str, across: float, stage: float, width: float, cap: float, deep: float) -> tuple[float, float]:
    """Where the photograph begins that stands over a word on the ground or under it, and how high it is (composed-where.css, data-phone)."""
    say, foot, plays = _held(.057 * across, 20, 34), _held(.024 * stage, 14, 28) if page.frame == "paper" else 24, 76 if page.bar != "strokes" else 164 if across < 700 else 100
    size = min((across - 2 * _held(.032 * across, 22, 64)) / width, .24 * across, .15 * stage)
    if stands == "foot":
        return 0, .96 * min(.735 * stage, stage - foot - plays - 3.5 * say)
    head = .05 * stage + size * cap + max(.95 * say, size * deep + .25 * say) + 2.5 * say
    return head, stage - foot - plays - head
