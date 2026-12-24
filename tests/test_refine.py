"""One page until it's done, with invented reviewers and an invented director. A page is a set of the faults that are on it."""
from dataclasses import replace
import unittest

from src.site_publish.refine import CHANGED, KEPT, LEFT, MAKERS, Answer, Entry, Finding, Refining, Reviewer, _file, refine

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
        self.assertFalse(Night([PALE], mends=False).run().went_back)   # it was never sound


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
