"""What stops a finished page is told before it is built."""
import copy
from dataclasses import replace
import io
from types import SimpleNamespace

import numpy as np
from PIL import Image
import pytest

from src.site_publish import legible, night_facts
from src.site_publish.composition import Impossible, read
from src.site_publish.foretold import Drawn, Foretold, Sheet, covering, outside
from src.site_publish.legible import _light
from src.site_publish.measure import AMONG, ends
from src.sound import engrave
from src.sound.artwork import Painter
from src.sound.drawn import Layout, Lettering
from src.sound.edition import contrast, read_night
from src.sound.scene import LARGE_CONTRAST
from tests import listen_records

PALE, DARK = "#efe8da", "#1a1512"
SKY, FIELD = [.3, .08, .7, .24], [.3, .5, .7, .62]


def photograph(above: tuple[int, int, int], below: tuple[int, int, int], size=(1200, 800)) -> bytes:
    """A sky over a field, with a soft edge between them and a slow swell that keeps the lines apart."""
    down, across = np.mgrid[0:size[1], 0:size[0]]
    part = np.clip((down / size[1] - .38) / .08, 0, 1)[..., None]
    swell = 1 + .06 * np.sin(across / 90 + down / 130)[..., None]
    out = io.BytesIO()
    Image.fromarray(((np.array(above) * (1 - part) + np.array(below) * part) * swell).clip(0, 255).astype(np.uint8)).save(out, "PNG")
    return out.getvalue()


WASH = photograph((238, 247, 248), (20, 70, 84))      # light over dark: its lines are the dark, and the field is full of them
DUSK = photograph((12, 14, 26), (200, 130, 70))       # dark over light: its lines are the light, so the field is full of them
NIGHT = read_night(listen_records.night())


def drawn(place=SKY, sentence="bar", word=PALE, ground=DARK, ink=PALE, keep=()):
    return {"act": {"verb": "glow", "by": "color", "says": "The field glows."}, "picture": {"kind": "drawing", "starts": [.3, .5, .7, .62]},
            "frame": {"kind": "window", "focus": [.5, .5], "phone": None, "shows": None}, "word": {"place": "sky", "on": "the sky", "wide": place, "phone": place}, "sentence": sentence,
            "moves": {"kind": "color", "light": None}, "bar": "line", "arrival": "lines", "keep": [list(part) for part in keep],
            "colours": {name: {"is": colour, "of": "the field"} for name, colour in (("ground", ground), ("ink", ink), ("accent", ink), ("word", word))},
            "icon": {"of": [.3, .3, .7, .7], "finish": "color"}}


@pytest.fixture(scope="module")
def dusk():
    return Foretold(NIGHT, DUSK)


def test_a_drawn_word_that_can_be_read_keeps_its_colour(dusk):
    file = drawn(SKY)
    assert dusk.settle(file) == file


def test_a_drawn_word_over_dense_lines_keeps_its_colour_because_they_grow_thin_round_it(dusk):
    file = drawn(FIELD)
    assert dusk.settle(file) == file
    page = Drawn(NIGHT, read(file), dusk._drawing(PALE))
    for thin, strong in zip(*(page._shine("wide", way) for way in (False, True))):
        assert np.median(thin) < np.median(strong) / 2
    file["word"]["phone"] = "foot"
    assert dusk.settle(file) == file


def test_a_word_already_cut_out_of_the_lines_stays_so(dusk):
    file = drawn(FIELD, word=DARK)
    assert dusk.settle(file) == file


TEAL = dict(ground="#eef7f8", ink="#1b4a5a", word="#1d5f69")
EDGE = [.3, .35, .7, .51]


def test_a_dark_word_over_an_edge_in_a_pale_drawing_keeps_its_colour():
    file = drawn(EDGE, **TEAL)
    assert Foretold(NIGHT, WASH).settle(file) == file


