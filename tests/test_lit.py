import io
import unittest

import numpy as np
from PIL import Image

from src.site_publish.lit import MOST, lights


def night(ground: int = 12, **boxes) -> np.ndarray:
    """A plain photograph of 600 by 400 pixels with one bright box for each name: (left, top, right, bottom), brightness."""
    pixels = np.full((400, 600, 3), ground, "uint8")
    for (left, top, right, bottom), bright in boxes.values():
        pixels[top:bottom, left:right] = bright
    return pixels


def found(pixels: np.ndarray) -> list:
    file = io.BytesIO()
    Image.fromarray(pixels).save(file, "PNG")
    return lights(file.getvalue())


class Lights(unittest.TestCase):
    def close(self, box, pixels):
        for side, asked, whole in zip(box, pixels, (600, 400, 600, 400)):
            self.assertAlmostEqual(side, asked / whole, delta=0.02)

    def test_a_lamp_and_a_window_the_largest_first(self):
        boxes = found(night(lamp=((60, 80, 100, 120), 255), window=((300, 100, 420, 260), 220)))
        self.assertEqual(len(boxes), 2)
        self.close(boxes[0], (300, 100, 420, 260))
        self.close(boxes[1], (60, 80, 100, 120))

    def test_a_window_with_bars_is_one_light(self):
        pixels = night(window=((300, 100, 420, 260), 230))
        pixels[:, 358:362] = pixels[178:182] = 12
        self.assertEqual(len(found(pixels)), 1)

    def test_a_dark_thing_and_a_gray_one_are_not_lit(self):
        self.assertEqual(found(night(firs=((60, 80, 200, 300), 3), wall=((300, 100, 420, 260), 60))), [])

    def test_the_whole_photograph_is_no_light(self):
        self.assertEqual(found(night(ground=200)), [])
        self.assertEqual(found(night(sky=((0, 0, 600, 160), 255))), [])   # two fifths of it

    def test_by_day_a_white_cup_is_not_lit(self):
        self.assertEqual(found(night(ground=100, cup=((300, 100, 420, 260), 255))), [])

    def test_a_light_stops_where_it_runs_into_something_else(self):
        box, = found(night(lamp=((280, 180, 310, 210), 255), ground_in_its_light=((150, 210, 480, 330), 120)))
        self.close(box, (280, 180, 310, 210))

    def test_no_more_than_the_letters_that_are_shown(self):
        many = {f"lamp{i}": ((20 + 60 * i, 100, 44 + 60 * i, 130), 255) for i in range(9)}
        self.assertEqual(len(found(night(**many))), MOST)
