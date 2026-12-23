"""What in a photograph follows the piece: how a choice names it, and the check against the pixels. Drawn pictures only."""

import io

import pytest
from PIL import Image, ImageDraw

from src.sound.moves import Move, read_move, refused


def picture(ground, *boxes):
    """A photograph of one tone with lighter or darker boxes in it, each as (left, top, right, bottom, tone) in shares."""
    image = Image.new("RGB", (1200, 800), (ground,) * 3)
    for left, top, right, bottom, tone in boxes:
        ImageDraw.Draw(image).rectangle((left * 1200, top * 800, right * 1200, bottom * 800), fill=(tone,) * 3)
    kept = io.BytesIO()
    image.save(kept, "PNG")
    return kept.getvalue()


LAMP = (0.7, 0.1, 0.8, 0.25)
NIGHT = picture(30, (*LAMP, 250))


def test_a_lit_lamp_in_a_dark_picture_moves():
    assert refused(NIGHT, Move("light", LAMP)) is None


@pytest.mark.parametrize("photograph, box, why", [
    (NIGHT, (0.1, 0.1, 0.2, 0.25), "light_too_dark"),                                  # the wrong place
    (picture(200, (*LAMP, 235)), LAMP, "light_not_brighter"),                          # a white candle in the snow, not lit
    (picture(5, (*LAMP, 60)), LAMP, "light_too_dark"),                                 # a dim spot in a black picture
    (picture(30, (0.1, 0.1, 0.9, 0.9, 250)), (0.1, 0.1, 0.9, 0.9), "light_too_large"),  # nearly all of the picture
])
def test_what_is_no_light_is_refused(photograph, box, why):
    assert refused(photograph, Move("light", box)) == why


def test_the_smallest_light_and_those_at_the_edge_are_measured_too():
    assert refused(picture(10, (0.495, 0.49, 0.51, 0.52, 255)), Move("light", (0.5, 0.5, 0.504, 0.506))) is None
    for edge in ((0.96, 0.0, 1.0, 0.1), (0.0, 0.0, 0.6, 0.8)):   # the second fills most of what is measured, and must not count as its own ring
        assert refused(picture(10, (*edge, 255)), Move("light", edge)) is None


@pytest.mark.parametrize("tone, box, why", [
    (150, (0.0, 0.0, 1.0, 0.5), None), (150, (0.0, 0.0, 0.4, 0.5), "field_too_small"), (150, (0.0, 0.0, 1.0, 0.1), "field_too_small"),
    (30, (0.0, 0.0, 1.0, 0.5), "field_too_dark")])
def test_a_field_is_wide_and_not_dark(tone, box, why):
    assert refused(picture(tone), Move("field", box)) == why


def test_a_choice_names_a_move_or_none():
    assert read_move(None) is None and read_move({"kind": "none"}) is None
    assert read_move({"kind": "light", "box": [0.7, 0.1, 0.8, 0.25]}) == Move("light", LAMP)


@pytest.mark.parametrize("given", [
    {}, [], "light", {"kind": "light"}, {"kind": "water", "box": [0, 0, 1, 1]}, {"kind": "light", "box": [0.8, 0.1, 0.7, 0.25]},
    {"kind": "light", "box": [0, 0, 1, 1.1]}, {"kind": "light", "box": [0, 0, 1]}, {"kind": "light", "box": [0, 0, True, 1]},
    {"kind": "light", "box": [0, 0, float("nan"), 1]}, {"kind": "light", "box": [0, 0, 1, 1], "more": 1}, {"kind": [], "box": [0, 0, 1, 1]}])
def test_anything_else_is_refused(given):
    with pytest.raises(ValueError):
        read_move(given)
