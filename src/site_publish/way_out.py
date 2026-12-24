"""A way out of a refusal, for whoever composed the page. Only one that code has tried is told: advice that fails in turn costs a question and helps nobody.

One part is changed at a time: the phone's first, because that is where most pages fail, the computer's when all that is wrong was found in wide windows, and the sentence when nothing else is wrong. The page keeps its picture, what moves, its light and its act.
"""
from __future__ import annotations

import copy
from typing import Any, Callable, Iterator, Sequence

from src.site_publish.composition import BESIDE_IT, FADED, Box, Impossible, Reason
from src.site_publish.legible import WINDOWS
from src.site_publish.quiet import LETTERS

TRIED = 5   # so many changes are tried at most. Never fewer for lack of time: a night that is begun again has to ask the same questions


def _in_wide_windows(reasons: Sequence[Reason]) -> bool:
    """Whether every reason names a window, and each of them one that is wider than high."""
    return bool(reasons) and all(one.window in WINDOWS and WINDOWS[one.window][0] > WINDOWS[one.window][1] for one in reasons)


def _changes(page: dict[str, Any], keep: Sequence[Box], wide: int, phone: int, at_a_computer: bool) -> Iterator[tuple[str, tuple[str, ...], Any]]:
    word, frame = page["word"], page["frame"]
    elsewhere = [("word.wide", ("word", "wide"), letter) for letter in LETTERS[:wide] if letter != word["wide"]] if word["place"] != "page" else []
    sentence = "sentence", ("sentence",), "word" if page["sentence"] == "bar" else "bar"
    if at_a_computer:
        yield from (*elsewhere, sentence)
        return
    if word["place"] != "page" and frame["kind"] not in FADED:
        if keep:   # what must be seen in the middle, and the word where it is
            yield "frame.phone", ("frame", "phone"), [500, round(500 * (min(part[0] for part in keep) + max(part[2] for part in keep)))]
        yield from (("word.phone", ("word", "phone"), stands) for stands in BESIDE_IT if stands != word["phone"])
    yield sentence
    if word["place"] != "page" and frame["kind"] not in FADED:
        yield from (("word.phone", ("word", "phone"), letter) for letter in LETTERS[:phone] if letter != word["phone"])


def way_out(page: Any, keep: Sequence[Box], wide: int, phone: int, holds: Callable[[dict[str, Any]], Any], reasons: Sequence[Reason] = ()) -> str:
    """The first change with which the page holds, in words, or "" when none does. wide and phone are how many quiet places there are for each, holds raises
    Impossible, and reasons are what stands against the page as it is."""
    try:
        changes = [*_changes(page, keep, wide, phone, _in_wide_windows(reasons))]
        if reasons and all("sentence" in one.part for one in reasons):   # then it is the sentence that goes elsewhere
            changes.sort(key=lambda one: one[0] != "sentence")
        for count, (name, way, value) in enumerate(changes):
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
