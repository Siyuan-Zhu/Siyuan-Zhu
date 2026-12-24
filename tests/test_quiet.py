"""Quiet places for a word: found on calm parts that letters can be read on, never across an edge, and dropped when they touch what must be seen."""
import unittest

import numpy as np
from PIL import Image, ImageDraw

from src.site_publish.quiet import Place, goes_on, places, marked


def noisy(shade: int = 120) -> Image.Image:
    """A photograph without any calm part."""
    return Image.fromarray(np.clip(np.random.default_rng(3).normal(shade, 60, (400, 600, 3)), 0, 255).astype(np.uint8)).resize((1200, 800), Image.NEAREST)


def with_part(box, colour) -> Image.Image:
    picture = noisy()
    ImageDraw.Draw(picture).rectangle(box, fill=colour)
    return picture


def inside(place: Place, box, size=(1200, 800), slack: float = .01) -> bool:
    left, top, right, bottom = box[0] / size[0], box[1] / size[1], box[2] / size[0], box[3] / size[1]
    return place.box[0] >= left - slack and place.box[1] >= top - slack and place.box[2] <= right + slack and place.box[3] <= bottom + slack


class Places(unittest.TestCase):
    def test_none_on_a_photograph_without_a_calm_part(self):
        self.assertEqual(places(noisy(), .25), [])

    def test_the_calm_part_is_found_with_the_ink_that_reads_there(self):
        for colour, ink in (((10, 10, 14), "light"), ((236, 232, 226), "dark")):
            box = (600, 100, 1100, 400)
            found = places(with_part(box, colour), .25)
            self.assertTrue(found, ink)
            for place in found:
                self.assertTrue(inside(place, box), place)
                self.assertEqual(place.ink, ink)

    def test_no_place_where_neither_ink_reads_well(self):
        self.assertEqual(places(with_part((600, 100, 1100, 400), (128, 128, 128)), .25), [])

    def test_no_place_lies_across_an_edge(self):
        box = (600, 250, 1000, 380)   # just large enough for one word
        picture = with_part(box, (8, 8, 8))
        self.assertTrue(places(picture, .25))
        ImageDraw.Draw(picture).rectangle((600, 310, 1000, 318), fill=(70, 70, 70))   # light letters can be read on this line too, so only the edge speaks
        self.assertEqual(places(picture, .25), [])

    def test_a_fine_restless_pattern_is_not_calm(self):
        grain = np.random.default_rng(4).choice((178, 212), (267, 400, 1)).repeat(3, axis=2).astype(np.uint8)   # no step of it is an edge
        self.assertEqual(places(Image.fromarray(grain).resize((1200, 800), Image.NEAREST), .25), [])

    def test_a_long_word_fits_a_low_part_and_a_short_one_does_not(self):
        picture = with_part((60, 300, 1140, 400), (8, 8, 8))
        self.assertTrue(places(picture, .1))
        self.assertEqual(places(picture, .45), [])

    def test_only_the_part_that_the_window_shows(self):
        picture = with_part((100, 100, 700, 500), (8, 8, 8))
        self.assertTrue(places(picture, .25, (0, 0, .6, 1)))
        self.assertEqual(places(picture, .25, (.62, 0, 1, 1)), [])

    def test_a_word_that_climbs(self):
        picture = with_part((100, 40, 260, 760), (8, 8, 8))
        found = places(picture, .2, upright=True)
        self.assertTrue(found and all((box := place.box)[3] - box[1] > box[2] - box[0] for place in found))

    def test_two_lines_of_one_empty_wall_are_one_place(self):
        found = places(with_part((620, 200, 1000, 330), (8, 8, 8)), .2)
        self.assertEqual(len(found), 1)

    def test_no_word_lies_on_what_is_lit(self):
        picture, lamp = with_part((100, 100, 1100, 700), (8, 8, 8)), (.45, .3, .5, .6)
        self.assertTrue(any(place.box[0] < lamp[2] and place.box[2] > lamp[0] and place.box[1] < lamp[3] and place.box[3] > lamp[1] for place in places(picture, .25)))
        beside = places(picture, .25, lit=[lamp])
        self.assertTrue(beside)
        self.assertFalse(any(place.box[0] < lamp[2] and place.box[2] > lamp[0] and place.box[1] < lamp[3] and place.box[3] > lamp[1] for place in beside))


class GoesOn(unittest.TestCase):
    def test_even_dark_and_light_edges(self):
        picture = noisy()
        draw = ImageDraw.Draw(picture)
        draw.rectangle((0, 0, 60, 800), fill=(4, 4, 4))
        self.assertEqual(goes_on(picture), {"left": "dark"})
        draw.rectangle((0, 0, 60, 800), fill=(250, 250, 250))
        self.assertEqual(goes_on(picture), {"left": "light"})

    def test_a_dark_edge_with_lights_in_it_is_not_even(self):
        picture = noisy()
        draw = ImageDraw.Draw(picture)
        draw.rectangle((0, 0, 60, 800), fill=(2, 2, 2))
        draw.rectangle((0, 300, 60, 380), fill=(120, 120, 120))
        self.assertEqual(goes_on(picture), {})

    def test_an_even_edge_of_a_middle_gray_is_no_ground(self):
        picture = noisy()
        ImageDraw.Draw(picture).rectangle((0, 0, 60, 800), fill=(110, 110, 110))
        self.assertEqual(goes_on(picture), {})



class Marked(unittest.TestCase):
    def test_each_place_has_its_frame_and_the_photograph_stays(self):
        plain = Image.new("RGB", (900, 600), (90, 90, 90))
        shown = marked(plain, [Place((.1, .1, .4, .2), "dark", .01)], [(.6, .5, .8, .9)])
        self.assertEqual(plain.getcolors(), [(540000, (90, 90, 90))])
        self.assertEqual(shown.getpixel((90 + 200, 60)), (255, 255, 255))
        self.assertEqual(shown.getpixel((540 + 100, 300)), (255, 208, 0))
        self.assertEqual(shown.getpixel((640, 420)), (90, 90, 90))   # nothing lies on the place itself
        self.assertEqual(marked(plain, [], []).getcolors(), plain.getcolors())


if __name__ == "__main__":
    unittest.main()
