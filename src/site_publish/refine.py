"""One page until it's done: fresh reviewers name its faults, the art director answers every one, and they look again.

What "done" means stands in open_points(), and nothing else decides it: not the money, not the hour and not the director. A reviewer remembers nothing and is told
nothing about who made the page. One that gives no answer has not looked, which is never the same as having found nothing.

The strongest version wins, not the last one. A change can take a fault away and pay for it with what held the page together. So every new version is held against
the best one so far, by what fresh eyes wrote about each of them alone (Refining._stronger). Nobody sees two versions and nobody votes.

This module asks no model and builds no page. It gets a function for each, so that it can be tried with invented ones.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Callable, Generic, Iterable, Mapping, Sequence, TypeVar

ROUNDS = 3
NEAR = 0.5      # two faults whose boxes share this much of the smaller one are at the same place
PROOF = "proof"  # who has found what a page doesn't show although it has to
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
    there is something to mend anyway. later: it is a fault and no mere remark, but it was first seen when somebody looked again; it is no reason to begin again
    and counts only when two versions are held against each other."""

    principle: str
    says: str
    stops: bool = False
    box: Box | None = None
    heavy: bool = False
    remark: bool = False
    picture: str = ""
    eye: str = ""
    later: bool = False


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
        """Whether it is small: a page may go up with it. One that would weigh double is small when a second fresh eye didn't see it."""
        return not self.finding.stops and (not self.finding.heavy or self.seen_twice is False)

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


@dataclass(frozen=True)
class Lost:
    """What a new version doesn't have any more of what held the old one together. idea: what somebody had seen who wasn't told anything. own: what only the
    director had said of its page; that weighs less."""

    idea: tuple[str, ...] = ()
    own: tuple[str, ...] = ()


Weight = tuple[int, int, int, int]


@dataclass
class Look(Generic[Page]):
    """One version and all that was said of it, as it stood then. missing gave no answer, and put_off wait until nothing stops the page. waiting holds what each
    eye looks for on it: None at a first look. proved: it was asked what it has to show. sound: it could go up as it is. looked: everybody who was due was asked
    about this very version."""

    page: Page
    entries: list[Entry] = field(default_factory=list)
    waiting: Mapping[str, list[Finding] | None] = field(default_factory=dict)
    missing: list[str] = field(default_factory=list)
    put_off: list[str] = field(default_factory=list)
    proved: bool = False
    sound: bool = False
    looked: bool = False

    @property
    def there(self) -> list[Entry]:
        """The faults that can be seen on it. What was kept with a reason or left to the makers is still there, on the next version too."""
        return [one for one in self.entries if one.answer != CHANGED and (one.finding.later or not one.finding.remark)]

    @property
    def unasked(self) -> set[str]:
        """Who has never said anything about it."""
        return {*self.put_off, *([] if self.proved else [PROOF])}

    def weight(self, beside: "Look[Page] | None" = None) -> Weight:
        """How many faults stop it, how many weigh double, how many small ones two eyes have named and how many one has. What only those could find who were never
        asked about the version beside it says nothing about which of the two is stronger."""
        there = [one for one in self.there if not beside or not set(one.by) <= beside.unasked]
        small = [one for one in there if one.may_be_left]
        stops = sum(one.finding.stops for one in there)
        return stops, len(there) - len(small) - stops, sum(len(one.by) > 1 for one in small), sum(len(one.by) == 1 for one in small)


@dataclass(frozen=True)
class Compared(Generic[Page]):
    """A new version beside the best one before it: whether it was the stronger one, and what decided."""

    page: Page
    stronger: bool
    why: str


