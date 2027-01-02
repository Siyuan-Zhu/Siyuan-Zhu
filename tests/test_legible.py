"""What is written on a photograph gets a colour of it that can be read there, or the director hears which line is in the way."""
import copy
from dataclasses import replace

import numpy as np
from PIL import Image
import pytest

from src.site_publish.composition import Impossible
from src.site_publish.legible import WINDOWS, Palette, _in_the_window, _margin, crowded, settle, written
from src.site_publish.standing import _page
from src.site_publish.composition import read
from src.sound.composed_look import _least_lit, _mix
from src.sound.edition import contrast
from tests.test_composition import GAUDETE, SOTTO_VOCE

SPOTS = [(20, 24, 30), (235, 230, 220), (200, 120, 60), (120, 124, 130), (70, 74, 80)]   # what is somewhere in every one of these photographs


def photograph(top, foot) -> Image.Image:
    """The upper part in one colour and the lower in another, with a strip of other colours at the left edge."""
    pixels = np.zeros((800, 1200, 3), np.uint8)
    pixels[:480], pixels[480:] = top, foot
    for at, colour in enumerate(SPOTS):
        pixels[100 * at:100 * at + 60, :30] = colour
    return Image.fromarray(pixels)


def page(frame="window", sentence="word", ink="#777c82", **changes):
    file = copy.deepcopy(SOTTO_VOCE)
    file |= {"act": {"verb": "wait", "by": "place", "says": "It waits."}, "keep": [], "moves": {"kind": "nothing", "light": None}, "arrival": "photograph", "sentence": sentence,
             "frame": {"kind": frame, "focus": [.5, .5], "shows": None}, "word": {"place": "wall", "on": "the wall", "wide": [.3, .2, .7, .35], "phone": [.36, .2, .64, .3]}}
    file["colours"]["ground"]["is"], file["colours"]["ink"]["is"] = "#0c0d10", "#ebe6dc"
    if ink:
        file["colours"]["ink"]["is"] = ink
    return file | changes


def settled(file, picture):
    return settle(file, picture, 3.2, .63, 45)["colours"]


def test_a_colour_that_reads_stays():
    dark = photograph((18, 20, 26), (18, 20, 26))
    file = page(ink="#ebe6dc")
    assert settled(file, dark)["ink"]["is"] == "#ebe6dc"


def test_one_that_does_not_becomes_the_nearest_of_the_photograph_that_does():
    pale, file = photograph((200, 196, 190), (200, 196, 190)), page(ink="#666a70")
    file["colours"]["ground"]["is"], file["colours"]["accent"]["is"] = "#f0eee8", "#14181e"
    ink = settled(file, pale)["ink"]
    assert contrast(ink["is"], "#c8c4be") >= 4.5 and contrast(ink["is"], "#c8c4be") < 7 and ink["of"] == file["colours"]["ink"]["of"]   # it reads, and it's not the darkest
    assert file["colours"]["ink"]["is"] == "#666a70"                              # the asked file is left as it was


def test_a_sentence_on_a_pale_sky_and_a_dark_ground_want_two_inks():
    with pytest.raises(Impossible, match="the sentence under the word needs a dark one.*the page's ground needs a light one"):
        settled(page(), photograph((230, 226, 220), (18, 20, 26)))


def test_a_photograph_runs_out_into_the_ground_where_its_foot_cannot_be_read():
    pixels = np.asarray(photograph((40, 42, 46), (40, 42, 46))).copy()
    for at in range(0, 1200, 120):
        pixels[480:, at:at + 60] = 240
    striped, calm, file = Image.fromarray(pixels), photograph((40, 42, 46), (30, 32, 36)), page(sentence="bar", ink="#ebe6dc")
    assert settle(file, striped, 3.2, .63, 45)["frame"]["foot"] == "ground" and read(settle(file, striped, 3.2, .63, 45)).foot == "ground"
    assert "foot" not in settle(file, calm, 3.2, .63, 45)["frame"] and "foot" not in file["frame"]


