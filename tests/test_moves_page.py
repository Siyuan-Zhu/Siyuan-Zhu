"""What the page does with the photograph while the piece plays, read from its style and its script. tests/test_moves_browser looks at the pictures."""
import re

from src.sound.listen_page import ASSETS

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
