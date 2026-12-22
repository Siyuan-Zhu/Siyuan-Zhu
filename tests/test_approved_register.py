"""The register of the listening page: the twelve elements that the owner approved, and for each one a test that fails the day it can no longer be reached
through the real build (listen_page.build_site and main, compose, drawn, space and the style files they publish).

One row, one test. Rows 6 and 8 are not built yet (strict expected failures: the suite turns red the day they are built, and the register is then updated).
Rows 11 and 12 are not code. The press within 200 ms of the bar (row 7) is a browser check and belongs to the walk, not to this file.
"""
import json
import re
import sys

import pytest

from src.sound import compose
from src.sound.edition import read_night
from src.sound.listen_page import build_site, main, night_html
from src.sound.space import SPACES, PhotoFacts, allowed
from tests.test_compose import EDGE, FREE, SKY_NAME, UNDER, WHOLE
from tests.test_drawn import SCREEN, SHAPED
from tests.test_drawn_page import DATE, built as built_drawn_page, drawn as drawn_template
from tests.test_engrave import encoded
from tests.test_listen_page import PLATE_NAMES, Files, Page, marked, night, plates, silent  # noqa: F401

CALM = PhotoFacts()
OTHER, THIRD = "2030-02-04", "2030-02-05"

# One row for each element. The walk-only parts are named in the note of the row.
REGISTER = [
    (1, "ground", "a built night page opens in the night's own ground colour before any script runs"),
    (2, "arrival", "each place has its arrival (word rises, sentence rises, photograph comes into focus) and under reduced motion nothing moves"),
    (3, "photograph_fade", "the photograph's place shows the night's ground, and the photograph fades in over it in 1 to 1.6 s"),
    (4, "drawn_layouts", "with photographs given the builder makes every drawn layout the photograph allows, and a drawn pick gives a drawn page"),
    (5, "spaces", "the build chooses among the allowed spaces each night and refuses the window for a word or phrase that is too long"),
    (6, "art_director", "NOT BUILT: an art director for page compositions chooses by fit; shadow first"),
    (7, "music_bar", "a night with music has the bar; one without has no bar and no player hooks (the press within 200 ms is walk-only)"),
    (8, "interactive_credits", "NOT BUILT: the credits of a page are interactive"),
    (9, "drawn_phase_in", "a drawn page brings its word first, then its sentence, then the music, and each kind of drawing has its own delays"),
    (10, "privacy_link", "the privacy link follows the music unless the builder is told always or never; the privacy page is always built"),
    (11, "host_speed", "proved on the real host, not here"),
    (12, "open_taste", "the owner's own pick, not code"),
]


def test_every_row_of_the_register_has_one_test_and_every_row_test_has_a_row():
    assert [number for number, _, _ in REGISTER] == list(range(1, len(REGISTER) + 1))
    tests = [name for name in vars(sys.modules[__name__]) if re.match(r"test_row_\d+_", name) and callable(vars(sys.modules[__name__])[name])]
    numbered = [re.match(r"test_row_(\d+)_", name)[1] for name in tests]
    assert set(numbered) == {str(number) for number, _, _ in REGISTER}, "a row without a test, or a test without a row"


# What the tests read from the build


def site_of(tmp_path, plates, records, **more):  # noqa: F811
    report = build_site(records, plates, tmp_path / "site", **more)
    return tmp_path / "site", report


def html_of(site, date=DATE):
    return (site / date / "index.html").read_text("utf-8")


def published(site, html, name):
    """The text of the style or script file that the page names (the page names it under a mark of its content)."""
    stem, ending = name.rsplit(".", 1)
    href = re.search(rf'(?:href|src)="(/a/{re.escape(stem)}\.[0-9a-f]{{10}}\.{ending})"', html)
    assert href, f"the page does not name {name}"
    return (site / href[1][1:]).read_text("utf-8")


def block_at(css, start):
    depth = 0
    for index in range(start, len(css)):
        depth += {"{": 1, "}": -1}.get(css[index], 0)
        if css[index] == "}" and depth == 0:
            return css[start:index + 1]
    raise AssertionError("a block of the style is not closed")


def media(css, needle):
    """Every @media block whose query holds this text, whole."""
    return [block_at(css, hit.start()) for hit in re.finditer(r"@media [^{]*" + re.escape(needle) + r"[^{]*\{", css)]


def without_motion(css):
    for each in media(css, "prefers-reduced-motion:no-preference"):
        css = css.replace(each, "")
    return css