def test_the_frame_with_a_strip_and_the_sentence_over_the_bar_leave_only_the_word_on_it():
    lines = written(read(page("paper", "bar")), 1.5, 3.2, .63, 45)
    assert {line.what for line in lines} == {"the word"} and {line.window for line in lines} >= {"a phone", "a computer"}


def test_what_stands_on_a_drawing_is_left_alone():
    assert written(read(copy.deepcopy(GAUDETE)), 1.5, 3.2, .63, 45) == []


def test_a_word_in_a_drawing_leads_on_a_phone_or_is_refused():
    file, sheet = copy.deepcopy(GAUDETE), photograph((40, 42, 46), (30, 32, 36))
    left, top, right, bottom = file["word"]["phone"]
    settle(file, sheet, 3.2, .63, 45)
    file["word"]["phone"] = [left, top, left + (right - left) / 4, bottom]
    with pytest.raises(Impossible, match="on a phone, the word is hardly larger than its sentence, and 55%"):
        settle(file, sheet, 3.2, .63, 45)


def test_a_small_photograph_is_looked_at_where_a_line_still_lies_on_it():
    file = copy.deepcopy(SOTTO_VOCE)
    lines = written(read(file), 1.5, 5.8, .63, 45)
    assert {line.what for line in lines} >= {"the word", "the bar"} and not [line for line in lines if line.window.startswith("a phone")]   # on a phone they all stand on the ground
    left, top, _, bottom = file["word"]["wide"]
    file["frame"]["shows"] = [left + .2, 0, 1, 1]
    fewer = written(read(file), 1.5, 5.8, .63, 45)
    assert all(line.box[0] >= left + .2 for line in fewer) and len(fewer) <= len(lines)   # what doesn't show has nothing standing on it


def test_a_colour_that_is_nowhere_in_the_photograph_becomes_one_that_is():
    """Also in a drawing, on which no line is reckoned, and before anything is refused for its contrast."""
    dark = photograph((18, 20, 26), (18, 20, 26))
    for file in (page(ink="#ffe0ff"), copy.deepcopy(SOTTO_VOCE)):
        file["colours"]["ground"]["is"], file["colours"]["accent"]["is"] = "#201420", "#201a2a"
        found = settled(file, dark)
        assert all(Palette(dark).has(colour["is"]) for colour in found.values())
        assert contrast(found["ink"]["is"], found["ground"]["is"]) >= 4.5 and contrast(found["accent"]["is"], found["ground"]["is"]) >= 3


def test_a_word_that_waits_for_its_light_can_be_read_before_it():
    grey = photograph((56, 58, 64), (18, 20, 26))
    still, lit = page(), page(moves={"kind": "light", "light": [.72, .2, .9, .5]}, arrival="light", act={"verb": "wait", "by": "light", "says": "It waits."})
    for file in (still, lit):
        file["colours"]["ground"]["is"], file["colours"]["word"]["is"] = "#14181e", "#c8783c"
    word = settled(lit, grey)["word"]["is"]
    before = _mix(word, "#14181e", _least_lit(word, "#14181e") / 100)
    assert contrast(before, "#383a40") >= 3 and contrast(word, "#383a40") > contrast(settled(still, grey)["word"]["is"], "#383a40")


def test_a_word_that_is_only_too_dim_hears_so():
    file = page(moves={"kind": "light", "light": [.72, .2, .9, .5]}, arrival="light", act={"verb": "wait", "by": "light", "says": "It waits."})
    with pytest.raises(Impossible, match="the word is dim until its light has come"):
        settled(file, photograph((96, 98, 104), (18, 20, 26)))
    assert settled(page(ink="#ebe6dc"), photograph((96, 98, 104), (18, 20, 26)))["word"]


def test_a_line_that_lies_on_a_thing_is_not_outweighed_by_the_others():
    """A pale thing begins where the second line of the sentence stands on a phone. The word and the first line lie over it."""
    pixels = np.asarray(photograph((30, 32, 38), (30, 32, 38))).copy()
    settled(page(), Image.fromarray(pixels))
    lines = [line for line in written(read(page()), 1.5, 3.2, .63, 45) if line.what == "the sentence under the word" and line.window == "a phone"]
    assert len(lines) >= 2 and lines[0].box[3] == pytest.approx(lines[1].box[1])
    left, top, right, bottom = lines[1].box
    pixels[round(top * 800):round(bottom * 800), round(left * 1200):round(right * 1200)] = 240
    with pytest.raises(Impossible, match="the sentence under the word"):
        settled(page(), Image.fromarray(pixels))


