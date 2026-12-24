"""A night's limits hold in every way it can end, and a night that is started again pays for nothing twice."""
import copy
import json
from pathlib import Path
import tempfile
import unittest

from src.site_publish.art_director import ArtDirector, night as whole_night
from src.site_publish import composition
from src.site_publish.composer import Stop, file_of
from src.site_publish.composition import Impossible, Reason
from src.site_publish.questions import LONGEST, MOST, Questions, kept_pages
from tests.test_page_art_director import PLAIN, WAIT, Model, build, near, tonight

USUAL = 32   # the ideas; six eyes on each of three pages, what happens there held against tonight, and whether its act was seen; one stop with its second eye, the answer, two eyes again and whether what held that page together is still so; which of three, and the plain page


def made_page():
    return composition.read(file_of(copy.deepcopy(WAIT), [(.24, .08, .38, .62)], tonight()))


class Killed(BaseException):
    """The machine is gone; nothing in the program hears of it."""


class Night:
    """One date with a clock, a purse and a model that counts what it is asked."""

    def __init__(self, folder: str, **ways):
        self.kept, self.ways = Path(folder) / "night.json", ways
        self.clock, self.purse, self.paid, self.waited = 0.0, ways.get("purse", 300.0), [], []
        self.each, self.director = ways.get("each", 0.0), None

    def questions(self, model, dies=0, drops=()) -> Questions:
        def ask(step, question, pictures):
            self.paid.append((step, question))
            self.purse -= 2
            self.clock += self.ways.get("takes", 10)
            if len(self.paid) in drops:
                raise ConnectionError("503")
            if len(self.paid) == dies:
                raise Killed
            return model(step, question, pictures)
        return Questions(ask, self.kept, self.ways.get("until", 1500.0), lambda *_: 3.0, lambda: self.purse, lambda: self.clock, self.waited.append, lambda: self.each * self.director.to_choose if self.director else 0.0)

    def run(self, model=None, **how):
        asks = self.questions(model or Model(wrong=near("count", "space", "distance", True)), **how)
        self.director = ArtDirector("2026-12-16", tonight(), [], kept_pages(asks.in_time(build), self.kept.parent / "pages"), asks, PLAIN)
        return whole_night(self.director)


class WhatWasKept(unittest.TestCase):
    def test_a_file_that_was_cut_off_is_read_as_empty(self):
        with tempfile.TemporaryDirectory() as folder:
            for text in ("", '{"asked": [["find", "', "[]", '{"asked": 3, "answers": {}}'):
                (kept := Path(folder) / "night.json").write_text(text)
                asks = Questions(lambda *_: "{}", kept, 1e4, lambda *_: 1, lambda: 9, lambda: 0.0)
                self.assertEqual(asks("find", "What?", []), "{}")
                self.assertEqual(len(json.loads(kept.read_text())["asked"]), 1)


