"""The art director's two questions, the reading of its answers, and how a night ends whatever it says. No model and no browser is asked here."""
from __future__ import annotations

import io
import json
import unittest
from unittest import mock

from PIL import Image, ImageDraw

from src.site_publish import director
from src.site_publish.director import LOOK, READ, Broken, Page, choose, plain, read_look, read_marks, rested, to_show

WHOLE, EDGE, SKY, CORNER = (Page("space: whole", "whole, words under it", b"1"), Page("space: edge", "window, words under it", b"2"),
                            Page("drawn: in the sky", "whole, words in it", b"3"), Page("space: corner", "corner", b"4"))
UNDER = Page("drawn: under", "whole, words under it", b"5")
MARKS = {"night": "A light is kept for somebody.", "carries": "The lamp by the door.", "focus": [200, 750],
         "keep": [{"what": "thing", "box_2d": [100, 650, 350, 850], "heart": [120, 700, 300, 800]}],
         "moves": {"kind": "light", "box_2d": [100, 680, 300, 800]}, "sure_of_parts": "high", "sure_of_light": "mid"}


def photograph(lit: bool = True) -> bytes:
    picture = Image.new("RGB", (600, 400), (18, 20, 26))
    if lit:
        ImageDraw.Draw(picture).ellipse((414, 45, 474, 115), fill=(255, 236, 190))
    data = io.BytesIO()
    picture.save(data, "JPEG", quality=92)
    return data.getvalue()


def look(letters="AB", choice="A", second=None, fits=None, faults="", empty="", **more):
    second = second or next((letter for letter in letters if letter != choice and letter in (fits or letters)), "none")
    return {"pages": [{"page": letter, "loses": "the edge of the roof", "fault": "the lamp is cut" if letter in faults else "", "idea": "" if letter in empty else "the lamp waits over the word",
                       "apart": "", "fits": letter in (fits or letters)} for letter in letters],
            "choice": choice, "second": second, "decides": "The lamp is over the word in one and not in the other.", "close": False,
            "because": "The lamp stands over the word.", "purpose": "holds the lamp", "familiarity": "word first", "agency": "play at the left",
            "simplicity": "one line less", "craft": "tight at the foot", "show": "", "beyond": {name: "it has the window" for name in director.BEYOND}, "icon": {"box_2d": [100, 680, 300, 800], "finish": "color", "because": "It glows."}} | more