@dataclass
class Refined(Generic[Page]):
    """page may go up when it is done, and why names each point that is still open. versions are all that there were, and went_back says that page isn't the last
    of them. idea_lost is a version that could go up but lost what held the page together, where no version could that has it."""

    page: Page
    why: list[str]
    entries: list[Entry]
    rounds: int
    versions: list[Page] = field(default_factory=list)
    compared: list[Compared[Page]] = field(default_factory=list)
    idea_lost: Look[Page] | None = None

    @property
    def went_back(self) -> bool:
        return bool(self.versions) and self.page is not self.versions[-1]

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
        if found.later and entry.answer == CHANGED:   # whoever had named it may be content, and somebody else sees something there: that stands by itself
            continue
        if same_fault(entry.finding, found):
            if by not in entry.by:
                entry.by.append(by)
            if found.later and entry.finding.remark:
                entry.finding = found
                if entry.seen_twice is False:   # that was said of an earlier version, and so was what the others had seen there
                    entry.seen_twice, entry.by = None, [by]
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
    confirm   a second fresh eye on a finding that stops the page or weighs double, or that the director wants to keep. When it sees nothing there, it is a fault like any other.
    proofs    what a page has to show once nothing stops it, by principle: None, or in a sentence what is missing.
    lost      what the second page doesn't have any more of what held the first one together, or None when nobody could say.

    now is the version that is worked on and best the strongest so far. When a new one isn't stronger, the work goes on from the best, with the faults that stood
    there, and taken_back tells the director what the change had cost. At the end the best goes up when it can: refining may not cost a page.
    """

    def __init__(self, page: Page, reviewers: Sequence[Reviewer], look: Callable[[Reviewer, Page], Sequence[Finding] | None], confirm: Callable[[Finding, Page], bool],
                 proofs: Mapping[str, Callable[[Page], str | None]] | None = None, lost: Callable[[Page, Page], Lost | None] = lambda old, new: Lost(), rounds: int = ROUNDS) -> None:
        self.reviewers, self.rounds = reviewers, rounds
        self._look, self._confirm, self._proofs, self._lost = look, confirm, proofs or {}, lost
        self.now: Look[Page] = Look(page)
        self.best: Look[Page] | None = None
        self._idea_lost: Look[Page] | None = None
        self.versions, self.compared, self.taken_back = [page], [], ""
        self.turn, self.todo, self.end = 0, {}, None
        self._due = list(reviewers)      # who looks in this round

    @property
    def page(self) -> Page:
        return self.now.page

    @property
    def last(self) -> bool:
        """No round is left, so nothing can be changed any more."""
        return self.turn == self.rounds

    @property
    def remarks(self) -> list[Finding]:
        return [entry.finding for entry in self.now.entries if entry.finding.remark]

    @property
    def sound(self) -> bool:
        """Whether some version of it could go up now."""
        return self.end.done if self.end else self.best is not None and self.best.sound

    @property
    def stopped(self) -> bool:
        return any(entry.open and entry.finding.stops for entry in self.now.entries)

    def may_keep(self, number: int) -> bool:
        """Whether the director may keep this fault with a reason: never one that stops the page, and any other only when a second fresh eye, who isn't told,
        doesn't see it. What a stranger noticed isn't taken back by a reason alone. That eye is asked once."""
        entry = self.todo[number]
        if not entry.finding.stops and entry.seen_twice is None:
            entry.seen_twice = self._confirm(entry.finding, self.page)
        return not entry.finding.stops and not entry.seen_twice

    def look(self) -> None:
        now = self.now
        self.turn, now.missing, now.put_off, now.looked, self.taken_back = self.turn + 1, [], [], False, ""
        for reviewer in sorted(self._due, key=lambda one: one.late):
            if reviewer.late and not self.last and (now.missing or self.stopped):
                now.put_off.append(reviewer.name)   # the page will change, so its look would be wasted
                continue
            said = self._look(reviewer, now.page)
            if said is None and (said := self._look(reviewer, now.page)) is None:
                now.missing.append(reviewer.name)
                continue
            asked = now.waiting.get(reviewer.name)
            for found in said:
                if asked is not None and not found.stops and not any(same_fault(found, old) for old in asked):
                    found = replace(found, remark=True, later=not found.remark)   # small new faults are no reason to begin again: whoever looks finds some every time. They stand in the record, and two who see the same make it a fault
                unseen = found.stops and not self._confirm(found, now.page)
                if unseen:
                    found = replace(found, stops=False)
                _file(now.entries, found, reviewer.name, self.turn)
                for entry in now.entries:   # that second eye has said that it isn't there: it needn't be asked again
                    if unseen and entry.finding == found and entry.seen_twice is None:
                        entry.seen_twice = False
        if not now.missing and not now.put_off and not self.stopped:
            for principle, proof in self._proofs.items():
                if says := proof(now.page):
                    _file(now.entries, Finding(principle, says, stops=True), PROOF, self.turn)
            now.proved = True
            now.sound = not any(entry.bars for entry in now.entries)
        now.looked = True
        self._hold_against_the_best()
        self.todo = {number: entry for number, entry in enumerate(self.now.entries) if entry.open}
        if not self.todo and not self.now.missing or self.now is not now and self.last and (self.now.sound or self.stopped):   # taken back when it is too late to mend
            self.stop()

    def _hold_against_the_best(self) -> None:
        """Whether this version is the best so far, once everybody has looked who was due. One that isn't is taken back."""
        new, old = self.now, self.best
        if new.missing or new is old:
            return
        if old is None:
            self.best = new
            return
        stronger, why = self._stronger(new, old)
        self.compared.append(Compared(new.page, stronger, why))
        if stronger:
            self.best = new
            return
        for before, after in zip(old.entries, new.entries):   # the new one began with these: what came back there is still there
            before.again = max(before.again, after.again)
        self.now, self.taken_back = old, why

    def _stronger(self, new: Look[Page], old: Look[Page]) -> tuple[bool, str]:
        """Whether the new version is the stronger one, and what decides it: first what a stranger had seen and is lost, then whether it can go up and what stops it
        or weighs double, then what only the director had said, then the small faults. When all is the same the earlier one stays, because the change wasn't
        needed. What was lost is asked only when the new one would win without it."""
        mine, its = new.weight(old), old.weight()
        if new.sound and old.sound and mine[:2] > its[:2]:
            # A heavy fault that only one eye saw is shown to a second one before it keeps the new page back. When none is left there that does, those of the old
            # page are shown too, or a fault that both have would weigh double on one of them alone.
            for one in (new, old):
                for entry in one.there:
                    if not entry.may_be_left and entry.seen_twice is None:
                        entry.seen_twice = self._confirm(entry.finding, one.page)
                mine, its = new.weight(), old.weight()   # everybody was asked about a page that can go up
                if mine[:2] > its[:2]:
                    break
        lighter = new.sound and not old.sound or mine[:2] < its[:2]
        if not lighter and (mine[:2] > its[:2] or mine[2:] >= its[2:]):
            came = "; ".join(one.finding.says for one in new.there if not any(one.finding == other.finding for other in old.there))
            return False, ("it took no fault away" if mine == its else "its faults weigh more than those before it") + (f", and it brought this: {came}" if came else "")
        lost = self._lost(old.page, new.page)
        if lost is None:
            return not old.sound, "nobody could say whether it still has what held the page together"
        if lost.idea:
            if new.sound and (self._idea_lost is None or new.weight() < self._idea_lost.weight()):
                self._idea_lost = new
            return False, f"it lost what held the page together: {'; '.join(lost.idea)}"
        if not lighter and lost.own:
            return False, f"what you had said of the page isn't so any more: {'; '.join(lost.own)}"
        return True, "less stands against it" if lighter else "it has fewer small faults"

    def take(self, given: Answer[Page] | None) -> None:
        """The director's answer to todo, or None when there is none."""
        now, new = self.now, given.page if given and not self.last else None
        said = {number: one for number, one in (given.said if given else {}).items() if number in self.todo and (one[0] in (KEPT, MAKERS) and one[1].strip() or one[0] == CHANGED and new is not None)}
        said = {number: one for number, one in said.items() if one[0] != KEPT or self.may_keep(number)}   # asked before anything is written down: the money may end here
        for number, (what, why) in said.items():
            self.todo[number].answer, self.todo[number].why = what, why.strip()
        if not now.missing and not now.put_off and not any(entry.finding.stops or not entry.may_be_left and (entry.open or entry.answer == CHANGED) for entry in self.todo.values()):
            now.sound = True   # it could go up as it is: what is left on it is small, or was kept with a reason
        if self.last or new is None and not now.missing:   # without a new page another look would say the same, unless somebody hasn't looked yet
            return self.stop()
        then = [replace(entry, by=list(entry.by)) for entry in now.entries] if new is not None else now.entries
        for number in self.todo if new is not None else ():
            if then[number].answer == MAKERS and then[number].open:   # it may have gone with what was changed: whoever saw it looks again, as after any change
                then[number].answer = CHANGED
            if now.entries[number].answer == CHANGED:   # on this version it is still there
                now.entries[number].answer, now.entries[number].why = None, ""
        out = (*now.missing, *now.put_off)
        waiting = {one.name: ((now.waiting.get(one.name) or []) if one.name in out else []) + [then[number].finding for number in self.todo if one.name in then[number].by and then[number].answer == CHANGED] for one in self.reviewers}
        parts = given.parts if new is not None else frozenset()
        self._due = [one for one in self.reviewers if one.name in out or waiting[one.name] or one.again_after & parts] or list(self.reviewers)
        waiting |= {name: None for name in out if now.waiting.get(name) is None}   # they never had their first look
        if new is None:
            now.waiting = waiting
        else:
            self.now = Look(new, then, waiting)
            self.versions.append(new)

    def stop(self) -> None:
        """Ends it with what is there: the best version when it can go up, and else the last one, which nobody may have held against it any more. Small faults that
        are still open are left, and the record says so."""
        up = self.best if self.best and self.best.sound else None
        it = up or self.now
        for entry in it.entries:
            if entry.open and not entry.bars:
                entry.answer = LEFT
        why = [] if up else [*open_points(it.entries, [*it.missing, *it.put_off]), *([] if it.looked else ["this version has not been looked at"])]
        self.end = Refined(it.page, why, it.entries, self.turn, self.versions, self.compared, self._idea_lost if why else None)


def refine(refining: Refining[Page], answer: Callable[[Refining[Page]], Answer[Page] | None]) -> Refined[Page]:
    """Refines one page by itself."""
    while refining.end is None:
        refining.look()
        if refining.end is None:
            refining.take(answer(refining) if refining.todo else None)
    return refining.end