def test_a_drawing_that_has_no_colour_to_give_is_not_offered_as_one():
    with pytest.raises(Impossible, match="nobody would see the color come"):
        Foretold(NIGHT, photograph((30, 30, 30), (150, 150, 150))).settle(drawn(SKY, ink="#969696", word=PALE))


def on_a_photograph(file):
    return file | {"picture": {"kind": "photograph", "starts": None}, "moves": {"kind": "nothing", "light": None}, "arrival": "photograph", "act": {**file["act"], "by": "place"}}


@pytest.mark.parametrize("frame, part, told", [
    ("window", (.8, .3, .98, .7), None), ("side", (.8, .3, .98, .7), "on a computer"), ("side", (.4, .3, .6, .7), None),
    ("window", (.4, .9, .6, .98), "on a large screen"), ("window", (.4, .8, .6, .95), None), ("paper", (.4, .8, .6, .95), "on a computer")])
@pytest.mark.parametrize("picture", ["photograph", "drawing"])
def test_a_thing_that_a_wide_window_cuts_off_is_told(frame, part, told, picture):
    """The frame side pushes the photograph away from the word at its left, a flat window cuts it at the foot, and so does the strip of the frame paper."""
    if (frame, picture) == ("side", "drawing"):
        pytest.skip("a drawing never fades to one side")
    file = drawn([.05, .4, .35, .5], keep=[part])
    file["frame"] |= {"kind": frame, "phone": [(part[0] + part[2]) / 2, .5]}   # a phone keeps it in view
    why = outside(read(on_a_photograph(file) if picture == "photograph" else file), 1.5, 3.2, .63, .2, 45)
    assert told in [f"on {one.window}" for one in why] if told else why == []


@pytest.mark.parametrize("focus, stands, told", [(.5, None, None), (.95, None, "on a phone"), (.95, "foot", "on a phone"), (.12, "foot", None), (.12, "head", None)])
@pytest.mark.parametrize("picture", ["photograph", "drawing"])
def test_a_phone_may_cut_a_thing_but_leaves_a_quarter_of_it(focus, stands, told, picture):
    """A phone shows a third of the photograph's width: with the cut at the other side nothing is left of what stands at the left."""
    file = drawn([.45, .05, .8, .2], keep=[(.05, .3, .25, .6)])
    file["frame"]["phone"] = [focus, .5]
    if stands:
        file["word"]["phone"] = stands
    elif focus < .9:
        file["keep"] = [[.35, .3, .6, .6]]
    why = outside(read(on_a_photograph(file) if picture == "photograph" else file), 1.5, 3.2, .63, .2, 45)
    assert (told, "25%") in [(f"on {one.window}", one.needed) for one in why] if told else why == []


def test_the_page_of_a_photograph_hears_only_of_what_is_cut_off(dusk):
    file = drawn(FIELD)
    file = on_a_photograph(file)
    assert dusk.settle(file) == file


def test_a_night_asks_it_about_every_page_and_shares_its_drawings():
    drawings = {}
    fit = night_facts.fit(NIGHT, photograph((238, 247, 248), (70, 110, 120)), drawings)
    for place in (EDGE, SKY):
        fit(drawn(place, ground="#eef7f8", ink="#466e78", word="#466e78"))
    assert len(drawings) == 1


def test_a_drawing_is_made_once_for_each_ink(dusk, monkeypatch):
    dusk.settle(drawn(SKY))
    monkeypatch.setattr(engrave, "draw_photograph", lambda *given, **more: pytest.fail("drawn again"))
    dusk.settle(drawn(FIELD))


def test_a_photograph_that_makes_no_lines_is_tried_once(monkeypatch):
    tried = []

    def none(*given, **more):
        tried.append(more)
        raise engrave.NoDrawing("one_tone")
    monkeypatch.setattr(engrave, "draw_photograph", none)
    night = Foretold(NIGHT, DUSK)
    for _ in range(2):
        with pytest.raises(Impossible, match="its light and dark make no lines"):
            night.settle(drawn(SKY))
    assert len(tried) == 1


