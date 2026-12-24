"""What can stand on a photograph is told before anybody composes. All of it has to be true, and settle is the judge."""
import numpy as np
from PIL import Image
import pytest

from src.site_publish.composition import Impossible
from src.site_publish.legible import settle
from src.site_publish.quiet import Place
from src.site_publish.standing import Stand, can_stand, ideas, lights_up, not_told, told
from tests.test_legible import page, photograph

FACE = 3.2, .63, 20   # how wide and how high the word is at size 1, and the letters of the sentence


def takes(picture, frame, sentence, place, focus, ground, phone="foot", keep=(), light=None):
    file = page(frame, sentence)
    ink = "#ece8e2" if ground == "dark" else "#18191e"
    for name, colour in (("ground", "#18191e" if ground == "dark" else "#ece8e2"), ("ink", ink), ("accent", ink), ("word", ink)):
        file["colours"][name]["is"] = colour
    file["word"] |= {"wide": list(place), "phone": phone}
    file["frame"] |= {"focus": [focus, .5] if frame == "small" else [.5, focus], "phone": None}
    file |= {"keep": [list(part) for part in keep], "moves": {"kind": "light" if light else "nothing", "light": light}}
    try:
        return bool(settle(file, picture, *FACE))
    except Impossible:
        return False


def named(ink="light", **boxes):
    return {name: Place(box, ink, 0) for name, box in boxes.items()}


def restless():
    """Dark at the left with a pale strip of stripes, which a window that cuts off the top brings under the word, and gray at the right."""
    pixels = np.asarray(photograph((24, 26, 30), (236, 232, 226))).copy()
    pixels[:, 700:] = (90, 88, 84)
    for column in range(4):
        pixels[180:300, :700][:, column::16] = (240, 240, 236)
    return Image.fromarray(pixels)


@pytest.mark.parametrize("frame", ["window", "side", "paper", "small"])
def test_all_that_is_told_is_taken_and_what_is_left_out_holds_for_no_cut(frame):
    picture, places = restless(), {"a": (.1, .1, .4, .2), "b": (.62, .3, .9, .4)}
    said = can_stand(picture, named(**places), {}, (), None, *FACE).get("photograph", {}).get(frame, {})
    for name, box in places.items():
        for where, sentence in (("over the bar", "bar"), ("under the word", "word")):
            found = said.get(name, {}).get(where, ())
            for one in found:
                for least, most in one.focus or ((0, 1000),):
                    for cut, ground in ((cut, ground) for cut in np.linspace(least, most, 4) / 1000 for ground in ([one.ground] if one.ground else ["dark", "light"])):
                        for tall in (.56, 1.) if frame == "small" else (None,):
                            assert takes(picture, frame, sentence, box, float(cut), ground, keep=[(0, 0, .02, tall)] if tall else ()), (name, where, cut, ground, tall)
            if not found and frame != "small":
                assert not any(takes(picture, frame, sentence, box, cut, ground) for cut in (0, .33, .66, 1) for ground in ("dark", "light")), (name, where)


def test_a_cut_that_brings_stripes_under_the_word_is_named():
    said = can_stand(restless(), named(a=(.1, .1, .4, .2)), {}, (), None, *FACE)["photograph"]
    assert any(one.focus and one.focus[-1][1] < 1000 for ways in said["window"].values() for found in ways.values() for one in found)


def test_the_word_has_one_color_for_every_window():
    """The upper part is dark, the lower one pale, and there is nothing between: the word can't stand on one on a computer and on the other on a phone."""
    pixels = np.full((800, 1200, 3), 12, np.uint8)
    pixels[500:] = 248
    places = {"a": (.3, .2, .7, .3), "b": (.3, .63, .7, .73)}
    said = can_stand(Image.fromarray(pixels), named(**places), named(**places), (), None, *FACE)
    assert set(said) == {"photograph"}
    for one, other in ("ab", "ba"):
        assert all(one in found.phone and other not in found.phone and found.phone[-2:] == ("foot", "head") for found in said["photograph"]["window"][one]["over the bar"])


def test_a_drawing_is_told_apart_and_a_small_word_isnt():
    dark, places = photograph((18, 20, 26), (18, 20, 26)), {"a": (.3, .2, .7, .35), "b": (.45, .2, .55, .3), "c": (.3, .8, .7, .9)}
    dark.paste((240, 238, 230), (0, 780, 1200, 800))   # something light, so that there is an ink
    places = named(**places)
    said = can_stand(dark, places, places, (), "dark", *FACE)
    assert set(said["drawing"]) == {"window", "paper"}
    assert said["drawing"]["window"]["a"]["over the bar"] == [Stand(("a", "foot", "head"))]   # b is too narrow there, c too low
    assert "c" not in said["photograph"]["window"] and "c" in said["photograph"]["paper"]
    assert all(one.phone == ("foot", "head") for one in said["photograph"]["side"]["a"]["over the bar"])   # beside a photograph that fades no letter changes anything there
    assert "drawing" not in can_stand(dark, places, places, (), "pale", *FACE)   # its word would be dark, in the middle of dark lines


