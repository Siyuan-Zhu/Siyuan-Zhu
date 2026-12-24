"""One page until it's done, with invented reviewers and an invented director. A page is a set of the faults that are on it."""
from dataclasses import replace
import unittest

from src.site_publish.refine import CHANGED, KEPT, LEFT, MAKERS, Answer, Entry, Finding, Look, Lost, Refining, Reviewer, _file, refine

PLACE, OTHER = (0.1, 0.1, 0.3, 0.2), (0.6, 0.6, 0.9, 0.9)
GAP = Finding("craft", "the gap under the word is wider than the others", box=PLACE)
PALE = Finding("flexibility", "the credits can hardly be read", stops=True, box=OTHER)
EMPTY = Finding("purpose", "the lower half is empty", box=OTHER, heavy=True)
SPACE, TYPE = Reviewer("space", frozenset({"frame"})), Reviewer("type", frozenset({"colours"}))
SEES = {"space": {GAP, EMPTY}, "type": {PALE}}


class Night:
    """What everybody was asked, and a director that mends what it is told to mend."""

    def __init__(self, page, keeps=(), breaks=None, mends=True, silent=(), slips=()):
        self.page, self.keeps, self.breaks, self.mends, self.silent, self.slips = frozenset(page), keeps, dict(breaks or {}), mends, list(silent), slips
        self.looks, self.confirmed, self.answers = [], [], []

    def look(self, reviewer, page):
        self.looks.append((reviewer.name, page))
        if reviewer.name in self.silent:
            self.silent.remove(reviewer.name)
            return None
        return sorted(page & SEES[reviewer.name] | {slip for slip in self.slips if reviewer.name == "type"}, key=str)

    def confirm(self, found, page):
        self.confirmed.append(found)
        return found in page

    def answer(self, page, todo, last):
        self.answers.append((dict(todo), last))
        kept = {number for number, entry in todo.items() if last or entry.finding in self.keeps}
        new = page - {entry.finding for number, entry in todo.items() if number not in kept} if self.mends else page
        broken = self.breaks.pop(len(self.answers), frozenset())
        new |= broken
        said = {number: (KEPT, "the empty half is the snow") if number in kept else (CHANGED, "mended") for number in todo}
        return Answer(new if new != page or not self.mends else None, frozenset({"word", "colours"} if broken else {"word"}), said)

    def run(self, **more):
        return refine(Refining(self.page, [SPACE, TYPE], self.look, self.confirm, **more), lambda on: self.answer(on.page, on.todo, on.last))


class ItIsDone(unittest.TestCase):
    def test_when_nobody_finds_anything(self):
        night = Night([])
        done = night.run()
        self.assertTrue(done.done)
        self.assertEqual((done.rounds, len(night.looks), night.answers), (1, 2, []))

    def test_when_every_fault_is_mended_and_was_looked_at_again(self):
        night = Night([GAP, PALE])
        done = night.run()
        self.assertTrue(done.done)
        self.assertEqual((done.page, done.rounds), (frozenset(), 2))
        self.assertEqual(night.looks[-1][1], done.page)          # the last version is the one that was looked at
        self.assertEqual([entry.answer for entry in done.entries], [CHANGED, CHANGED])

    def test_when_a_small_fault_is_kept_with_a_reason(self):
        night = Night([GAP], keeps=[GAP])
        night.confirm = lambda *_: False
        done = night.run()
        self.assertTrue(done.done)
        self.assertEqual((done.rounds, done.entries[0].answer, done.entries[0].why), (1, KEPT, "the empty half is the snow"))

    def test_a_reason_alone_takes_back_nothing_that_a_second_eye_sees_too(self):
        night = Night([GAP], keeps=[GAP])
        done = night.run()
        self.assertEqual((night.confirmed, done.entries[0].answer), ([GAP], LEFT))   # small, so the page may go up, and the record says that it's there

    def test_only_those_look_again_whose_fault_was_answered_or_whose_part_is_new(self):
        night = Night([GAP])
        night.run()
        self.assertEqual([name for name, _ in night.looks], ["space", "type", "space"])


