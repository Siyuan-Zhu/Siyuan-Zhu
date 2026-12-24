"""The layouts off the middle: the three scenes, corner, spine and room, and the pages with the words apart from the photograph, aside, facing and across. Which
nights they take, that only a choice takes them, what their page says of itself, and that the light of a playing page only grows."""
from dataclasses import replace
import json
import re

from PIL import Image
import pytest

from src.site_publish.runner import CREDIT
from src.sound import compose
from src.sound.edition import read_night
from src.sound.listen_page import ASSETS, build_site, night_css, night_html
from src.sound.scene import LETTERS, SCENES, phone_letters, read_dress, reads_on, takes_scene, warmed, worn
from src.sound.space import ACROSS, APART, BESIDE, PhotoFacts, apart, arrangement_of, composition_of, longest_part, pick_space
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
    ((0.6, 0.1, 0.8, 0.35), ("corner", "spine", "room")), ((0.6, 0.1, 0.9, 0.35), ("corner",)), ((0.6, 0.1, 0.8, 0.5), ("corner", "room")), ((0.2, 0.6, 0.4, 0.84), ("spine", "room")), ((0.2, 0.7, 0.4, 0.9), ("spine",)), ((0.02, 0.3, 0.1, 0.5), ("corner",)),
    ((0.05, 0.5, 0.5, 0.9), ())])
def test_no_letter_covers_what_the_photograph_is_about(heart, takes):
    assert tuple(scene for scene in SCENES if takes_scene(wide(), scene, (heart,))) == takes


def test_the_room_never_cuts_what_must_be_seen_whole():
    jug = ((0.4, 0.3, 0.6, 0.7),)
    assert takes_scene(wide(), "room", jug, ((0.2, 0.3, 0.7, 0.8),))
    assert not takes_scene(wide(), "room", jug, ((0.05, 0.3, 0.6, 0.8),)) and not takes_scene(wide(), "room", jug, ((0.4, 0.3, 0.9, 0.8),))
    assert not takes_scene(wide(), "room", ((0.2, 0.3, 0.3, 0.5), (0.65, 0.3, 0.75, 0.5)))    # a phone shows less than half of the width
    assert takes_scene(wide(), "corner", jug, ((0.0, 0.0, 1.0, 1.0),))                        # the others show all of it


def test_the_light_of_the_room_is_registered_and_moves_only_with_the_piece():
    """Without @property a light cannot glide, and each step would jump."""
    assert re.search(r"@property --in\{[^}]*syntax:.<number>.[^}]*\}", STYLE)
    assert {name for name in re.findall(r"([^{}]*)\{[^{}]*--in:[^{}]*\}", STYLE) if "room" not in name and "@property" not in name} == set()
    assert '<dl id="credits"><div><dt class="caps">Photograph:' in html("room") and 'class="music-credit"' in html("room")    # the lines that the light answers to


@pytest.mark.parametrize("word, accent", [("#f0e5d6", "#e6ab5a"), ("#e9dcc0", "#ffe2a0"), ("#ffffff", "#7a4a1c"), ("#c8d2da", "#e08a3c"), ("#ffe8a0", "#ff2000")])
def test_the_word_of_the_room_turns_warm_and_never_darker(word, accent):
    (red, green, blue), (r, g, b) = ([int(colour[at:at + 2], 16) for at in (1, 3, 5)] for colour in (word, warmed(word, accent)))
    assert 0.2126 * r + 0.7152 * g + 0.0722 * b >= 0.2126 * red + 0.7152 * green + 0.0722 * blue


def test_the_page_of_a_room_carries_the_warm_colour_of_its_word():
    assert "--warm:#fce4c3;" in night_css(worn(wide(), read_dress(DRESS | {"word": "#f0e5d6", "accent": "#e6ab5a"})), "room", SEEN)


def test_a_phone_loads_the_photograph_of_a_room_as_large_as_it_shows_it():
    """There it is 72 of 100 parts of the window high and more than twice as wide as the window."""
    assert "--H:max(72svh,112vw/var(--ar))" in STYLE
    assert re.search(r'sizes="\(orientation:portrait\) (\d+)vh, ', html("room"))[1] == str(round(72 * wide().photo_width / wide().photo_height))
    assert "orientation" not in re.search(r'sizes="([^"]*)"', html("corner"))[1]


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


