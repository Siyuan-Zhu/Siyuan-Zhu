"""Several finished pages for one night, and the one that goes up.

Every idea is refined until it is done (refine.py) or dropped. Then the director says which of the finished ones goes up. When the money or the time ends, what is
finished by then still counts, and nothing that isn't finished ever goes up. This module asks no model: it gets a function for each step.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Generic, Mapping, Sequence, TypeVar

from src.site_publish.composer import Stop
from src.site_publish.refine import Answer, Refined, Refining

WANTED = 3      # finished pages of a night
SPARE = 2       # ideas that may take the place of dropped ones
LETTERS = "ABCDE"   # the pages of a night as the director knows them

Page = TypeVar("Page")
Settle = Callable[[Sequence[Refined[Page]]], tuple[int, str, str] | None]


@dataclass
class Choice(Generic[Page]):
    """by is "director" when it said which page and by which principle, "only" for a single page and "first" when it couldn't be asked any more: the one with the
    least that could be stronger. "plain" is said by whoever compares with the night's plain page: the chosen one was no better than that, and this one is.
    "idea lost" is a page that could go up but lost what held it together, when there is no other."""

    page: Page
    by: str
    why: str = ""
    principle: str = ""


@dataclass
class Varied(Generic[Page]):
    """choice is None when no page was finished: then the last page stays up. short: fewer were finished than wanted."""

    choice: Choice[Page] | None
    finished: list[Refined[Page]]
    dropped: list[Refined[Page]]
    why: str = ""
    fault: str = ""     # the kind of a fault of our own that ended the refining

    @property
    def short(self) -> bool:
        return len(self.finished) < WANTED


def choose(finished: Sequence[Refined[Page]], settle: Settle[Page]) -> Choice[Page]:
    """The page that goes up. All of them are sound. Which of two sound pages is better, strangers can't say reliably, so nobody votes: settle
    says which one, why, and which principle decided, or None."""
    if len(finished) > 1:
        try:
            if (said := settle(finished)) is not None:
                return Choice(finished[said[0]].page, "director", *said[1:])
        except Stop:
            pass
    return Choice(min(finished, key=lambda one: len(one.entries)).page, "first" if len(finished) > 1 else "only")


def vary(ideas: Sequence[Page], begin: Callable[[Page], Refining[Page]], answers: Callable[[Mapping[str, Refining[Page]]], Mapping[str, Answer[Page] | None]],
         another: Callable[[Sequence[Refined[Page]], Sequence[Refined[Page]]], Page | None], settle: Settle[Page]) -> Varied[Page]:
    """Refines one idea until it is finished and then the others side by side, asks for another one in the place of each that was dropped, and chooses.

    begin     an idea on its way (refine.py)
    answers   the director's answers to the open faults of all pages that have some, by their letters, in one go
    another   a new idea; it gets the dropped ones with what they failed on and the finished ones, and says None when it is too late
    """
    under_way = {letter: begin(page) for letter, page in zip(LETTERS, ideas)}
    spare, why, fault = SPARE, "", ""
    try:
        while going := {letter: page for letter, page in under_way.items() if page.end is None}:
            if not any(page.end and page.end.done for page in under_way.values()):
                going = dict([min(going.items(), key=lambda one: (-one[1].turn, one[0]))])   # one page first, so that the night has one; then the others side by side
            for page in sorted(going.values(), key=lambda page: (len(page.todo), page.turn)):   # who has least to mend first: when the money ends, more is finished
                page.look()
            open_ = {letter: page for letter, page in going.items() if page.end is None}
            given = answers({letter: page for letter, page in open_.items() if page.todo})
            for letter, page in open_.items():
                page.take(given.get(letter))
            ends = [page.end for page in under_way.values()]
            if all(ends) and spare and sum(end.done for end in ends) < WANTED:
                if (new := another([end for end in ends if not end.done], [end for end in ends if end.done])) is not None:
                    under_way[LETTERS[len(under_way)]], spare = begin(new), spare - 1
    except Exception as end:   # a stop, or a fault of our own: either way what is finished by now counts, and somebody must hear of a fault
        why, fault = (end.why, "") if isinstance(end, Stop) else ("broken", type(end).__name__)
        for page in under_way.values():
            if page.end is None:
                page.stop()
    finished, dropped = ([page.end for page in under_way.values() if page.end.done is done] for done in (True, False))
    if not finished:
        return Varied(None, finished, dropped, why or "no_idea", fault)
    return Varied(choose(finished, settle), finished, dropped, why, fault)
