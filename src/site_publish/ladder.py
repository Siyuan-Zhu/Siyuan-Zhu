"""What goes up when the finished page fails its last check, at an hour when nobody is there.

The page that was chosen is built and walked. When it fails, the night's other finished pages come next: fresh eyes have judged them too. Only then the chosen
page in its simplest form, whose parts are the ones with the least to go wrong. That form no eye has seen, so its walk decides alone. When nothing passes, the
last page stays up. This module builds nothing; it gets a function for each step.
"""
from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Generic, TypeVar

Page = TypeVar("Page")
Built = TypeVar("Built")


@dataclass
class Landed(Generic[Built]):
    """built is None when nothing passed. rung: chosen, finished, simple or last page stays. failed: each try before it, with its reason."""

    built: Built | None
    rung: str
    failed: list[str] = field(default_factory=list)


def simplest(file: Mapping[str, Any]) -> dict[str, Any] | None:
    """The night's file (composition.py) with nothing that follows the piece, the plain bar, the picture there first, and the press on the word. None when it is like that already.
    The press shows the picture alone, so the visitor does what the light, the color or the count did."""
    drawn = file["picture"]["kind"] == "drawing"
    simple = {**file, "act": {**file["act"], "by": "visitor"}, "picture": {**file["picture"], "starts": None}, "moves": {"kind": "nothing", "light": None},
              "bar": "line", "arrival": "lines" if drawn else "photograph", "touch": {"kind": "press", "on": None, "at": None, "says": None}}
    return None if all(simple[part] == file[part] for part in ("moves", "bar", "arrival")) and file.get("touch", simple["touch"]) == simple["touch"] else simple


def land(finished: Sequence[Page], attempt: Callable[[Page], Built], simpler: Callable[[Page], Page | None]) -> Landed[Built]:
    """finished: the night's finished pages, the chosen one first. attempt builds and walks one, and raises when it fails."""
    failed: list[str] = []
    if finished:
        simple = simpler(finished[0])
        rungs = [("chosen", finished[0]), *(("finished", page) for page in finished[1:]), *([("simple", simple)] if simple not in (None, finished[0]) else [])]
        for rung, page in rungs:
            try:
                return Landed(attempt(page), rung, failed)
            except Exception as fault:
                failed.append(f"{rung}: {fault}")
    return Landed(None, "last page stays", failed)