@pytest.mark.parametrize("scene, bar", [("corner", "2"), ("spine", "3"), ("room", "2")])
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
    assert {"space: corner", "space: spine", "space: room"} <= {each.name for each in names(SEEN, True)}
    for facts, with_light in ((SEEN, False), (None, True)):
        assert not {"space: corner", "space: spine", "space: room"} & {each.name for each in names(facts, with_light)}
    assert compose.fixed_choice(names(SEEN, True)).name not in ("space: corner", "space: spine", "space: room")
    assert pick_space(wide(), "corner", None) == "whole"


def test_while_the_piece_plays_only_light_is_added():
    """The owner: nothing goes dark when the music starts, no picture changes its size and no title grows."""
    playing = re.findall(r'\[data-space="room"\]\)\[data-state="plays"\] ([^{]+)\{([^}]*)\}', STYLE)
    assert [name for name, _ in playing] == ["figure::before", ".alone::after"]
    assert all(rule.startswith("--shine:calc(") and ";" not in rule for _, rule in playing)
    assert "--fade:calc(47% - 13%*var(--in))" in STYLE and "--fade:calc(32% - 8%*var(--in))" in STYLE      # the dark of the room only draws back
    glows = re.search(r'figure::before,[^{]*\.alone::after,[^{]*\{([^}]*)\}', STYLE)[1]
    assert "mix-blend-mode:color-dodge" in glows and "opacity:var(--shine,0)" in glows and "pointer-events:none" in glows


def test_no_light_that_is_mixed_with_the_photograph_gets_a_layer_of_its_own():
    """Where opacity or transform glide, Safari's engine on Linux lays the light over the photograph as a gray veil. So its strength glides, as a number."""
    assert re.search(r"@property --shine\{[^}]*initial-value:0\}", STYLE) and re.search(r"@property --along\{[^}]*initial-value:0\}", STYLE)
    mixed = [rule for rule in re.findall(r"\{([^{}]*)\}", STYLE) if "mix-blend-mode" in rule or "--shine 1s" in rule]
    assert len(mixed) >= 4 and not any(re.search(r"transition:[^;]*\b(opacity|transform)\b", rule) for rule in mixed)


def test_a_phone_too_keeps_the_letters_off_what_the_photograph_is_about():
    assert takes_scene(wide(), "corner", ((0.7, 0.7, 0.9, 0.84),)) and not takes_scene(wide(), "corner", ((0.7, 0.88, 0.9, 0.97),))


def test_the_sentence_beside_the_upright_word_keeps_off_what_the_photograph_is_about_and_can_be_read():
    assert takes_scene(wide(), "spine", ((0.6, 0.1, 0.8, 0.38),)) and not takes_scene(wide(), "spine", ((0.6, 0.1, 0.8, 0.42),))
    left, top, right, bottom = LETTERS["spine"][1]
    bright = picture(20, (left, top, right, top + 0.25 * (bottom - top)), 150)
    assert reads_on(picture(20), "spine", "#e9dcc0", ("#eeeeee", "#a0a0a0")) and not reads_on(picture(100), "spine", "#ffffff", ("#eeeeee", "#a0a0a0"))
    assert reads_on(bright, "spine", "#e9dcc0") and not reads_on(bright, "spine", "#e9dcc0", ("#eeeeee", "#a0a0a0"))
    assert reads_on(bright, "corner", "#e9dcc0", ("#eeeeee", "#a0a0a0"))      # there the small letters stand on the ground


def test_the_sentence_that_lies_on_the_photograph_is_painted_over_it_and_goes_and_comes_with_the_word():
    """Without a place of its own it lies behind the photograph as soon as nothing animates it, for a visitor who asked for less motion."""
    assert re.search(r'html\[data-space="spine"\] \.phrase\{position:relative;', STYLE)
    assert 'html[data-space="spine"][data-alone] .phrase{opacity:0}' in STYLE
    assert 'html:is([data-space="spine"],[data-space="room"]) .phrase{transition:opacity .5s}' in STYLE


