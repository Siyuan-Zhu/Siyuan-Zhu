"""Tests for the places of the edition's lettering (what the listening page needs from the plate)."""

from __future__ import annotations

from dataclasses import replace
import threading

from PIL import Image, ImageDraw
import pytest

from src.sound.edition import read_night
from src.zeitgeist.plate import edition_look as L
from src.zeitgeist.plate.edition_lines import Unmeasurable, measure_with_colour
from tests.listen_records import night

WORD = "Lantern"
GLOSS = "A light kept for whoever comes late."
CREDIT = "Photograph by Avery Example"
DATE = "2026-12-02"


def _warm_photo() -> Image.Image:
    img = Image.new("RGB", (1200, 800), (30, 34, 40))
    ImageDraw.Draw(img).ellipse([480, 300, 720, 540], fill=(200, 80, 60))
    return img


def _monolith() -> Image.Image:
    img = Image.new("RGB", (1200, 800), (200, 215, 230))
    ImageDraw.Draw(img).rectangle([520, 150, 579, 750], fill=(70, 40, 25))
    return img


def _measure(*arguments) -> dict:
    """The edition part of a record for the plan that drew."""
    return measure_with_colour(*arguments)[0]


def _on_photo(template: str, photo: Image.Image, voice: str, colour_on: bool) -> L.NightPlan:
    face = L.PAIRS[voice][0] if template != "S1_CAESURA" else L.caesura_face(voice, L.PAIRS[voice][0])
    return L.NightPlan(template, voice, face, colour_on, "word", False, None)


@pytest.mark.parametrize("voice", L.VOICES)
def test_photo_inks_are_the_colours_the_plate_draws_with(voice: str) -> None:
    photo = _warm_photo()
    facts = L.analyse_photo(photo)
    plan = _on_photo("S1_FRAME", photo, voice, True)
    pl = L.place_on_photo(photo, plan.template, plan.voice, plan.gloss_face, WORD, GLOSS, DATE, CREDIT, facts)
    assert pl is not None and facts.colour is not None
    ink, word_fill, stop_fill = L._photo_inks(plan, pl, facts)
    assert ink == L.PHOTO_INK[pl["ink"]]
    if L.word_takes_colour(pl["lines"][0][1]):
        assert word_fill == L._towards(facts.colour, pl["word_bg"], 7.0)
        assert stop_fill == L._towards(facts.colour, pl["word_bg"], 3.0)
    else:
        assert word_fill == stop_fill == ink  # thin capitals stay in ink


def test_photo_inks_without_colour_are_all_the_ink() -> None:
    photo = _warm_photo()
    facts = L.analyse_photo(photo)
    plan = _on_photo("S1_FRAME", photo, "wide", False)
    pl = L.place_on_photo(photo, plan.template, plan.voice, plan.gloss_face, WORD, GLOSS, DATE, CREDIT, facts)
    ink, word_fill, stop_fill = L._photo_inks(plan, pl, facts)
    assert word_fill == stop_fill == ink


def test_caesura_stops_take_their_own_ground() -> None:
    photo = _monolith()
    facts = L.analyse_photo(photo)
    plan = _on_photo("S1_CAESURA", photo, "wide", True)
    pl = L.place_on_photo(photo, plan.template, plan.voice, plan.gloss_face, WORD, GLOSS, DATE, CREDIT, facts)
    assert pl is not None and "stop_bg" in pl
    pl = dict(pl, word_bg=0.05, stop_bg=0.9)  # grounds far apart, so that the other one would give another ink
    grey = (40, 40, 50)  # reads on the light ground as it is; on the dark one it must be moved
    facts = L.PhotoFacts(**{**facts.__dict__, "colour": grey})
    _ink, word_fill, stop_fill = L._photo_inks(plan, pl, facts)
    assert stop_fill == L._towards(grey, 0.9, 3.0)
    assert stop_fill != L._towards(grey, 0.05, 3.0)
    assert word_fill == L._towards(grey, 0.05, 7.0)