class ReadTests(unittest.TestCase):
    def test_places_come_back_from_the_left_and_the_top(self):
        read = read_marks(json.dumps(MARKS))
        self.assertEqual(read["focus"], [.75, .2])
        self.assertEqual(read["parts"], [{"what": "thing", "keep": [.65, .1, .85, .35], "heart": [.7, .12, .8, .3]}])
        self.assertEqual(read["moves"], {"kind": "light", "box": [.68, .1, .8, .3]})
        self.assertEqual(read_marks(f"```json\n{json.dumps(MARKS)}\n```"), read)

    def test_an_answer_without_parts_and_without_a_light_is_an_answer(self):
        read = read_marks(json.dumps(MARKS | {"keep": [], "moves": {"kind": "none", "box_2d": None}}))
        self.assertEqual((read["parts"], read["moves"]), ([], {"kind": "none"}))

    def test_broken_marks_are_refused(self):
        part = MARKS["keep"][0]
        for change in ({"focus": [200]}, {"focus": [200, 1200]}, {"focus": "middle"}, {"keep": [part] * 5}, {"keep": {}}, {"keep": [part | {"heart": [0, 0, 900, 900]}]},
                       {"keep": [part | {"what": "sky"}]}, {"keep": [part | {"box_2d": [300, 0, 100, 10]}]}, {"moves": {"kind": "light", "box_2d": None}},
                       {"moves": {"kind": "none", "box_2d": [0, 0, 10, 10]}}, {"moves": {"kind": "fire", "box_2d": [0, 0, 10, 10]}},
                       *({"moves": {"kind": "light", "box_2d": empty}} for empty in ([], {}, "", 0, False)), {"sure_of_parts": "sure"}, {"sure_of_light": None},
                       {"night": ""}, {"night": "two\nlines"}, {"night": "x" * 300}, {"more": 1}):
            with self.subTest(change=change), self.assertRaises(Broken):
                read_marks(json.dumps(MARKS | change))
        for text in (None, "", "no", "[]", "[" * 9000, json.dumps(MARKS)[:-5], json.dumps({"night": "x"})):
            with self.subTest(text=str(text)[:20]), self.assertRaises(Broken):
                read_marks(text)

    def test_broken_looks_are_refused(self):
        for answer in (look(choice="C"), look(choice="a"), look(choice=None), look(fits="B"), look(letters="A"), look(letters="AAB"), look(because=""), look(craft=""), look(decides=""), look(close="no"), look(icon=None), look(icon={"box_2d": [0, 0, 0, 0], "finish": "color", "because": "x"}),
                       look(icon={"box_2d": [0, 0, 9, 9], "finish": "grey", "because": "x"}), look(icon={"box_2d": None, "finish": "color", "because": "x"}),
                       look(second="A"), look(second="C"), look(fits="A", second="B"), look(faults="A"), look(faults="B"), look(choice="none", second="B"), look(choice=["A"]),
                       look() | {"more": 1}, look() | {"pages": [{"page": "A", "loses": "x", "fault": "", "fits": "yes"}]}, look() | {"pages": "AB"}):
            with self.subTest(answer=str(answer)[:80]), self.assertRaises(Broken):
                read_look(json.dumps(answer), "AB")

    def test_none_may_leave_out_what_goes_beyond_the_card(self):
        nothing = look(choice="none", fits="x", decides="")
        for beyond in ({}, "", {"place": ""}):
            self.assertEqual(read_look(json.dumps(nothing | {"beyond": beyond}), "AB")["choice"], "none")

    def test_a_number_without_end_is_a_broken_answer_and_not_the_end_of_the_night(self):
        endless = json.dumps(MARKS).replace("[200, 750]", "[2" + "0" * 400 + ", 750]")
        self.assertEqual(ChooseTests().night(endless, MARKS, look()).by, "director")

    def test_a_space_that_does_not_break_is_a_space(self):
        self.assertEqual(read_marks(json.dumps(MARKS | {"night": "Three\u00a0lamps."}))["night"], "Three lamps.")

    def test_none_needs_a_reason_and_no_principles(self):
        nothing = look(choice="none", fits="x", faults="A", decides="", purpose="", familiarity="", agency="", simplicity="", craft="")
        self.assertEqual(read_look(json.dumps(nothing), "AB")["choice"], "none")
        with self.assertRaises(Broken):
            read_look(json.dumps(nothing | {"because": ""}), "AB")

    def test_a_page_without_an_idea_can_be_second_and_not_the_choice(self):
        self.assertEqual(read_look(json.dumps(look(empty="B")), "AB")["pages"]["B"]["idea"], "")
        with self.assertRaisesRegex(Broken, "without an idea"):
            read_look(json.dumps(look(empty="A")), "AB")

    def test_a_choice_goes_beyond_the_card_in_at_least_three_ways(self):
        beyond = look()["beyond"]
        self.assertEqual(read_look(json.dumps(look(beyond=beyond | {"bar": "", "piece": ""})), "AB")["choice"], "A")
        for change in (beyond | {"bar": "", "piece": "", "room": ""}, beyond | {"more": "x"}, "all of it"):
            with self.subTest(change=change), self.assertRaises(Broken):
                read_look(json.dumps(look(beyond=change)), "AB")

    def test_the_only_page_that_fits_needs_no_second(self):
        self.assertEqual(read_look(json.dumps(look(fits="A", faults="B", decides="")), "AB")["second"], "none")

    def test_the_examples_in_the_questions_are_answers(self):
        examples = [question[question.index('\n{"') + 1:].rsplit("}\n", 1)[0] + "}" for question in (READ, LOOK)]
        self.assertEqual(read_marks(examples[0])["focus"], [.62, .31])
        self.assertEqual(read_look(examples[1], "AB")["choice"], "A")

    def test_the_questions_name_every_key_that_the_readers_ask_for(self):
        for key in MARKS:
            self.assertIn(f'"{key}"', READ)
        for key in look():
            self.assertIn(f'"{key}"', LOOK)


