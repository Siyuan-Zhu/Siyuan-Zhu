"""One page until it's done: fresh reviewers name its faults, the art director answers every one, and they look again.

What "done" means stands in open_points(), and nothing else decides it: not the money, not the hour and not the director. A reviewer remembers nothing and is told
nothing about who made the page. One that gives no answer has not looked, which is never the same as having found nothing.

This module asks no model and builds no page. It gets a function for each, so that it can be tried with invented ones.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any, Callable, Generic, Iterable, Mapping, Sequence, TypeVar

ROUNDS = 3
NEAR = 0.5      # two faults whose boxes share this much of the smaller one are at the same place
CHANGED, KEPT, MAKERS, LEFT = "changed", "kept", "for the makers of the parts", "left"

Box = tuple[float, float, float, float]
Page = TypeVar("Page")


@dataclass(frozen=True)
class Reviewer:
    """name, and again_after: the parts of the night's file whose change makes this one look again. late: it looks only at a page that nothing stops so far."""

    name: str
    again_after: frozenset[str] = frozenset()
    late: bool = False


@dataclass(frozen=True)
class Finding:
    """One fault: which principle it is about, and where it is, on which picture. eye is the reviewer who named it. stops: a page with it can't go up, whatever
    the director says. heavy: its principle weighs more than the others, so it is kept only when a second fresh eye doesn't see it. remark: nothing is wrong
    there, it could only be stronger. A remark asks for no answer and for no other round, unless a second reviewer makes the same one; the director reads it when
    there is something to mend anyway."""

    principle: str
    says: str
    stops: bool = False
    box: Box | None = None
    heavy: bool = False
    remark: bool = False
    picture: str = ""
    eye: str = ""


@dataclass
class Entry:
    """A finding and what became of it. by holds everybody who named it, answer is None while it is open."""

    finding: Finding
    by: list[str]
    round: int
    answer: str | None = None
    why: str = ""
    again: int = 0     # how often it came back after the director said that it was changed
    seen_twice: bool | None = None   # whether a second fresh eye saw a heavy one too; None while nobody was asked

    @property
    def open(self) -> bool:
        return not self.finding.remark and (self.answer is None or self.finding.stops and self.answer == KEPT or self.answer == MAKERS and (self.finding.stops or self.finding.heavy and self.seen_twice is not False))

    @property
    def may_be_left(self) -> bool:
        """Whether it is small: a page may go up with it."""
        return not self.finding.stops and not self.finding.heavy

    @property
    def bars(self) -> bool:
        """Whether the page can't go up like this. A small fault that is still open when the rounds are over is left, and the record says so."""
        return self.open and not self.may_be_left


@dataclass(frozen=True)
class Answer(Generic[Page]):
    """What the director did. page is the new one, or None when nothing was changed; parts are those of the file that are new; said gives "changed" or "kept" and
    the reason for each finding, by its number, or that no part which can be chosen has to do with it: then its reason is for the makers of the parts, and a page that can't go up with it waits for them."""

    page: Page | None
    parts: frozenset[str]
    said: Mapping[int, tuple[str, str]]


@dataclass
class Refined(Generic[Page]):
    """page may go up when it is done, and why names each point that is still open. went_back: a later version was worse, so this is the last one that was sound."""

    page: Page
    why: list[str]
    entries: list[Entry]
    rounds: int
    went_back: bool = False

    @property
    def done(self) -> bool:
        return not self.why


def same_fault(one: Finding, other: Finding) -> bool:
    """Whether two findings are about the same principle at the same place. One without a place is about the whole page."""
    return one.principle == other.principle and (one.box is None or other.box is None or one.picture == other.picture and _same_place(one.box, other.box))


def _same_place(one: Box, other: Box) -> bool:
    shared = max(0.0, min(one[2], other[2]) - max(one[0], other[0])) * max(0.0, min(one[3], other[3]) - max(one[1], other[1]))
    smaller = min((box[2] - box[0]) * (box[3] - box[1]) for box in (one, other))
    return shared >= NEAR * smaller > 0