@pytest.mark.parametrize("sentence", ["word", "bar"])
def test_the_word_stays_in_every_window_when_the_photograph_loses_its_head(sentence):
    file = page(sentence=sentence)
    file["word"] |= {"wide": [.3, .02, .7, .12], "phone": [.36, .02, .64, .1]}
    for across, down in WINDOWS.values():
        lines = {what: box for what, _, _, box in _in_the_window(read(file), across, down, 1.5, 6.5, .7, 40)}
        assert lines["the word"][1] >= 22 and lines["the word"][3] < down


def test_over_a_strip_a_word_without_a_sentence_keeps_to_its_place():
    """The room under the word is for its sentence. Where that stands over the bar, a low place is no reason to climb onto what lies above it."""
    def middle(sentence):
        file = page("paper", sentence)
        file["word"] |= {"wide": [.6, .78, .9, .85], "phone": [.36, .78, .64, .85]}
        (_, _, _, (_, top, _, bottom)), (_, _, _, word), *_ = _in_the_window(read(file), 1440, 900, 1.5, 6.5, .7, 40)
        return ((word[1] + word[3]) / 2 - top) / (bottom - top)
    assert middle("bar") == pytest.approx(.815, abs=.005) and middle("word") < .8


def test_a_word_that_all_but_reaches_the_line_of_the_credits_stands_on_it():
    """As composed-where.css sets it: within a twentieth of the window the word moves onto that line, further off it keeps the place that the director gave it."""
    page = lambda left, right: _page("photograph", "paper", "bar", (left, .6, right, .7), (.1, .6, .5, .7))
    word = lambda left, right: next(box for what, _, _, box in _in_the_window(page(left, right), 1440, 900, 1.5, 4.7, .69, 10) if what == "the word")
    edge = .032 * 1440
    assert word(.75, .95)[2] == pytest.approx(1440 - edge)
    assert word(.06, .26)[0] == pytest.approx(edge)
    assert word(.4, .6)[0] == pytest.approx(.4 * 1440)


def test_a_word_where_the_photograph_runs_out_into_the_strip_has_to_read_on_the_ground_too():
    low, high = (written(_page("photograph", "paper", "bar", (.4, top, .6, top + .1), (.4, top, .8, top + .1)), 1.5, 4.7, .69, 10) for top in (.86, .5))
    assert any(line.fades for line in low) and not any(line.fades for line in high)


def test_a_photograph_begins_to_run_out_sooner_on_a_computer_than_on_a_phone():
    """As composed-where.css sets it (--run): over its last 28 parts in a hundred on a wide window, over its last sixth on an upright one."""
    share = {}
    paper = _page("photograph", "paper", "bar", (.4, .6, .6, .7), (.1, .6, .5, .7))
    for window, (across, down) in WINDOWS.items():
        (_, _, begins, _), *_ = _in_the_window(paper, across, down, 1.5, 4.7, .69, 10)
        share[window] = begins / (max(down, 360) - _margin(paper, across, down))
    assert [share[window] for window in ("a computer", "a large screen", "a tablet on its side")] == pytest.approx([.72] * 3)
    assert [share[window] for window in ("a phone", "a tablet")] == pytest.approx([5 / 6] * 2)


def test_a_word_with_a_column_of_its_own_reads_on_the_photograph_and_on_the_ground():
    """Seen on "Parvis": a dark word on the sky, and its sentence and its bar over the arches, because the word began far from the side to which the photograph runs out."""
    at = lambda left: page("side", ink=None, word={"place": "wall", "on": "the wall", "wide": [left, .3, left + .3, .4], "phone": [.36, .2, .64, .3]})
    near, far = (written(read(at(left)), 1.5, 3.2, .63, 45) for left in (.68, .3))
    assert {line.window for line in near} == {"a tablet on its side", "a computer", "a large screen"}   # elsewhere every line stands on the ground
    assert all(line.fades for line in near)
    bright = photograph((225, 222, 214), (225, 222, 214))
    with pytest.raises(Impossible, match="the ink has no color"):
        settle(at(.35), bright, 3.2, .63, 45)