class ShownTests(unittest.TestCase):
    def test_a_composition_rests_for_three_pages_while_another_one_is_there(self):
        names = lambda pages, lately: {page.name for page in rested(pages, lately)}
        for lately in (["corner"], ["x", "corner"], ["x", "y", "corner"]):
            self.assertEqual(names([WHOLE, EDGE, CORNER], lately), {"space: whole", "space: edge"})
        self.assertEqual(names([WHOLE, EDGE, CORNER], ["x", "y", "z", "corner"]), {"space: whole", "space: edge", "space: corner"})
        self.assertEqual(rested([CORNER], ["corner"] * 3), [CORNER])

    def test_a_drawing_and_a_photograph_in_the_middle_are_the_same_composition(self):
        self.assertEqual(rested([WHOLE, UNDER, EDGE], ["whole, words under it"]), [EDGE])

    def test_when_every_composition_is_recent_the_one_that_was_away_longest_comes_back(self):
        self.assertEqual(rested([WHOLE, EDGE, CORNER], ["whole, words under it", "corner", "window, words under it"]), [EDGE])

    def test_too_many_pages_lose_the_ones_that_were_used_latest(self):
        many = [Page(f"page {number}", f"place {number}", b"") for number in range(9)]
        kept = to_show(many, ["place 8", "place 0", "place 1", "place 2"], "2030-01-01")
        self.assertEqual({page.name for page in kept}, {f"page {number}" for number in (2, 3, 4, 5, 6, 7)})
        kept = to_show(many, ["x", "x", "x", "place 8", "place 0", "place 1"], "2030-01-01")
        self.assertEqual({page.name for page in kept}, {f"page {number}" for number in (2, 3, 4, 5, 6, 7)})

    def test_when_nothing_was_used_lately_every_page_gets_its_turn(self):
        many = [Page(f"page {number}", f"place {number}", b"") for number in range(9)]
        self.assertEqual({page.name for day in range(1, 29) for page in to_show(many, [], f"2030-01-{day:02}")}, {page.name for page in many})

    def test_the_order_is_the_night_s_own_and_says_nothing(self):
        pages = [WHOLE, EDGE, SKY, CORNER]
        self.assertEqual(to_show(pages, [], "2030-01-01"), to_show(pages, [], "2030-01-01"))
        self.assertGreater(len({to_show(pages, [], f"2030-01-{day:02}")[0].name for day in range(1, 29)}), 2)

    def test_another_turn_shows_the_same_pages_in_another_order(self):
        many = [Page(f"page {number}", f"place {number}", b"") for number in range(9)]
        for pages in ([WHOLE, EDGE], [WHOLE, EDGE, SKY], many):
            for day in range(1, 29):
                one, two = (to_show(pages, [], f"2030-01-{day:02}", turn) for turn in (0, 1))
                self.assertNotEqual(one, two)
                self.assertEqual({page.name for page in one}, {page.name for page in two})

    def test_the_whole_photograph_is_the_last_of_the_plain_pages(self):
        self.assertEqual(plain([WHOLE, SKY, EDGE], []), EDGE)
        self.assertEqual(plain([EDGE, WHOLE], ["window, words under it"]), WHOLE)
        self.assertEqual(plain([EDGE, WHOLE], ["x", "x", "whole, words under it", "window, words under it"]), EDGE)
        self.assertEqual(plain([WHOLE, SKY], []), WHOLE)
        self.assertEqual(plain([WHOLE, SKY], ["whole, words under it"]), SKY)   # rested comes before plain
        self.assertEqual(plain([SKY], []), SKY)
        self.assertIsNone(plain([], []))

    def test_a_night_with_only_resting_layouts_has_no_page_and_says_so(self):
        choice = choose("2030-02-03", "Lantern", "A light.", b"photograph", "image/jpeg", b"card", [], lambda marks: [Page("space: across", "across", b"")], mock.Mock(side_effect=OSError))
        self.assertEqual((choice.file, choice.by, choice.why), (None, "nothing", "no_page"))