def _thin_capitals(pl: dict) -> dict:
    """The placement with its word set in thin Cormorant capitals."""
    word, style, *rest = pl["lines"][0]
    return dict(pl, lines=[(word, replace(style, key="corm", upper=True), *rest), *pl["lines"][1:]])


def _framed(colour_on: bool = True):
    photo = _warm_photo()
    plan = _plan("S1_FRAME", colour_on=colour_on)
    with L.use_lettering(plan.lettering):
        pl = L.place_on_photo(photo, plan.template, plan.voice, plan.gloss_face, WORD, GLOSS, DATE, CREDIT)
    return photo, plan, pl


def test_a_word_in_thin_capitals_stays_in_ink() -> None:
    photo, plan, pl = _framed()
    facts = L.analyse_photo(photo)
    ink, word_fill, stop_fill = L._photo_inks(plan, _thin_capitals(pl), facts)
    assert word_fill == stop_fill == ink
    assert L._photo_inks(plan, pl, facts)[1] != ink  # any other word takes the colour


def test_a_word_in_thin_capitals_gives_the_page_no_word_colour() -> None:
    photo, plan, pl = _framed()
    assert measure_with_colour(replace(plan, placement=pl), photo, WORD, GLOSS, DATE, CREDIT)[1] is not None
    part, colour = measure_with_colour(replace(plan, placement=_thin_capitals(pl)), photo, WORD, GLOSS, DATE, CREDIT)
    assert colour is None and part["ink"]["word"] == part["ink"]["phrase"]


def test_off_photo_only_the_word_device_gives_the_page_a_word_colour() -> None:
    plan = _plan("S1_SLEEVE", colour_on=True)
    assert plan.device == "none"
    for device, given in (("word", True), ("rule", False), ("none", False)):
        colour = measure_with_colour(replace(plan, device=device), _warm_photo(), WORD, GLOSS, DATE, CREDIT)[1]
        assert (colour is not None) is given, device


def _plan(template: str, *, lettering: str = "v2+caslon", setting: str = "standard", centred: bool = False,
          colour_on: bool = False, voice: str = "italic") -> L.NightPlan:
    pair = L.PAIRS_V2 if lettering.startswith("v2") else L.PAIRS
    face = pair[voice][0]
    if template == "S1_CAESURA":
        face = L.caesura_face(voice, face)
    device = "word" if template in L.ON_PHOTO else "none"
    return L.NightPlan(template, voice, face, colour_on, device, centred, None, setting, lettering)


def _photo_for(template: str) -> Image.Image:
    return _monolith() if template == "S1_CAESURA" else _warm_photo()


def _record(template: str, part: dict) -> dict:
    """A whole invented record whose edition part is the measured one."""
    record = night(template, DATE)
    record.update(word=WORD, phrase=GLOSS)
    record["piece"].update(word=WORD, date=DATE)
    record.update(part)
    return record


CASES = [(t, {}) for t in L.TEMPLATES] + [
    ("S1_BLEED", {"centred": True}),
    ("S1_PLATE", {"setting": "large"}), ("S1_SLEEVE", {"setting": "large"}),
    ("S1_ENTRY", {"setting": "large"}), ("S1_WALL", {"setting": "large"}),
    ("S1_FRAME", {"colour_on": True}), ("S1_CAESURA", {"colour_on": True}),
]


@pytest.mark.parametrize("template, options", CASES)
def test_the_measured_part_makes_a_record_the_page_accepts(template: str, options: dict) -> None:
    plan = _plan(template, **options)
    part = _measure(plan, _photo_for(template), WORD, GLOSS, DATE, CREDIT)
    shown = read_night(_record(template, part))
    assert shown.template == template and shown.centred is plan.centred
    assert shown.word_line.text == WORD
    assert " ".join(line.text for line in shown.phrase_lines) == GLOSS


@pytest.mark.parametrize("template", ["S1_ENTRY", "S1_FRAME"])
def test_the_part_carries_the_bar_style_the_plan_holds(template: str) -> None:
    plan = _plan(template)
    assert plan.bar_style is None
    assert _measure(plan, _photo_for(template), WORD, GLOSS, DATE, CREDIT)["bar_style"] is None
    for style in ("frame", "track"):
        part = _measure(replace(plan, bar_style=style), _photo_for(template), WORD, GLOSS, DATE, CREDIT)
        assert part["bar_style"] == style and read_night(_record(template, part)).bar_style == style