@pytest.mark.parametrize("keep, takes", [((0.6, 0.1, 0.82, 0.35), True), ((0.6, 0.1, 0.84, 0.35), False), ((0.3, 0.6, 0.45, 0.9), True), ((0.3, 0.6, 0.45, 0.92), False), ((0.1, 0.2, 0.3, 0.8), True), ((0.08, 0.2, 0.3, 0.8), False)])
def test_what_must_be_seen_stands_where_the_photograph_does_not_run_out(keep, takes):
    """Beside the upright word a tablet cuts off its right side, and on a phone its foot runs out into the ground."""
    assert takes_scene(wide(), "spine", (), (keep,)) is takes


def test_the_upright_word_is_read_where_a_phone_has_it_too():
    """The photograph moves to what must be seen there, so other parts of it lie under the letters than on a computer."""
    keep = ((0.5, 0.2, 0.7, 0.8),)
    places = phone_letters(wide(), keep)
    assert all(left > 0.1 for left, _, _, _ in places) and phone_letters(wide(), ((0.3, 0.2, 0.4, 0.8),))[0][0] < 0.07
    bright = picture(20, (0.22, 0.0, 0.42, 1.0))
    assert reads_on(bright, "spine", "#e9dcc0") and not reads_on(bright, "spine", "#e9dcc0", phone=places)
    assert not takes_scene(wide(), "spine", ((0.15, 0.2, 0.17, 0.8),), ((0.15, 0.2, 0.17, 0.8),))   # a phone can't move the photograph past its own edge


def beside(width, height, ar=1.5, stays=(0, 1), word=4.6):
    """What space.css reckons for the upright word in a window that isn't upright, in pixels."""
    rule = re.search(r'html\[data-space="spine"\] body\{(--H:max\(min\(122vw.*?)\}', STYLE, re.S)[1]
    given = {"ar": ar, "wl": word, "stay-from": stays[0], "stay-to": stays[1], "edge": min(88, max(20, .042 * width))}
    sizes = {name: value for name, value in re.findall(r"--([\w-]+):([^;}]+)", rule)}

    def worth(text):
        text = re.sub(r"var\(--([\w-]+)(?:,[\d.]+)?\)", lambda name: repr(given[name[1]]) if name[1] in given else f"({worth(sizes[name[1]])!r})", text)
        for unit, pixels in (("vw", width / 100), ("svh", height / 100), ("px", 1)):
            text = re.sub(rf"([\d.]+){unit}\b", lambda number: f"({number[1]}*{pixels!r})", text)
        return eval(text, {"calc": float, "min": min, "max": max, "clamp": lambda least, value, most: max(least, min(value, most))})
    return {name: worth(f"var(--{name})") for name in ("W", "H", "top", "left", "high", "air", "type", "begin", "end")}


@pytest.mark.parametrize("window", [(1440, 900), (1554, 796), (1920, 1080), (1920, 950), (2560, 1320), (2560, 1080), (3440, 1300), (5120, 1440), (1280, 800), (1024, 768), (1180, 820), (1200, 1300)])
@pytest.mark.parametrize("stays", [(0, 1), (.19, .93), (.06, .97), (.4, .7)])
def test_the_photograph_beside_the_upright_word_reaches_the_right_edge_and_keeps_what_must_be_seen(window, stays):
    width, height = window
    at = beside(*window, stays=stays)
    assert at["left"] + at["W"] >= width - .01                                                       # nothing is empty at the right
    assert at["top"] + stays[0] * at["H"] >= -.01 and at["top"] + stays[1] * at["H"] <= height + .01   # and nothing that must be seen is cut
    if width >= 1.5 * height:
        assert at["top"] <= 0.01 and at["top"] + at["H"] >= height - .01
    share = height / at["H"]
    assert at["left"] == 0 or share == pytest.approx(stays[1] - stays[0])                            # it stands off the left edge only when it can't grow any more
    assert width - at["end"] - at["begin"] >= .38 * min(at["W"], width)                                       # and the lines beside it have room


def test_a_window_no_wider_than_the_photograph_shows_it_as_before():
    for width, height in ((1024, 768), (1180, 820), (1200, 1300), (1350, 900)):
        at, across = beside(width, height, stays=(.19, .93)), min(1.22 * width, 1.5 * height)
        assert (at["W"], at["left"]) == (pytest.approx(across), 0) and at["top"] == pytest.approx((height - across / 1.5) / 2)
        assert at["begin"] == pytest.approx(.47 * across) and at["type"] == pytest.approx(min(.124 * across, .93 * across / 1.5 / 4.6))


