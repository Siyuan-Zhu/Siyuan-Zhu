"""The photograph on a page is the photograph as it was taken: a cut, a scale and a fade at the edge pass, everything else is found."""
import io
import unittest

import numpy as np
from PIL import Image, ImageFilter

from src.site_publish.untouched import SHEET, altered, glows, veiled, washed

GROUND = (13, 9, 6)
PLACED = (-60.0, -20.5, 1140.0, 779.5)   # larger than the window: the page cuts it
SIZE = (1000, 700)


def photograph() -> Image.Image:
    """A made picture with calm parts, edges and grain."""
    lot = np.random.default_rng(5)
    wide = Image.fromarray(lot.integers(30, 230, (8, 12, 3), dtype=np.uint8)).resize((900, 600), Image.BICUBIC)
    grain = lot.normal(0, 6, (600, 900, 1))
    return Image.fromarray(np.clip(np.asarray(wide, float) + grain, 0, 255).astype(np.uint8))


def page(picture: Image.Image, share=None) -> Image.Image:
    """The page as a browser paints it: the whole photograph scaled to its place, then mixed with the ground."""
    whole = picture.resize((1200, 800), Image.BICUBIC)
    pixels = np.asarray(whole.transform(SIZE, Image.AFFINE, (1, 0, 60, 0, 1, 20.5), Image.BILINEAR), float)
    share = np.ones(SIZE[::-1]) if share is None else share
    return Image.fromarray((np.array(GROUND) * (1 - share[..., None]) + pixels * share[..., None]).round().astype(np.uint8))


def faults(shown: Image.Image, letters=(), share=None) -> list[str]:
    """share is what the page's own fade leaves of the photograph: on the plain sheet that and nothing else is seen."""
    return altered(shown, photograph(), PLACED, GROUND, page(Image.new("RGB", (900, 600), SHEET), share), letters)


class AsTaken(unittest.TestCase):
    def test_a_cut_and_a_scale_pass(self):
        self.assertEqual(faults(page(photograph())), [])

    def test_a_fade_at_the_edge_passes(self):
        across = np.broadcast_to(np.clip((960 - np.arange(1000)) / 420, 0, 1), SIZE[::-1])
        self.assertEqual(faults(page(photograph(), across), share=across), [])

    def test_the_first_squares_of_a_fade_may_stand_by_themselves(self):
        """In a photograph full of small things a fade shows on some squares a little earlier than on their neighbors. Further away the same squares are a shade."""
        for left, found in ((544, []), (408, ["a shade lies over"])):
            fade = np.broadcast_to(np.clip((960 - np.arange(1000)) / 420, 0, 1), SIZE[::-1])
            share = fade.copy()
            for top in range(8, 688, 16):
                share[top:top + 8, left:left + 8] = .8
            self.assertEqual([one[:17] for one in faults(page(photograph(), share), share=fade)], found, left)

    def test_a_fade_over_a_dark_foreground_with_lamps_in_it(self):
        """The lamps show the fade from its first row on, the dark round them only a hand's breadth further down. That is one fade and no shade over the lamps.
        A shade over the same lamps where the page has no fade is still found."""
        size, down = (800, 640), np.arange(640)[:, None]
        pixels = np.full((640, 800, 3), 150.0)
        pixels[380:] = np.array(GROUND) + 11
        share = np.interp(down, (430, 493, 564, 619, 640), (1, .8, .4, .07, 0))   # the fade of the frame paper
        for lamps, over, found in ((np.s_[454:468, 100:700], 1, []), (np.s_[392:406, 100:700], .85, ["a shade lies over"])):
            taken = pixels.copy()
            taken[lamps] = 215
            shown = taken * share[..., None] + np.array(GROUND) * (1 - share[..., None])
            shown[lamps] = shown[lamps] * over + np.array(GROUND) * (1 - over)
            plain = np.full((640, 800, 3), 64.0) * share[..., None] + np.array(GROUND) * (1 - share[..., None])
            picture = lambda part: Image.fromarray(part.round().astype(np.uint8))
            self.assertEqual([one[:17] for one in altered(picture(shown), picture(taken), (0, 0, *size), GROUND, picture(plain))], found)

    def test_a_photograph_that_was_packed_again_passes(self):
        """The host may pack it smaller; at 70 of 100 nobody sees it."""
        packed = io.BytesIO()
        photograph().save(packed, "JPEG", quality=70)
        self.assertEqual(faults(page(Image.open(packed))), [])

    def test_an_edge_between_two_pixels(self):
        small = photograph().resize((600, 400), Image.LANCZOS)
        shown = Image.new("RGB", (800, 600), GROUND)
        shown.paste(small, (100, 80))
        plain = Image.new("RGB", (800, 600), GROUND)
        plain.paste(SHEET, (100, 80, 700, 480))
        self.assertEqual(altered(shown, photograph(), (100.3, 80.4, 700.3, 480.4), GROUND, plain), [])

    def test_thin_bars_before_a_bright_sky(self):
        """A gate, on Dec 5, 2026: the browser scales it a little differently, half a pixel to the side, and nothing was done to it. A shade between the bars is still found."""
        pixels = np.full((649, 973, 3), 60.0) + np.random.default_rng(2).normal(0, 4, (649, 973, 1))
        pixels[180:470, 360:590] = 252
        pixels[180:470, 366:590:19] = pixels[180:470, 367:590:19] = pixels[180:470, 368:590:19] = pixels[180:470, 369:590:19] = 40
        gate = Image.fromarray(np.clip(pixels, 0, 255).astype(np.uint8))
        whole = np.asarray(gate.resize((585, 390), Image.BILINEAR).transform((585, 390), Image.AFFINE, (1, 0, .5, 0, 1, 0), Image.BILINEAR), float)
        paint = lambda part: altered(Image.fromarray(part.round().astype(np.uint8)), gate, (0, 0, 585, 390), GROUND, Image.new("RGB", (585, 390), SHEET))
        self.assertEqual(paint(whole), [])
        shaded = whole.copy()
        shaded[150:200, 230:300] = shaded[150:200, 230:300] * .8 + np.array(GROUND) * .2
        self.assertTrue(paint(shaded))

    def test_letters_are_not_looked_at(self):
        shown = page(photograph())
        shown.paste((255, 255, 255), (300, 300, 600, 380))
        self.assertTrue(faults(shown))
        self.assertEqual(faults(shown, [(300, 300, 600, 380)]), [])


