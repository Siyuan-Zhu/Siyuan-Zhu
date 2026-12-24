"""Three finished pages and one that goes up, with invented pages: a page is a letter, and a better one stands earlier in the alphabet."""
import unittest

from src.site_publish.composer import Stop
from src.site_publish.refine import Refined
from src.site_publish.variations import choose, vary


def best(finished):
    """The director who takes the earliest letter."""
    pages = [one.page for one in finished]
    return pages.index(min(pages)), "it is clearer", "act"


def never(*_):
    raise AssertionError("nobody has to settle this")


def done(page, open_=0):
    return Refined(page, [] if page.islower() else ["craft: a gap"], ["a remark"] * open_, 1)


class Choose(unittest.TestCase):
    def test_the_director_says_which_one_and_by_which_principle(self):
        choice = choose([done(page) for page in "cab"], best)
        self.assertEqual((choice.page, choice.by, choice.why, choice.principle), ("a", "director", "it is clearer", "act"))

    def test_a_single_page_needs_no_choice(self):
        choice = choose([done("a")], never)
        self.assertEqual((choice.page, choice.by), ("a", "only"))

    def test_without_an_answer_it_is_the_one_with_the_least_to_make_stronger(self):
        def ends(_):
            raise Stop("no_money")
        for settle in (ends, lambda _: None):
            choice = choose([done("a", 2), done("b", 1), done("c", 2)], settle)
            self.assertEqual((choice.page, choice.by, choice.principle), ("b", "first", ""))


class Way:
    """A page under way: a small letter is finished after its first look, a capital one never, and "m" only after an answer."""

    def __init__(self, page, looked=lambda page: None):
        self.page, self.turn, self.todo, self.end, self.looked = page, 0, {}, None, looked

    def look(self):
        self.turn += 1
        self.looked(self.page)
        if self.page == "m" and self.turn == 1:
            self.todo = {0: "a gap"}
        else:
            self.end = done(self.page)

    def take(self, answer):
        assert answer == "mended"

    def stop(self):
        self.end = Refined(self.page, ["this version has not been looked at"], [], self.turn)


class Vary(unittest.TestCase):
    def night(self, ideas, spare="", looked=lambda page: None, settle=best):
        spare, self.asked = iter(spare), []
        answers = lambda pages: self.asked.append(sorted(pages)) or {letter: "mended" for letter in pages}
        return vary(ideas, lambda page: Way(page, looked), answers, lambda dropped, finished: next(spare, None), settle)

    def test_three_finished_pages_and_the_best_of_them(self):
        night = self.night("cab")
        self.assertEqual((night.choice.page, night.short, len(night.finished)), ("a", False, 3))

    def test_one_page_first_and_then_the_answers_for_the_others_at_once(self):
        night = self.night("mmm")
        self.assertEqual(([asked for asked in self.asked if asked], len(night.finished)), ([["A"], ["B", "C"]], 3))

    def test_a_dropped_one_is_replaced(self):
        night = self.night("cXb", "a")
        self.assertEqual((night.choice.page, night.short, [page.page for page in night.dropped]), ("a", False, ["X"]))

    def test_not_for_ever(self):
        night = self.night("XYZ", "UVWabc")
        self.assertIsNone(night.choice)
        self.assertEqual(len(night.dropped), 5)

    def test_a_page_that_is_not_done_never_goes_up(self):
        night = self.night("Ab")
        self.assertEqual((night.choice.page, night.choice.by, night.short), ("b", "only", True))
        self.assertIsNone(self.night("A").choice)

    def test_what_is_finished_when_the_time_ends_still_counts(self):
        def ends(page):
            if page == "c":
                raise Stop("no_time")
        night = self.night("bac", looked=ends)
        self.assertEqual((night.choice.page, night.why, night.short), ("a", "no_time", True))
        self.assertEqual((self.night("c", looked=ends).choice, self.night("c", looked=ends).why), (None, "no_time"))


if __name__ == "__main__":
    unittest.main()