class ItIsNot(unittest.TestCase):
    def test_a_fault_that_stops_is_not_talked_away(self):
        done = Night([PALE], keeps=[PALE]).run()
        self.assertFalse(done.done)
        self.assertEqual(done.why, ["flexibility: the credits can hardly be read"])

    def test_who_did_not_answer_did_not_look(self):
        done = Night([], silent=["type"] * 9).run()
        self.assertEqual((done.done, done.why), (False, ["type did not look"]))
        night = Night([], silent=["type"])
        self.assertTrue(night.run().done)
        self.assertEqual([name for name, *_ in night.looks], ["space", "type", "type"])

    def test_who_missed_the_first_look_gets_a_whole_one(self):
        faint = replace(PALE, stops=False)   # small, so it would not count in a second look
        night = Night([GAP], silent=["type", "type"], breaks={1: {faint}})
        SEES["type"] |= {faint}
        self.addCleanup(SEES["type"].discard, faint)
        done = night.run()
        self.assertTrue(done.done)
        self.assertEqual([entry.finding for entry in done.entries], [GAP, faint])

    def test_a_director_that_says_changed_and_changed_nothing(self):
        done = Night([PALE], mends=False).run()
        self.assertFalse(done.done)
        self.assertEqual((done.rounds, done.entries[0].again), (3, 2))

    def test_one_that_stops_waits_for_the_makers_of_the_parts(self):
        class Makers(Night):
            def answer(self, page, todo, last):
                given = super().answer(page, todo, last)
                return replace(given, said={number: (MAKERS, "the credits need more room") if entry.finding == PALE else given.said[number] for number, entry in todo.items()})
        done = Makers([PALE, GAP], keeps=[PALE]).run()
        self.assertEqual((done.done, done.why, done.entries[1].answer), (False, ["flexibility: the credits can hardly be read"], MAKERS))
        gone = Makers([PALE, GAP]).run()   # it went with something else that was changed, and whoever had seen it was asked again
        self.assertTrue(gone.done)
        self.assertEqual({entry.answer for entry in gone.entries}, {CHANGED})

    def makers(self, page, **more):
        """A director that leaves PALE to the makers and changes everything else."""
        class Makers(Night):
            def answer(self, page, todo, last):
                given = super().answer(page, todo, last)
                return replace(given, said={number: (MAKERS, "the credits need more room") if entry.finding.principle == PALE.principle else given.said[number] for number, entry in todo.items()})
        return Makers(page, **more)

    def test_two_have_seen_it_and_one_of_them_does_not_see_it_any_more(self):
        SEES["space"] |= {PALE}
        self.addCleanup(SEES["space"].discard, PALE)
        for blind in ("space", "type"):
            night = self.makers([PALE, GAP], keeps=[PALE])
            looks = night.look
            night.look = lambda who, page: [one for one in looks(who, page) if not (one == PALE and who.name == blind and len(night.looks) > 2)]
            self.assertFalse(night.run().done, blind)

    def test_nothing_was_changed_so_nothing_is_mended(self):
        night = self.makers([PALE], silent=["space", "space"], keeps=[PALE])
        looks = night.look
        night.look = lambda who, page: [] if who.name == "type" and len(night.looks) > 3 else looks(who, page)
        self.assertFalse(night.run().done)

    def test_what_the_second_eye_denied_drops_no_page(self):
        night = self.makers([PALE], keeps=[PALE])
        night.confirm = lambda *_: False
        self.assertTrue(night.run().done)

    def test_a_small_fault_that_came_back_every_time_is_left_and_written_down(self):
        done = Night([GAP], mends=False).run()
        self.assertTrue(done.done)
        self.assertEqual((done.rounds, done.entries[0].answer, done.entries[0].again), (3, LEFT, 2))

    def test_a_change_that_breaks_something_is_found(self):
        night = Night([GAP], breaks={1: {replace(PALE, box=PLACE)}})
        sees = SEES["space"]
        SEES["space"] = sees | {replace(PALE, box=PLACE)}
        self.addCleanup(SEES.update, space=sees)
        done = night.run()
        self.assertTrue(done.done)
        self.assertEqual(done.rounds, 3)

    def test_no_answer_of_the_director_is_none(self):
        """No answer at all, a change without a new page, and a reason that says nothing. A small fault is left and written down; what weighs more is not."""
        for said in (None, Answer(None, frozenset(), {0: (CHANGED, "mended")}), Answer(None, frozenset(), {0: (KEPT, " ")})):
            for fault, done in ((GAP, True), (EMPTY, False), (PALE, False)):
                end = refine(Refining(frozenset([fault]), [SPACE, TYPE], Night([fault]).look, lambda *_: True), lambda _: said)
                self.assertEqual((end.done, end.entries[0].answer), (done, LEFT if done else None), (said, fault))

    def test_when_it_is_stopped_only_a_version_that_everybody_has_seen_counts(self):
        night = Night([GAP])
        on = Refining(night.page, [SPACE, TYPE], night.look, night.confirm)
        on.stop()
        self.assertEqual(on.end.why, ["this version has not been looked at"])
        for page, done, back in (([GAP], True, True), ([PALE], False, False)):   # stopped after the change and before anybody looked again
            night = Night(page)
            on = Refining(night.page, [SPACE, TYPE], night.look, night.confirm)
            on.look()
            on.take(night.answer(on.page, on.todo, on.last))
            on.stop()
            self.assertEqual((on.end.done, on.end.went_back), (done, back))

    def test_a_change_that_makes_it_worse_costs_no_page(self):
        night = Night([GAP], breaks={1: {PALE}, 2: {PALE}, 3: {PALE}})
        done = night.run()
        self.assertTrue(done.done and done.went_back)
        self.assertEqual(done.page, frozenset([GAP]))


