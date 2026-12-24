"""The night's file: what can be built is read, and what can't be is refused with a sentence."""
import copy
import unittest

from src.site_publish.composition import Impossible, read

GAUDETE = {
    "act": {"verb": "come back", "by": "color", "says": "The evening's rose comes back into the wintry wood."},
    "picture": {"kind": "drawing", "starts": [0, 0.6, 1, 0.68]},
    "frame": {"kind": "window", "focus": [0.58, 0.5], "shows": None},
    "word": {"place": "sky", "on": "the sky over the low firs", "wide": [0.42, 0.16, 0.86, 0.37], "phone": [0.42, 0.18, 0.88, 0.35]}, "sentence": "bar",
    "moves": {"kind": "color", "light": None}, "bar": "line", "arrival": "lines", "keep": [[0.24, 0.08, 0.38, 0.62]],
    "colours": {"ground": {"is": "#170d0c", "of": "snow in shade"}, "ink": {"is": "#ebe4e4", "of": "snow"}, "accent": {"is": "#f09696", "of": "rose at the trees"},
                "word": {"is": "#170d0c", "of": "snow in shade"}},
    "icon": {"of": [0.24, 0.08, 0.38, 0.4], "finish": "color"}}
SOTTO_VOCE = {
    "act": {"verb": "invite", "by": "light", "says": "The open door lights the word."},
    "picture": {"kind": "photograph", "starts": None}, "frame": {"kind": "small", "focus": [0.45, 0.45], "shows": [0, 0, 0.64, 1]},
    "word": {"place": "dark", "on": "the wall left of the door", "wide": [0.1, 0.66, 0.42, 0.72], "phone": [0.1, 0.74, 0.9, 0.8]}, "sentence": "word",
    "moves": {"kind": "light", "light": [0.425, 0.17, 0.475, 0.73]}, "bar": "loudness", "arrival": "light", "keep": [[0.425, 0.17, 0.475, 0.73]],
    "colours": {"ground": {"is": "#010101", "of": "the dark room"}, "ink": {"is": "#d6c4b0", "of": "the door"}, "accent": {"is": "#dea664", "of": "its frame"},
                "word": {"is": "#ffe8c8", "of": "the light in the gap"}},
    "icon": {"of": [0.4, 0.15, 0.5, 0.75], "finish": "color"}}


def changed(night, *steps):
    """The night with one value changed: the way to it, and the value at the end."""
    night, *way, last, value = copy.deepcopy(night), *steps
    inner = night
    for step in way:
        inner = inner[step]
    inner[last] = value
    return night