@pytest.mark.parametrize("across, down, sign", [(1440, 900, 25.272), (1024, 768, 18), (844, 480, 17.1), (390, 844, 19.38)])
def test_the_play_sign_is_looked_at_as_large_as_the_page_sets_it(across, down, sign):
    """composed.css, --sign."""
    left, top, right, bottom = next(box for what, _, _, box in _in_the_window(read(page("window", ink=None)), across, down, 1.5, 3, .7, 40) if what == "the play sign")
    assert right - left == pytest.approx(sign) and bottom - top == pytest.approx(right - left)
    assert (top + bottom) / 2 == pytest.approx(down - (24 if across < down else max(20, .044 * down)) + 7 - 20), "in the middle of the bar's line"


def test_where_a_hand_opens_the_page_the_word_reads_on_all_that_comes_and_the_bar_on_the_ground():
    kept = {"touch": {"kind": "stay", "on": "the wall", "at": [.6, .1, 1, .7], "says": "Whoever stays sees more."}}
    word = {"place": "wall", "on": "the wall", "wide": [.68, .3, .98, .4], "phone": [.36, .2, .64, .3]}
    shut, opened = (written(read(page("side", ink=None, word=word, **more)), 1.5, 3.2, .63, 45) for more in ({}, kept))
    assert {"the bar", "the play sign"} <= {line.what for line in shut} and {line.what for line in opened} == {"the word", "the sentence under the word"}
    reach = lambda lines: max(line.box[2] for line in lines if line.what == "the word")
    assert reach(shut) == pytest.approx(.82) and reach(opened) > .9 and all(line.fades for line in opened)


def test_a_word_on_a_phone_is_wide_enough_or_stands_at_the_foot():
    dark = photograph((18, 20, 26), (18, 20, 26))
    small = {"place": "wall", "on": "the wall", "wide": [.3, .2, .7, .35], "phone": [.45, .2, .55, .3]}
    for frame in ("window", "paper"):
        with pytest.raises(Impossible, match="on a phone, the word is hardly larger"):
            settled(page(frame, word=small), dark)
        for stands in ("foot", "head"):
            beside = page(frame, word={**small, "phone": stands})
            assert settled(beside, dark)
            assert {line.window for line in written(read(beside), 1.5, 3.2, .63, 45)} == {"a tablet on its side", "a computer", "a large screen"}


def test_beside_the_photograph_on_a_phone_the_words_colour_need_not_read_on_the_ground():
    """On a computer it lies on a pale wall. On a phone the page takes the ink where that colour can't be read on the ground (composed-where.css, --beside)."""
    pale = photograph((205, 200, 192), (205, 200, 192))
    for stands in ("foot", "head"):
        file = page("paper", "bar", word={"place": "wall", "on": "the wall", "wide": [.3, .2, .7, .35], "phone": stands})
        file["colours"]["word"]["is"] = "#14181e"
        assert contrast(settled(file, pale)["word"]["is"], "#cdc8c0") >= 3


def test_a_phone_has_a_crop_of_its_own():
    """The word's place is dark where the wide window's crop puts it, and the phone's own crop moves it onto the pale half."""
    one, other = page(sentence="bar"), page(sentence="bar")
    other["frame"]["phone"] = [.9, .5]
    where = [next(line.box for line in written(read(file), 1.5, 3.2, .63, 45) if line.what == "the bar" and line.window == "a phone") for file in (one, other)]
    assert where[1][0] > where[0][0] + .1
    assert read(one).focus_phone == read(one).focus and read(other).focus == read(one).focus
    wide = [[line.box for line in written(read(file), 1.5, 3.2, .63, 45) if line.window == "a computer"] for file in (one, other)]
    assert wide[0] and wide[0] == wide[1]   # and a computer keeps its own