def at(number, **more):
    """A small fault with a place of its own."""
    return Finding("craft", f"fault {number}", box=(number / 10, 0, number / 10 + .05, .1), **more)


class TheStrongestWins(unittest.TestCase):
    """Versions by name, each with what one eye finds on it, and a director that hands in the next name whatever it is told."""

    def run_through(self, faults, lost=None, eyes=(SPACE,), confirm=lambda *_: True, end=None):
        names, self.told = list(faults), []
        lost = lost or {}

        def gone(old, new):
            self.told.append((old, new))
            if end == new:
                raise InterruptedError
            return lost.get(new, Lost())
        on = Refining(names[0], eyes, lambda eye, page: faults[page] if type(faults[page]) is list else faults[page][eye.name], confirm, lost=gone)
        self.answers = []
        try:
            while on.end is None:
                on.look()
                if on.end is None:
                    self.answers.append((on.page, [entry.finding.says for entry in on.todo.values()], on.taken_back))
                    new = names[len(on.versions)] if len(on.versions) < len(names) else None
                    on.take(Answer(new, frozenset({"word"}), {number: (CHANGED, "mended") for number in on.todo}))
        except InterruptedError:
            on.stop()
        return on.end

    def test_one_that_lost_what_a_stranger_had_seen_never_wins(self):
        done = self.run_through({"old": [GAP], "new": []}, {"new": Lost(idea=("the word ends at the door",))})
        self.assertEqual((done.page, done.done, done.went_back, done.idea_lost), ("old", True, True, None))
        self.assertEqual(self.answers[1], ("old", [GAP.says], "it lost what held the page together: the word ends at the door"))
        self.assertEqual([(one.page, one.stronger, one.why) for one in done.compared], [("new", False, "it lost what held the page together: the word ends at the door")])

    def test_one_that_stops_weighs_more_than_all_others_and_a_heavy_one_more_than_two_small(self):
        self.assertEqual(self.run_through({"old": [PALE], "new": [EMPTY, at(3), at(4)]}).versions, ["old", "new"])
        self.assertEqual(self.run_through({"old": [EMPTY], "new": [at(3), at(4)]}).page, "new")
        self.assertEqual(self.run_through({"old": [at(3), at(4)], "new": [EMPTY]}).page, "old")

    def test_a_heavy_fault_that_one_eye_saw_takes_no_page_back_until_a_second_one_sees_it(self):
        asked = []
        for seen, page in ((False, "new"), (True, "old")):
            done = self.run_through({"old": [at(3), at(4)], "new": [EMPTY]}, confirm=lambda found, page: asked.append((found.principle, page)) or seen)
            self.assertEqual(done.page, page)
        self.assertEqual(asked, [(EMPTY.principle, "new")] * 2)
        for versions in ({"old": [EMPTY, PALE], "new": [EMPTY]}, {"old": [at(3)], "new": [PALE, EMPTY]}):   # where it doesn't decide, nobody is asked
            asked.clear()
            self.run_through(versions, confirm=lambda found, page: asked.append((found.principle, page)) or True)
            self.assertNotIn((EMPTY.principle, "new"), asked)

    def test_a_heavy_fault_that_both_pages_have_weighs_the_same_on_both(self):
        """Nobody but the first eye sees either of the heavy ones, so the third page is the second one with a small fault more."""
        asked, other = [], replace(EMPTY, box=PLACE, says="the line is lost")
        versions = {"first": [PALE, at(1)], "second": [EMPTY, at(1)], "third": [other, at(1), at(3)]}
        done = self.run_through(versions, confirm=lambda found, page: asked.append((found.says, page)) or found.stops)
        self.assertEqual((done.page, [one.stronger for one in done.compared]), ("second", [True, False]))
        self.assertEqual(asked.count((EMPTY.says, "second")), 1)
        asked.clear()   # when the new one still weighs more, the old one needs no second eye
        self.run_through(versions, confirm=lambda found, page: asked.append((found.says, page)) or True)
        self.assertNotIn((EMPTY.says, "second"), asked)

    def test_a_second_eye_that_has_answered_isn_t_asked_again(self):
        asked = []
        on = Refining("old", [SPACE], lambda *_: [], lambda found, page: asked.append(page) or False)
        two = [Entry(replace(EMPTY, principle=name), ["space"], 1) for name in ("sound", "purpose")]
        self.assertTrue(on._stronger(Look("new", two, sound=True), Look("old", [Entry(EMPTY, ["space"], 1, seen_twice=True)], sound=True))[0])
        self.assertEqual(asked, ["new", "new"])

    def test_a_second_eye_speaks_of_the_page_that_it_was_shown(self):
        """It denied the fault on the second page. On the third one somebody names it again, and there it is so."""
        asked = []
        done = self.run_through({"first": [at(1), at(2), at(3)], "second": [EMPTY, at(1)], "third": [EMPTY]}, confirm=lambda found, page: asked.append(page) or page == "third")
        self.assertEqual((done.page, asked), ("second", ["second", "third"]))

    def test_an_eye_that_was_denied_on_an_earlier_page_doesn_t_count_on_this_one(self):
        asked, eyes = [], (SPACE, Reviewer("type", frozenset({"word"})))
        done = self.run_through({"first": {"space": [at(1), at(2), at(3)], "type": []}, "second": {"space": [EMPTY, at(1)], "type": []}, "third": {"space": [], "type": [EMPTY]}}, eyes=eyes, confirm=lambda found, page: asked.append(page) or False)
        self.assertEqual((done.page, asked), ("third", ["second", "third"]))

    def test_what_only_the_director_said_is_worth_less_than_a_heavy_fault_and_more_than_a_small_one(self):
        own = {"new": Lost(own=("on a phone: it ends at the door",))}
        self.assertEqual(self.run_through({"old": [EMPTY], "new": []}, own).page, "new")
        done = self.run_through({"old": [GAP], "new": []}, own)
        self.assertEqual((done.page, done.compared[0].why), ("old", "what you had said of the page isn't so any more: on a phone: it ends at the door"))

    def test_of_the_small_ones_what_two_eyes_named_comes_first(self):
        both, one = {"space": [at(1)], "type": [at(1)]}, {"space": [at(3), at(4)], "type": []}
        self.assertEqual(self.run_through({"old": both, "new": one}, eyes=(SPACE, TYPE)).page, "new")
        self.assertEqual(self.run_through({"old": {"space": [at(1), at(2)], "type": []}, "new": {"space": [at(3)], "type": []}}, eyes=(SPACE, TYPE)).page, "new")

    def test_when_all_is_the_same_the_earlier_one_stays(self):
        done = self.run_through({"old": [GAP], "new": [at(5)]})
        self.assertEqual((done.page, done.compared[0].why), ("old", "it took no fault away, and it brought this: fault 5"))

    def test_a_small_fault_of_the_new_version_counts_although_it_asks_for_no_answer(self):
        """Whoever looks again finds some every time, so it begins nothing anew. But a page with three new ones isn't the better one."""
        done = self.run_through({"old": [GAP], "new": [at(3), at(4), at(5)]})
        self.assertEqual((done.page, done.compared[0].why), ("old", "its faults weigh more than those before it, and it brought this: fault 3; fault 4; fault 5"))

    def test_a_mere_remark_doesn_t_count(self):
        self.assertEqual(self.run_through({"old": [GAP], "new": [at(3, remark=True), at(4, remark=True)]}).page, "new")

    def test_what_was_kept_is_on_both(self):
        """A reason doesn't take a fault away, so the next version may not look better for it."""
        on = Refining("old", [SPACE], lambda eye, page: [GAP, at(5)], lambda *_: False)
        on.look()
        on.take(Answer("new", frozenset({"word"}), {0: (KEPT, "the empty half is the snow"), 1: (CHANGED, "mended")}))
        on.look()
        self.assertEqual((on.page, on.taken_back), ("old", "it took no fault away"))
        self.assertEqual([entry.answer for entry in on.now.entries], [KEPT, None])   # and it stays settled there

    def test_a_fault_left_to_the_makers_that_went_with_a_change_speaks_for_it(self):
        other = replace(PALE, box=PLACE)
        faults = {"old": [PALE, other], "new": [other]}
        on = Refining("old", [SPACE], lambda eye, page: faults[page], lambda *_: True)
        on.look()
        on.take(Answer("new", frozenset({"word"}), {0: (MAKERS, "the credits need more room"), 1: (CHANGED, "mended")}))
        on.look()
        self.assertEqual((on.page, on.compared[0].stronger), ("new", True))

    def test_two_changes_that_each_lose_something_both_begin_at_the_first_version(self):
        lost = {name: Lost(idea=("the word ends at the door",)) for name in ("second", "third")}
        done = self.run_through({"first": [GAP], "second": [], "third": []}, lost)
        self.assertEqual((done.page, done.rounds, self.told), ("first", 3, [("first", "second"), ("first", "third")]))

    def test_after_going_back_the_old_faults_are_open_again_and_the_new_ones_are_not(self):
        self.run_through({"old": [GAP, at(5)], "new": [PALE]})
        self.assertEqual(self.answers[1][:2], ("old", [GAP.says, "fault 5"]))

    def test_after_going_back_the_eyes_look_for_what_stood_on_the_older_version(self):
        asked, faults = [], {"old": {"space": [GAP], "type": []}, "new": {"space": [PALE], "type": [PALE]}, "newest": {"space": [], "type": []}}
        on = Refining("old", [SPACE, TYPE], lambda eye, page: asked.append((page, eye.name)) or faults[page][eye.name], lambda *_: True)
        for new in ("new", "newest"):
            on.look()
            on.take(Answer(new, frozenset({"colours"} if new == "new" else {"word"}), {number: (CHANGED, "mended") for number in on.todo}))
        on.look()
        self.assertEqual(asked[2:], [("new", "space"), ("new", "type"), ("newest", "space")])   # who found nothing on the old one and whose part is the same needn't look
        self.assertEqual((on.end.page, on.end.done), ("newest", True))

    def test_one_that_could_go_up_but_lost_its_idea_is_kept_in_reserve(self):
        lost = {name: Lost(idea=("the word ends at the door",)) for name in ("second", "third")}
        done = self.run_through({"first": [PALE], "second": [GAP], "third": []}, lost)
        self.assertEqual((done.done, done.page, done.why, done.idea_lost.page), (False, "first", [f"{PALE.principle}: {PALE.says}"], "third"))
        self.assertEqual(self.run_through({"first": [PALE], "second": [], "third": [GAP]}, lost).idea_lost.page, "second")
        self.assertIsNone(self.run_through({"first": [PALE, replace(PALE, box=PLACE)], "second": [PALE]}, lost).idea_lost)   # that one can't go up either

    def test_in_reserve_a_heavy_fault_weighs_more_than_a_small_one(self):
        lost = {name: Lost(idea=("the word ends at the door",)) for name in ("second", "third")}
        done = self.run_through({"first": [PALE], "second": [at(3), at(4)], "third": [EMPTY]}, lost)
        self.assertEqual((done.idea_lost.page, len(done.idea_lost.there)), ("second", 2))

    def test_a_fault_that_only_the_newer_version_was_asked_for_is_mended_and_not_taken_back(self):
        """While something stops a page nobody asks what it has to show, and some eyes wait. What they find later was there all along."""
        late = Reviewer("whole", frozenset({"word"}), late=True)
        for proofs, eyes in (({"meaning": lambda page: "nobody sees what happens" if page == "second" else None}, (SPACE,)), (None, (SPACE, late))):
            hidden = replace(PALE, principle="together")
            faults = {"first": {"space": [PALE], "whole": [hidden]}, "second": {"space": [], "whole": [hidden]}, "third": {"space": [], "whole": []}}
            names, on = iter(("second", "third")), Refining("first", eyes, lambda eye, page: faults[page][eye.name], lambda *_: True, proofs)
            done = refine(on, lambda on: Answer(next(names), frozenset({"word"}), {number: (CHANGED, "mended") for number in on.todo}))
            self.assertEqual((done.page, done.done, [one.stronger for one in done.compared]), ("third", True, [True, True]))

    def test_one_that_can_go_up_wins_over_one_that_can_t(self):
        """The heavy fault is new, so it asks for no answer, and by the numbers the two are the same."""
        new = replace(EMPTY, box=PLACE)
        self.assertEqual(self.run_through({"old": [EMPTY], "new": [new]}).page, "new")
        self.assertEqual(self.run_through({"old": [EMPTY], "new": [new]}, {"new": Lost(own=("it ends at the door",))}).page, "new")
        self.assertEqual(self.run_through({"old": [EMPTY], "new": [new]}, {"new": Lost(idea=("it ends at the door",))}).idea_lost.page, "new")

    def test_a_heavy_fault_that_a_second_eye_doesn_t_see_is_a_small_one(self):
        slip = replace(PALE, heavy=True, box=PLACE)
        done = self.run_through({"old": [EMPTY], "new": [slip]}, confirm=lambda found, page: found != slip)
        self.assertTrue(done.compared[0].stronger)

    def test_one_that_can_go_up_is_never_given_away_for_one_that_can_t(self):
        """The new version has fewer small faults, and one eye names a heavy one there. The money ends before the director can answer it."""
        for denied, page in ((True, "new"), (False, "old")):   # what a second eye denies is small, and small faults are left
            faults = {"old": {"space": [at(1), at(2)], "type": []}, "new": {"space": [], "type": [replace(EMPTY, stops=denied)]}}
            on = Refining("old", [SPACE, Reviewer("type", frozenset({"word"}), late=False)], lambda eye, page: faults[page][eye.name], lambda *_: not denied)
            on.look()
            on.take(Answer("new", frozenset({"word"}), {number: (CHANGED, "mended") for number in on.todo}))
            on.look()
            if on.end is None:
                on.stop()
            self.assertEqual((on.end.page, on.end.done), (page, True))

    def test_the_money_ends_while_a_second_eye_is_asked_and_nothing_is_half_written(self):
        def ends(*_):
            raise InterruptedError
        on = Refining("old", [SPACE], lambda eye, page: [PALE, GAP], lambda found, page: found == PALE or ends())
        on.look()
        with self.assertRaises(InterruptedError):
            on.take(Answer("new", frozenset({"word"}), {0: (CHANGED, "mended"), 1: (KEPT, "the empty half is the snow")}))
        on.stop()
        self.assertFalse(on.end.done)

    def test_a_fault_where_there_was_a_mere_remark_counts(self):
        done = self.run_through({"old": [GAP, replace(EMPTY, remark=True)], "new": [EMPTY]})
        self.assertEqual((done.page, done.compared[0].stronger), ("old", False))

    def test_a_version_that_no_longer_shows_what_it_has_to_is_taken_back(self):
        proofs = {"meaning": lambda page: "nobody sees what happens" if page == "new" else None}
        on = Refining("old", [SPACE], lambda eye, page: [GAP] if page == "old" else [], lambda *_: True, proofs)
        on.look()
        on.take(Answer("new", frozenset({"word"}), {0: (CHANGED, "mended")}))
        on.look()
        self.assertEqual((on.page, on.taken_back), ("old", "its faults weigh more than those before it, and it brought this: nobody sees what happens"))

    def test_an_eye_that_answers_a_round_later_still_decides(self):
        """Until then the new version is neither the best nor taken back."""
        looks = iter([[], None, None, []])
        on = Refining("old", [SPACE, Reviewer("type", frozenset({"word"}))], lambda eye, page: next(looks) if eye is not SPACE else [GAP] if page == "old" else [], lambda *_: True)
        on.look()
        on.take(Answer("new", frozenset({"word"}), {0: (CHANGED, "mended")}))
        on.look()
        self.assertEqual((on.page, on.compared, on.end), ("new", [], None))
        on.take(None)
        on.look()
        self.assertEqual((on.end.page, on.end.done), ("new", True))

    def test_what_another_eye_sees_at_the_place_that_was_mended_counts(self):
        faults = {"old": {"space": [EMPTY], "type": [at(1)]}, "new": {"space": [], "type": [EMPTY]}}
        done = self.run_through(faults, eyes=(SPACE, TYPE))
        self.assertEqual([(entry.by, entry.answer, entry.finding.later) for entry in done.entries], [(["space"], CHANGED, False), (["type"], CHANGED, False), (["type"], None, True)])

    def test_what_was_lost_is_asked_only_when_the_change_would_win_without_it(self):
        self.run_through({"old": [GAP], "new": [at(5)]})
        self.assertEqual(self.told, [])
        self.run_through({"old": [GAP], "new": [EMPTY]})
        self.assertEqual(self.told, [])
        self.run_through({"old": [GAP], "new": []})
        self.assertEqual(self.told, [("old", "new")])

    def test_taken_back_in_the_last_round_to_one_that_can_t_go_up_nothing_is_asked_any_more(self):
        self.run_through({"first": [PALE], "second": [PALE], "third": [PALE]})
        self.assertEqual(len(self.answers), 2)

    def test_who_names_a_fault_on_the_newer_version_hasn_t_named_it_on_the_older_one(self):
        on = Refining("old", [SPACE, TYPE], lambda eye, page: [GAP] if eye is SPACE or page == "new" else [], lambda *_: True)
        on.look()
        on.take(Answer("new", frozenset({"colours"}), {0: (CHANGED, "mended")}))
        on.look()
        self.assertEqual((on.page, on.now.entries[0].by, len(on.now.entries)), ("old", ["space"], 1))

    def test_nobody_could_say_what_was_lost(self):
        self.assertEqual(self.run_through({"old": [GAP], "new": []}, {"new": None}).page, "old")
        self.assertEqual(self.run_through({"old": [PALE], "new": []}, {"new": None}).page, "new")

    def test_the_money_ends_between_the_change_and_the_question(self):
        self.assertEqual((self.run_through({"old": [GAP], "new": []}, end="new").page), "old")
        done = self.run_through({"old": [PALE], "new": []}, end="new")
        self.assertEqual((done.page, done.done), ("new", True))

    def test_a_version_that_somebody_has_not_seen_is_held_against_nothing(self):
        silent = {"space": [], "type": None}
        done = self.run_through({"old": {"space": [GAP], "type": []}, "new": silent}, eyes=(SPACE, Reviewer("type", frozenset({"word"}))))
        self.assertEqual((self.told, done.page, done.done), ([], "old", True))


