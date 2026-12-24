"""A way out of a refusal, for whoever composed the page. Only one that code has tried is told: advice that fails in turn costs a question and helps nobody.

One part is changed at a time, the phone's first, because that is where most pages fail. The page keeps its picture, what moves, its light and its act.
"""
from __future__ import annotations

import copy
from typing import Any, Callable, Iterator, Sequence

from src.site_publish.composition import BESIDE_IT, FADED, Box, Impossible
from src.site_publish.quiet import LETTERS

TRIED = 5   # so many changes are tried at most. Never fewer for lack of time: a night that is begun again has to ask the same questions


def _changes(page: dict[str, Any], keep: Sequence[Box], places: int) -> Iterator[tuple[str, tuple[str, str], Any]]:
    word, frame = page["word"], page["frame"]
    if word["place"] != "page" and frame["kind"] not in FADED:
        if keep:   # what must be seen in the middle, and the word where it is
            yield "frame.phone", ("frame", "phone"), [500, round(500 * (min(part[0] for part in keep) + max(part[2] for part in keep)))]
        yield from (("word.phone", ("word", "phone"), stands) for stands in BESIDE_IT if stands != word["phone"])
    yield "sentence", ("sentence",), "word" if page["sentence"] == "bar" else "bar"
    if word["place"] != "page" and frame["kind"] not in FADED:
        yield from (("word.phone", ("word", "phone"), letter) for letter in LETTERS[:places] if letter != word["phone"])


def way_out(page: Any, keep: Sequence[Box], places: int, holds: Callable[[dict[str, Any]], Any]) -> str:
    """The first change with which the page holds, in words, or "" when none does. places is how many quiet places a phone has, and holds raises Impossible."""
    try:
        for count, (name, way, value) in enumerate(_changes(page, keep, places)):
            if count == TRIED:
                break
            tried = inner = copy.deepcopy(page)
            for step in way[:-1]:
                inner = inner[step]
            inner[way[-1]] = value
            try:
                holds(tried)
            except Impossible:
                continue
            return f"{name} {value}"
    except (KeyError, TypeError, ValueError, IndexError):   # it isn't a page, and the refusal says so
        pass
    return ""