def test_what_it_cannot_work_out_is_left_to_the_finished_page(monkeypatch, capsys):
    monkeypatch.setattr(Foretold, "settle", lambda self, file: 1 / 0)
    file = on_a_photograph(drawn(SKY))
    assert night_facts.fit(NIGHT, DUSK)(file)["word"] == file["word"] and "ZeroDivisionError" in capsys.readouterr().err


def test_a_word_that_a_phone_would_move_onto_what_must_be_seen_is_told(dusk):
    """The phone shows the left side of the sheet, so the word moves there with it, onto a thing that its own place keeps off."""
    file = drawn(SKY, keep=[(.03, .05, .24, .35)])
    file["frame"]["phone"] = [.135, .5]
    with pytest.raises(Impossible, match="on a phone, the word has no room where it was put, and moves onto thing 1 that must be seen"):
        dusk.settle(file)
    file["word"]["over"] = {"1": "only the dark end of the wall lies there"}
    assert dusk.settle(file)["word"] == file["word"]
    file["word"]["over"], file["word"]["phone"] = None, "foot"   # on the ground it is off the picture
    assert dusk.settle(file)["word"] == file["word"]


@pytest.mark.parametrize("where, line, thing", [("word", "the sentence under the word", (.35, .262, .5, .45)), ("bar", "the sentence over the bar", (.35, .5, .5, .81))])
def test_a_sentence_that_comes_to_lie_on_what_must_be_seen_is_told_too(where, line, thing):
    """On a computer the one stands from .240 to .274 of this photograph's height, the other from .801 to .835. Each is touched by a hundredth, which the word's place would be let off."""
    file = {**on_a_photograph(drawn(SKY)), "sentence": where, "keep": [[.8, .4, .9, .5], list(thing)]}
    _, width, cap = Lettering.of(NIGHT).places(1)
    told = lambda: [one for one in covering(read(file), NIGHT, width, cap) if one.window == "a computer"]
    assert [(one.part, one.over) for one in told()] == [(line, 2)] and "thing 2 that must be seen" in told()[0].what
    file["word"]["over"] = {"1": "this is about another thing"}
    assert len(told()) == 1
    file["word"]["over"] = {"2": "nothing but floor"}
    assert told() == []


def test_what_the_builder_would_refuse_without_a_browser_is_told_with_the_rest(dusk):
    cut = drawn(SKY, keep=[(.03, .3, .16, .5)])
    pale = drawn(SKY, ground="#f5ebe0", ink="#5a3010", word="#5a3010", keep=[(.03, .3, .16, .5)])
    for file, more in ((cut | {"arrival": "word"}, "the lines come first"), (pale, "would be a negative of its photograph")):
        with pytest.raises(Impossible) as refused:
            dusk.settle(file)
        assert more in str(refused.value) and "thing 1 that must be seen" in str(refused.value)
    with pytest.raises(Impossible, match="isn't three wide by two high"):
        Foretold(NIGHT, photograph((12, 14, 26), (200, 130, 70), (900, 900))).settle(drawn(SKY))


def test_only_the_colour_moves_in_a_drawing_that_has_a_piece(dusk):
    still = drawn(SKY)
    still |= {"picture": {"kind": "drawing", "starts": None}, "moves": {"kind": "nothing", "light": None}, "act": {**still["act"], "by": "place"}}
    with pytest.raises(Impossible, match="take color for what moves"):
        dusk.settle(still)
    assert Foretold(replace(NIGHT, piece=None), DUSK, dusk.drawings).settle(still) == still


def test_a_night_without_a_piece_needs_no_colour_unless_the_page_lets_it_come():
    grey = photograph((30, 30, 30), (150, 150, 150))
    file, silent = drawn(SKY, ink="#969696", word=PALE), Foretold(replace(NIGHT, piece=None), grey)
    with pytest.raises(Impossible, match="nobody would see the color come"):
        silent.settle(file)
    still = file | {"picture": {"kind": "drawing", "starts": None}, "moves": {"kind": "nothing", "light": None}, "act": {**file["act"], "by": "place"}}
    assert silent.settle(still) == still


