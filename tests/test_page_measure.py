"""What measure.py says about pages that measure.mjs saw. The pages are drawn here; tests/test_measure_browser/check.py does the same in a real browser."""
from __future__ import annotations

import copy
import io
import json
import tempfile
import unittest
from pathlib import Path

from PIL import Image, ImageDraw

from src.site_publish.measure import ALONG, CALM, COVERED, LOOKS, PICTURES, SIZES, _carried, _first, _readable, covered, faults, inked, shown_at
from src.sound.moves import Move
from src.sound.space import PhotoFacts

GROUND, INK = (20, 16, 14), (236, 230, 222)
FACTS = PhotoFacts(keep=((.6, .1, .9, .5),), heart=((.7, .2, .8, .4),))


def text(part, words, box, **more):
    return {"part": part, "name": part, "text": words, "lines": [box], "colour": [*INK, 1], "seen": 1, "size": 16, "weight": 400, "upright": False, "cut": 0, "holder": None, "shortened": False} | more


# A photograph on the left, its words on the right, in a window of 400 by 300.
PAGE = {"marks": {"space": "facing"}, "width": 400, "height": 300, "page": [400, 300], "figure": [0, 0, 200, 200], "picture": [0, 0, 200, 200], "natural": [1000, 1000],
        "place": "50% 50%", "fit": "cover", "mark": [220, 150, 264, 194], "sound": [220, 150, 380, 194], "music": True, "still": True, "said": [], "dot": {"off": 0, "at": 0}, "alone": None,
        "plays": {"free": True, "played": True, "said": "Pause Nocturne", "dot": {"off": .2, "at": 60}, "told": {"title": "Nocturne", "artist": "A. Maker", "artwork": []}, "lost": [],
                  "heard": {"volume": 1, "speed": 1, "worked": 0, "sounds": 1}},
        "texts": [text("word", "Lantern", [220, 20, 380, 60], size=40), text("sentence", "A light is kept.", [220, 70, 380, 90]), text("bar", "3 min", [280, 160, 380, 180]), text("credits", "Privacy", [220, 250, 380, 270])]}


def drawn(page):
    """The page as it is, without letters, with black ones, with white ones, and with only the word's in white. A letter is a row of upright strokes."""
    bare = Image.new("RGB", (400, 300), GROUND)
    word = {"texts": [one for one in page["texts"] if one["part"] == "word"]}
    black = strokes(page, bare.copy(), (0, 0, 0, 1))
    return [strokes(page, bare.copy(), None), bare, black, strokes(page, bare.copy(), (255, 255, 255, 1)), strokes(word, black.copy(), (255, 255, 255, 1))]


def strokes(page, picture, ink):
    pen = ImageDraw.Draw(picture)
    for one in page["texts"]:
        red, green, blue, cover = ink or one["colour"]
        colour = tuple(round(ink * cover * one["seen"] + ground * (1 - cover * one["seen"])) for ink, ground in zip((red, green, blue), GROUND))
        for left, top, right, bottom in one["lines"]:
            for x in range(int(left) + 2, int(right) - 2, 6):
                pen.rectangle((x, top + (bottom - top) * .3, x + 2, bottom - (bottom - top) * .3), fill=colour)
    return picture