def long_word(date):
    record = night("S1_PLATE", date)
    record["word"] = record["piece"]["word"] = "Counterrevolutionary"
    record["lines"]["word"]["text"] = "Counterrevolutionary"
    return record


# Row 1


def test_row_1_a_night_page_opens_in_its_own_ground(tmp_path, plates):  # noqa: F811
    site, _ = site_of(tmp_path, plates, [night()])
    for html in (html_of(site), (site / "index.html").read_text("utf-8")):
        page = Page(html)
        sheets = [tag["href"] for tag in page.all("link") if tag.get("rel") == "stylesheet"]
        assert sheets[-1] == f"/{DATE}/" + marked(site / DATE, "night.css").name, "the night's own style is a style file of the page, not a script's work"
        # The ground is set by style files that stand before the first script, and every script waits until the page is laid out.
        assert html.rindex('rel="stylesheet"') < html.index("<script")
        assert all("defer" in script for script in page.all("script")) and not re.search(r"<script[^>]*>[^<]", html)
        assert "html{background:var(--bg)" in published(site, html, "page.css")
    night_style = marked(site / DATE, "night.css").read_text("utf-8")
    light, dark = night_style.split("@media (prefers-color-scheme:dark)")
    assert "--bg:#fcefee" in light and "--bg:#170d0c" in dark


# Row 2


def test_row_2_each_place_has_its_arrival_and_with_reduced_motion_nothing_moves(tmp_path, plates):  # noqa: F811
    site, _ = site_of(tmp_path, plates, [night()])
    html = html_of(site)
    space = published(site, html, "space.css")
    moving = "".join(media(space, "prefers-reduced-motion:no-preference"))
    assert re.search(r"\.word\{animation:rise", moving) and re.search(r"\.phrase\{animation:rise", moving), "the word and the sentence rise"
    expected = {  # the arrival of the photograph in each place that a plate may take
        ("above", "left"): r'\[data-place="above"\] figure img\{[^}]*animation:spread',
        ("on", "centre"): r'\[data-place="on"\] figure img\{animation:show',
        ("on", "left"): r'\[data-place="on"\] figure img\{animation:show',
        ("under", "left"): r'\[data-place="under"\]:not\(\[data-side="centre"\]\) figure img\{animation:show[^}]*focus',
        ("under", "centre"): r"\[data-space\] figure img\{animation:show[^}]*light",
    }
    seen = {}
    for template in ("S1_PLATE", "S1_SLEEVE", "S1_WALL", "S1_FRAME", "S1_CAESURA"):
        for each in SPACES:
            root = Page(night_html(read_night(night(template)), Files(), True, space=each, facts=CALM)).all("html")[0]
            seen[(root["data-place"], root["data-side"])] = each
    assert set(seen) == set(expected), "a place with no arrival, or an arrival for no place"
    for place, pattern in expected.items():
        assert re.search(pattern, moving), place
    assert "@keyframes focus{from{filter:blur" in space
    # Under reduced motion nothing moves: no animation, in any style of the page or of a drawn page, stands outside the query for motion.
    (tmp_path / "drawn").mkdir()
    _, drawn_html, _ = built_drawn_page(tmp_path / "drawn", plates, night(), drawn_template(night()))
    for name, text in (("space.css", space), ("page.css", published(site, html, "page.css")), ("drawn.css", published(tmp_path / "drawn" / "site", drawn_html, "drawn.css"))):
        assert "animation:" in "".join(media(text, "no-preference")) or name == "page.css"
        assert "animation" not in re.sub(r"@keyframes [\w]+\{(?:[^{}]|\{[^{}]*\})*\}", "", without_motion(text)), name


# Row 3


def test_row_3_the_photograph_arrives_over_the_night_s_own_ground(tmp_path, plates):  # noqa: F811
    site, _ = site_of(tmp_path, plates, [night()])
    html = html_of(site)
    page_style = published(site, html, "page.css")
    assert "figure img,figure .blank{display:block;width:100%;height:100%;object-fit:cover;background:var(--bg)}" in page_style
    assert Page(html).all("figure") and Page(html).all("img")
    fades = re.findall(r"figure img\{animation:show ([\d.]+)s", "".join(media(published(site, html, "space.css"), "prefers-reduced-motion:no-preference")))
    assert len(fades) >= 3 and all(1 <= float(seconds) <= 1.6 for seconds in fades), fades


# Row 4


