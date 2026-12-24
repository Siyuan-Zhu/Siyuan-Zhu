"""The night's file: what can be built is read, what can't be is refused with a sentence, and a page that a visitor has just seen is known."""
import copy
import itertools
import random
from types import SimpleNamespace
import unittest

from src.site_publish.composition import ARRIVALS, BARS, FRAMES, MOVES, PICTURES, PLACES, Impossible, Reason, only_covers, read, read_settled, repeats, resting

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
THE_ROOM = ("photograph", "side", "dark", "light", "line", "light")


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
        self.assertEqual(read(GAUDETE).parts, ("drawing", "window", "sky", "color", "line", "lines", "press", "on it"))
        self.assertEqual(read(SOTTO_VOCE).light, (0.425, 0.17, 0.475, 0.73))

    def test_the_word_has_a_reason_for_each_window(self):
        both = {"wide": "it ends at the tallest fir", "phone": "it begins over the lowest fir"}
        page = read(changed(GAUDETE, "word", "on", both))
        self.assertEqual((page.on, page.on_phone), tuple(both.values()))
        self.assertEqual((read(GAUDETE).on, read(GAUDETE).on_phone), ("the sky over the low firs", ""))   # a file with one line for both
        self.refused(changed(GAUDETE, "word", "on", {**both, "phone": None}), "word.on.phone says why there")
        self.refused(changed(GAUDETE, "word", "on", {**both, "phone": " "}), "the reason for the word's place on a phone")
        self.refused(changed(GAUDETE, "word", "on", {"wide": both["wide"]}), "word.on needs exactly: wide, phone")
        foot = changed(changed(GAUDETE, "word", "on", {**both, "phone": None}), "word", "phone", "foot")
        self.assertEqual(read(foot).on_phone, "")   # there the word stands with any picture

    def test_a_low_word_leaves_the_bar_no_room(self):
        low = [0.1, 0.7, 0.4, 0.78]
        for window in ("wide", "phone"):
            self.refused(changed(GAUDETE, "word", window, low), "the bar has no room")
            self.assertEqual(getattr(read(changed(changed(GAUDETE, "word", window, low), "frame", "kind", "paper")), window), tuple(low))
        self.refused(changed(SOTTO_VOCE, "word", "wide", low), "the bar has no room")
        read(changed(SOTTO_VOCE, "word", "phone", low))   # there a small photograph has the word under it

    def test_on_a_phone_the_word_may_stand_at_the_foot_of_a_photograph(self):
        page = read(changed(SOTTO_VOCE, "word", "phone", "foot"))
        self.assertEqual((page.phone, page.at_foot, page.wide), (None, True, read(SOTTO_VOCE).wide))
        self.assertFalse(read(SOTTO_VOCE).at_foot)
        for stands in ("foot", "head"):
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
        still = changed(changed(changed(SOTTO_VOCE, "moves", {"kind": "nothing", "light": None}), "arrival", "photograph"), "act", "by", "visitor")
        self.assertEqual(read(changed(SOTTO_VOCE, "touch", {**touch, "kind": "linger"})).touch, "linger")
        self.refused(changed(still, "touch", {**touch, "kind": "linger"}), "moves has to be light")
        asks = changed(still, "touch", {**touch, "kind": "sense"})
        self.assertEqual(read(asks | {"sense": "under the voice: said low"}).sense, "under the voice: said low")
        for wrong in (asks, still | {"sense": "under the voice"}):
            self.refused(wrong, "stands only with it")
        self.refused(asks | {"sense": "x" * 61}, "at most 60 letters")
        self.refused(changed(GAUDETE, "touch", {**touch, "kind": "sense"}) | {"sense": "rejoice, all of you"}, "over a photograph")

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

    def test_at_most_three_things_must_be_seen(self):
        self.refused(changed(GAUDETE, "keep", [[0, 0.9, 0.1, 1]] * 4), "at most 3")

    def test_a_page_with_another_fault_than_letters_on_a_thing_is_not_let_through(self):
        letters, other = Reason("the word", "moves onto thing 1 that must be seen", over=1), Reason("the bar", "can't be read")
        self.assertTrue(only_covers([letters, letters]))
        for wrong in ([], [other], [letters, other], [other, letters], [letters, "the bar can't be read"]):
            self.assertFalse(only_covers(wrong), wrong)

    def test_letters_may_lie_on_a_thing_when_the_file_says_why(self):
        with_a_reason = lambda over: {**GAUDETE, "keep": [[0, 0.9, 0.1, 1]], "word": {**GAUDETE["word"], "over": over}}
        self.assertEqual(read(GAUDETE).over, ())
        self.assertEqual(read(with_a_reason(None)).over, ())
        self.assertEqual(read(with_a_reason({"1": "only the dark end of the steps lies there"})).over, (1,))
        for wrong in ({"2": "there is no second thing"}, {"0": "nor one before the first"}, ["1"], {"1": ""}, {"1": None}):
            self.refused(with_a_reason(wrong), "why letters may lie there")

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

    def test_a_colour_is_six_digits_and_nothing_after_them(self):
        """It goes into the page's style as it stands."""
        for shade in ("#ffe8c8;}", "#ffe8c8\n", "red", "#fff", "#FFE8C8", "url(x)", 7, None):
            for part in ("ground", "ink", "accent", "word"):
                self.refused(changed(GAUDETE, "colours", part, "is", shade), "#rrggbb")