def _file(entries: list[Entry], found: Finding, by: str, turn: int) -> None:
    """Puts a finding with the others. The same principle at the same place is the same fault: one that was kept with a reason stays settled, one that was said to
    be changed is open again."""
    for entry in entries:
        if same_fault(entry.finding, found):
            if by not in entry.by:
                entry.by.append(by)
            if found.remark:   # what was wrong there is at most weaker now
                if entry.finding.remark and len(entry.by) > 1:   # but what two see who know nothing of each other counts
                    entry.finding = replace(entry.finding, remark=False)
                return
            if entry.finding.remark:
                entry.finding, entry.round = found, turn
                return
            if entry.answer == CHANGED and entry.round < turn:   # it's as bad as it is seen now
                entry.finding = found
                entry.answer, entry.again, entry.round, entry.seen_twice = None, entry.again + 1, turn, None
            if found.stops and not entry.finding.stops:
                entry.finding, entry.answer = found, None
            return
    entries.append(Entry(found, [by], turn))


def open_points(entries: Iterable[Entry], missing: Sequence[str]) -> list[str]:
    """Everything that keeps a page from being done, each in a few words."""
    return [f"{name} did not look" for name in missing] + [f"{entry.finding.principle}: {entry.finding.says}" for entry in entries if entry.open]