def test_what_stays_in_a_wide_window_has_air_round_it():
    css = night_css(wide(), "spine", replace(SEEN, keep=((0.27, 0.23, 0.41, 0.86),)))
    assert "--stay-from:0.19;" in css and "--stay-to:0.93;" in css
    assert "--stay-from:0;" in night_css(wide(), "spine", replace(SEEN, keep=((0.3, 0.02, 0.42, 0.9),)))
    assert "--stay-" not in night_css(wide(), "spine", replace(SEEN, keep=())) and "--stay-" not in night_css(wide(), "room", replace(SEEN, keep=((0.3, 0.2, 0.42, 0.8),)))


@pytest.mark.parametrize("window", [(1400, 600), (1554, 796), (2048, 800), (2560, 1320), (3440, 1000)])
@pytest.mark.parametrize("ar", [1.3, 1.5, 1.8])
def test_the_sentence_stays_on_the_part_that_was_looked_at_when_the_foot_is_cut(window, ar):
    """What must be seen can lie high up. LETTERS says from where on the photograph has to be calm under the sentence, the bar and the credits."""
    css = night_css(wide(), "spine", replace(SEEN, keep=((0.6, 0.1, 0.8, 0.38),)))
    at = beside(*window, ar=ar, stays=[float(re.search(rf"--stay-{end}:([\d.]+);", css)[1]) for end in ("from", "to")])
    say = min(42, max(20, .028 * at["W"]), .047 * window[1])
    lines = 3 * 1.16 * say + min(34, .034 * window[1]) + 1.35 * .68 * say + 40 + min(26, .024 * window[1]) + 4 * 30 + .04 * at["high"]
    assert (window[1] - at["air"] - lines - at["top"]) / at["H"] >= LETTERS["spine"][1][1] - .01


def test_the_photograph_runs_out_at_its_left_and_only_what_the_window_shows_answers_the_press():
    figure, press = (re.search(rf'html\[data-space="spine"\] {part}\{{([^}}]*)\}}', STYLE)[1] for part in ("figure", r"\.alone"))
    assert figure.startswith("position:absolute;left:var(--left);top:var(--top);width:var(--W);--out:clamp(0px,var(--left)*99,") and "--dusk:linear-gradient(270deg,#000 calc(100% - var(--out))" in figure
    assert "left:var(--aside);top:var(--over);" in press and "--aside:calc(var(--out)*.8);--over:max(0px,-1*var(--top));" in press
    assert "figure{clip-path:inset(0 0 max(0px,var(--top) + var(--H) - 100svh) 0)}" in STYLE   # in a low window the credits stand under it


def test_the_far_light_beside_the_upright_word_is_placed_on_the_photograph():
    """What answers the press covers a part of the photograph only, and the light is given in shares of all of it."""
    assert 'html[data-space="spine"][data-side] .alone::after{inset:calc(-1*var(--over)) auto auto calc(-1*var(--aside));width:var(--W);height:var(--H)}' in STYLE
    assert 'html[data-space="spine"][data-side] .alone::after{left:var(--left)}' in STYLE


def test_on_a_phone_the_upright_word_stands_beside_what_the_photograph_is_about():
    """The photograph is wider than the window there and moves until what must be seen stands beside the word: something wider wouldn't fit."""
    assert takes_scene(wide(), "spine", (), ((0.3, 0.2, 0.6, 0.8),)) and not takes_scene(wide(), "spine", (), ((0.3, 0.2, 0.7, 0.8),))
    assert not takes_scene(replace(wide(), photo_width=wide().photo_height * 16 / 9), "spine", (), ((0.3, 0.2, 0.6, 0.8),))      # a wider photograph is shown larger there
    assert "--left:clamp(100vw - var(--W),62vw - var(--W)*var(--kx,.5),0px)" in STYLE
    assert "--kx:0.36;" in night_css(wide(), "spine", replace(SEEN, keep=((0.3, 0.2, 0.42, 0.8),)))
    assert "min(142vw,62svh)" in STYLE and re.search(r'sizes="\(orientation:portrait\) (\d+)vh, ', html("spine"))[1] == str(round(62 * wide().photo_width / wide().photo_height))
    assert re.search(r'sizes="([^"]*)"', html("spine"))[1].endswith("max(100vw,150vh)")   # it fills a wide window, so a smaller file would be drawn up there