@pytest.fixture(scope="module")
def drawn_build(tmp_path_factory):
    """One night with one photograph, built once by the command (a drawing takes seconds): every layout is made, and the pick is a drawn one."""
    folder = tmp_path_factory.mktemp("register-drawn")
    for name in ("records", "photographs", "facts", "plates"):
        (folder / name).mkdir()
    for name in PLATE_NAMES:
        (folder / "plates" / name).write_bytes(name.encode())
    (folder / "records" / f"{DATE}.json").write_text(json.dumps(night()))
    (folder / "photographs" / f"{DATE}.jpg").write_bytes(encoded(SCREEN, "JPEG"))
    (folder / "facts" / f"{DATE}.json").write_text(json.dumps({"focus": [0.5, 0.5], "keep": [], "tones": [0.1, 0.4, 0.8]}))
    code = main(["--records", str(folder / "records"), "--plates", str(folder / "plates"), "--out", str(folder / "out"),
                 "--photographs", str(folder / "photographs"), "--photo-facts", str(folder / "facts"), "--pick", FREE])
    return folder, code


@SHAPED
def test_row_4_with_photographs_the_builder_makes_every_drawn_layout_the_photograph_allows_and_a_drawn_pick_gives_a_drawn_page(drawn_build):
    folder, code = drawn_build
    assert code == 0
    said = json.loads((folder / "out-candidates" / "choices.json").read_text("utf-8"))[DATE]
    found = [each["name"] for each in said["candidates"]]
    # The photograph (a screen: dark ground, a lit rectangle) allows a word beside its lit part and under it, but no sky.
    assert {FREE, UNDER, WHOLE, EDGE} <= set(found) and SKY_NAME not in found
    for name in found:
        if name.startswith("drawn: "):
            assert (folder / "out-candidates" / DATE / compose.DRAWN[name[len("drawn: "):]] / f"{DATE}.bin").is_file(), name
    assert said["pick"] == FREE
    html = (folder / "out" / DATE / "index.html").read_text("utf-8")
    root = Page(html).all("html")[0]
    assert root["data-drawing"] == "free" and "/drawn." in html and not list((folder / "out").rglob("*-candidates"))


# Row 5


def test_row_5_the_build_chooses_among_the_allowed_spaces_each_night_and_refuses_the_window_for_a_long_word(tmp_path, plates):  # noqa: F811
    records = [night(), long_word(OTHER), long_word(THIRD)]
    asked = {DATE: "window", OTHER: "window", THIRD: "edge"}
    site, report = site_of(tmp_path, plates, records, spaces=asked, facts={date: CALM for date in asked})
    shown = {date: re.search(r'data-space="(\w+)"', html_of(site, date))[1] for date in asked}
    assert shown == {DATE: "window", OTHER: "whole", THIRD: "edge"}
    assert {date: note["space"] for date, note in report.pictures.items()} == shown
    assert allowed(read_night(records[0]), CALM) == SPACES and "window" not in allowed(read_night(records[1]), CALM)
    # With no facts about the photograph nothing but the whole photograph is allowed.
    site, _ = site_of(tmp_path / "none", plates, [night()], spaces={DATE: "edge"})
    assert 'data-space="whole"' in html_of(site)


# Row 6


@pytest.mark.xfail(strict=True, reason="not built: the art director chooses by fit; shadow first")
def test_row_6_an_art_director_chooses_the_composition_of_a_page_by_fit():
    # Not the plate's director of the edition (src.zeitgeist.plate.art_director): the one for the compositions of the listening page.
    import importlib

    module = importlib.import_module("src.sound.art_director")
    assert callable(module.choose)


# Row 7


def test_row_7_a_night_with_music_has_the_bar_and_a_night_without_has_neither_the_bar_nor_the_hooks(tmp_path, plates):  # noqa: F811
    # The press within 200 ms of the mark is a browser check: walk-only, not tested here.
    site, _ = site_of(tmp_path, plates, [night(), silent("S1_PLATE", OTHER)])
    with_music, without = Page(html_of(site)), Page(html_of(site, OTHER))
    assert len(with_music.classed("sound")) == len(with_music.all("audio")) == 1 and with_music.all("button") + with_music.classed("mark")
    scripts = [script["src"] for script in with_music.all("script")]
    assert any(re.fullmatch(r"/a/bar\.[0-9a-f]{10}\.js", each) for each in scripts) and published(site, html_of(site), "bar.js")
    html = html_of(site, OTHER)
    assert not without.classed("sound") and not without.all("audio") and not without.classed("music-credit") and not without.all("button")
    assert not re.search(r"bar\.|role=\"(slider|status)\"|<audio|class=\"(sound|bar|music-credit)\"", html)
    assert [script["src"].split(".")[0] for script in without.all("script")] == ["/a/picture"]


# Row 8