# Where the lines lie and how strong they are, worked out by hand from composed-where.css and composed.js


def page_of(night=NIGHT, frame="window", focus=(.5, .5), phone=None, **more):
    file = drawn(SKY, **more)
    file["frame"] |= {"kind": frame, "focus": list(focus), "phone": phone and list(phone)}
    return Drawn(night, read(file), SimpleNamespace(raw=b"", ground="night"))


LOW = Layout("left free", "", x=400, base=500, size=100, width=300, cap=63)


@pytest.mark.parametrize("frame, sentence, window, foot", [
    ("window", "word", "a computer", 797.15), ("window", "word", "a phone", 753.65),
    ("paper", "bar", "a computer", 750.21), ("paper", "word", "a computer", 815.15), ("paper", "bar", "a phone", 541.28), ("paper", "word", "a phone", 541.28)])
def test_the_lines_grow_thin_toward_the_first_line_at_the_foot(frame, sentence, window, foot):
    kind = "upright" if window == "a phone" else "wide"
    assert page_of(frame=frame, sentence=sentence)._sheet(window, kind, LOW).foot == pytest.approx(foot, abs=.01)


def test_a_sentence_over_the_bar_begins_higher_than_the_bar():
    feet = [page_of(sentence=sentence)._sheet("a computer", "wide", LOW).foot for sentence in ("bar", "word")]
    assert feet[1] - feet[0] == pytest.approx((.9 + 1.16) * .0195 * 1440, abs=.01)


def test_without_a_piece_the_credits_are_the_first_line():
    assert page_of(replace(NIGHT, piece=None), sentence="word")._sheet("a computer", "wide", LOW).foot == pytest.approx(752.4)


def test_each_kind_of_window_has_its_own_focus_and_a_high_word_keeps_its_room():
    page = page_of(focus=(.2, .1), phone=(.9, .5))
    wide, upright = page._sheet("a large screen", "wide", LOW), page._sheet("a phone", "upright", LOW)
    assert (wide.x, wide.y) == pytest.approx((0, -20)) and (upright.x, upright.y) == pytest.approx((-788.4, 0))
    high = replace(LOW, base=64)
    _, _, cap = page.lettering.places(1)
    assert page_of(focus=(.5, 1))._sheet("a large screen", "wide", high).y == pytest.approx(min(0, 22 + 1920 / 1350 * (100 * cap - 64)))


def test_the_lines_keep_a_tenth_under_the_foot_and_all_of_it_well_above():
    painter = SimpleNamespace(ink_state=lambda scale, x, y, across, down, finer: np.full((down, across, 3), 255.))
    seen = page_of()._lines(painter, Sheet(1, 0, 0, 10, 1000, 700), (0, 0, 10, 1000))[:, 0, 0]
    assert seen[[100, 400, 560, 720, 990]] == pytest.approx([1, 1, .55, .1, .1])


def test_a_word_is_looked_at_in_every_window(dusk):
    page = read(drawn(SKY))
    lines = Drawn(NIGHT, page, dusk._drawing(PALE))
    assert [len(list(lines._shine(kind, False))) for kind in ("wide", "upright")] == [3, 1]


# Which colour the word takes: brightness between the letters, for each window


def word_among(monkeypatch, wide, upright, near=(), own=PALE):
    """The colour for a word among lines of these brightnesses, darkest and brightest, in each window of a kind."""
    page = page_of(word=own)
    monkeypatch.setattr(page, "_shine", lambda kind, cut: iter([np.repeat(ends, 20) for ends in (wide if kind == "wide" else upright)]))
    palette = SimpleNamespace(near=lambda colour: iter(near), has=lambda colour: colour != "#ffffff")
    return page.word(palette)


THIN, DENSE = (.01, .02), (.6, .7)


