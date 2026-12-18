"""Tests for the listening page's colours, taken from the night's photograph."""

from __future__ import annotations

import colorsys

import numpy as np
from PIL import Image
import pytest

from src.sound.edition import contrast, read_night
from src.zeitgeist.plate import page_colours as P
from tests.listen_records import night

TEXT = ("ink", "quiet", "accent", "word")
HUES = [(round(255 * r), round(255 * g), round(255 * b))
        for r, g, b in (colorsys.hsv_to_rgb(h / 24, s, v) for h in range(24) for s, v in ((0.85, 0.8), (0.4, 0.6), (0.6, 0.3)))]
FLAT = [(0, 0, 0), (255, 255, 255), (128, 128, 128), (30, 30, 30), (225, 225, 225)]
WORD = (200, 80, 60)


def _flat(rgb) -> Image.Image:
    return Image.new("RGB", (240, 160), rgb)


def _holds(colours: dict) -> None:
    for theme in ("light", "dark"):
        for name in TEXT:
            value = colours[theme][name]
            if value is not None:
                for ground in ("bg", "bg_play"):
                    assert contrast(value, colours[theme][ground]) >= 4.5, (theme, name, ground)


@pytest.mark.parametrize("rgb", HUES + FLAT)
def test_every_text_colour_holds_4_5_on_both_rounded_grounds(rgb) -> None:
    colours = P.page_colours(_flat(rgb), WORD)
    _holds(colours)
    assert set(colours) == {"light", "dark"} and set(colours["dark"]) == {"bg", "bg_play", "ink", "quiet", "accent", "word"}
    record = night("S1_PLATE")
    record["colours"] = colours
    assert read_night(record).colours == colours  # the page's own reader agrees


@pytest.mark.parametrize("rgb", [(0, 0, 0), (255, 255, 255), (128, 128, 128), (131, 130, 128)])
def test_grey_gives_neutral_grounds(rgb) -> None:
    colours = P.page_colours(_flat(rgb), None)
    for theme in ("light", "dark"):
        for name in ("bg", "bg_play"):
            r, g, b = (int(colours[theme][name][i:i + 2], 16) for i in (1, 3, 5))
            assert r == g == b, (theme, name)


def test_a_coloured_photograph_tints_its_grounds() -> None:
    colours = P.page_colours(_flat((200, 60, 50)), None)
    r, g, b = (int(colours["dark"]["bg"][i:i + 2], 16) for i in (1, 3, 5))
    assert r > g and r > b


def test_the_word_colour_is_set_only_when_given() -> None:
    assert P.page_colours(_flat((200, 60, 50)), None)["dark"]["word"] is None
    given = P.page_colours(_flat((200, 60, 50)), WORD)
    assert given["light"]["word"] and given["dark"]["word"]
    assert given["light"]["word"] != given["dark"]["word"]


def test_the_strongest_lit_hue_wins_over_the_dull_field() -> None:
    img = Image.new("RGB", (240, 160), (120, 120, 120))
    img.paste((40, 90, 200), (0, 0, 120, 160))
    r, g, b = (int(P.page_colours(img, None)["light"]["accent"][i:i + 2], 16) for i in (1, 3, 5))
    assert b > r


def test_an_unreachable_target_raises(monkeypatch) -> None:
    monkeypatch.setattr(P, "TEXT_CONTRAST", 30.0)
    with pytest.raises(ValueError):
        P.page_colours(_flat((200, 60, 50)), WORD)


def test_the_result_is_the_same_every_time() -> None:
    img = Image.fromarray(np.random.default_rng(3).integers(0, 255, (160, 240, 3), dtype=np.uint8))
    assert P.page_colours(img, WORD) == P.page_colours(img, WORD)