@pytest.mark.xfail(strict=True, reason="not built: the credits are interactive; the builder would write the element with the id credits as a details "
                   "element or give it a button that names it in aria-controls")
def test_row_8_the_credits_of_a_night_are_interactive(tmp_path, plates):  # noqa: F811
    site, _ = site_of(tmp_path, plates, [night()])
    page = Page(html_of(site))
    controls = [button for button in page.all("button") if button.get("aria-controls") == "credits" and "aria-expanded" in button]
    assert [tag for tag, attributes in page.tags if tag == "details" and attributes.get("id") == "credits"] or controls


# Row 9


@pytest.mark.parametrize("kind, slug", [("under", "under"), ("inside", "inside"), ("left free", "free"), ("in the sky", "sky")])
def test_row_9_a_drawn_page_phases_in_its_word_first_and_each_kind_has_its_own_delays(kind, slug, tmp_path, plates):  # noqa: F811
    record = night()
    note, html, _ = built_drawn_page(tmp_path, plates, record, drawn_template(record, kind))
    site = tmp_path / "site"
    root = Page(html).all("html")[0]
    assert note["template"] == "drawing.bin" and root["data-drawing"] == slug
    style, script = published(site, html, "drawn.css"), published(site, html, "drawn.js")
    assert all(state in script for state in ("state.in = 'wait'", "'cut'", "'late'", "state.in = 'done'"))
    motion = "".join(media(style, "prefers-reduced-motion:no-preference"))
    free = slug in ("free", "sky")

    def start(state, part):
        """When this part of the page starts to come, in this state of the drawing: the last rule of the style that names it, or None."""
        found = None
        for selector, rule in re.findall(r"([^{}]+)\{(animation:\w+ [\d.]+s linear ?[\d.]*s? both)\}", motion):
            kind = re.findall(r'data-drawing="(\w+)"', selector)
            if f'data-in="{state}"' in selector and f".{part}" in selector and (not kind or slug in kind):
                found = float((re.search(r"linear ([\d.]+)s", rule) or [0, 0])[1])
        return found

    # The order of reading: the word, the sentence, the music. A word under or inside the picture is there at once; a word in the picture waits
    # for its first strokes, or for 0.7 s if they are late. The sentence and the music wait for both.
    assert start("wait", "word") == (0.7 if free else 0) and start("cut", "word") == (None if free else 0)
    assert start("wait", "word") < start("wait", "phrase") <= start("wait", "sound")
    assert start("cut", "phrase") == (0.55 if free else 0.3) and start("cut", "phrase") < start("cut", "sound")


# Row 10


@pytest.mark.parametrize("asked, expected", [(None, (True, False, False)), (True, (True, True, True)), (False, (False, False, False))])
def test_row_10_the_privacy_link_follows_the_music_unless_the_builder_is_told_and_the_page_is_always_built(asked, expected, tmp_path, plates):  # noqa: F811
    site, _ = site_of(tmp_path, plates, [night(), silent("S1_PLATE", OTHER)], privacy_link=asked)
    # The newest night has no music, and the front page is a copy of it.
    linked = tuple('href="/privacy/?from=' in (site / name).read_text("utf-8") for name in (f"{DATE}/index.html", f"{OTHER}/index.html", "index.html"))
    assert linked == (expected[0], expected[1], expected[2])
    assert (site / "privacy" / "index.html").is_file()


@pytest.mark.parametrize("option, expected", [("music", (True, False)), ("always", (True, True)), ("never", (False, False))])
def test_row_10_the_command_takes_the_same_three_ways(option, expected, tmp_path, plates):  # noqa: F811
    records = tmp_path / "records"
    records.mkdir()
    for record in (night(), silent("S1_PLATE", OTHER)):
        (records / f"{record['date']}.json").write_text(json.dumps(record))
    assert main(["--records", str(records), "--plates", str(plates), "--out", str(tmp_path / "out"), "--privacy-link", option]) == 0
    assert tuple('href="/privacy/?from=' in (tmp_path / "out" / date / "index.html").read_text("utf-8") for date in (DATE, OTHER)) == expected
    assert (tmp_path / "out" / "privacy" / "index.html").is_file()


# Rows 11 and 12 are not code


@pytest.mark.skip(reason="proved on the real host by the walk and the standards rows; rerun after any change to what a page loads")
def test_row_11_the_page_is_fast_on_the_real_host():
    raise AssertionError("walk only")


@pytest.mark.skip(reason="the owner's pick; no code")
def test_row_12_the_open_taste_is_the_owner_s_own_pick():
    raise AssertionError("not code")