class Limits(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = folder.name

    def test_a_usual_night(self):
        night = Night(self.folder)
        self.assertEqual(night.run().why, "settled")
        self.assertEqual(len(night.paid), USUAL)

    def test_a_night_that_goes_in_a_circle_ends(self):
        asks = Night(self.folder, purse=1000).questions(lambda *_: "{}")
        with self.assertRaises(Stop):
            for number in range(MOST + 1):
                asks("eye", str(number), [])
        self.assertEqual(number, MOST)

    def test_the_money(self):
        night = Night(self.folder, purse=4.5)
        self.assertEqual(night.run().why, "no_money")
        self.assertEqual(len(night.paid), 1)   # 2.5 are left, and the next may cost 3

    def test_the_choice_has_its_money_set_aside_once_there_is_something_to_choose(self):
        for purse in range(17, 110, 3):
            night = Night(tempfile.mkdtemp(dir=self.folder), purse=purse, each=3.0)
            end = night.run()
            finished = len(end.record.get("finished", []))
            self.assertEqual([[step for step, _ in night.paid].count(step) for step in ("choose settle", "choose better")], [finished > 1, finished > 0], purse)
            self.assertEqual(end.file is None, not finished)
        self.assertEqual(finished, 3)

    def test_the_time_before_a_question_and_before_a_page(self):
        night = Night(self.folder, until=LONGEST + 9)
        self.assertEqual(night.run().why, "no_time")
        self.assertEqual([step for step, _ in night.paid], ["ideas"])   # the pages of its answer aren't built any more
        late = Night(self.folder + "/", until=LONGEST - 1)
        with self.assertRaises(Stop):
            late.questions(Model()).in_time(build)(None)
        with self.assertRaises(Stop):
            late.questions(Model())("eye", "what happens?", [])
        self.assertEqual(late.paid, [])

    def test_a_moment_of_nothing_costs_one_question_and_not_the_night(self):
        for at in range(1, USUAL + 1):
            with tempfile.TemporaryDirectory() as folder:
                night = Night(folder)
                self.assertEqual(night.run(drops=(at,)).why, "settled", at)
                self.assertEqual((len(night.paid), night.waited), (USUAL + 1, [20.0]))

    def test_twice_nothing_ends_it(self):
        self.assertEqual(Night(self.folder).run(drops=(1, 2)).why, "broken")

    def test_killed_at_any_question_and_started_again(self):
        whole = Night(self.folder).run()
        for at in range(1, USUAL + 1):
            with tempfile.TemporaryDirectory() as folder:
                night = Night(folder)
                with self.assertRaises(Killed):
                    night.run(dies=at)
                end = night.run()
                self.assertEqual((end.file, end.record), (whole.file, whole.record))
                self.assertEqual(len(night.paid), USUAL + 1)   # the lost one twice, and no other

    def test_started_again_when_the_time_is_nearly_over(self):
        whole = Night(self.folder).run()
        night = Night(self.folder + "/again")
        night.kept.parent.mkdir()
        with self.assertRaises(Killed):
            night.run(dies=USUAL)
        night.ways["until"] = night.clock + LONGEST + 1   # time for the one question that was lost, and for no page
        self.assertEqual(night.run().file, whole.file)

    def test_a_page_that_was_cut_off_is_built_again(self):
        made, folder = [], Path(self.folder) / "pages"
        page = made_page()
        make = kept_pages(lambda one: made.append(one) or build(one), folder)
        first = make(page)
        self.assertEqual((make(page), len(made)), (first, 1))
        next(folder.glob("*/files.txt")).unlink()
        self.assertEqual((make(page), len(made)), (first, 2))

    def test_a_page_that_was_refused_is_refused_again_with_the_same_words_and_picture(self):
        """The browser draws it a little differently each time, and the next question holds its picture: a new one would be paid for again."""
        made, folder = [], Path(self.folder) / "pages"

        def refuse(one):
            made.append(one)
            raise Impossible(Reason("the word", "is cut", "all of it", "a phone"), "no", pictures=[b"picture %d" % len(made)])
        told = []
        for _ in range(2):
            with self.assertRaises(Impossible) as caught:
                kept_pages(refuse, folder)(made_page())
            told.append((str(caught.exception), caught.exception.reasons, caught.exception.pictures))
        self.assertEqual((told[0], len(made)), (told[1], 1))
        self.assertEqual(told[0][2], (b"picture 1",))
        next(folder.glob("*/refused.json")).unlink()   # the machine was gone before it was written
        self.assertEqual(kept_pages(build, folder)(made_page()), kept_pages(refuse, folder)(made_page()))

    def test_another_picture_is_another_question(self):
        night = Night(self.folder)
        asks = night.questions(lambda *_: "x")
        for picture in (b"a", b"a", b"b"):
            asks("eye", "what happens?", [(picture, "image/jpeg")])
        self.assertEqual(len(night.paid), 2)


if __name__ == "__main__":
    unittest.main()