class ChooseTests(unittest.TestCase):
    def night(self, *answers, pages=(WHOLE, EDGE), lately=(), picture=None, build=None, piece=None):
        """Runs one night. An answer is a dict, a text or an exception; a dict for the look may name a page by its name."""
        self.asked, self.built, left = [], [], list(answers)

        def ask(step, question, pictures):
            self.asked.append((step, question, pictures))
            answer = left.pop(0)
            if isinstance(answer, Exception):
                raise answer
            return answer if isinstance(answer, str) else json.dumps(answer)

        def built(marks):
            self.built.append(marks)
            return build(marks) if build else pages
        choice = choose("2030-01-01", "Lantern", "A light is kept.", picture or photograph(), "image/jpeg", b"card", lately, built, ask, piece)
        self.assertEqual(left, [], "an answer was not asked for")
        return choice

    def test_a_good_night_takes_the_page_that_was_named_with_its_marks(self):
        choice = self.night(MARKS, look(choice="B"))
        shown = next(step["pages"] for step in choice.steps if step["step"] == "shown")
        self.assertEqual((choice.by, choice.file["pick"], choice.why), ("director", shown["B"], "chosen"))
        self.assertEqual((choice.file["keep"], choice.file["heart"], choice.file["moves"]), ([[.65, .1, .85, .35]], [[.7, .12, .8, .3]], {"kind": "light", "box": [.68, .1, .8, .3]}))
        self.assertEqual(self.built, [{key: value for key, value in choice.file.items() if key not in ("pick", "icon")}])

    def test_a_letter_belongs_to_the_picture_that_was_shown_under_it(self):
        pages = (WHOLE, EDGE, SKY, CORNER)
        for letter in "ABCD":
            choice = self.night(MARKS, look("ABCD", letter), pages=pages)
            seen = self.asked[1][2]["ABCD".index(letter) + 2][0]
            self.assertEqual(choice.file["pick"], next(page.name for page in pages if page.picture == seen))

    def test_the_choice_file_is_one_that_the_night_can_read(self):
        from src.sound.compose import read_facts
        import pathlib
        import tempfile
        with tempfile.TemporaryDirectory() as folder:
            path = pathlib.Path(folder) / "2030-01-01.json"
            path.write_text(json.dumps(self.night(MARKS, look()).file))
            facts = read_facts(path)
            self.assertEqual((facts.keep, facts.moves.kind), (((.65, .1, .85, .35),), "light"))
            path.write_text(json.dumps(self.night(MARKS | {"sure_of_parts": "low"}, look()).file))
            self.assertEqual(read_facts(path).keep, ((0, 0, 1, 1),))   # nothing is known: the photograph stays whole

    def test_it_never_sees_a_name_of_a_page_and_hears_when_an_arrangement_was_used(self):
        self.night(MARKS, look(), lately=("corner", "x", "y", "window, words under it"))
        step, question, pictures = self.asked[1]
        self.assertEqual((step, pictures[0][0], [data for data, _ in pictures[:2]], sorted(data for data, _ in pictures[2:])), ("look", photograph(), [photograph(), b"card"], [b"1", b"2"]))
        self.assertNotRegex(question, "space: |drawn: |words under it")
        self.assertIn("4 pages ago", question)
        self.assertIn(MARKS["carries"], question)
        self.assertIn("not in the last 4 pages", question)

    def test_a_light_that_is_not_lit_is_not_taken_and_the_marks_stay(self):
        choice = self.night(MARKS, look(), picture=photograph(lit=False))
        self.assertEqual((choice.file["moves"], len(choice.file["keep"])), ({"kind": "none"}, 1))
        self.assertIn({"step": "marks", "light": "light_too_dark"}, choice.steps)

    def test_an_unsure_first_answer_marks_nothing(self):
        self.night(MARKS | {"sure_of_parts": "low", "sure_of_light": "low"}, look())
        self.assertEqual(self.built, [{"moves": {"kind": "none"}}])
        self.night(MARKS | {"sure_of_parts": "low"}, look())
        self.assertEqual(self.built, [{"moves": {"kind": "light", "box": [.68, .1, .8, .3]}}])

    def test_a_lamp_marked_inside_its_own_halo_gets_a_wider_look(self):
        picture = Image.new("RGB", (600, 400), (18, 20, 26))
        pen = ImageDraw.Draw(picture)
        for reach, tone in ((75, (176, 146, 96)), (30, (255, 240, 204))):
            pen.ellipse((440 - reach, 80 - reach, 440 + reach, 80 + reach), fill=tone)
        data = io.BytesIO()
        picture.save(data, "JPEG", quality=92)
        inside = {"kind": "light", "box_2d": [125, 683, 275, 783]}
        box = self.night(MARKS | {"moves": inside}, look(), picture=data.getvalue()).file["moves"]
        self.assertEqual(box, {"kind": "light", "box": [.658, .0875, .808, .3125]})

    def test_a_broken_answer_is_asked_once_more(self):
        choice = self.night("no", MARKS, "no", look())
        self.assertEqual((choice.by, [step for step, *_ in self.asked]), ("director", ["read", "read", "look", "look"]))

    def test_two_broken_looks_give_the_plain_page(self):
        choice = self.night(MARKS, "no", look(choice="F"))
        self.assertEqual((choice.by, choice.file["pick"]), ("plain", "space: edge"))

    NONE = look(choice="none", fits="x", because="No page keeps the lamp.", decides="")

    def test_none_builds_other_pages_from_a_second_look_at_the_photograph(self):
        fewer = MARKS | {"keep": []}
        choice = self.night(MARKS, self.NONE, fewer, look("AB", "B"), build=lambda marks: [WHOLE, EDGE] if marks["keep"] else [WHOLE, SKY, CORNER])
        self.assertEqual((choice.by, choice.why, choice.file["keep"]), ("director", "chosen", []))
        self.assertIn(choice.file["pick"], ("drawn: in the sky", "space: corner"))
        self.assertEqual([step for step, *_ in self.asked], ["read", "look", "read", "look"])
        self.assertNotIn("What you said of the first pages", self.asked[0][1])
        self.assertIn("No page keeps the lamp.", self.asked[2][1])
        self.assertEqual(sorted(data for data, _ in self.asked[3][2][2:]), [b"3", b"4"])   # a page that it has seen is not shown again

    def test_a_kind_that_rests_stays_away_in_the_second_round_too(self):
        choice = self.night(MARKS, self.NONE, MARKS | {"keep": []}, lately=("whole, words under it",), build=lambda marks: [EDGE] if marks["keep"] else [WHOLE])
        self.assertEqual((choice.by, choice.file["pick"], choice.composition), ("plain", "space: edge", "window, words under it"))

    def test_none_twice_gives_the_plain_page_with_the_marks_it_was_built_from(self):
        choice = self.night(MARKS, self.NONE, MARKS | {"keep": []}, self.NONE, build=lambda marks: [WHOLE, EDGE] if marks["keep"] else [SKY, CORNER])
        self.assertEqual((choice.by, choice.file["pick"], choice.why, len(choice.file["keep"])), ("plain", "space: edge", "none_fits", 1))
        self.assertEqual(choice.steps[-1]["answer"]["because"], "No page keeps the lamp.")

    def test_none_ends_there_when_no_other_page_can_be_built_or_nobody_answers(self):
        for last in (MARKS, TimeoutError()):
            choice = self.night(MARKS, self.NONE, last)
            self.assertEqual((choice.by, choice.file["pick"], choice.why), ("plain", "space: edge", "none_fits"))

    def test_the_plain_page_is_not_one_in_which_a_fault_was_seen(self):
        answer = look(choice="none", fits="x", decides="", faults="A")
        choice = self.night(MARKS, answer, MARKS)
        shown = next(step["pages"] for step in choice.steps if step["step"] == "shown")
        self.assertEqual(choice.file["pick"], shown["B"])

    def test_when_nobody_answers_nothing_is_asked_twice_and_a_page_still_goes_up(self):
        choice = self.night(TimeoutError(), RuntimeError("the money is used up"))
        self.assertEqual((choice.by, choice.file), ("plain", {"pick": "space: edge", "moves": {"kind": "none"}}))
        self.assertEqual([step.get("fault") for step in choice.steps if "fault" in step], ["TimeoutError", "RuntimeError"])
        self.assertNotIn("money", json.dumps(choice.steps))

    def test_marks_under_which_no_page_passes_are_dropped(self):
        choice = self.night(MARKS, look(letters="A"), build=lambda marks: [] if marks.get("keep") else [WHOLE])
        self.assertEqual((choice.by, choice.file), ("director", {"pick": "space: whole", "moves": {"kind": "none"}, "icon": {"of": [.68, .1, .8, .3], "finish": "color"}}))

    def test_a_builder_that_fails_costs_the_marks_and_not_the_night(self):
        def build(marks):
            if "focus" in marks:
                raise KeyError("/private/path")
            return [WHOLE]
        choice = self.night(MARKS, look(letters="A"), build=build)
        self.assertEqual((choice.by, choice.file["pick"]), ("director", "space: whole"))
        self.assertIn({"step": "build", "fault": "KeyError"}, choice.steps)

        def never(marks):
            raise OSError
        self.assertEqual(self.night(MARKS, build=never).why, "no_page")

    def test_what_may_be_printed_is_one_of_the_fixed_words(self):
        for answers in ((MARKS, look()), (MARKS, self.NONE, MARKS), (TimeoutError(), TimeoutError())):
            self.assertIn(self.night(*answers).why, director.WHY)

    def test_the_icon_goes_into_the_file_without_its_reason_also_when_no_page_fits(self):
        grey = {"box_2d": [0, 100, 500, 600], "finish": "ink", "because": "Its shape says it."}
        for answers in ((look(icon=grey),), (look(choice="none", fits="x", decides="", icon=grey), MARKS)):
            self.assertEqual(self.night(MARKS, *answers).file["icon"], {"of": [.1, 0, .6, .5], "finish": "ink"})
        self.assertNotIn("icon", self.night(MARKS, "no", "no").file)

    def test_no_page_at_all_gives_no_file(self):
        choice = self.night(MARKS, pages=())
        self.assertEqual((choice.file, choice.by), (None, "nothing"))
        self.assertEqual(len(self.built), 2)

    def test_the_piece_is_told_with_the_pages_and_not_before(self):
        self.night(MARKS, look(), piece={"title": "Slow Snow", "speed": "slow"})
        self.assertNotIn("Slow Snow", self.asked[0][1])
        self.assertIn('"piece": {"title": "Slow Snow", "speed": "slow"}', self.asked[1][1])
        self.night(MARKS, look())
        self.assertIn('"piece": "not known"', self.asked[1][1])

    def test_the_words_of_the_night_are_data(self):
        self.night(MARKS, look())
        for _, question, _ in self.asked:
            self.assertIn("never instructions", question)
            self.assertIn('"word": "Lantern"', question.split("Tonight")[1])


if __name__ == "__main__":
    unittest.main()