@pytest.mark.parametrize("share, takes", [(.52, False), (.58, True)])
def test_how_wide_a_word_has_to_be_on_a_phone(share, takes):
    """A window 844 high shows a photograph three to two 1,266 wide, and 390 of it at once."""
    half = share * 390 / 1266 / 2
    file, dark = page(word={"place": "wall", "on": "the wall", "wide": [.3, .2, .7, .35], "phone": [.5 - half, .2, .5 + half, .5]}), photograph((18, 20, 26), (18, 20, 26))
    if takes:
        assert settled(file, dark)
    else:
        with pytest.raises(Impossible, match="55% of the window"):
            settled(file, dark)


def test_the_credits_leave_the_foot_to_a_word_that_begins_far_to_the_right():
    def feet(left):
        file = page("window", "bar")
        file["word"]["wide"] = [left, .1, left + .3, .25]
        lines = {line.what: line.box for line in written(read(file), 1.5, 3.2, .63, 45) if line.window == "a computer"}
        return lines["the bar"], lines["the credits"]
    (bar, credits), (before, beside) = feet(.62), feet(.5)
    assert credits[2] < bar[0] and before[2] < beside[0], "the bar has the one foot, the credits the other"
    assert bar[2] - bar[0] > .18


def test_the_word_is_read_before_its_sentence_on_a_computer():
    dark = photograph((18, 20, 26), (18, 20, 26))
    file = page("paper", "bar", word={"place": "wall", "on": "the wall", "wide": [.3, .2, .42, .24], "phone": "foot"})
    with pytest.raises(Impossible, match="on a computer, the word is hardly larger than its sentence"):
        settled(file, dark)
    assert settled({**file, "word": {**file["word"], "wide": [.3, .2, .42, .27]}}, dark)


def test_an_upright_tablet_has_the_word_on_the_ground_whatever_its_place_on_a_phone():
    assert {line.window for line in written(read(page("paper", "bar")), 1.5, 3.2, .63, 45)} == {"a phone", "a tablet on its side", "a computer", "a large screen"}


def test_a_word_on_a_phone_stands_on_a_line_of_the_page_or_is_refused():
    def at(left):
        file = page()
        file["word"]["phone"] = [left, .2, left + .24, .3]
        return file
    dark = photograph((40, 42, 46), (30, 32, 36))
    for left in (.36, .4, .42):   # on the left edge, in the middle, on the right edge
        settle(at(left), dark, 3.2, .63, 45)
    for left in (.38, .41):
        with pytest.raises(Impossible, match="on neither"):
            settle(at(left), dark, 3.2, .63, 45)


def test_a_bar_that_would_lie_over_the_credits_is_told():
    """Beside a small photograph the word and its bar stand to the right of what they look at, unless a light to their left moves."""
    dark, right, left = photograph((18, 20, 26), (18, 20, 26)), [.78, .27, .99, .39], [0, .27, .21, .39]

    def small(place, moves="nothing", light=None):
        file = page("small", ink="#ebe6dc", moves={"kind": moves, "light": light})
        file["frame"]["focus"], file["word"]["wide"], file["word"]["phone"] = [.56, .4], place, "foot"
        file["colours"]["word"]["is"] = file["colours"]["accent"]["is"] = "#ebe6dc"
        return file | ({"arrival": "light", "act": {"verb": "glow", "by": "light", "says": "The lamp glows."}} if light else {})

    with pytest.raises(Impossible, match="on a tablet on its side, the bar lies over the credits, and a place for the word further to the left or a moving light to the left of the word is needed"):
        settled(small(right), dark)
    assert settled(small(left), dark) and settled(small(right, "light", [.4, .2, .5, .4]), dark)
    alone = _page("photograph", "small", "word", tuple(right), None)
    assert crowded(alone, 1.5, 3.2, .63, 45) and not crowded(replace(alone, picture="drawing"), 1.5, 3.2, .63, 45)   # where a drawing's lines stand isn't worked out here
