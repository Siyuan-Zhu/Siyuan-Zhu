"""The two scenes, corner and spine: which nights they take, what their page says of itself, and that the light of a playing page only grows."""
from dataclasses import replace
import re

from PIL import Image
import pytest

from src.site_publish.runner import CREDIT
from src.sound import compose
from src.sound.edition import read_night
from src.sound.listen_page import ASSETS, build_site, night_css, night_html
from src.sound.scene import LETTERS, SCENES, read_dress, reads_on, takes_scene, worn
from src.sound.space import PhotoFacts, arrangement_of, pick_space
from tests.test_engrave import encoded
from tests.test_listen_page import Files, Page, night, plates  # noqa: F401

STYLE = (ASSETS / "space.css").read_text("utf-8")
DRESS = {"bg": "#101010", "ink": "#eeeeee", "quiet": "#a0a0a0", "accent": "#ffe2a0", "word": "#e9dcc0", "font": "instr"}
SEEN = PhotoFacts(focus=(0.7, 0.2), keep=(), tones=(0.0, 0.1, 0.3), heart=(), home=(0.4, 0.6))


def wide(dress=DRESS, **changes):
    """An invented night, three to two, in a dress."""
    return worn(replace(read_night(night()), **changes), read_dress(dress))


def picture(tone, box=None, other=255):
    """A photograph of one grey, with another grey in one part of it."""
    image = Image.new("RGB", (300, 200), (tone,) * 3)
    if box:
        image.paste((other,) * 3, tuple(round(share * side) for share, side in zip(box, (300, 200, 300, 200))))
    return encoded(image)


def html(scene, at=None):
    return night_html(at or wide(), Files(), True, space=scene, facts=SEEN)


@pytest.mark.parametrize("wrong", [
    {"bg": "black"}, {"word": "#E9DCC0"}, {"ink": "#444444"}, {"quiet": "#555555"}, {"word": "#404040"}, {"accent": "#303030"}, {"font": "comic"},
    {"tracking": 1}, {"tracking": "0"}, {"upper": "yes"}, {"shadow": "#000000"}])
def test_a_dress_that_cannot_be_read_or_is_not_a_dress_is_refused(wrong):
    assert read_dress(DRESS).font == "instr" and read_dress(None) is None
    with pytest.raises(ValueError):
        read_dress(DRESS | wrong)


def test_a_dress_without_all_its_colours_is_refused():
    with pytest.raises(ValueError):
        read_dress({name: value for name, value in DRESS.items() if name != "quiet"})


@pytest.mark.parametrize("scene", SCENES)
def test_a_scene_takes_a_wide_photograph_that_somebody_looked_at(scene):
    assert takes_scene(wide(), scene, ())
    assert not takes_scene(wide(), scene, None)
    assert not takes_scene(replace(wide(), photo_width=900.0), scene, ())
    assert not takes_scene(replace(wide(), phrase="a phrase of many words " * 5), scene, ())
    line = wide().word_line
    assert not takes_scene(replace(wide(), word="Counterrevolutionaries met", word_line=replace(line, text="Counterrevolutionaries met")), scene, ())


@pytest.mark.parametrize("heart, takes", [
    ((0.6, 0.1, 0.9, 0.5), ("corner", "spine")), ((0.2, 0.7, 0.4, 0.9), ("spine",)), ((0.02, 0.3, 0.1, 0.5), ("corner",)), ((0.05, 0.5, 0.5, 0.9), ())])
def test_no_letter_covers_what_the_photograph_is_about(heart, takes):
    assert tuple(scene for scene in SCENES if takes_scene(wide(), scene, (heart,))) == takes


def test_the_upright_word_never_gets_darker_while_it_fills():
    dim = wide(DRESS | {"accent": "#c9b88f"})
    assert not takes_scene(dim, "spine", ()) and takes_scene(dim, "corner", ())
    assert takes_scene(replace(dim, piece=None), "spine", ())      # without a piece nothing fills


@pytest.mark.parametrize("scene", SCENES)
def test_the_word_must_stand_out_from_the_photograph_under_it(scene):
    assert reads_on(picture(20), scene, "#e9dcc0") and not reads_on(picture(200), scene, "#e9dcc0")
    left, top, right, bottom = LETTERS[scene][0]
    assert not reads_on(picture(20, LETTERS[scene][0]), scene, "#e9dcc0")
    assert reads_on(picture(20, (right + 0.1, 0, 1, 1)), scene, "#e9dcc0")                                # bright only beside the letters
    assert reads_on(picture(20, (left, top, right, top + 0.05 * (bottom - top))), scene, "#e9dcc0")       # a lamp or two under them is allowed


@pytest.mark.parametrize("scene, bar", [("corner", "2"), ("spine", "3")])
def test_the_page_says_which_scene_it_is_and_carries_its_own_bar(scene, bar):
    page = html(scene)
    assert f'data-space="{scene}"' in page and f'data-bar="{bar}"' in page and "data-phone" not in page
    assert arrangement_of(page) == f"{scene}, left"
    assert 'data-bar="2"' in html(scene, replace(wide(), shape=()))     # strokes need the loudness of a recording