class Altered(unittest.TestCase):
    def changed(self, change) -> list[str]:
        return faults(page(Image.fromarray(np.clip(change(np.asarray(photograph(), float).copy()), 0, 255).astype(np.uint8))))

    def test_a_little_more_colour(self):
        gray = lambda pixels: pixels.mean(axis=2, keepdims=True)
        self.assertTrue(self.changed(lambda pixels: gray(pixels) + (pixels - gray(pixels)) * 1.35))

    def test_a_tint_over_everything(self):
        self.assertTrue(self.changed(lambda pixels: pixels + np.array([16, 4, -10])))

    def test_a_part_that_was_painted_over(self):
        def paint(pixels):
            pixels[250:330, 400:500] = pixels[250:330, 380:400].mean(axis=1, keepdims=True) + 25
            return pixels
        self.assertTrue(self.changed(paint))

    def test_a_small_thing_taken_out(self):
        def without(pixels):
            pixels[300:318, 420:440] = pixels[340:358, 420:440]
            return pixels
        self.assertTrue(self.changed(without))

    def test_a_faint_tint(self):
        found = self.changed(lambda pixels: pixels * np.array([1, 1, .97]))
        self.assertTrue(any("on the whole" in one for one in found), found)

    def test_a_part_that_was_moved(self):
        def move(pixels):
            pixels[200:300, 500:600] = pixels[200:300, 300:400]
            return pixels
        self.assertTrue(self.changed(move))

    def test_a_photograph_turned_round(self):
        self.assertTrue(self.changed(lambda pixels: pixels[:, ::-1]))

    def test_a_softer_photograph_of_the_same_things_with_a_dark_middle(self):
        share = np.ones(SIZE[::-1])
        share[300:420, 400:640] = .6
        found = faults(page(photograph(), np.asarray(Image.fromarray((share * 255).astype(np.uint8)).filter(ImageFilter.GaussianBlur(9)), float) / 255))
        self.assertTrue(any("shade" in one for one in found), found)

    def test_the_whole_photograph_darker(self):
        self.assertTrue(faults(page(photograph(), np.full(SIZE[::-1], .8))))

    def test_a_moon_and_a_dark_wall_that_shines(self):
        def add(at, colour):
            def change(pixels):
                pixels[at] = colour
                return pixels
            return change
        self.assertTrue(self.changed(add(np.s_[60:90, 150:180], (232, 230, 218))))
        self.assertTrue(self.changed(add(np.s_[200:320, 600:700], (154, 122, 80))))

    def test_a_little_darker_all_over(self):
        self.assertTrue(self.changed(lambda pixels: pixels * .97))

    def test_a_photograph_that_is_not_there(self):
        self.assertEqual(altered(page(photograph()), photograph(), (2000, 0, 3000, 600), GROUND, page(photograph())), ["the photograph is not on the page"])