class Fairness(unittest.TestCase):
    def test_a_slip_of_one_eye_does_not_stop_a_clean_page(self):
        slip = Finding("responsibility", "a face was painted in", stops=True, box=PLACE)
        night = Night([], slips=[slip], keeps=[replace(slip, stops=False)])
        done = night.run()
        self.assertTrue(done.done)
        self.assertEqual((night.confirmed, done.entries[0].finding.stops), ([slip], False))

    def test_what_weighs_double_is_kept_only_when_a_second_eye_does_not_see_it(self):
        self.assertFalse(Night([EMPTY], keeps=[EMPTY]).run().done)
        night = Night([EMPTY], keeps=[EMPTY])
        night.confirm = lambda *_: False
        self.assertTrue(night.run().done)

    def test_who_gave_no_answer_still_looks_for_the_old_fault(self):
        night = Night([EMPTY], mends=False)
        look, times = night.look, iter(range(99))
        night.look = lambda reviewer, page: look(reviewer, page) if reviewer is TYPE or next(times) not in (1, 2) else None
        self.assertFalse(night.run().done)

    def test_a_fault_that_stopped_the_page_and_is_small_now_may_stay(self):
        night = Night([PALE], mends=False)
        night.look = lambda reviewer, page: [replace(PALE, stops=not night.answers)] if reviewer is TYPE else []
        done = night.run()
        self.assertTrue(done.done)
        self.assertFalse(done.entries[0].finding.stops)

    def test_a_version_that_its_answers_make_sound_is_remembered(self):
        night = Night([GAP, EMPTY], keeps=[EMPTY], breaks={1: {PALE}, 2: {PALE}})
        night.confirm = lambda found, page: found.stops
        done = night.run()
        self.assertEqual((done.done, done.went_back, done.page), (True, True, {GAP, EMPTY}))

    def test_a_second_eye_is_asked_once(self):
        night = Night([EMPTY], keeps=[EMPTY])
        way = Refining(night.page, [SPACE, TYPE], night.look, night.confirm)
        way.look()
        self.assertEqual([way.may_keep(0), way.may_keep(0), len(night.confirmed)], [False, False, 1])

    def test_two_who_say_the_same_make_one_finding(self):
        night = Night([GAP], keeps=[GAP])
        near = replace(GAP, says="too much air", box=(0.12, 0.1, 0.32, 0.2))
        night.look = lambda reviewer, page: [GAP if reviewer is SPACE else near]
        self.assertEqual([entry.by for entry in night.run().entries], [["space", "type"]])

    def test_new_small_faults_do_not_begin_it_again(self):
        fresh = iter(range(99))
        night = Night([GAP])
        night.look = lambda reviewer, page: [GAP] if GAP in page else [replace(GAP, box=(0.5, next(fresh) / 100, 0.51, 1))] if reviewer is SPACE else []
        done = night.run()
        self.assertTrue(done.done)
        self.assertEqual((done.rounds, [entry.finding.remark for entry in done.entries]), (2, [False, True]))   # the record has it

    def test_a_remark_asks_for_nothing(self):
        night = Night([])
        night.look = lambda reviewer, page: [replace(EMPTY, remark=True)] if reviewer is SPACE else []
        done = night.run()
        self.assertEqual((done.done, done.rounds, night.answers, [entry.finding.remark for entry in done.entries]), (True, 1, [], [True]))

    def test_a_remark_that_two_make_is_a_fault(self):
        night = Night([EMPTY])
        night.look = lambda reviewer, page: [replace(EMPTY, remark=True)] if EMPTY in page else []
        done = night.run()
        self.assertEqual((done.done, len(night.answers), done.entries[0].by, done.entries[0].answer), (True, 1, ["space", "type"], CHANGED))

    def test_a_fault_where_somebody_made_a_remark_counts(self):
        night = Night([PALE], mends=False)
        night.look = lambda reviewer, page: [PALE if reviewer is TYPE else replace(PALE, stops=False, remark=True)]
        self.assertFalse(night.run().done)

    def test_a_fault_that_comes_back_as_a_remark_is_mended(self):
        night = Night([EMPTY], mends=False)
        night.look = lambda reviewer, page: [replace(EMPTY, remark=bool(night.answers))] if reviewer is SPACE else []
        done = night.run()
        self.assertEqual((done.done, done.entries[0].answer), (True, CHANGED))

    def test_what_was_settled_stays_settled(self):
        night = Night([GAP, PALE], keeps=[GAP])
        night.confirm = lambda found, page: found == PALE
        done = night.run()
        self.assertTrue(done.done)
        self.assertEqual({entry.finding: entry.answer for entry in done.entries}, {GAP: KEPT, PALE: CHANGED})


