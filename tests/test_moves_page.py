"""What the page does with the photograph while the piece plays, read from its style and its script. tests/test_moves_browser looks at the pictures."""
from dataclasses import replace
import io
import json
import re

from PIL import Image
import pytest

from src.sound import compose
from src.sound.edition import read_night
from src.sound.listen_page import ASSETS, build_site, night_css, night_html
from src.sound.moves import MOST, Move, lift
from src.sound.space import BRIGHT, PhotoFacts
from tests.listen_records import night
from tests.test_listen_page import night as recorded, plates  # noqa: F401
from tests.test_listen_space import Files, silent

STYLE, PAGE, SCRIPT = ((ASSETS / name).read_text("utf-8") for name in ("space.css", "page.css", "picture.js"))


def test_the_light_of_the_piece_lies_over_the_photograph_and_lifts_only_what_is_bright():
    moving = STYLE[STYLE.index("@media screen and (prefers-reduced-motion:no-preference){\n  [data-space] .word"):]
    assert re.search(r"figure\{isolation:isolate\}\n.*? figure img\{position:relative;z-index:-1\}", moving, re.S)
    assert "mix-blend-mode:screen" not in STYLE and "mix-blend-mode" not in STYLE.replace(moving, "")


def test_nothing_on_the_photograph_announces_the_press_but_a_screen_reader_hears_it():
    # The owner, 22 Dec 2026: the press stays, the notice about it goes.
    button = SCRIPT[SCRIPT.index("const alone"):SCRIPT.index("append(button)")]
    assert "button.setAttribute('aria-label', 'Show the photograph without the word')" in button
    assert "textContent" not in button and "title" not in button


def test_the_arrival_waits_for_the_photograph_but_not_for_ever():
    assert "photograph.addEventListener('load', come);" in SCRIPT and "setTimeout(come, 5000);" in SCRIPT
    assert "root.removeAttribute('data-wait')" in SCRIPT[SCRIPT.index("const leave"):SCRIPT.index("const none")]


def test_the_dot_and_the_played_part_have_the_middle_of_the_line():
    # The owner, 22 Dec 2026: the dot was off the middle. Whole pixels at both sides of a line of 1 px, or the browser moves them apart.
    assert ".track .line,.track .line::before{position:absolute;left:0;right:0;top:50%;height:1px;" in PAGE
    assert "top:-1px;height:3px;" in PAGE and ".track .dot{position:absolute;top:calc(50% + .5px);" in PAGE
    for style in (PAGE, STYLE):
        for rule in re.findall(r"\.track \.line::before\{([^}]*)\}", style):
            assert "height" not in rule or "top:-1px;height:3px" in rule or "position:absolute" in rule, rule


LIGHT = Move("light", (0.6, 0.1, 0.8, 0.3))
FIELD = Move("field", (0.0, 0.0, 1.0, 0.5))


def page(moves, template="S1_PLATE", record=None, space="whole"):
    at, facts = read_night(record or night(template)), PhotoFacts(moves=moves, lift=0.4)
    return night_html(at, Files(), True, space=space, facts=facts), night_css(at, space, facts)


def test_without_a_word_on_what_moves_the_page_is_the_one_it_was():
    at = read_night(night("S1_PLATE"))
    assert page(None) == (night_html(at, Files(), True, space="whole", facts=PhotoFacts()), night_css(at, "whole", PhotoFacts()))
    assert "glow" not in page(None)[0] and "data-moves" not in page(None)[0]


@pytest.mark.parametrize("moves, said", [(LIGHT, "light"), (FIELD, "field"), (BRIGHT, "bright")])
def test_what_moves_is_marked_on_the_page_and_a_screen_reader_hears_nothing_of_it(moves, said):
    html, _ = page(moves)
    assert f'data-moves="{said}"' in html and html.count('<i class="glow" aria-hidden="true"></i></figure>') == 1


def test_a_night_without_music_has_nothing_to_follow():
    assert "data-moves" not in page(LIGHT, record=silent())[0]


def test_the_glow_of_a_light_is_its_box_with_soft_sides():
    # Half the box's own size round it: 0.2 wide and high becomes 0.4, from 0.5 and from 0.
    assert re.search(r"--gx:50%;--gy:0%?;--gw:40%;--gh:40%;", page(LIGHT)[1])
    assert "--gx" not in page(BRIGHT)[1]


def test_letters_on_the_photograph_get_half_the_glow_and_no_light_behind_them():
    html, css = page(FIELD, "S1_FRAME")
    assert 'data-place="on"' in html and 'data-moves="bright"' in html and "--lift:0.4;" in css
    # On a phone they stand under it and need no half.
    assert '@media (min-width:701px){:is([data-space="window"],[data-place="on"]) .glow{--part:.5}}' in STYLE


def encoded(tone):
    stream = io.BytesIO()
    Image.new("RGB", (30, 20), (tone,) * 3).save(stream, "PNG")
    return stream.getvalue()


def test_a_dark_photograph_and_a_pale_one_rise_alike():
    rise = [lift(encoded(tone)) * min(tone, 255 - tone) / 255 for tone in (40, 90, 128, 200)]
    assert max(rise) - min(rise) < 0.002 and lift(encoded(0)) == lift(encoded(255)) == MOST


@pytest.mark.parametrize("given, moves", [
    ({"moves": {"kind": "none"}}, BRIGHT), ({"moves": {"kind": "light", "box": [0.6, 0.1, 0.8, 0.3]}}, LIGHT), ({}, None)])
def test_the_choice_file_says_what_moves(tmp_path, given, moves):
    path = tmp_path / "2030-01-01.json"
    path.write_text(json.dumps({"focus": [0.5, 0.5], "keep": [], "tones": [0, 0.1, 0.3]} | given))
    assert compose.read_facts(path).moves == moves
    if given:   # and it may be all that somebody saw
        path.write_text(json.dumps({"pick": "space: whole"} | given))
        assert compose.read_facts(path).moves == moves and compose.read_facts(path).keep == ((0.0, 0.0, 1.0, 1.0),)


@pytest.mark.parametrize("box, said", [([0.6, 0.1, 0.8, 0.3], "light"), ([0.1, 0.6, 0.3, 0.8], "bright")])
def test_from_the_choice_file_to_the_page_the_pixels_decide(tmp_path, plates, box, said):  # noqa: F811
    """The whole way of a night: a lamp that is there is marked on the page, and a place without one leaves it at whatever is bright."""
    photographs, choices = tmp_path / "photographs", tmp_path / "choices"
    photographs.mkdir(), choices.mkdir()
    lamp = Image.new("RGB", (300, 200), (12,) * 3)
    lamp.paste((255, 220, 160), (180, 20, 240, 60))
    lamp.save(photographs / "2030-02-03.webp", lossless=True)
    (choices / "2030-02-03.json").write_text(json.dumps({"moves": {"kind": "light", "box": box}}))
    composed = compose.compose_nights([recorded()], plates, photographs, choices, tmp_path / "work", ["space: whole"])
    build_site([recorded()], plates, tmp_path / "site", spaces=composed.spaces, facts=composed.facts)
    assert re.findall(r'data-moves="(\w+)"', (tmp_path / "site/2030-02-03/index.html").read_text("utf-8")) == [said]


def test_what_moves_is_a_move_or_whatever_is_bright():
    with pytest.raises(ValueError):
        replace(PhotoFacts(), moves="light")


def test_the_press_is_on_every_page_whose_letters_lie_on_the_photograph():
    assert "['corner', 'spine', 'room', 'window'].includes(space) || place === 'on'" in SCRIPT and "layout !== 'drawn'" in SCRIPT