def test_a_quarter_of_the_ground_too_bright_is_too_much():
    left, top, right, bottom = LETTERS["corner"][0]
    assert not reads_on(picture(20, (left, top, right, top + 0.25 * (bottom - top))), "corner", "#e9dcc0")


def test_the_photograph_alone_ends_with_the_next_press_or_escape_and_stays_off_paper():
    script = (ASSETS / "picture.js").read_text("utf-8")
    assert "if (!rested && root.dataset.space === space) turn(!root.hasAttribute('data-alone'))" in script and "if (event.key === 'Escape') turn(false)" in script
    assert "@media print{.alone{display:none}" in STYLE and re.search(r"\[data-alone\] \.word,[^{]*\{opacity:0\}", STYLE)
    assert re.search(r'@media \(forced-colors:active\)\{[^@]*html\[data-space="spine"\] \.word\{background:none;color:CanvasText\}', STYLE)


def test_the_upright_word_can_be_pressed_itself():
    """In a very wide window it stands beside the photograph, where the photograph's press isn't heard. test_press.mjs holds what the press does."""
    assert 'html:is([data-space="corner"],[data-space="room"]) .word{pointer-events:none}' in STYLE
    assert not re.search(r'data-space="spine"[^{}]*\.word[^{}]*\{[^}]*pointer-events:none', STYLE)


def test_the_upright_word_is_colored_to_its_last_letter_on_a_phone():
    """The color is painted inside the word's box only, and the rule for capitals keeps that box as narrow as the screen: a least width wins over it."""
    assert re.search(r'html\[data-space="spine"\] \.word\{[^}]*min-width:max-content', STYLE)


def test_the_credits_beside_the_upright_word_leave_no_dot_at_the_end_of_a_line():
    """The column is narrow on a computer: names that don't fit beside their label go to the next line together."""
    assert re.search(r'\[data-space="spine"\] footer dl dd\{[^}]*display:inline-block', STYLE)


def test_a_browser_that_cannot_count_the_steps_keeps_a_plain_word_and_no_glow():
    for used in re.finditer(r"round\(var", STYLE):
        assert "@supports (opacity:round(1,1))" in STYLE[STYLE.rindex("@supports", 0, used.start()):used.start()]


def renamed(at, word):
    return replace(at, word=word, word_line=replace(at.word_line, text=word))


def test_the_words_apart_from_the_photograph_need_no_look_at_it():
    at = read_night(night())
    assert [pick_space(at, space, None) for space in APART] == list(APART)
    assert apart(replace(at, phrase="a phrase of many words " * 5)) == () == apart(renamed(at, "Counterrevolutionaries" * 2))
    assert pick_space(renamed(at, "Counterrevolutionaries" * 2), "aside", None) == "whole"


def test_two_words_take_two_lines_beside_and_one_across_and_no_word_is_ever_broken():
    at = read_night(night())
    two = renamed(at, "Lantern House")
    assert longest_part(two, "aside") == longest_part(at, "aside") < longest_part(two, ACROSS) == longest_part(two, "corner")
    column = re.search(r'\[data-space="facing"\]\)\[data-side\] \.word\{align-self:end[^}]*', STYLE)[0]
    assert "-wrap:normal" in column and "hyphens:none" in column
    assert "white-space:nowrap" in re.search(r'\[data-space="across"\]\[data-side\] \.word\{grid-area[^}]*', STYLE)[0]


def test_the_two_columns_are_one_arrangement_and_none_of_the_three_is_in_the_middle():
    pages = [night_html(read_night(night("S1_SLEEVE")), Files(), True, space=space) for space in APART]   # this plate's own bar is 2
    assert [arrangement_of(page) for page in pages] == ["beside", "beside", "across, left"]
    assert all('data-bar="3"' in page and "data-phone" not in page for page in pages)


