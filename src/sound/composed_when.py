"""What on a composed page comes, moves, plays and answers a hand: the words and numbers for assets/composed-when.css, composed.js, bar.js and touch.js."""
from __future__ import annotations

from typing import TYPE_CHECKING

from src.sound.composed_look import short
from src.sound.edition import Night

if TYPE_CHECKING:
    from src.site_publish.composition import Composition

SOFT = 1 / 16     # a light fades out over half its own size, and at least over this share of the photograph


def touched(page: Composition) -> str | None:
    """What a hand finds beyond the plain press."""
    return None if page.touch == "press" else page.touch


def words(night: Night, page: Composition) -> dict[str, str]:
    """data-name and value. Without a piece nothing counts, and nothing waits for a bar."""
    bar, touch = ({"bar": page.bar} if night.piece else {}), touched(page)
    return {"moves": page.moves} | bar | {"arrival": page.arrival, "state": "ready"} | ({"touch": touch} if touch else {})


def numbers(page: Composition) -> dict[str, str]:
    """The box of the light that moves, with the room in which it fades out, and its middle, in shares of the photograph."""
    if not page.light:
        return {}
    left, top, right, bottom = page.light
    wide, high = max((right - left) / 2, SOFT), max((bottom - top) / 2, SOFT)
    return {name: short(value) for name, value in (("gx", left - wide), ("gy", top - high), ("gw", right - left + 2 * wide), ("gh", bottom - top + 2 * high), ("mx", (left + right) / 2), ("my", (top + bottom) / 2))}