class PageMeasureTests(unittest.TestCase):
    def found(self, change=lambda page: None, facts=FACTS, pictures=lambda *all_five: None, photograph=None, later=lambda pictures: None, looks=LOOKS, **more):
        page = copy.deepcopy(PAGE)
        change(page)
        five = drawn(page)
        pictures(*five)
        after = {kind: five[0].copy() for kind in ("alone", "without", "wordless", "again", "loud", "after", "quiet", "calm")}   # nothing changed yet
        after["loud-bare"] = five[1].copy()
        ImageDraw.Draw(after["loud"]).rectangle((285, 184, 330, 188), fill=INK)   # the played part of the bar
        lit = after["loud"].crop(tuple(page["figure"])).point(lambda value: value + 24)   # and what follows the piece in the photograph
        after["loud"].paste(lit, (0, 0))
        later(after)
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / "measured.json").write_text(json.dumps({"sizes": {size: page for size in SIZES}, "not_there": [], "icons": [], "looks": LOOKS} | more))
            for kind, picture in (*zip((*PICTURES, "word"), five), *after.items()):
                first, *others = (Path(folder) / f"{size}-{kind}.png" for size in SIZES)
                picture.save(first)
                for other in others:
                    other.hardlink_to(first)
            report = faults(Path(folder), facts, photograph, looks=looks)
        self.assertLessEqual({fault.size for fault in report} - {"page"}, set(SIZES))
        return [fault.what for fault in report if fault.size in (SIZES[0], "page") or fault.size == CALM and "less motion" in fault.what or fault.size == ALONG and "against the loudness" in fault.what]

    def one(self, **more):
        """Changes one text: one(sentence={...})."""
        (part, values), = more.items()
        return lambda page: next(text for text in page["texts"] if text["part"] == part).update(values)

    def test_a_good_page_has_no_fault_with_or_without_marks(self):
        self.assertEqual(self.found(), [])
        self.assertEqual(self.found(facts=None), [])

    def test_a_part_that_is_not_there_is_named(self):
        for part in ("word", "sentence", "bar", "credits"):
            self.assertIn(f"no {part}", self.found(lambda page: page.update(texts=[text for text in page["texts"] if text["part"] != part])))

    def test_a_night_without_music_needs_no_bar_and_no_button(self):
        self.assertEqual(self.found(lambda page: page.update(music=False, mark=None, texts=[text for text in page["texts"] if text["part"] != "bar"])), [])

    def test_a_text_that_leaves_the_page_or_its_own_box_is_found(self):
        self.assertEqual(self.found(self.one(word={"lines": [[250, 20, 410, 60]]})), ['word "Lantern" leaves its place'])
        self.assertEqual(self.found(self.one(sentence={"holder": [220, 70, 300, 90]})), ['sentence "A light is kept." leaves its place'])

    def test_broken_and_shortened_words_are_found(self):
        self.assertEqual(self.found(self.one(word={"cut": 1})), ['word "Lantern" has a word on two lines'])
        self.assertEqual(self.found(self.one(bar={"shortened": True})), ['bar "3 min" is shortened'])

    def test_texts_on_each_other_are_found_but_not_the_room_above_letters(self):
        self.assertEqual(self.found(self.one(sentence={"lines": [[220, 40, 380, 60]]})), ['word "Lantern" lies on sentence "A light is kept."'])
        self.assertEqual(self.found(self.one(sentence={"lines": [[220, 54, 380, 74]]})), [])

    def test_what_the_word_says_stands_as_well_as_the_sentence_whose_place_it_takes(self):
        def asked(box, colour=(*INK, 1)):
            says = text("sentence", "a lamp to carry", box, colour=[*colour])
            def lay(pictures):
                for kind, picture in zip(PICTURES, drawn({"texts": [says]})):
                    pictures[f"says-{kind}"] = picture
            return self.found(lambda page: page.update(says=[says]), later=lay)
        self.assertEqual(asked([220, 70, 380, 90]), [])
        self.assertEqual(asked([220, 70, 410, 90]), ['sentence "a lamp to carry" leaves its place'])
        self.assertEqual(asked([280, 150, 380, 175]), ['bar "3 min" lies on sentence "a lamp to carry"'])
        self.assertRegex(asked([220, 70, 380, 90], (*GROUND, 1))[0], r'sentence "a lamp to carry" has 1\.0 to 1')

    def test_what_lies_over_the_word_of_a_drawing_is_found(self):
        """Seen on Dec 23, 2026: the calm ground behind the sentence reached up over the feet of the word."""
        word = text("word", "Ingathering", [20, 20, 380, 100], size=80)
        shown, _, black, white, _ = drawn({"texts": [word]})
        self.assertEqual(covered(word, shown, black, white), 0)
        ImageDraw.Draw(shown).rectangle((0, 70, 400, 100), fill=GROUND)
        self.assertGreater(covered(word, shown, black, white), COVERED)

    def test_a_word_among_lines_reads_at_their_easiest_place_and_is_not_lost_at_their_hardest(self):
        """The lines behind the right part of the word are nearer to its own light. A light word and a dark one are held to the same."""
        def among(ink, ground, lines, share):
            def picture(letters, behind=True):
                painted = Image.new("RGB", (400, 120), (ground,) * 3)
                pen = ImageDraw.Draw(painted)
                if behind:
                    pen.rectangle((400 * (1 - share), 0, 400, 120), fill=(lines,) * 3)
                for left in range(24, 380, 30) if letters is not None else ():
                    pen.rectangle((left, 20, left + 5, 100), fill=(letters,) * 3)
                return painted
            word = text("word", "Interstice", [20, 20, 380, 100], size=60, colour=[*[ink] * 3, 1])
            shown, bare, black, white = picture(ink), picture(None), picture(0, False), picture(255, False)
            return _readable({"texts": [word], "marks": {"layout": "composed", "picture": "drawing"}, "width": 1440, "height": 900}, (shown, bare, black, white))
        for ink, ground, near, lost in ((230, 20, 150, 175), (25, 235, 75, 60)):
            with self.subTest(ink=ink):
                self.assertEqual(among(ink, ground, near, .3), [])           # 2 to 1 and more at the hardest place
                self.assertRegex(among(ink, ground, lost, .3)[0], r'^word "Interstice" has 1\.\d to 1 at its hardest place among the lines, where 1\.9 is needed')
                self.assertRegex(among(ink, ground, near, 1)[0], r'has 2\.\d to 1 where 3\.0 is needed')
                self.assertEqual(len(among(ink, ground, lost, 1)), 1)      # said once

    def test_two_lines_of_a_tight_word_may_touch(self):
        self.assertEqual(self.found(lambda page: page["texts"].insert(1, text("word", "Keeper", [220, 36, 380, 70], size=40))), [])

    def test_a_button_too_small_for_a_finger_is_found(self):
        self.assertEqual(self.found(lambda page: page.update(mark=[220, 150, 234, 164])), ["the play button is missing or too small for a finger"])
        self.assertEqual(self.found(lambda page: page.update(mark=[220, 150, 244, 174])), [])

    def test_contrast_counts_the_colour_the_opacity_and_the_size_of_the_letters(self):
        self.assertRegex(self.found(self.one(credits={"colour": [105, 100, 96, 1]}))[0], r'credits "Privacy" has 3\.\d to 1 where 4.5 is needed')
        self.assertRegex(self.found(self.one(credits={"seen": .35}))[0], "where 4.5 is needed")
        self.assertEqual(self.found(self.one(word={"colour": [105, 100, 96, 1]})), [])

    @staticmethod
    def ground(box, colour, letters=lambda x: True):
        """Paints a patch behind the letters of all five pictures."""
        def paint(*five):
            for picture in five:
                pixels, (left, top, right, bottom) = picture.load(), box
                for x in range(left, right):
                    for y in range(top, bottom):
                        if pixels[x, y] == GROUND and letters(x):
                            pixels[x, y] = colour
        return paint

    def test_a_bright_patch_behind_a_few_letters_is_found(self):
        self.assertRegex(self.found(pictures=self.ground((300, 70, 380, 90), (210, 205, 198)))[0], r'sentence "A light is kept." has 1\.\d to 1')

    def test_letters_in_the_colour_of_what_is_behind_them_are_found(self):
        self.assertRegex(self.found(pictures=self.ground((260, 70, 380, 90), (228, 222, 214)))[0], r'sentence "A light is kept." has 1\.\d to 1')

    def test_a_bright_leaf_behind_the_edge_of_one_letter_is_no_fault(self):
        self.assertEqual(self.found(pictures=self.ground((222, 70, 226, 90), (210, 205, 198))), [])

    def test_a_bright_edge_right_beside_the_letters_counts(self):
        self.assertRegex(self.found(pictures=self.ground((222, 70, 378, 90), (214, 208, 200), lambda x: (x - 222) % 6 >= 3))[0], 'sentence "A light is kept." has 1')

    def test_letters_that_are_covered_are_found_but_not_a_lone_dot(self):
        def covered(*five):
            for picture in five:
                picture.paste(five[1])
        self.assertIn('word "Lantern" cannot be seen', self.found(pictures=covered))
        self.assertEqual(self.found(lambda page: page["texts"].append(text("credits", "·", [300, 275, 303, 285]))), [])

    def test_a_faded_text_is_still_found(self):
        self.assertRegex(self.found(self.one(credits={"seen": .12}))[0], 'credits "Privacy" has 1')

    def test_a_word_cut_out_of_a_colour_is_judged_by_what_the_picture_shows(self):
        def filled(colour):
            return lambda shown, *others: [ImageDraw.Draw(shown).rectangle((x, 32, x + 2, 48), fill=colour) for x in range(222, 378, 6)]
        clear = self.one(word={"colour": [0, 0, 0, 0]})
        self.assertEqual(self.found(clear, pictures=filled((230, 150, 60))), [])
        self.assertRegex(self.found(clear, pictures=filled((60, 52, 46)))[0], 'word "Lantern" has')

    def test_what_a_visitor_needs_first_is_on_the_first_screen(self):
        page = PAGE | {"height": 80}
        self.assertEqual(_first("tablet-flat", page), ['sentence "A light is kept." is below the first screen', "the play button is below the first screen"])
        self.assertEqual(_first("wide", PAGE | {"height": 182}), [])   # the sign is there, only the room round it is not
        self.assertEqual((_first("phone-flat", page), _first("wide", PAGE)), ([], []))

    def test_a_text_below_the_end_of_the_page_is_found(self):
        self.assertEqual(self.found(self.one(credits={"lines": [[220, 285, 380, 315]]})), ['credits "Privacy" leaves its place'])

    def test_a_named_part_that_is_cut_is_found_with_a_hand_s_breadth_of_grace(self):
        self.assertEqual(self.found(lambda page: page.update(picture=[40, 0, 240, 200])), ["part 1 of the photograph is cut"])
        self.assertEqual(self.found(lambda page: page.update(picture=[22, 0, 222, 200])), [])

    def test_a_text_on_the_heart_of_a_part_is_found_but_not_on_a_drawing(self):
        over = self.one(word={"lines": [[130, 36, 260, 76]]})
        self.assertEqual(self.found(over), ['word "Lantern" lies on part 1 of the photograph'])
        self.assertEqual(self.found(lambda page: (over(page), self.a_drawing(page))), [])

    @staticmethod
    def a_drawing(page):
        page.update(marks={"layout": "drawn"}, picture=[0, 0, 210, 140], figure=[0, 0, 210, 140], natural=[840, 560], fit="fill")

    def test_a_part_that_the_drawing_leaves_out_is_found(self):
        top = PhotoFacts(keep=((.4, .02, .6, .15),))
        self.assertEqual(self.found(self.a_drawing, top, photograph=(721, 1082)), ["part 1 of the photograph is cut"])
        self.assertEqual(self.found(self.a_drawing, top, photograph=(1200, 800)), [])
        self.assertEqual(self.found(self.a_drawing, PhotoFacts(keep=((0, .4, .07, .6),)), photograph=(1600, 900)), ["part 1 of the photograph is cut"])
        self.assertEqual(self.found(self.a_drawing, PhotoFacts(keep=((.1, .4, .3, .6),)), photograph=(1600, 900)), [])

    def test_too_little_room_between_the_word_and_the_sentence_is_found(self):
        def tail(length):   # the tail of a g, under the line of the word
            def draw(*five):
                for picture, ink in zip(five, (INK, None, (0, 0, 0), (255, 255, 255), (255, 255, 255))):
                    if ink:
                        ImageDraw.Draw(picture).rectangle((300, 48, 304, 48 + length), fill=ink)
            return draw
        # The strokes of the sentence begin at 76, and 0.36 of its type is 5.8: the least room is then 8 pixels.
        self.assertEqual(self.found(pictures=tail(19)), [])
        self.assertEqual(self.found(pictures=tail(20)), ["only 7 pixels between the word and the sentence, 8 are needed"])
        self.assertEqual(self.found(pictures=tail(29)), ["only 0 pixels between the word and the sentence, 8 are needed"])

    def test_a_bar_cut_by_the_window_is_found_and_one_that_ends_at_its_edge_is_not(self):
        self.assertEqual(_first("wide", PAGE | {"height": 182}), [])
        low = copy.deepcopy(PAGE) | {"height": 184}
        low["texts"][2]["lines"] = [[280, 172, 380, 196]]
        self.assertEqual(_first("wide", low), ['bar "3 min" is cut by the edge of the first screen'])

    @staticmethod
    def pressed(gone=(".word", ".phrase")):
        return lambda page: page.update(alone=list(gone))

    @staticmethod
    def spot(kind, box, colour):
        return lambda pictures: ImageDraw.Draw(pictures[kind]).rectangle(box, fill=colour)

    def test_what_a_press_on_the_photograph_leaves_behind_is_found(self):
        self.assertEqual(self.found(self.pressed()), [])
        self.assertEqual(self.found(self.pressed([])), ["a press on the photograph does not take the word away"])
        self.assertRegex(self.found(self.pressed(), later=self.spot("alone", (60, 90, 61, 92), INK))[0], r"something of the word is left after a press: \d+ of 255")
        def on_both(pictures):   # it hangs on the press itself, not on the word
            for kind in ("alone", "without"):
                ImageDraw.Draw(pictures[kind]).rectangle((230, 230, 231, 232), fill=INK)
        self.assertRegex(self.found(self.pressed(), later=on_both)[0], "something of the word is left after a press")
        self.assertRegex(self.found(self.pressed(), later=self.spot("again", (220, 20, 260, 60), GROUND))[0], "the next press does not bring the page back")
        self.assertEqual(self.found(later=self.spot("alone", (60, 90, 61, 92), INK)), [])   # a page without this press has no such picture

    def test_an_edge_that_the_browser_draws_a_little_differently_is_no_fault(self):
        def edge(pictures):
            for x, colour in ((60, 40), (61, 0)):
                ImageDraw.Draw(pictures["alone"]).line((x, 90, x, 97), fill=tuple(value + (12 if x == 60 else -12) for value in GROUND))
        self.assertEqual(self.found(self.pressed(), later=edge), [])

    def playing(self, **more):
        return lambda page: page["plays"].update(more)

    def test_a_piece_that_does_not_play_or_a_bar_that_does_not_show_it_is_found(self):
        self.assertEqual(self.found(self.playing(played=False)), ["the piece does not play"])
        self.assertEqual(self.found(self.playing(free=False)), ["something lies on the play button"])
        self.assertEqual(self.found(self.playing(said="Play Nocturne")), ["the play button does not say that it pauses"])
        self.assertEqual(self.found(later=self.spot("loud", (285, 184, 330, 188), GROUND)), ["the bar does not show that the piece plays"])

    def test_a_letter_that_the_light_of_the_piece_swallows_is_found(self):
        self.assertRegex(" ".join(self.found(later=self.spot("loud-bare", (220, 250, 380, 270), (170, 160, 150)))), r"credits .* to 1 where 4.5 is needed while it plays\Z")

    def test_a_dot_off_its_line_is_found(self):
        self.assertEqual(self.found(lambda page: page.update(dot={"off": 1.5, "at": 0})), ["the dot of the bar stands 1.5 pixels off its line at rest"])
        self.assertEqual(self.found(self.playing(dot={"off": -1, "at": 60})), ["the dot of the bar stands -1 pixels off its line while it plays"])
        self.assertEqual(self.found(lambda page: (page.update(dot=None), page["plays"].update(dot=None))), [])   # not every bar has one

    def test_a_piece_that_is_not_played_as_it_was_recorded_is_found(self):
        heard = {"volume": 1, "speed": 1, "worked": 0, "sounds": 1}
        for change, why in (({"volume": .5}, "the piece is played at 50% of its loudness"), ({"speed": 1.25}, "the piece is played at 125% of its speed"),
                            ({"worked": 1}, "the page works on the piece's sound"), ({"sounds": 2}, "the page starts 2 sounds, and the piece is one")):
            self.assertEqual(self.found(self.playing(heard=heard | change)), [why])

    def test_what_the_music_controls_are_not_told_is_found(self):
        self.assertEqual(self.found(self.playing(told=None)), ["the music controls are not told the title and the maker"])
        self.assertEqual(self.found(self.playing(lost=["/2030-02-03/art-512.0123456789.webp"])), ["the picture for the music controls is not there: .webp"])

    def test_a_light_that_nobody_sees_or_that_burns_is_found(self):
        still = lambda pictures: pictures["loud"].paste(pictures["shown"] if "shown" in pictures else Image.new("RGB", (200, 200), GROUND), (0, 0))
        self.assertEqual(self.found(later=still), ["what follows the piece cannot be seen: 0 of 255"])
        self.assertEqual(self.found(lambda page: page.update(marks={"space": "whole"}), later=still), [])   # nothing is meant to move there
        self.assertEqual(self.found(later=self.spot("loud", (0, 0, 60, 60), (255, 255, 255))), ["9.2% of the photograph turns white"])
        self.assertEqual(self.found(later=self.spot("loud", (0, 0, 60, 60), (0, 0, 0))), ["a part of the photograph goes darker by 17 of 255"])

    def test_a_light_that_goes_against_the_loudness_is_found(self):
        moments = lambda quiet, loud: [{"what": "at rest", "loudness": None}, {"what": "a quiet place", "loudness": quiet}, {"what": "the loudest place", "loudness": loud}]
        def grown(first, second):
            def later(pictures):
                for number, more in ((1, 0), (2, first), (3, second)):
                    pictures[f"piece-{number}"] = pictures["shown" if "shown" in pictures else "alone"].copy()
                    ImageDraw.Draw(pictures[f"piece-{number}"]).rectangle((20, 20, 60, 60), fill=tuple(value + more for value in GROUND))
            return later
        page = lambda page: page.update(marks={"layout": "composed", "moves": "light"}, light=[20, 20, 60, 60])
        against = lambda first, second, quiet=28, loud=84, page=page: [one for one in self.found(page, None, later=grown(first, second), piece=moments(quiet, loud)) if "loudness" in one]
        self.assertEqual(against(12, 27), [])
        self.assertEqual(against(27, 12), ["the light goes against the loudness of the piece: 27 of 255 at a quiet place, 12 at the loudest"])
        self.assertEqual(against(27, 27), ["the light goes against the loudness of the piece: 27 of 255 at a quiet place, 27 at the loudest"])   # it doesn't follow
        self.assertEqual(against(26, 27, quiet=80), [])   # an even piece gives an even light
        self.assertEqual(against(27, 12, page=lambda page: page.update(marks={"layout": "composed", "moves": "strokes"})), [])

    def test_the_light_is_held_against_the_piece_without_the_letters_in_it_and_only_where_the_loudness_is_known(self):
        def later(quiet, loud, letters):   # letters: how much brighter the word in the light is at the quiet place
            def add(pictures):
                for number, (more, lit) in enumerate(((0, 0), (quiet, letters), (loud, 0)), 1):
                    pictures[f"piece-{number}"] = pictures["shown" if "shown" in pictures else "alone"].copy()
                    pen = ImageDraw.Draw(pictures[f"piece-{number}"])
                    pen.rectangle((20, 20, 60, 60), fill=tuple(value + more for value in GROUND))
                    pen.rectangle((24, 30, 56, 40), fill=tuple(value + more + lit for value in GROUND))
            return add
        moments = lambda *loudness: [{"what": what, "loudness": one} for what, one in zip(("at rest", "a quiet place", "the loudest place"), (None, *loudness))]
        page = lambda page: page.update(marks={"layout": "composed", "moves": "light"}, light=[20, 20, 60, 60], texts=[*page["texts"], {**page["texts"][0], "part": "word", "lines": [[24, 30, 56, 40]]}])
        against = lambda later, piece: [one for one in self.found(page, None, later=later, piece=piece) if "loudness" in one]
        self.assertEqual(against(later(12, 27, 60), moments(28, 84)), [])
        self.assertEqual(len(against(later(27, 12, 0), moments(28, 84))), 1)
        self.assertEqual(against(later(27, 12, 0), moments(None, None)), [])   # a piece whose shape nobody has measured

    def test_a_light_is_looked_for_where_it_was_named(self):
        named = PhotoFacts(keep=FACTS.keep, heart=FACTS.heart, moves=Move("light", (.1, .1, .3, .3)))
        page = lambda page: page.update(marks={"space": "whole", "moves": "light"})
        elsewhere = self.spot("loud", (15, 15, 65, 65), GROUND)
        self.assertEqual(self.found(page, named), [])
        self.assertEqual(self.found(page, named, later=elsewhere), ["what follows the piece cannot be seen: 0 of 255"])

    def test_a_page_that_changes_beside_the_photograph_or_stays_changed_is_found(self):
        self.assertRegex(self.found(later=self.spot("loud", (220, 220, 380, 240), (30, 24, 20)))[0], "the page beside the photograph changes with the piece: 1")
        self.assertEqual(self.found(self.playing(ended=True)), [])
        self.assertEqual(self.found(self.playing(ended=False)), ["the piece does not end"])
        self.assertRegex(self.found(self.playing(ended=True), later=self.spot("after", (0, 0, 60, 60), INK))[0], "the page is not the first one again after the piece")

    def test_a_drawing_takes_its_colours_with_the_piece_and_keeps_them(self):
        def page(page):
            self.playing(ended=True)(page)
            page["marks"]["layout"] = "drawn"
        def coloured(*kinds, beside=0):
            return lambda pictures: [ImageDraw.Draw(pictures[kind]).rectangle((0, 0, 199 + beside, 199), fill=(90, 60, 40)) for kind in kinds]
        self.assertEqual(self.found(page, None, later=coloured("loud", "after", "calm")), [])
        self.assertEqual(self.found(page, None, later=coloured("loud", "calm")), ["the drawing has no colour at the end of the piece"])
        self.assertRegex(self.found(page, None, later=coloured("loud", "after", beside=16))[0], "the page beside the photograph changes with the piece")
        self.assertRegex(self.found(page, None, later=coloured("after", beside=16))[0], "the page is not the first one again after the piece")

    def test_a_composed_page_keeps_what_its_piece_has_added_up(self):
        for moves, kind, place in (("strokes", "count", (285, 184, 330, 188)), ("light", "letters", (230, 30, 300, 50))):
            def page(page):
                self.pressed()(page)
                self.playing(ended=True)(page)
                page["marks"] = {"layout": "composed", "moves": moves}
            said = lambda pictures, place=place: ImageDraw.Draw(pictures["after"]).rectangle(place, fill=(200, 120, 40))
            self.assertEqual(self.found(page), [f"at the end of the piece the page has lost its {kind}"], moves)
            self.assertEqual(self.found(page, later=said), [], moves)
            self.assertRegex(self.found(page, later=lambda pictures: (said(pictures), self.spot("after", (0, 0, 60, 60), INK)(pictures)))[0], "not the first one again")

    def test_a_photograph_that_moves_for_a_visitor_who_asked_for_less_is_found(self):
        self.assertRegex(self.found(later=self.spot("calm", (0, 0, 60, 60), INK))[0], "the photograph changes for a visitor who asked for less motion")

    def test_a_page_that_keeps_a_phone_on_a_slow_line_waiting_is_found(self):
        self.assertEqual(self.found(slow={"word": 4.9, "picture": 3.1}), [])
        self.assertEqual(self.found(slow={"word": 9.24, "picture": 3.1}), ["on a slow line the word comes after 9.2 seconds, 7 is the most"])
        self.assertEqual(self.found(slow={"word": 2.0, "picture": None}), ["on a slow line the picture is not there after 7 seconds"])

    def test_a_file_that_is_not_there_is_found_and_not_named_by_its_path(self):
        self.assertEqual(self.found(not_there=["/2030-02-03/plate-dark.0123456789.webp", "/privacy/"]),
                         ["a file that the page names is not there: .webp", "a file that the page names is not there: a page"])

    def test_an_unsteady_page_is_found(self):
        self.assertEqual(self.found(lambda page: page.update(still=False, said=["TypeError: x"], page=[460, 300])),
                         ["the page does not come to rest", "a script failed: TypeError: x", "the page is 460 wide in a window of 400"])
        self.assertEqual(self.found(lambda page: page.update(marks={"fallback": "", "picture": "template"})), ["the drawing gave way to the photograph"])

    def test_a_page_passes_only_after_both_looks(self):
        for taken, missing in ((["rest"], ["not looked at: piece"]), (["piece"], ["not looked at: rest"]), ([], ["not looked at: rest", "not looked at: piece"])):
            with tempfile.TemporaryDirectory() as folder:   # what a page looks like that stopped half way
                (Path(folder) / "measured.json").write_text(json.dumps({"sizes": {}, "not_there": [], "icons": [], "looks": taken}))
                self.assertEqual([fault.what for fault in faults(Path(folder)) if fault.size == "page"], missing)

    def test_each_look_names_its_own_faults(self):
        def spoiled(page):
            page["texts"][0]["cut"] = 1
            page["plays"].update(said="Play")
        rest, piece = 'word "Lantern" has a word on two lines', "the play button does not say that it pauses"
        self.assertEqual(self.found(spoiled), [rest, piece])
        self.assertEqual(self.found(spoiled, looks=["rest"]), [rest])
        self.assertEqual(self.found(spoiled, looks=["piece"]), [piece])
        self.assertEqual(self.found(lambda page: page.update(said=["TypeError: x"]), looks=["piece"]), ["a script failed: TypeError: x"])   # it may fail only as the piece plays
        self.assertEqual(self.found(looks=["piece"], not_there=["/a/late.webp"]), ["a file that the page names is not there: .webp"])

    def test_a_window_that_was_not_measured_is_a_fault(self):
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / "measured.json").write_text('{"sizes": {}, "not_there": [], "icons": [], "looks": ["rest", "piece"]}')
            self.assertEqual([str(fault) for fault in faults(Path(folder))], [f"{size}: steady: not measured" for size in SIZES])

    def test_where_a_part_stands_follows_the_fit_and_the_place(self):
        self.assertEqual(shown_at((0, 0, 1, 1), (0, 0, 200, 100), (1000, 1000), "50% 0%", "cover"), (0, 0, 200, 200))
        self.assertEqual(shown_at((0, 0, 1, 1), (0, 0, 200, 100), (1000, 1000), "50% 50%", "contain"), (50, 0, 150, 100))
        self.assertEqual(shown_at((0, 0, .5, 1), (0, 0, 200, 100), (1000, 1000), "50% 50%", "fill"), (0, 0, 100, 100))

    def test_the_letters_of_an_upright_word_are_narrower_not_shorter(self):
        self.assertEqual(inked((0, 0, 100, 400), True), (22, 0, 78, 400))
        self.assertEqual(inked((0, 0, 400, 100), False), (0, 22, 400, 78))