def test_every_window_of_every_kind_counts(monkeypatch):
    assert word_among(monkeypatch, [THIN] * 3, [THIN] * 2) == PALE
    assert word_among(monkeypatch, [DENSE] * 3, [DENSE] * 2) == DARK
    for wide, upright, where in (([THIN, THIN, DENSE], [THIN] * 2, "a computer"), ([THIN] * 3, [THIN, DENSE], "a phone")):
        with pytest.raises(Impossible, match=rf"^on {where}, the word can't be read among the lines.*a place with fewer lines is needed\Z"):
            word_among(monkeypatch, wide, upright)


@pytest.mark.parametrize("own, lines, takes", [(PALE, (0., .3), PALE), ("#767676", (0., .87), None), ("#767676", (.18, .2), DARK)])
def test_a_word_of_middling_light_is_lost_where_lines_as_light_as_it_run_past(monkeypatch, own, lines, takes):
    """The lines round it go from dark to pale, and somewhere between lies the place where they are as light as the word. The finished page finds that place, so it is told before the build."""
    around, page = np.linspace(*lines, 60), page_of(word=own)
    monkeypatch.setattr(page, "_shine", lambda kind, cut: iter([around]))
    easiest, hardest = ends(_light(own), around)   # as the finished page is judged
    assert (easiest >= LARGE_CONTRAST and hardest >= AMONG) == (takes == own)
    nothing_else = SimpleNamespace(near=lambda colour: iter(()), has=lambda colour: True)
    if takes:
        assert page.word(nothing_else) == takes
    else:
        with pytest.raises(Impossible, match="can't be read among the lines"):
            page.word(nothing_else)


def test_a_new_colour_reads_at_both_ends_and_is_in_the_photograph(monkeypatch):
    """Neither gray nor the ground's colour reads here. A pale word is lost at the bright end, white isn't in this photograph, and black reads everywhere."""
    middling = [(.12, .75)] * 3, [(.12, .75)] * 2
    assert word_among(monkeypatch, *middling, near=("#f0f0f0", "#ffffff", "#000000"), own="#808080") == "#000000"
    assert word_among(monkeypatch, [(.08, .2)] * 3, [(.08, .2)] * 2, near=("#ffffff", "#f8f8f8"), own="#808080") == "#f8f8f8"


def test_the_lines_are_strong_round_the_word_only_where_it_is_cut_out_of_them(monkeypatch):
    """Its own colour is looked at among thin lines, and the ground's among strong ones."""
    page, asked = page_of(word=PALE), []

    def shine(kind, cut):
        asked.append((kind, cut))
        return iter([np.array(DENSE)] * 3)
    monkeypatch.setattr(page, "_shine", shine)
    assert page.word(SimpleNamespace(near=lambda colour: iter(()), has=lambda colour: True)) == DARK
    assert asked == [("wide", False), ("upright", False), ("wide", True), ("upright", True)]


def test_a_word_may_come_nearer_to_the_lines_in_one_place_but_not_be_lost_there(monkeypatch):
    """Light or dark, it needs 3 to 1 where the lines are easiest on it, and 1.9 where they are hardest."""
    for own, easy, near, lost in ((PALE, .01, .35, .6), (DARK, .7, .06, .01)):
        assert word_among(monkeypatch, [(near, easy)] * 3, [(near, easy)] * 2, own=own) == own
        with pytest.raises(Impossible):
            word_among(monkeypatch, [(lost, easy)] * 3, [(lost, easy)] * 2, own=own)


def test_a_word_all_but_at_the_limit_is_left_to_the_finished_page(monkeypatch):
    light = .05 + _light(PALE)
    just, clearly = light / 2.8 - .05, light / 2.6 - .05
    assert word_among(monkeypatch, [(just, just)] * 3, [THIN] * 2) == PALE
    with pytest.raises(Impossible):
        word_among(monkeypatch, [(clearly, clearly)] * 3, [THIN] * 2)