class WhatAPageHasToShow(unittest.TestCase):
    def test_a_fault_that_an_eye_names_in_the_place_of_a_proof_is_that_eyes(self):
        """Otherwise nobody knows whom to ask when the director wants to keep it."""
        small = Finding("meaning", "the event is hard to make out", box=PLACE, eye="type", picture="loud")
        entries = [Entry(Finding("meaning", "nobody sees what happens", stops=True), ["proof"], 1, answer=CHANGED)]
        _file(entries, small, "type", 2)
        self.assertEqual([(entry.finding, entry.answer) for entry in entries], [(small, None)])

    def test_a_proof_that_fails_is_answered_like_a_fault_that_stops(self):
        night = Night([])
        proof = lambda page: None if "act" in page else "nobody sees what happens"
        done = night.run(proofs={"meaning": proof})
        self.assertEqual((done.done, done.why), (False, ["meaning: nobody sees what happens"]))
        night.breaks = {1: {"act"}}
        night.answers.clear()
        self.assertTrue(night.run(proofs={"meaning": proof}).done)

    def test_it_is_not_asked_while_something_stops_the_page(self):
        asked = []
        Night([PALE], keeps=[PALE]).run(proofs={"meaning": lambda page: asked.append(page)})
        self.assertEqual(asked, [])

    def test_a_small_fault_that_is_kept_does_not_spare_a_page_the_proof(self):
        self.assertFalse(Night([GAP], keeps=[GAP]).run(proofs={"meaning": lambda page: "nobody sees what happens"}).done)


if __name__ == "__main__":
    unittest.main()