class IconTests(unittest.TestCase):
    """The host may pack a PNG again, so an icon counts by what opens and not by its bytes."""

    def found(self, use="icon", size=64, packed=None, kind="PNG", side=None, plain=False):
        side = side or size
        made = Image.new("RGBA", (side, side), (0, 0, 0, 0 if use == "icon" else 255))
        pen = ImageDraw.Draw(made)
        pen.ellipse((0, 0, side - 1, side - 1), fill=(30, 26, 24))
        if not plain:
            pen.ellipse((side * .3, side * .2, side * .7, side * .8), fill=(240, 200, 120))
        with tempfile.TemporaryDirectory() as folder:
            made.save(Path(folder) / "tab.png", kind)
            if packed is not None:
                (Path(folder) / "tab.png").write_bytes(packed)
            return _carried({"not_there": [], "icons": [{"use": use, "size": size, "address": "/tab.png"}]}, Path(folder))

    def test_an_icon_that_the_host_packed_again_is_whole(self):
        for kind in ("PNG", "WEBP"):
            self.assertEqual(self.found(kind=kind), [])
            self.assertEqual(self.found("apple-touch-icon", 180, kind=kind), [])

    def test_an_icon_that_is_broken_of_another_size_or_unreadable_is_found(self):
        self.assertEqual(self.found(packed=b"<!doctype html>"), ["the icon of 64 pixels does not open"])
        self.assertEqual(self.found(side=32), ["the icon of 64 pixels is 32 by 32"])
        self.assertRegex(self.found(plain=True)[0], r"the icon of 64 pixels does not read at 16 pixels: \d+, 40 are needed")

    def test_the_tab_has_a_circle_and_the_home_screen_a_square(self):
        self.assertEqual(self.found("apple-touch-icon", 180, packed=self.png("icon")), ["the icon of 180 pixels has the wrong corners"])
        self.assertEqual(self.found(packed=self.png("square", 64)), ["the icon of 64 pixels has the wrong corners"])

    @staticmethod
    def png(shape, side=180):
        made = Image.new("RGBA", (side, side), (30, 26, 24, 255))
        ImageDraw.Draw(made).ellipse((side * .3, side * .2, side * .7, side * .8), fill=(240, 200, 120))
        if shape == "icon":
            made.putpixel((0, 0), (0, 0, 0, 0))
        made.save(stream := io.BytesIO(), "PNG")
        return stream.getvalue()


if __name__ == "__main__":
    unittest.main()