def ramp(shape=(500, 800), left=0.0, right=0.0, foot=0.0) -> np.ndarray:
    """How much of the sheet is seen: fades of these widths, in pixels, at three of its sides."""
    y, x = np.mgrid[:shape[0], :shape[1]] + 0.5
    share = np.ones(shape)
    for far, width in ((x, left), (shape[1] - x, right), (shape[0] - y, foot)):
        if width:
            share *= np.clip(far / width, 0, 1)
    return share


def sheet(share: np.ndarray, glow=None) -> Image.Image:
    lit = np.array(SHEET, float) + (0 if glow is None else glow)
    return Image.fromarray(np.clip(np.array(GROUND) * (1 - share[..., None]) + lit * share[..., None], 0, 255).round().astype(np.uint8))


def spot(x: float, y: float, wide: float, high: float, strength=70.0, colour=(1, 0.85, 0.6), shape=(500, 800)) -> np.ndarray:
    down, across = np.mgrid[:shape[0], :shape[1]]
    return strength * np.clip(1.3 - np.hypot((across - x) / wide, (down - y) / high), 0, 1)[..., None] * np.array(colour)


WHOLE = (0, 0, 800, 500)


class OnAPlainSheet(unittest.TestCase):
    def lies(self, share, letters=()) -> list[str]:
        return veiled(sheet(share), WHOLE, GROUND, letters)

    def test_fades_pass(self):
        self.assertEqual(self.lies(ramp()), [])
        self.assertEqual(self.lies(ramp(left=130, right=55, foot=60)), [])
        self.assertEqual(self.lies(ramp(right=500)), [])

    def test_a_moon_in_the_band_of_a_fade(self):
        share = ramp(right=300)
        moon = share.copy()
        moon[80:140, 690:750] = 1
        self.assertTrue(self.lies(moon))
        y, x = np.mgrid[:500, :800]
        soft = np.maximum(share, np.clip(1.5 - np.hypot(x - 730, y - 250) / 40, 0, 1))
        self.assertIn("by itself", " ".join(self.lies(soft)))

    def test_a_dark_figure_in_the_band_of_a_fade(self):
        share = ramp(foot=200)
        share[330:420, 300:340] = 0
        self.assertIn("edge", " ".join(self.lies(share)))

    def test_a_wire_of_the_ground_colour_and_a_pale_moon_on_a_pale_ground(self):
        wire = ramp()
        wire[240:246] = 0
        self.assertIn("edge", " ".join(self.lies(wire)))
        pale, share = (241, 238, 234), ramp(right=300)
        page = np.array(pale) * (1 - share[..., None]) + np.array(SHEET) * share[..., None]
        page[80:140, 560:620] = (232, 230, 218)
        self.assertTrue(veiled(Image.fromarray(page.round().astype(np.uint8)), WHOLE, pale))

    def test_a_soft_shade_in_the_middle(self):
        y, x = np.mgrid[:500, :800]
        self.assertIn("by itself", " ".join(self.lies(1 - 0.9 * np.clip(1.4 - np.hypot(x - 400, y - 250) / 100, 0, 1))))

    def test_a_colour_that_is_not_the_ground(self):
        page = np.asarray(sheet(ramp())).copy()
        page[100:140, 100:140] = (120, 30, 30)
        self.assertTrue(any("isn't the page's ground" in fault for fault in veiled(Image.fromarray(page), WHOLE, GROUND)))

    def test_the_word_on_it_is_not_looked_at(self):
        page = np.asarray(sheet(ramp(left=130))).copy()
        page[200:260, 80:420] = 230
        self.assertEqual(veiled(Image.fromarray(page), WHOLE, GROUND, [(80, 200, 420, 260)]), [])
        self.assertTrue(veiled(Image.fromarray(page), WHOLE, GROUND))

    def test_a_photograph_that_is_not_there(self):
        self.assertTrue(veiled(sheet(ramp()), (900, 0, 1200, 500), GROUND))


