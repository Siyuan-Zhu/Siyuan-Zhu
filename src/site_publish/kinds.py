"""What a visitor would call a night's page, so that the same kind doesn't come twice in a row unless a page was asked for by name (runner.py chosen).

The kind is what happens on the page while the piece plays, not how the page is laid out: a drawing stays a drawing in every frame. Only a photograph in which
nothing happens is known by how it stands.
"""
from __future__ import annotations

from typing import Any

from src.sound.space import composition

DRAWING, LIGHT, STILL = "a drawing", "a photograph whose light moves", "a photograph that stays as it is"


def kind_of(choice: Any) -> str | None:
    """The kind of the page that the night's file chooses (data/page_choice/DATE.json), in words that may stand in a public log. None when it chooses none."""
    pick = _at(choice, "pick")
    if type(pick) is not str:
        return None
    if pick == "composed":
        picture, moves, frame = (_at(choice, "page", part, "kind") for part in ("picture", "moves", "frame"))
        stands = {"layout": "composed", "frame": frame if type(frame) is str else ""}
    else:
        family, _, name = pick.partition(": ")
        picture, moves = {"drawn": "drawing", "space": "photograph"}.get(family), "light" if name == "light" else _at(choice, "moves", "kind")
        stands = {"space": name}
    if picture == "drawing":
        return DRAWING
    if picture != "photograph" or not (stood := composition(stands)):
        return None
    return LIGHT if moves in ("light", "field", "shade") else f"{STILL}: {stood}"


def _at(given: Any, *keys: str) -> Any:
    for key in keys:
        given = given.get(key) if isinstance(given, dict) else None
    return given