class Read(unittest.TestCase):
    def refused(self, night, part: str):
        with self.assertRaises(Impossible) as caught:
            read(night)
        self.assertIn(part, str(caught.exception))

    def test_the_nights_composed_by_hand(self):
        page = read(GAUDETE)
        self.assertEqual((page.picture, page.frame, page.place, page.moves, page.bar, page.arrival, page.touch), ("drawing", "window", "sky", "color", "line", "lines", "press"))
        self.assertEqual(read(SOTTO_VOCE).light, (0.425, 0.17, 0.475, 0.73))

    def test_a_low_word_leaves_the_bar_no_room(self):
        low = [0.1, 0.7, 0.4, 0.78]
        for window in ("wide", "phone"):
            self.refused(changed(GAUDETE, "word", window, low), "the bar has no room")
            self.assertEqual(getattr(read(changed(changed(GAUDETE, "word", window, low), "frame", "kind", "paper")), window), tuple(low))
        self.refused(changed(SOTTO_VOCE, "word", "wide", low), "the bar has no room")
        read(changed(SOTTO_VOCE, "word", "phone", low))   # there a small photograph has the word under it

    def test_on_a_phone_the_word_may_stand_over_or_under_the_photograph(self):
        self.assertEqual(read(SOTTO_VOCE).stands, "on it")
        for stands in ("foot", "head"):
            page = read(changed(SOTTO_VOCE, "word", "phone", stands))
            self.assertEqual((page.phone, page.stands, page.wide), (None, stands, read(SOTTO_VOCE).wide))
            self.assertEqual(read(changed(GAUDETE, "word", "phone", stands)).stands, stands)   # a drawing stands whole there, without the word in its lines
            self.refused(changed(SOTTO_VOCE, "word", {"place": "page", "on": "the dark", "wide": None, "phone": stands}), "has no place")
        self.refused(changed(SOTTO_VOCE, "word", "phone", "middle"), "foot (at the photograph's foot) or head (above the photograph)")

    def test_a_phone_may_have_a_crop_of_its_own(self):
        self.assertEqual(read(SOTTO_VOCE).focus_phone, read(SOTTO_VOCE).focus)
        page = read(changed(SOTTO_VOCE, "frame", "phone", [.2, .6]))
        self.assertEqual((page.focus_phone, page.focus), ((.2, .6), read(SOTTO_VOCE).focus))
        for wrong in ([.2, 1.6], [.2], "left"):
            self.refused(changed(SOTTO_VOCE, "frame", "phone", wrong), "focus on a phone")

    def test_what_a_hand_can_do(self):
        stay = {"kind": "stay", "on": "the dark room", "at": None, "says": "Whoever waits at the door sees the room."}
        page = read(changed(SOTTO_VOCE, "touch", stay))
        self.assertEqual((page.touch, page.touched, page.at), ("stay", "the dark room", None))
        self.assertEqual(read(SOTTO_VOCE).touch, "press")   # a file from before there was a choice
        self.refused(changed(SOTTO_VOCE, "touch", {**stay, "kind": "shake"}), "touch is one of")
        self.refused(changed(SOTTO_VOCE, "touch", {**stay, "kind": "press"}), "needs no reason")
        self.refused(changed(SOTTO_VOCE, "touch", {**stay, "says": ""}), "what the touch has to do with this night")
        self.refused(changed(SOTTO_VOCE, "touch", {**stay, "at": [0.7, 0.1, 0.9, 0.3]}), "outside the part that shows")
        self.refused(changed(GAUDETE, "touch", stay), "opens what the page hides")

    def test_a_touch_that_the_night_cannot_carry(self):
        touch = {"kind": "stay", "on": "the dark room", "at": None, "says": "Whoever waits sees it."}
        whole = changed(changed(changed(SOTTO_VOCE, "frame", {"kind": "window", "focus": [0.45, 0.45], "shows": None}), "word", "phone", [0.1, 0.5, 0.4, 0.56]), "keep", [])
        self.refused(changed(whole, "touch", touch), "opens what the page hides")   # nothing is hidden there
        self.assertEqual(read(changed(changed(whole, "frame", "foot", "ground"), "touch", touch)).touch, "stay")
        for kind in ("linger", "again", "hour"):
            self.assertEqual(read(changed(SOTTO_VOCE, "touch", {**touch, "kind": kind})).touch, kind)
            still = changed(changed(changed(SOTTO_VOCE, "moves", {"kind": "nothing", "light": None}), "arrival", "photograph"), "act", "by", "visitor")
            self.refused(changed(still, "touch", {**touch, "kind": kind}), "moves has to be light")

    def test_the_photograph_takes_no_colour(self):
        self.refused(changed(changed(GAUDETE, "picture", "kind", "photograph"), "arrival", "word"), "as it was taken")

    def test_what_belongs_to_the_other_kind_of_picture(self):
        light = changed(changed(changed(GAUDETE, "moves", {"kind": "light", "light": [0.1, 0.1, 0.2, 0.2]}), "picture", "starts", None), "act", "by", "light")
        self.refused(light, "belongs to the photograph")
        self.refused(changed(SOTTO_VOCE, "arrival", "lines"), "lines come first")
        self.refused(changed(GAUDETE, "arrival", "photograph"), "lines come first")
        self.refused(changed(GAUDETE, "arrival", "light"), "only where a light is named")
        self.refused(changed(GAUDETE, "frame", "kind", "small"), "never stands small")

    def test_a_word_on_the_page_is_read_on_the_ground(self):
        beside = changed(SOTTO_VOCE, "word", {"place": "page", "on": "the dark that goes on", "wide": None, "phone": None})
        self.assertIsNone(read(beside).wide)
        self.refused(changed(beside, "colours", "word", "is", "#1a1410"), "the word can't be read")

    def test_a_part_of_the_photograph_that_shows(self):
        self.assertEqual(read(SOTTO_VOCE).shows, (0, 0, 0.64, 1))
        self.assertIsNone(read(changed(SOTTO_VOCE, "frame", "shows", None)).shows)
        self.refused(changed(GAUDETE, "frame", "shows", [0, 0, 0.9, 1]), "only a frame that fades (side or small)")
        for part in ([0.43, 0, 1, 1], [0, 0.18, 1, 1], [0, 0, 0.47, 1], [0, 0, 1, 0.72]):   # the door is 0.425, 0.17, 0.475, 0.73
            self.refused(changed(SOTTO_VOCE, "frame", "shows", part), "outside the part that shows")
        self.refused(changed(changed(SOTTO_VOCE, "keep", []), "frame", "shows", [0, 0, 0.47, 1]), "outside the part that shows")   # the light alone

    def test_a_place_may_touch_what_must_be_seen_by_a_hair(self):
        left, top, right, bottom = GAUDETE["word"]["wide"]
        for much, touches in ((0.015, False), (0.03, True)):
            beside = changed(GAUDETE, "keep", [[left - 0.15, top, left + much, bottom]])
            self.refused(beside, "something that must be seen") if touches else self.assertTrue(read(beside))
        self.refused(changed(GAUDETE, "keep", [[left + 0.1, top + 0.05, left + 0.12, top + 0.06]]), "something that must be seen")   # a small thing under the word

    def test_at_most_four_things_must_be_seen(self):
        self.refused(changed(GAUDETE, "keep", [[0, 0.9, 0.1, 1]] * 5), "at most four")

    def test_a_part_that_is_not_on_offer(self):
        for way in (("bar", "ring"), ("sentence", "beside"), ("arrival", "blur"), ("word", "place", "gate"), ("frame", "kind", "tilted"), ("moves", "kind", "everything")):
            with self.assertRaises(Impossible):
                read(changed(GAUDETE, *way))

    def test_a_wish_beside_the_parts(self):
        self.refused({**GAUDETE, "filter": "sepia"}, "exactly")

    def test_the_word_keeps_off_what_must_be_seen(self):
        self.refused(changed(GAUDETE, "word", "wide", [0.3, 0.1, 0.8, 0.3]), "on a wide window")
        self.refused(changed(GAUDETE, "word", "phone", [0.3, 0.1, 0.8, 0.3]), "on a phone window")

    def test_what_does_the_act_has_to_move(self):
        self.refused(changed(GAUDETE, "act", "by", "light"), "has to move")

    def test_strokes_are_bar_and_movement(self):
        self.refused(changed(GAUDETE, "bar", "strokes"), "both or neither")

    def test_a_colour_without_a_thing_and_one_that_cannot_be_read(self):
        self.refused(changed(GAUDETE, "colours", "accent", "of", " "), "comes from")
        self.refused(changed(GAUDETE, "colours", "ink", "is", "#3a2a28"), "can't be read")

    def test_a_colour_is_six_digits_and_nothing_after_them(self):
        """It goes into the page's style as it stands."""
        for shade in ("#ffe8c8;}", "#ffe8c8\n", "red", "#fff", "#FFE8C8", "url(x)", 7, None):
            for part in ("ground", "ink", "accent", "word"):
                self.refused(changed(GAUDETE, "colours", part, "is", shade), "#rrggbb")

    def test_places_that_are_none(self):
        for value in ([0.4, 0.2, 0.3, 0.4], [0, 0, 1], [0, 0, 1, 1.2], [0, 0, 1, float("nan")], [0, 0, 1, True], "sky", None):
            with self.assertRaises(Impossible, msg=value):
                read(changed(GAUDETE, "word", "wide", value))

    def test_a_light_needs_its_place(self):
        self.refused(changed(SOTTO_VOCE, "moves", "light", None), "is missing")

    def test_anything_else_is_refused_and_not_a_crash(self):
        for data in (None, [], "", 3, {}, {"act": None}):
            with self.assertRaises(Impossible):
                read(data)
        for name in GAUDETE:
            for value in (None, [], "x", 7, {"kind": []}):
                with self.assertRaises(Impossible, msg=f"{name}: {value}"):
                    read(changed(GAUDETE, name, value) if name != "keep" or value != [] else {})


if __name__ == "__main__":
    unittest.main()