class Settled(unittest.TestCase):
    def test_a_settled_page_has_its_fingerprint(self):
        print_ = "a" * 64
        self.assertEqual(read_settled({"by": "director", "why": "settled", "files": print_})["by"], "director")
        self.assertEqual(read_settled({"by": "nobody", "why": "broken", "files": None})["why"], "broken")
        for by, why, files in (("nobody", "settled", print_), ("director", "no_time", None), ("director", "settled", None), ("nobody", "no_time", print_),
                               ("Ann", "settled", print_), ("person", "liked it", print_), ("director", "settled", "abc")):
            with self.assertRaises(Impossible, msg=(by, why)):
                read_settled({"by": by, "why": why, "files": files})


def pages(picture=PICTURES, frame=FRAMES, place=PLACES, moves=MOVES):
    """Every page of these parts that can be built, in the order of the lists: a lazy director takes the first that is let through."""
    for parts in itertools.product(picture, frame, place, moves, BARS, ARRIVALS):
        drawn, moved = parts[0] == "drawing", parts[3]
        if (moved == "strokes") == (parts[4] == "strokes") and moved != ("light" if drawn else "color") and parts[5] != ("photograph" if drawn else "lines") \
                and (parts[5] != "light" or moved == "light") and not (drawn and parts[1] == "small"):
            yield parts


def nights(offered, many=60) -> list:
    """What goes up when a director wants the first page of the list every night. Ends early when none is let through."""
    offered, up = list(offered), []
    while len(up) < many and (page := next((page for page in offered if not repeats(SimpleNamespace(parts=page), up[::-1])), None)):
        up.append(page)
    return up