@pytest.mark.parametrize("marks,said", [
    ('data-space="whole" data-place="under" data-side="centre"', "whole, words under it"), ('data-space="whole" data-place="above" data-side="left"', "whole, words under it"),
    ('data-space="light" data-place="under" data-side="centre"', "whole, words under it"), ('data-space="whole" data-drawing="under"', "whole, words under it"),
    ('data-space="whole" data-place="on" data-side="left"', "whole, words in it"), ('data-drawing="sky"', "whole, words in it"),
    ('data-space="edge" data-place="under" data-side="left"', "window, words under it"), ('data-space="edge" data-place="on" data-side="left"', "window, words in it"),
    ('data-space="window" data-place="under" data-side="left"', "window, words in it"), ('data-space="aside"', "beside"), ('data-space="facing"', "beside"),
    ('data-space="across"', "across"), ('data-space="corner"', "corner"), ('data-space="spine"', "spine"), ("", None)])
def test_what_a_visitor_would_call_the_same_page_is_one_composition(marks, said):
    assert composition_of(f"<!doctype html><html lang=en {marks}><body>") == said


def test_only_a_choice_takes_the_words_apart_from_the_photograph(tmp_path):
    """The owner on 22 December 2026, asked whether the job may take such a page by itself: not yet."""
    at, photograph, named = read_night(night()), picture(120), {f"space: {space}" for space in APART}
    without, found = (compose.candidates(at, photograph, None, tmp_path / str(asked), asked) for asked in (False, True))
    assert not named & {each.name for each in without} and named <= {each.name for each in found}
    for before in (None, "under, centre", "beside"):
        assert compose.fixed_choice(compose.unlike(at, found, before)).name not in compose.BY_NAME_ONLY


def test_apart_from_the_photograph_too_a_playing_piece_only_adds_light():
    glow = re.search(r'\[data-space="across"\]\)\[data-side\] figure::after\{([^}]*)\}', STYLE)[1]
    assert "color-dodge" in glow and "opacity:var(--shine,0)" in glow and "pointer-events:none" in glow
    assert re.findall(r'\[data-side\]\[data-state="plays"\] ([^{]+)\{([^:]+):', STYLE) == [("figure::after", "--shine")]


def composed_with(tmp_path, plates, tone, space, facts=None):
    """The invented night in this layout, from a photograph of one grey."""
    (tmp_path / "photographs").mkdir()
    (tmp_path / "photographs/2030-02-03.webp").write_bytes(picture(tone))
    if facts:
        (tmp_path / "facts").mkdir()
        (tmp_path / "facts/2030-02-03.json").write_text(json.dumps(facts))
    folder = tmp_path / "facts" if facts else None
    return compose.compose_nights([night()], plates, tmp_path / "photographs", folder, tmp_path / "work", [f"space: {space}"], with_light=True)


@pytest.mark.parametrize("space", APART)
@pytest.mark.parametrize("tone, dark", [(20, True), (200, False)])
def test_a_dark_photograph_gets_a_dark_page_for_every_reader(tmp_path, plates, tone, dark, space):
    composed, at = composed_with(tmp_path, plates, tone, space), read_night(night())
    seen = composed.facts["2030-02-03"]
    assert composed.spaces == {"2030-02-03": space} and seen.dark is dark
    css = night_css(at, space, seen)
    assert css.count("--bg:" + at.colours["dark"]["bg"]) == (2 if dark else 1) and css.count("--bg:" + at.colours["light"]["bg"]) == (0 if dark else 1)


def test_a_choice_that_cannot_be_built_as_it_was_made_is_refused_with_a_code(tmp_path, plates):
    given = {"focus": [0.7, 0.2], "keep": [], "tones": [0.0, 0.1, 0.3], "dress": DRESS}
    with pytest.raises(ValueError) as stop:   # the page would come without the dress that was chosen for it
        composed_with(tmp_path, plates, 20, "aside", given)
    assert stop.value.code == "dress_without_scene"
    (tmp_path / "bright").mkdir()
    with pytest.raises(ValueError) as stop:
        composed_with(tmp_path / "bright", plates, 200, "light")
    assert stop.value.code == "not_possible"


@pytest.mark.parametrize("space", [*APART, "corner"])
def test_a_page_that_is_not_the_layout_that_was_picked_is_known(space):
    assert compose.fell_back(f"space: {space}", {"space": "whole"}) and not compose.fell_back(f"space: {space}", {"space": space})