def test_off_photo_box_and_height_are_the_ones_the_layout_drew() -> None:
    plan = _plan("S1_SLEEVE")
    part = _measure(plan, _warm_photo(), WORD, GLOSS, DATE, CREDIT)
    with L.use_lettering(plan.lettering):
        _ops, height, (_x, _y, width, tall) = L._builder("S1_SLEEVE")(plan, WORD, GLOSS, DATE, CREDIT)
    assert (part["height"], part["photo_width"], part["photo_height"]) == (round(height, 2), width, tall)
    assert part["ink"] is None
    assert part["lines"]["word"]["align"] == "left"


def test_on_photo_inks_are_the_colours_drawn() -> None:
    plan = _plan("S1_FRAME", colour_on=True)
    photo = _warm_photo()
    part = _measure(plan, photo, WORD, GLOSS, DATE, CREDIT)
    facts = L.analyse_photo(photo)
    with L.use_lettering(plan.lettering):
        pl = L.place_on_photo(photo, plan.template, plan.voice, plan.gloss_face, WORD, GLOSS, DATE, CREDIT, facts)
        ink, word_fill, stop_fill = L._photo_inks(plan, pl, facts)
    hexed = ["#%02x%02x%02x" % tuple(rgb) for rgb in (word_fill, ink, stop_fill)]
    assert [part["ink"][name] for name in ("word", "phrase", "stop")] == hexed
    assert part["ink"]["word"] != part["ink"]["phrase"]  # the word took the photograph's colour
    assert (part["height"], part["photo_width"], part["photo_height"]) == (800.0, 1200, 800)


def test_a_given_placement_is_measured_as_it_is() -> None:
    photo = _warm_photo()
    plan = _plan("S1_FRAME")
    with L.use_lettering(plan.lettering):
        pl = L.place_on_photo(photo, plan.template, plan.voice, plan.gloss_face, WORD, GLOSS, DATE, CREDIT)
    moved = dict(pl, lines=[(t, st, a, x + 3, b) for t, st, a, x, b in pl["lines"]])
    part = _measure(replace(plan, placement=moved), photo, WORD, GLOSS, DATE, CREDIT)
    assert part["lines"]["word"]["x"] == round(pl["lines"][0][3] + 3, 2)


def test_measure_gives_the_same_part_in_a_new_thread() -> None:
    plan = _plan("S1_WALL", lettering="v2+roman", setting="large")
    photo = _warm_photo()
    here = _measure(plan, photo, WORD, GLOSS, DATE, CREDIT)
    found = {}
    thread = threading.Thread(target=lambda: found.update(part=_measure(plan, photo, WORD, GLOSS, DATE, CREDIT)))
    thread.start()
    thread.join()
    assert found["part"] == here
    assert L.lettering() == "v1"  # the calling thread's lettering is left as it was


def test_a_font_the_page_has_no_file_for_is_refused_by_name() -> None:
    plan = _plan("S1_PLATE", lettering="v1", voice="wide")
    with pytest.raises(Unmeasurable) as caught:
        _measure(plan, _warm_photo(), WORD, GLOSS, DATE, CREDIT)
    assert caught.value.reason == "unknown_font"


def test_five_phrase_lines_are_refused_by_name() -> None:
    plan = _plan("S1_WALL", setting="large")
    phrase = "A light kept for whoever comes late to the door of a house on a very long and quiet road"
    with pytest.raises(Unmeasurable) as caught:
        _measure(plan, _warm_photo(), WORD, phrase, DATE, CREDIT)
    assert caught.value.reason == "too_many_lines"


def test_an_unknown_template_is_refused_by_name() -> None:
    with pytest.raises(Unmeasurable) as caught:
        _measure(replace(_plan("S1_PLATE"), template="S1_NONE"), _warm_photo(), WORD, GLOSS, DATE, CREDIT)
    assert caught.value.reason == "no_template"