@pytest.mark.parametrize("scene", SCENES)
def test_the_sentence_and_the_credits_say_the_same_as_on_every_page(scene):
    plain, page = night_html(read_night(night()), Files(), True), html(scene)
    said = ["".join(Page(each[each.index("<main>"):]).text).replace("\u00a0", " ").split() for each in (plain, page)]
    assert said[0] == said[1]
    credit = CREDIT.search(html(scene))
    assert (credit["maker"], credit["source"], credit["url"].rpartition("/")[2]) == ("Sample Ensemble", "Jamendo", "1000001")


def test_in_the_narrow_column_a_line_does_not_end_on_a_small_word():
    line = wide().phrase_lines[0]
    page = html("spine", wide(phrase_lines=(replace(line, text="Parting from the hall"), replace(line, text="for quiet winter hearths."))))
    assert '<span class="part">Parting from\u00a0the\u00a0hall</span> <span class="part">for\u00a0quiet winter hearths' in page


def test_the_light_of_the_page_stands_where_the_light_of_the_photograph_is():
    css = night_css(wide(), "corner", SEEN)
    assert "--lx:70%;--ly:20%;" in css and "--hx:40%;--hy:60%;--far:1;" in css and "--bg:#101010" in css and "--word:#e9dcc0" in css
    assert "--far" not in night_css(wide(), "corner", replace(SEEN, home=None))


@pytest.mark.parametrize("scene", SCENES)
def test_a_night_that_the_scene_does_not_take_gets_the_whole_photograph_in_its_own_colours(tmp_path, plates, scene):
    asked = {"spaces": {"2030-02-03": scene}, "dresses": {"2030-02-03": read_dress(DRESS)}, "facts": {"2030-02-03": SEEN}}
    for name, record, space in (("taken", night(), scene), ("upright", night() | {"photo_width": 600, "photo_height": 900}, "whole")):
        report = build_site([record], plates, tmp_path / name, **asked)
        styles = "".join(path.read_text("utf-8") for path in (tmp_path / name / "2030-02-03").glob("night*.css"))
        assert report.pictures["2030-02-03"]["space"] == space and ("#101010" in styles) is (space == scene)


def test_a_scene_is_offered_only_when_it_is_asked_for_and_never_taken_by_the_rule(tmp_path):
    at, photograph = read_night(night()), picture(20)
    def names(facts, with_light):
        folder = tmp_path / f"{facts is None}{with_light}"
        return compose.candidates(at, photograph, facts, folder, with_light, read_dress(DRESS))
    assert {"space: corner", "space: spine"} <= {each.name for each in names(SEEN, True)}
    for facts, with_light in ((SEEN, False), (None, True)):
        assert not {"space: corner", "space: spine"} & {each.name for each in names(facts, with_light)}
    assert compose.fixed_choice(names(SEEN, True)).name not in ("space: corner", "space: spine")
    assert pick_space(wide(), "corner", None) == "whole"


def test_while_the_piece_plays_only_light_is_added():
    """The owner: nothing goes dark when the music starts, no picture changes its size and no title grows."""
    playing = re.findall(r'\[data-space="spine"\]\)\[data-state="plays"\] ([^{]+)\{([^}]*)\}', STYLE)
    assert [name for name, _ in playing] == ["figure::before", ".alone::after"]
    assert all(rule.startswith("opacity:calc(") and ";" not in rule for _, rule in playing)
    glows = re.search(r'figure::before,[^{]*\.alone::after\{([^}]*)\}', STYLE)[1]
    assert "mix-blend-mode:screen" in glows and "opacity:0" in glows and "pointer-events:none" in glows


def test_a_phone_too_keeps_the_letters_off_what_the_photograph_is_about():
    assert takes_scene(wide(), "spine", ((0.7, 0.88, 0.9, 0.97),)) and not takes_scene(wide(), "corner", ((0.7, 0.88, 0.9, 0.97),))


def test_a_quarter_of_the_ground_too_bright_is_too_much():
    left, top, right, bottom = LETTERS["corner"][0]
    assert not reads_on(picture(20, (left, top, right, top + 0.25 * (bottom - top))), "corner", "#e9dcc0")


def test_the_photograph_alone_ends_with_the_next_press_or_escape_and_stays_off_paper():
    script = (ASSETS / "picture.js").read_text("utf-8")
    assert "button.addEventListener('click', () => turn(!root.hasAttribute('data-alone')))" in script and "if (event.key === 'Escape') turn(false)" in script
    assert "@media print{.alone{display:none}" in STYLE and re.search(r"\[data-alone\] \.word,[^{]*\{opacity:0\}", STYLE)
    assert re.search(r'@media \(forced-colors:active\)\{[^@]*html\[data-space="spine"\] \.word\{background:none;color:CanvasText\}', STYLE)


def test_a_browser_that_cannot_count_the_steps_keeps_a_plain_word_and_no_glow():
    for used in re.finditer(r"round\(var", STYLE):
        assert "@supports (opacity:round(1,1))" in STYLE[STYLE.rindex("@supports", 0, used.start()):used.start()]