class TheLight(unittest.TestCase):
    PLACE = (0.45, 0.3, 0.55, 0.7)   # 360 to 440 across, 150 to 350 down
    GLOW = spot(400, 250, 90, 160)

    def adds(self, glow, share=None, letters=()) -> list[str]:
        share = ramp(left=130, right=130) if share is None else share
        return glows(sheet(share), sheet(share, glow), WHOLE, self.PLACE, letters)

    def test_one_light_passes(self):
        self.assertEqual(self.adds(self.GLOW), [])
        self.assertEqual(self.adds(0.2 * self.GLOW), [])

    def test_cold_or_lower_is_found(self):
        self.assertIn("cold", self.adds(self.GLOW[..., ::-1])[0])
        self.assertTrue(any("goes down" in fault for fault in self.adds(self.GLOW - 0.5 * spot(100, 100, 60, 60), ramp())))

    def test_the_whole_photograph_that_brightens(self):
        self.assertTrue(any("more than its light" in fault for fault in self.adds(np.full((500, 800, 3), 26.0), ramp())))

    def test_a_sun_and_a_figure_in_the_light(self):
        y, x = np.mgrid[:500, :800]
        sun = np.where(np.hypot(x - 400, y - 250) < 30, 160, 0)[..., None] * np.array([1, 0.9, 0.6])
        self.assertTrue(any("edge" in fault for fault in self.adds(np.maximum(self.GLOW, sun))))
        figure = self.GLOW.copy()
        figure[200:300, 390:410] += 45
        self.assertTrue(any("edge" in fault for fault in self.adds(figure)))

    def test_a_second_light_near_by(self):
        self.assertIn("more than one place", " ".join(self.adds(self.GLOW + spot(560, 250, 40, 40), ramp())))

    def test_letters_that_light_up_with_it_are_not_looked_at(self):
        glow = self.GLOW.copy()
        glow[330:380, 200:360] += 150
        self.assertEqual(self.adds(glow, letters=[(200, 330, 360, 380)]), [])

    def test_a_word_across_the_light_makes_no_second_one(self):
        glow = self.GLOW.copy()
        glow[230:270, 100:700] = 0
        self.assertEqual(self.adds(glow, letters=[(100, 230, 700, 270)]), [])

    def test_a_light_that_the_page_does_not_show(self):
        self.assertEqual(self.adds(self.GLOW, letters=[WHOLE]), ["the light is not on the page"])


LAMP = (.3, 100 / 700, .6, 300 / 700)   # the window's place in the night below


class TheShadowsStay(unittest.TestCase):
    def night(self, more=0.0, lit=0.0):
        """A dark room with a window in it, and what the light adds to the room and to the window."""
        pixels = np.full((*SIZE[::-1], 3), 30.0) + more
        pixels[100:300, 300:600] = 180 + lit
        return Image.fromarray(pixels.round().astype(np.uint8))

    def test_a_window_that_brightens_in_a_dark_room(self):
        self.assertEqual(washed(self.night(), self.night(6, 40), PLACED, LAMP), [])

    def test_a_room_that_turns_milky(self):
        self.assertIn("shadows away: they brighten by 40", washed(self.night(), self.night(40, 5), PLACED, LAMP)[0])

    def test_a_photograph_without_shadows(self):
        self.assertEqual(washed(Image.new("RGB", SIZE, (200, 190, 180)), Image.new("RGB", SIZE, (230, 220, 200)), PLACED, LAMP), [])

    def test_the_dark_part_of_the_lit_thing_itself(self):
        dim, lit = self.night(), self.night()
        dim.paste((40, 30, 20), (300, 100, 600, 300))
        lit.paste((140, 110, 80), (300, 100, 600, 300))
        self.assertEqual(washed(dim, lit, PLACED, LAMP), [])


def test_a_thin_veil_over_the_whole_photograph_is_found_on_the_plain_sheet():
    ground = (12, 10, 8)
    thin = Image.new("RGB", (600, 400), tuple(round(of * .92 + under * .08) for of, under in zip(SHEET, ground)))
    assert any("a veil lies over the whole" in one for one in veiled(thin, (0, 0, 600, 400), ground))
    assert veiled(Image.new("RGB", (600, 400), SHEET), (0, 0, 600, 400), ground) == []
