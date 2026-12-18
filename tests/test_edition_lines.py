"""Tests for the places of the edition's lettering (what the listening page needs from the plate)."""

from __future__ import annotations

from PIL import Image, ImageDraw
import pytest

from src.zeitgeist.plate import edition_look as L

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
    facts = L.PhotoFacts(**{**facts.__dict__, "colour": (200, 80, 60)})
    _ink, _word, stop_fill = L._photo_inks(plan, pl, facts)
    assert stop_fill == L._towards((200, 80, 60), pl["stop_bg"], 3.0)