class Repeats(unittest.TestCase):
    def after(self, page, *lately):
        return repeats(read(page), lately)

    def test_the_same_shape_rests_for_two_nights(self):
        other = ("drawing", "paper", "page", "nothing", "line", "word")
        self.assertIn("1 night ago again: the picture fills the window, with the word on it", self.after(GAUDETE, THE_ROOM))   # one drawn, one a photograph
        self.assertIn("2 nights ago", self.after(GAUDETE, other, THE_ROOM))
        self.assertIsNone(self.after(GAUDETE, other, other, THE_ROOM))
        self.assertIsNone(self.after(GAUDETE))

    def test_another_name_is_no_other_page(self):
        for place, bar, arrival in (("wall", "line", "word"), ("cloth", "loudness", "word")):
            self.assertTrue(self.after(GAUDETE, ("photograph", "window", place, "nothing", bar, arrival)))
        for frame in ("window", "side"):   # a word in the dark beside a photograph that fades is taken for one on a dark wall
            self.assertTrue(self.after(GAUDETE, ("photograph", frame, "page", "nothing", "line", "word")))
        self.assertIsNone(self.after(GAUDETE, ("photograph", "paper", "page", "nothing", "line", "word")))

    def test_the_same_thing_does_not_move_two_nights_running(self):
        lit = ("photograph", "paper", "page", "light", "line", "word")
        self.assertIn("light moves, as on", self.after(SOTTO_VOCE, lit))
        self.assertIsNone(self.after(SOTTO_VOCE, ("drawing", "paper", "page", "color", "line", "word"), lit))

    def test_a_whole_page_rests_for_five(self):
        page, other = read(SOTTO_VOCE).parts, ("drawing", "paper", "page", "nothing", "line", "word")
        self.assertIn("in all that a visitor remembers", self.after(SOTTO_VOCE, *[other] * 4, page))
        self.assertIsNone(self.after(SOTTO_VOCE, *[other] * 5, page))

    def test_a_touch_of_its_own_rests_for_three_nights_and_the_press_on_the_word_for_none(self):
        page = SimpleNamespace(parts=("photograph", "small", "wall", "nothing", "line", "word", "stay"))
        other = ("drawing", "paper", "page", "nothing", "line", "word", "press")
        self.assertIn("the visitor's hand does the same as on the page of 3 nights ago", repeats(page, [other, other, ("photograph", "paper", "page", "nothing", "line", "word", "stay")]))
        self.assertIsNone(repeats(page, [other, other, other, ("photograph", "paper", "page", "nothing", "line", "word", "stay")]))
        self.assertIsNone(repeats(SimpleNamespace(parts=other), [("photograph", "window", "page", "nothing", "line", "word", "press")]))
        self.assertEqual(resting([page.parts, other])["touches"], ["stay"])

    def test_on_a_phone_the_same_arrangement_does_not_come_two_nights_running(self):
        foot, head = (read(changed(SOTTO_VOCE, "word", "phone", stands)) for stands in ("foot", "head"))
        before = ("photograph", "paper", "table", "nothing", "line", "photograph", "press", "foot")
        self.assertIn("on a phone it's the page of 1 night ago again, with the word at the photograph's foot: head, or a wide place", repeats(foot, [before]))
        self.assertIsNone(repeats(head, [before]))
        self.assertIsNone(repeats(foot, [("photograph", "paper", "table", "nothing", "line", "photograph", "press")] + [before]))   # one night between them is enough, and a page from before had no such choice
        self.assertEqual(resting([before])["on a phone"], "the word at the photograph's foot")
        self.assertNotIn("on a phone", resting([before[:7]]))
        self.assertEqual(read(changed(changed(SOTTO_VOCE, "frame", {"kind": "side", "focus": [.4, .45], "shows": None}), "word", "phone", [.1, .6, .4, .66])).parts[-1], "foot")   # there it stands under the photograph by itself
        with self.assertRaises(ValueError):
            resting([before[:5]])

    def test_a_photograph_that_fades_has_its_words_beside_it_on_a_phone(self):
        before = ("photograph", "paper", "table", "nothing", "line", "photograph", "press", "foot")
        self.assertEqual(read(SOTTO_VOCE).on_a_phone, "foot")
        self.assertIn("on a phone it's", repeats(read(SOTTO_VOCE), [before]))
        over = changed(changed(SOTTO_VOCE, "word", "phone", [.1, .02, .9, .12]), "keep", [[.42, .17, .48, .6]])
        self.assertEqual(read(over).on_a_phone, "head")

    def test_a_night_with_one_frame_lets_its_shape_come_back_sooner(self):
        paper, other = ("photograph", "paper", "table", "nothing", "line", "photograph", "press"), ("photograph", "window", "dark", "nothing", "line", "photograph", "press")
        page = read(changed(changed(SOTTO_VOCE, "frame", {"kind": "paper", "focus": [.45, .45], "shows": None}), "word", "phone", "head"))
        self.assertIn("2 nights ago again", repeats(page, [other, paper]))
        self.assertIsNone(repeats(page, [other, paper], 1))
        self.assertIsNotNone(repeats(page, [paper, other], 1))
        self.assertEqual(resting([other, paper], 1)["shapes"], ["the picture fills the window, with the word on it (frame window or side)"])

    def test_what_the_director_is_told_is_what_is_refused(self):
        told = resting([THE_ROOM, read(SOTTO_VOCE).parts, read(GAUDETE).parts])
        self.assertEqual(told["shapes"], ["the picture fills the window, with the word on it (frame window or side)", "the picture stands small in the ground, with the word on it (frame small)"])
        beside = resting([("photograph", "small", "page", "light", "line", "photograph", "press")])["shapes"]
        self.assertEqual(beside, ["the picture stands small in the ground, with the word beside it"])   # the frame small is free, with the word on it
        self.assertEqual(told["what moves"], ["light moves"])
        self.assertEqual(told["shape, picture and what moves together"], ["the picture fills the window, with the word on it, a drawing, color moves"])

    def test_a_photograph_that_fills_the_window_is_never_there_two_nights_of_three(self):
        self.assertEqual(len(nights(pages(["photograph"], ["window", "side"], ["dark", "wall", "cloth"]))), 1)
        full = [page[1] in ("window", "side") for page in nights(pages())]
        self.assertTrue(all(sum(full[night:night + 3]) <= 1 for night in range(58)), full)

    def test_a_lazy_director_gets_sixty_different_enough_nights_and_is_never_stuck(self):
        for offered in ({}, {"moves": ["nothing", "strokes", "color"]}, {"place": ["page"]}, {"place": ["page"], "moves": ["nothing", "strokes", "color"]}, {"picture": ["photograph"]}):
            up = nights(pages(**offered))
            self.assertEqual(len(up), 60, offered)
            week = [tuple((page[0], page[1].replace("side", "window"), page[2] == "page" and page[1] not in ("window", "side"), page[3]) for page in up[night:night + 6]) for night in range(55)]
            self.assertTrue(all(len({page for page in six if page[3] != "nothing"}) == sum(page[3] != "nothing" for page in six) for six in week), offered)

    def test_some_page_is_left_after_any_last_nights(self):
        """The hardest night has no lit place and no quiet one, and the frames as they stand."""
        still, frames = ["nothing", "strokes", "color"], ["window", "small", "paper"]
        for offered in ({"frame": frames, "place": ["page"], "moves": still}, {"frame": frames, "place": ["dark"], "moves": still}, {"picture": ["photograph"], "frame": frames, "place": ["dark"]}):
            offered, lot = list(pages(**offered)), random.Random(5)
            for _ in range(40):
                lot.shuffle(offered)
                self.assertEqual(len(nights(offered, 30)), 30)


if __name__ == "__main__":
    unittest.main()