class Refining(Generic[Page]):
    """One page on its way: look() lets the reviewers look, todo then holds the open faults by their number, and take() hears the director's answer to them. Several
    pages can be on their way at once, so that the director answers for all of them together. end is set when no more is to be done.

    look      one reviewer's findings, or None when there is no answer. At a reviewer's first look everything counts; later only what was said to be changed and is
              still there, and what stops the page.
    confirm   a second fresh eye on a finding that stops the page. When it sees nothing there, it is a fault like any other.
    proofs    what a page has to show once nothing stops it, by principle: None, or in a sentence what is missing.

    A version that every reviewer has seen, that nothing stops and that shows what it has to show is sound. When a change makes it worse and the rounds are over,
    or when money or time end, the last sound one is taken: refining may not cost a page.
    """

    def __init__(self, page: Page, reviewers: Sequence[Reviewer], look: Callable[[Reviewer, Page], Sequence[Finding] | None], confirm: Callable[[Finding, Page], bool],
                 proofs: Mapping[str, Callable[[Page], str | None]] | None = None, rounds: int = ROUNDS) -> None:
        self.page, self.reviewers, self.rounds = page, reviewers, rounds
        self._look, self._confirm, self._proofs = look, confirm, proofs or {}
        self.entries: list[Entry] = []
        self.turn, self.todo, self.end = 0, {}, None
        self._due, self._waiting = list(reviewers), {}      # who looks in this round, and what each of them looks for
        self._missing, self._put_off = [], []               # who gave no answer, and who waits until nothing stops the page
        self._sound: Page | None = None
        self._looked = False                                # everybody who was due has looked at this very version

    @property
    def last(self) -> bool:
        """No round is left, so nothing can be changed any more."""
        return self.turn == self.rounds

    @property
    def remarks(self) -> list[Finding]:
        return [entry.finding for entry in self.entries if entry.finding.remark]

    @property
    def sound(self) -> bool:
        """Whether some version of it could go up now."""
        return self.end.done if self.end else self._sound is not None

    @property
    def stopped(self) -> bool:
        return any(entry.open and entry.finding.stops for entry in self.entries)

    def may_keep(self, number: int) -> bool:
        """Whether the director may keep this fault with a reason: never one that stops the page, and any other only when a second fresh eye, who isn't told,
        doesn't see it. What a stranger noticed isn't taken back by a reason alone. That eye is asked once."""
        entry = self.todo[number]
        if not entry.finding.stops and entry.seen_twice is None:
            entry.seen_twice = self._confirm(entry.finding, self.page)
        return not entry.finding.stops and not entry.seen_twice

    def look(self) -> None:
        self.turn, self._missing, self._put_off, self._looked = self.turn + 1, [], [], False
        for reviewer in sorted(self._due, key=lambda one: one.late):
            if reviewer.late and not self.last and (self._missing or self.stopped):
                self._put_off.append(reviewer.name)   # the page will change, so its look would be wasted
                continue
            said = self._look(reviewer, self.page)
            if said is None and (said := self._look(reviewer, self.page)) is None:
                self._missing.append(reviewer.name)
                continue
            asked = self._waiting.get(reviewer.name)
            for found in said:
                if asked is not None and not found.stops and not any(same_fault(found, old) for old in asked):
                    found = replace(found, remark=True)   # small new faults are no reason to begin again: whoever looks finds some every time. They stand in the record, and two who see the same make it a fault
                unseen = found.stops and not self._confirm(found, self.page)
                if unseen:
                    found = replace(found, stops=False)
                _file(self.entries, found, reviewer.name, self.turn)
                for entry in self.entries:   # that second eye has said that it isn't there: it needn't be asked again
                    if unseen and entry.finding == found and entry.seen_twice is None:
                        entry.seen_twice = False
        if not self._missing and not self._put_off and not self.stopped:
            for principle, proof in self._proofs.items():
                if says := proof(self.page):
                    _file(self.entries, Finding(principle, says, stops=True), "proof", self.turn)
            if not any(entry.bars for entry in self.entries):
                self._sound = self.page
        self._looked = True
        self.todo = {number: entry for number, entry in enumerate(self.entries) if entry.open}
        if not self.todo and not self._missing:
            self.stop()

    def take(self, given: Answer[Page] | None) -> None:
        """The director's answer to todo, or None when there is none."""
        new = given.page if given and not self.last else None
        for number, (what, why) in (given.said if given else {}).items():
            if number in self.todo and (what in (KEPT, MAKERS) and why.strip() or what == CHANGED and new is not None):
                if what != KEPT or self.may_keep(number):
                    self.todo[number].answer, self.todo[number].why = what, why.strip()
        if not self._missing and not self._put_off and not any(entry.finding.stops or entry.finding.heavy and (entry.open or entry.answer == CHANGED) for entry in self.todo.values()):
            self._sound = self.page   # it could go up as it is: what is left on it is small, or was kept with a reason
        if self.last or new is None and not self._missing:   # without a new page another look would say the same, unless somebody hasn't looked yet
            return self.stop()
        for entry in self.todo.values() if new is not None else ():   # it may have gone with what was changed: whoever saw it looks again, as after any change
            if entry.answer == MAKERS and entry.open:
                entry.answer = CHANGED
        first = [name for name in (*self._missing, *self._put_off) if self._waiting.get(name) is None]   # they never had their first look
        old = {name: self._waiting[name] for name in (*self._missing, *self._put_off) if self._waiting.get(name) is not None}
        self._waiting = {one.name: old.get(one.name, []) + [entry.finding for entry in self.todo.values() if one.name in entry.by and entry.answer == CHANGED] for one in self.reviewers}
        parts = given.parts if new is not None else frozenset()
        self._due = [one for one in self.reviewers if one.name in (*self._missing, *self._put_off) or self._waiting[one.name] or one.again_after & parts] or list(self.reviewers)
        self._waiting |= {name: None for name in first}
        if new is not None:
            self.page, self._looked = new, False

    def stop(self) -> None:
        """Ends it with what is there: small faults that are still open are left, and the record says so."""
        for entry in self.entries:
            if entry.open and not entry.bars:
                entry.answer = LEFT
        why = open_points(self.entries, [*self._missing, *self._put_off]) + ([] if self._looked else ["this version has not been looked at"])
        if self._sound is self.page or not why:
            self.end = Refined(self.page, [], self.entries, self.turn)
        elif self._sound is not None:
            self.end = Refined(self._sound, [], self.entries, self.turn, went_back=True)
        else:
            self.end = Refined(self.page, why, self.entries, self.turn)


def refine(refining: Refining[Page], answer: Callable[[Refining[Page]], Answer[Page] | None]) -> Refined[Page]:
    """Refines one page by itself."""
    while refining.end is None:
        refining.look()
        if refining.end is None:
            refining.take(answer(refining) if refining.todo else None)
    return refining.end