def test_a_light_that_would_leave_the_word_too_dim_may_not_move():
    """A middling gray: at its full color the word reads on it, and as dim as it is before the light has come it doesn't."""
    picture, light = photograph((90, 90, 90), (90, 90, 90)), (.8, .1, .9, .3)
    [one] = [one for one in can_stand(picture, named(a=(.3, .2, .7, .35)), {}, (light,), None, *FACE)["photograph"]["paper"]["a"]["over the bar"] if one.ground == "dark"]
    assert (one.still, one.lights, one.barred) == (True, (), (1,)) and one.told("paper").endswith("no light moves")
    assert takes(picture, "paper", "bar", (.3, .2, .7, .35), .5, "dark") and not takes(picture, "paper", "bar", (.3, .2, .7, .35), .5, "dark", light=light)


def test_how_it_is_told():
    stands = {"photograph": {"small": {"a": {"over the bar": [Stand(("foot", "head"), ((0, 250), (650, 1000)), "dark", False, (1, 2), (3,)), Stand(("foot", "head"), (), "light", True, (3,), (1, 2))]}},
                             "window": {"a": {"over the bar": [Stand(("a", "foot"), ((0, 0),))]}}}}
    assert told(stands)["photograph"]["small"]["a"]["over the bar"] == ("on a dark ground: foot, head; frame.focus 0 to 250 or 650 to 1000 from the left; only when light 1 or 2 moves"
                                                                        " / on a light ground: foot, head; no light but 3 moves")
    assert told(stands)["photograph"]["window"]["a"]["over the bar"] == "a, foot; frame.focus 0 from the top"


def test_the_ideas_that_a_photograph_leaves():
    only_light = {"photograph": {"small": {"a": {"over the bar": [Stand(("foot",), (), "dark", False, (1,))]}}}, "drawing": {"paper": {"a": {"over the bar": [Stand(("foot",))]}}}}
    assert ideas(only_light) == {("photograph", "small", "light"), ("drawing", "paper", "color")}   # in a drawing the color comes, and nothing else


def test_a_refused_page_hears_what_it_took_that_is_not_in_the_list():
    stands = {"photograph": {"paper": {"c": {"over the bar": [Stand(("a", "foot"), (), "dark"), Stand(("b", "foot"), (), "light")]}}}}
    page = lambda picture="photograph", frame="paper", wide="c", phone="d", sentence="bar": {"picture": {"kind": picture}, "frame": {"kind": frame}, "word": {"wide": wide, "phone": phone}, "sentence": sentence}
    assert not_told(stands, page()) == "with c in the frame paper and the sentence over the bar the list has on a phone only a, foot, b, and you took d"
    assert not_told(stands, page(phone="foot")) == "" and "only a, b, and you took foot" in not_told(stands, page(phone="foot"), "foot")
    assert not_told(stands, page(sentence="word")) == "the list has no place c for a photograph in the frame paper with the sentence under the word"
    assert not_told(stands, page(wide=["c"])) == not_told(stands, page(picture="drawing")) == not_told(stands, {}) == ""


def test_a_place_whose_bar_has_no_room_is_not_listed_unless_a_light_makes_room():
    dark, right, light = photograph((18, 20, 26), (18, 20, 26)), {"a": (.72, .3, .98, .42)}, (.3, .2, .4, .4)
    without, with_one = (can_stand(dark, named(**right), {}, lights, None, *FACE)["photograph"].get("small", {}) for lights in ((), (light,)))
    assert all(one.focus and one.focus[0][0] > 500 for ways in without.values() for found in ways.values() for one in found)   # only cuts that move the photograph to the left
    assert any(one.lights == (1,) and one.focus[0][0] <= 500 for ways in with_one.values() for found in ways.values() for one in found)


@pytest.mark.parametrize("pale, seen", [(236, True), (150, False)])
def test_a_word_on_the_ground_of_a_phone_lights_up_only_where_a_color_is_much_stronger_than_the_ground(pale, seen):
    """At 150 the paler half has about 6 to 1 on the darker one: it can be read, and hardly more."""
    picture = Image.new("RGB", (600, 400), (24, 26, 30))
    picture.paste((pale, pale, pale), (0, 0, 600, 200))
    assert lights_up(picture) == {"dark": seen, "light": seen}
