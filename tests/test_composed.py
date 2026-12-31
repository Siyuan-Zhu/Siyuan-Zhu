"""A page that is built from the night's file (src/sound/composed.py): it stands alone, says in words and numbers what the file says, and leaves the photograph
as it was taken."""
import copy
import itertools
import json
from dataclasses import replace
from pathlib import Path
import re
from types import SimpleNamespace

import numpy as np
from PIL import Image, ImageDraw
import pytest

from src.site_publish import composition as made
from src.site_publish.composition import Impossible, read
from src.sound import composed, composed_look, composed_where, engrave
from src.sound.composed import ComposedPage, drawing_files, night_css, state
from src.sound.composed_where import over, seat, toward
from src.sound.drawn import _stamp
from src.sound.edition import contrast, read_night
from src.sound.engrave import H, W
from src.sound.listen_page import COMPOSED, PHOTO_WIDTHS, build_site
from tests.shaping import SHAPED
from tests.test_composition import GAUDETE, SOTTO_VOCE
from tests.test_drawn import raw_strokes
from tests.test_listen_page import night, plates  # noqa: F401 (plates is a fixture)

DATE = "2030-02-03"
ASSETS = Path(composed.__file__).parent / "assets"
PLAIN = {name: re.sub(r"/\*.*?\*/", "", (ASSETS / name).read_text("utf-8"), flags=re.S) for name in (*COMPOSED, "touch.css")}   # each file of the style without its comments
STYLE = "\n".join(PLAIN[name] for name in COMPOSED)


def a_drawing():
    return engrave.Drawing(raw_strokes((500, 260, 120), (500, 700, 120)), Image.new("RGB", (8, 6), "#884422"), "night", .3, 2, 40, .2, .25, .1)


def built(tmp_path, plates, file, name="site"):  # noqa: F811
    record = night()
    at, page = read_night(record), read(copy.deepcopy(file))
    drawing = drawing_files(at, page, a_drawing()) if page.picture == "drawing" else {}
    out = tmp_path / name
    report = build_site([record], plates, out, pages={DATE: ComposedPage(at, page, drawing)})
    folder = out / DATE
    return report, folder, (folder / "index.html").read_text("utf-8")


def sheets(html):
    return re.findall(r'<link rel="stylesheet" href="([^"]+)"', html)


def test_the_page_says_what_the_file_says_and_brings_its_own_style_only(tmp_path, plates):  # noqa: F811
    report, folder, html = built(tmp_path, plates, SOTTO_VOCE)
    root = re.search(r"<html [^>]*>", html)[0]
    for words in ('data-layout="composed"', 'data-frame="small"', 'data-moves="light"', 'data-bar="loudness"', 'data-arrival="light"', 'data-toward="right"'):
        assert words in root
    shared, own = sheets(html)
    assert re.fullmatch(r"/a/composed\.[0-9a-f]{10}\.css", shared) and own.startswith(f"/{DATE}/night.")
    assert "@font-face" in (folder.parent / shared[1:]).read_text("utf-8")
    assert '<i class="light" aria-hidden="true"></i>' in html and 'fetchpriority="high"' in html
    assert report.pictures[DATE]["space"] == "composed"
    wide, upright = (round(high * night()["photo_width"] / night()["photo_height"]) for high in (100, 45 / .56))
    assert f'sizes="(max-aspect-ratio:1/1) {upright}vh,{wide}vh"' in html      # small: as high as its door asks, also where that is wider than a phone


@SHAPED
def test_a_drawing_names_both_cuts_and_a_visitor_loads_one(tmp_path, plates):  # noqa: F811
    _, folder, html = built(tmp_path, plates, GAUDETE)
    script = re.search(r'<script src="/a/composed\.[^>]*>', html)[0]
    names = [re.search(rf'data-{name}="/{DATE}/([^"]+)"', script)[1] for name in ("wide", "upright", "ink")]
    assert all((folder / name).is_file() for name in names) and 'data-from="[0.0, 0.6, 1.0, 0.68]"' in script
    assert "engraving." in html and 'loading="lazy"' in html
    assert re.search(r'sizes="max\(100vw,\d+vh\)"', html)      # it fills the window, and on a phone it is wider than that
    _, _, plain = built(tmp_path, plates, SOTTO_VOCE, "plain")
    assert "engraving." not in plain


@SHAPED
def test_everything_that_is_read_can_be_built():
    """Every combination of the parts is refused in a sentence, or its page has every number and every rule that it needs."""
    at, marks = read_night(night()), {name: name for name in ("night.css", "wide.bin", "upright.bin", "flat.bin", "ink.webp", "shade.webp")}
    files = dict.fromkeys(("composed.css", "composed.js", "bar.js", "engraving.js", "shade.js", "shade.css", "icon.svg", *(font for _, _, font in composed_look.FONTS.values())), "/a/x")
    needed = {name for name in re.findall(r"var\(--([\w-]+)\)", STYLE)} - set(re.findall(r"(?:--|@property --)([\w-]+)[:{]", STYLE))
    only = {"light": {"gx", "gy", "gw", "gh", "mx", "my"}, "drawing": {prefix + name for prefix in "wp" for name in ("k", "kx", "ky")}, "small": {"tall", "ptall"}, "script": {"p", "i"}}
    accepted = 0
    for picture, frame, moves, bar, arrival, sentence in itertools.product(made.PICTURES, made.FRAMES, made.MOVES, made.BARS, made.ARRIVALS, made.SENTENCES):
        file = copy.deepcopy(SOTTO_VOCE)
        file["act"]["by"] = "visitor"
        file |= {"picture": {"kind": picture, "starts": [0, .6, 1, .7] if moves == "color" else None}, "frame": {"kind": frame, "focus": [.45, .45], "shows": None},
                 "moves": {"kind": moves, "light": SOTTO_VOCE["moves"]["light"] if moves == "light" else None}, "bar": bar, "arrival": arrival, "sentence": sentence}
        try:
            page = read(file)
        except Impossible:
            continue
        if why := composed.unbuilt(page):
            assert picture == "drawing" and arrival != "lines", why
            continue
        accepted += 1
        has = set(re.findall(r"--([\w-]+):", night_css(at, page)))
        assert needed - only["script"] - (set() if page.light else only["light"]) - (set() if picture == "drawing" else only["drawing"]) - (set() if frame == "small" else only["small"]) - (set() if over(page) else {"keep-at"}) <= has, (picture, frame, moves, arrival)
        html = ComposedPage(at, page, {"shade.webp": b""} if moves == "shade" else {}).html(files, marks)
        assert ('class="shade"' in html) == (moves == "shade")
        assert ("engraving" in html or "data-wide=" in html) == (picture == "drawing") and ("data-from=" in html) == (moves == "color")
        for name, value in (("frame", frame), ("arrival", arrival)):
            assert value == "window" or f'[data-{name}="{value}"]' in STYLE, value
    assert accepted >= 40


@pytest.mark.parametrize("part, value, why", [
    ("frame", {"kind": "small", "focus": [.45, .45], "shows": [.4, 0, .6, 1]}, "too little of the photograph"),
    ("word", {"place": "page", "on": "the dark that goes on", "wide": None, "phone": None}, "stands beside the photograph")])
def test_what_has_no_page_yet_is_refused_in_a_sentence(part, value, why):
    file = copy.deepcopy(SOTTO_VOCE)
    file["word"]["phone"] = [.1, .6, .4, .66]   # over the bar in every frame
    page = read(file | {part: value})
    assert why in composed.unbuilt(page)
    with pytest.raises(ValueError, match=why):
        ComposedPage(read_night(night()), page)


def touching(kind):
    """What a night's file says about its touch, laid over it."""
    return {"touch": {"kind": kind, "on": "the door", "at": None, "says": "Whoever stays sees more."}} | ({"sense": "under the voice: said low"} if kind == "sense" else {})


def test_a_touch_brings_its_files_and_only_then(tmp_path, plates):  # noqa: F811
    _, _, plain = built(tmp_path, plates, SOTTO_VOCE)
    assert "touch" not in plain and "class=\"sense\"" not in plain
    for kind in ("stay", "linger", "sense"):
        _, folder, html = built(tmp_path, plates, SOTTO_VOCE | touching(kind), kind)
        assert f'data-touch="{kind}"' in html and ('class="dawn"' in html) == (kind == "linger")
        assert ('<span class="sense">under the voice: said low</span></p>' in html) == (kind == "sense")
        shared = re.findall(r'(?:href|src)="(/a/touch\.[^"]+)"', html)
        assert len(shared) == 2 and all((folder.parent / name[1:]).is_file() for name in shared)


def test_a_photograph_that_fades_to_one_side_makes_room_there_for_the_words():
    for left, side in ((.05, "left"), (.7, "right")):
        file = copy.deepcopy(SOTTO_VOCE) | {"frame": {"kind": "side", "focus": [.45, .45], "shows": None}, "keep": []}
        file["word"] |= {"wide": [left, .6, left + .25, .7]}
        assert composed.state(read_night(night()), read(file))["side"] == side


def test_a_foot_on_the_ground_is_said_on_the_page_and_is_only_for_a_photograph_that_fills_the_window():
    file = copy.deepcopy(SOTTO_VOCE) | {"frame": {"kind": "window", "focus": [.45, .45], "shows": None, "foot": "ground"}, "keep": []}
    file["word"]["phone"] = [.1, .5, .4, .56]
    assert composed.state(read_night(night()), read(file))["foot"] == "ground"
    assert "foot" not in composed.state(read_night(night()), read(file | {"frame": {"kind": "window", "focus": [.45, .45], "shows": None}}))
    for frame in ("small", "paper", "side"):
        with pytest.raises(Impossible, match="fills the window fades"):
            read(file | {"frame": file["frame"] | {"kind": frame}})


def test_a_drawing_whose_lines_do_not_come_first_is_refused():
    assert "lines come first" in composed.unbuilt(read(copy.deepcopy(GAUDETE) | {"arrival": "word"}))
    assert composed.unbuilt(read(GAUDETE)) is None and composed.unbuilt(read(SOTTO_VOCE)) is None


@pytest.mark.parametrize("name, letter", [("caslond", "B"), ("instr", "G"), ("caslond", "A"), ("instr_i", "B")])
def test_the_sentence_begins_where_the_word_is_seen_to_begin(name, letter):
    sheet = Image.new("L", (1400, 1200))
    ImageDraw.Draw(sheet).text((300, 900), letter, font=composed_look._font(name, 400, 1000), fill=255, anchor="ls")
    seen = np.flatnonzero(np.asarray(sheet).max(axis=0) > 64)[0] - 300
    assert composed_look._bearing(SimpleNamespace(font=name, weight=400, word=letter + "ilan")) * 1000 == pytest.approx(seen, abs=3)


def test_the_text_of_a_drawing_lies_where_its_letters_are_cut_out():
    at, page = read_night(night()), read(GAUDETE)
    css, place = night_css(at, page), composed_where.seat(at, page, "wide")
    size, left, bear = (float(re.search(rf"--{name}:([^;]+);", css)[1]) for name in ("wk", "wkx", "bear"))
    assert bear > 0 and (left - size * bear) * composed_where.W == pytest.approx(place.x, abs=1)


@pytest.mark.parametrize("ink, ground", [("#d6c4b0", "#010101"), ("#2b2622", "#f1eeea"), ("#767676", "#ffffff"), ("#8a8a8a", "#101010")])
def test_a_bar_at_rest_is_seen_on_every_ground(ink, ground):
    quiet = composed_look._quiet(ink, ground)
    assert contrast(quiet, ground) >= 3 and contrast(quiet, ground) <= contrast(ink, ground)
    assert contrast(composed_look._mix(quiet, ground, composed_look.LINE), ground) >= 3 or quiet == ink
    assert f"var(--quiet) {composed_look.LINE:.0%}" in STYLE and "opacity" not in re.search(r"\.track \.base\{([^}]*)\}", STYLE)[1]


def test_a_small_photograph_is_as_high_as_its_tallest_marked_part_asks():
    def high(*parts):
        page = replace(read(SOTTO_VOCE), keep=tuple((0.1, 0.1, 0.2, 0.1 + part) for part in parts))
        return composed_where.tall(page, "wide"), composed_where.tall(page, "upright")
    assert high(.56) == pytest.approx((1, .45 / .56)) and high(.7, .3) == pytest.approx((.8, .7))
    assert high(.2) == (1, 1) and high(.9) == (.7, .7) and high() == (.7, .7)   # never higher than the window, never lost in it


def test_what_waits_for_the_count_comes_without_it_too():
    """The photograph comes with the first strokes. A script that never came, or a recording that is gone, must not leave the page empty."""
    motion = STYLE[STYLE.index("prefers-reduced-motion:no-preference"):]
    waits = '[data-arrival="photograph"][data-bar="strokes"]'
    assert re.search(re.escape(waits) + r" :is\(figure,\.word,\.phrase,footer\)\{animation-delay:\d+s\}", motion)
    assert waits + '[data-music="gone"]:not([data-begun]) :is(figure,.word,.phrase,footer){animation-delay:' in motion
    counted = "".join(line for line in motion.splitlines() if waits in line or ".count[data-first]" in line)
    assert "data-sound" not in counted and "[data-begun] figure{animation:nearer" in counted   # begun stays when the recording fails, so nothing arrives twice
    assert " both" not in motion[:motion.index("@keyframes")]   # what has arrived is left as it is, and no layer is kept for it
    assert waits not in STYLE[:STYLE.index("prefers-reduced-motion:no-preference")]   # with less motion everything is there at once


def test_a_drawing_names_who_took_the_photograph_that_it_was_drawn_from(tmp_path, plates):  # noqa: F811
    _, _, photograph = built(tmp_path, plates, SOTTO_VOCE)
    _, _, drawing = built(tmp_path, plates, GAUDETE, "drawing")
    assert "Photograph:</dt>" in photograph and "Drawn from a photograph by</dt>" in drawing and "Photograph:</dt>" not in drawing


def test_what_was_lit_stays_lit_also_for_who_asked_for_less_motion():
    moving = PLAIN["composed-when.css"]
    still = moving[:moving.index("@media screen and (prefers-reduced-motion:no-preference)")]
    assert '[data-moves="light"]{--near:var(--reach,0)}' in still


def test_a_word_that_no_piece_will_light_is_lit_from_the_start(plates, tmp_path):  # noqa: F811
    """--reach is how far the piece is (bar.js); touch.css takes the larger of it and the hand's own light, so it holds for every touch."""
    assert '[data-moves="light"]:is(:not([data-bar]),[data-music="gone"]:not([data-sound="here"])){--reach:1!important}' in PLAIN["composed-when.css"]
    silent = night() | {"piece": None, "recording": None}
    build_site([silent], plates, tmp_path / "site", pages={DATE: ComposedPage(read_night(silent), read(SOTTO_VOCE))})
    tag = re.search(r"<html[^>]*>", (tmp_path / "site" / DATE / "index.html").read_text("utf-8"))[0]
    assert 'data-moves="light"' in tag and "data-bar" not in tag


def test_the_same_file_gives_the_same_page(tmp_path, plates):  # noqa: F811
    first, again = (built(tmp_path, plates, SOTTO_VOCE, name)[2] for name in ("first", "again"))
    assert first == again


def test_a_night_without_a_piece_has_no_bar_and_no_script_of_one(plates, tmp_path):  # noqa: F811
    silent = night() | {"piece": None, "recording": None}
    at, page = read_night(silent), read(SOTTO_VOCE)
    build_site([silent], plates, tmp_path / "site", pages={DATE: ComposedPage(at, page)})
    html = (tmp_path / "site" / DATE / "index.html").read_text("utf-8")
    assert "<audio" not in html and "/a/bar." not in html


def test_words_from_outside_are_escaped(tmp_path, plates):  # noqa: F811
    record = night() | {"phrase": "A <b>light</b> & \"more\"."}
    record["lines"]["phrase"][0]["text"] = record["phrase"]
    at = replace(read_night(record), word='A <i>"word"')   # read_night refuses such a word; the page doesn't count on it
    html = ComposedPage(at, read(SOTTO_VOCE)).html(*named(tmp_path, plates))
    assert "<b>" not in html and "&lt;b&gt;light&lt;/b&gt; &amp;" in html
    assert '<i>"' not in html and html.count("A &lt;i&gt;&quot;word&quot;") == 4   # title, description, the name of the photograph, heading


def test_a_page_without_its_photograph_shows_its_word_on_the_ground():
    """The word's colour was chosen for the photograph; --beside can be read on the ground."""
    assert '[data-photo="none"]:not([data-picture="drawing"]) body{--now:var(--beside)}' in STYLE
    assert re.search(r"\.word\{[^}]*color:var\(--now\)", STYLE) and "var(--word)" not in re.search(r'\[data-moves="light"\] \.word span\{[^}]*\}', STYLE)[0]   # the plain word and the lit one both follow it


@SHAPED
def test_a_drawing_says_without_a_script_that_the_photograph_stands_in_for_it(tmp_path, plates):  # noqa: F811
    tag = re.search(r"<html[^>]*>", built(tmp_path, plates, GAUDETE)[2])[0]
    assert 'data-picture="photograph"' in tag and 'data-asked="drawing"' in tag and '[data-picture="photograph"][data-asked="drawing"] body{--now:var(--ink)}' in STYLE


def named(tmp_path, plates):  # noqa: F811
    """The names of the shared files and of the night's own, as a build gives them."""
    _, folder, html = built(tmp_path, plates, SOTTO_VOCE, "names")
    shared = {re.sub(r"\.[0-9a-f]{10}(?=\.)", "", path.name): f"/a/{path.name}" for path in (folder.parent / "a").iterdir()}
    return shared, {"night.css": sheets(html)[1].rsplit("/", 1)[1]}


def test_the_light_stands_where_the_file_names_it_and_fades_outside():
    numbers = {name: float(value) for name, value in re.findall(r"--(g[xywh]|m[xy]):([-\d.]+);", night_css(read_night(night()), read(SOTTO_VOCE)))}
    left, top, right, bottom = SOTTO_VOCE["moves"]["light"]
    assert numbers["gx"] < left and numbers["gx"] + numbers["gw"] > right and numbers["gy"] < top and numbers["gy"] + numbers["gh"] > bottom
    assert numbers["mx"] == pytest.approx((left + right) / 2, abs=1e-3) and numbers["my"] == pytest.approx((top + bottom) / 2, abs=1e-3)


def test_the_word_knows_on_which_side_its_light_stands():
    page = read(SOTTO_VOCE)
    assert toward(page) == "right"
    left = copy.deepcopy(SOTTO_VOCE)
    left["word"].update(wide=[.55, .66, .9, .72])
    assert toward(read(left)) == "left"
    assert toward(read(GAUDETE)) is None


@SHAPED
@pytest.mark.parametrize("window", composed_where.WINDOWS)
def test_a_word_cut_out_of_the_lines_stays_inside_the_window(window):
    """Also in windows that the list doesn't name, and for a word that somebody put near an edge."""
    by_the_edge = copy.deepcopy(GAUDETE)
    by_the_edge["frame"]["focus"] = [.2, .5]
    by_the_edge["word"].update(wide=[.55, .02, .97, .2], phone=[.55, .02, .97, .2])
    shapes = {"wide": ((1000, 900), (1280, 720), (1366, 1024), (844, 390), (3440, 1440)), "upright": ((390, 844), (600, 960), (900, 1000))}
    for file, (across, down) in itertools.product((GAUDETE, by_the_edge), composed_where.WINDOWS[window] + shapes[window]):
        page = read(file)
        place, scale = seat(read_night(night()), page, window), max(across / W, down / H)
        left, top = (across - W * scale) * page.focus[0], (down - H * scale) * page.focus[1]
        if window == "wide":   # there the sheet gives way (composed.css does the same)
            left, top, _ = composed_where.sheet(place, page, across, down)
        assert left + place.x * scale >= 20 and left + (place.x + place.width) * scale <= across - 20, (across, down)
        assert top + (place.base - place.cap) * scale > 14 and top + place.base * scale < down - 14, (across, down)


@pytest.mark.parametrize("wide", [[.578, .079, .978, .271], [.728, .029, .978, .142], [.019, .539, .639, .671], [.3, .3, .7, .5]])
def test_a_word_in_a_drawing_stands_where_it_was_put_on_a_wide_window(wide):
    file = copy.deepcopy(GAUDETE)
    file["word"]["wide"], file["keep"] = wide, []
    place = seat(read_night(night()), read(file), "wide")
    assert place.x / W >= wide[0] - .001 and (place.x + place.width) / W <= wide[2] + .001
    assert place.base - place.cap / 2 == pytest.approx(H * (wide[1] + wide[3]) / 2, abs=10)   # and as far from the sheet's edge as every window asks


@pytest.mark.parametrize("word", ["Lantern", "Orison", "Vigil"])
def test_the_style_knows_where_the_letters_are_cut_out_of_the_lines(word):
    """The first letter begins on, right of and left of its place."""
    at = read_night(json.loads(json.dumps(night()).replace('"Lantern"', json.dumps(word))))
    values = dict(re.findall(r"--(\w+):([-\d.]+);", night_css(at, read(GAUDETE))))
    for prefix, window in (("w", "wide"), ("p", "upright")):
        place = seat(at, read(GAUDETE), window)
        cut = _stamp(composed_where.Lettering.of(at), place.size, place.x, place.base, (W, H)).getbbox()
        assert float(values[prefix + "kx"]) * W == pytest.approx(cut[0], abs=1.5)


def test_only_a_word_cut_out_of_the_lines_keeps_above_the_part_that_runs_out_over_a_strip():
    low = copy.deepcopy(GAUDETE)
    low["frame"]["kind"], low["word"]["wide"], low["keep"] = "paper", [.1, .85, .5, .95], []
    at, dark = read_night(night()), read(low)
    dark = replace(dark, colours=dark.colours | {"word": dark.colours["ground"]})
    bright = replace(dark, colours=dark.colours | {"word": dark.colours["ink"]})
    assert state(at, dark)["lies"] == "photograph" and "lies" not in state(at, bright)
    assert seat(at, dark, "wide").base <= .85 * H < seat(at, bright, "wide").base


@pytest.mark.parametrize("wide, stands_high", [([.019, .079, .419, .271], True), ([.019, .642, .419, .733], False)])
def test_the_credits_beside_a_photograph_make_way_for_a_word_that_stands_high(wide, stands_high):
    file = copy.deepcopy(SOTTO_VOCE)
    file["frame"].update(kind="side", shows=None)
    file["word"].update(wide=wide, phone="foot")
    file["keep"] = []
    assert ("high" in state(read_night(night()), read(file))) is stands_high
    assert '[data-side="left"] footer' not in STYLE.split("@media not all and (max-aspect-ratio:1/1){")[0], "on a phone the credits stand on the page's own edge"


def test_nothing_on_the_page_changes_the_photograph():
    """What touches it is the window's cut, a fade at its own edge, and a light of its own that grows."""
    for rule in re.findall(r"([^{}]*\bfigure\b[^{}]*)\{([^{}]*)\}", STYLE):
        assert not re.search(r"(?<![-\w])filter:|transform:|object-fit", rule[1]) or "print" in rule[0] or "static" in rule[1], rule
    blends = re.findall(r"([^{}]*)\{[^{}]*mix-blend-mode:([\w-]+)", STYLE)
    assert [(name.strip(), kind) for name, kind in blends] == [(".light", "color-dodge")]


def test_movement_is_only_for_who_did_not_ask_for_less():
    moving = STYLE.index("@media screen and (prefers-reduced-motion:no-preference)")
    assert not re.search(r"(?<![-\w])(?:animation|transition):", STYLE[:moving].replace("transition:opacity .15s", ""))


def test_neither_cut_needs_the_other(plates, tmp_path):  # noqa: F811
    at, page = read_night(night()), read(GAUDETE)
    files = drawing_files(at, page, a_drawing())
    assert set(files) == {"wide.bin", "upright.bin", "flat.bin", "ink.webp"} and len({files[f"{window}.bin"] for window in ("wide", "upright", "flat")}) == 3


def test_a_long_title_is_named_so_that_a_low_window_gives_it_room(tmp_path, plates):  # noqa: F811
    at = read_night(night())
    assert "long" not in composed.state(at, read(SOTTO_VOCE))
    long = replace(at, piece=at.piece | {"title": "The very long road that leads home through the snow"})
    assert " data-long " in ComposedPage(long, read(SOTTO_VOCE)).html(*named(tmp_path, plates))


def test_what_plays_stands_in_the_flow_so_that_a_long_title_never_leaves_the_window():
    assert not re.search(r"\.sound\{[^}]*position:absolute", STYLE)
    assert re.search(r"main\{display:flex;flex-direction:column;justify-content:flex-end", STYLE) and re.search(r"footer\{[^}]*max-width:", STYLE)


def test_on_a_phone_the_word_stands_over_what_must_be_seen_when_its_place_ends_above_it():
    above = copy.deepcopy(SOTTO_VOCE)
    above["word"]["phone"] = [.3, .02, .7, .16]
    page, numbers = read(above), night_css(read_night(night()), read(above))
    assert over(page) and "--keep-at:0.17;" in numbers and "over" in state(read_night(night()), page)
    assert not over(read(SOTTO_VOCE)) and "--keep-at" not in night_css(read_night(night()), read(SOTTO_VOCE))
    above["frame"] = {"kind": "window", "focus": [.45, .45], "shows": None}
    assert not over(read(above))


def test_a_phone_on_its_side_has_the_words_beside_the_photograph_on_the_side_that_is_free():
    at, file = read_night(night()), copy.deepcopy(SOTTO_VOCE)
    file["keep"] = [[.4, .1, .6, .7]]
    assert "flat" not in composed.state(at, read(file)) and "--seen:0.5;" in composed.night_css(at, read(file))
    file["frame"]["shows"], file["keep"] = None, [[.7, .1, .95, .7]]   # there it would run out into the ground
    assert composed.state(at, read(file))["flat"] == "left"


def test_a_word_that_was_chosen_for_a_bright_sky_takes_the_ink_where_it_stands_on_the_ground():
    at, file = read_night(night()), copy.deepcopy(SOTTO_VOCE)
    colours = read(file).colours
    assert f"--beside:{colours['word']};" in composed.night_css(at, read(file))
    file["colours"]["word"] = {**file["colours"]["word"], "is": colours["ground"]}
    assert f"--beside:{colours['ink']};" in composed.night_css(at, read(file))


@pytest.mark.parametrize("word, least", [("#ffffff", 75), ("#8a7a5c", 75), ("#77684e", 85)])
def test_a_letter_without_light_can_still_be_read(word, least):
    part = composed_look._least_lit(word, "#0a0800")
    assert part >= least and contrast(composed_look._mix(word, "#0a0800", part / 100), "#0a0800") >= 3.3


@pytest.mark.parametrize("word, ground", [("#f3d8bf", "#111215"), ("#d2d2d0", "#0b1413"), ("#5a1720", "#bccdd4")])
def test_a_word_is_one_word_before_its_light_has_come(word, ground):
    """Its dimmest letter stands at least three quarters as far from the ground as its brightest, light on dark and dark on light, or the two look like letters of two words. And it leaves the light something to do."""
    light = lambda colour: 116 * max(contrast(colour, "#000000") * .05 - .05, .008856) ** (1 / 3) - 16
    dim = composed_look._mix(word, ground, composed_look._least_lit(word, ground) / 100)
    far, near = abs(light(word) - light(ground)), abs(light(dim) - light(ground))
    assert .7 <= near / far <= .85


# The words on <html> by the part that they belong to. Where: where everything stands. When: what moves, comes and answers. Look: how the letters are set. The picture is a part of its own.
PARTS = {
    "where": "frame phone tablet lies high credits side foot sentence toward falls over head flat long",
    "when": "moves bar arrival touch state sound music wait begun first hand alone says",
    "look": "upper italic",
    "picture": "picture asked in photo",
}


# What each file of the style reads from the others. It can be changed alone as long as it keeps to this.
READS = {
    "composed.css": "small say",
    "composed-look.css": "type",
    "composed-where.css": "strip takes row sign runs-out open a hides",
    "composed-picture.css": "SW SH W H fx fy edge under at-foot at-sentence behind drawn goes",
    "composed-when.css": "small p X Y W H falls stays now keeps",
    "composed-print.css": "",
    "touch.css": "X Y W H reach",
}


def test_every_rule_of_the_style_stands_with_the_one_part_that_it_names():
    """No rule names choices of two parts, so that each part can be changed and tested alone. A new word is given to a part here first."""
    of, home, count = {word: part for part, words in PARTS.items() for word in words.split()}, {name: name.split("-")[-1][:-4] for name in COMPOSED[1:]} | {"touch.css": "when"}, 0
    for name, css in PLAIN.items():
        for words in (re.findall(r"\[data-([a-z]+)", rule) for rule in re.findall(r"([^{};]+)\{[^{}]*\}", css)):
            count += bool(words)
            assert {of[word] for word in words} <= {"picture" if name == "composed-print.css" else home.get(name)}, (name, words)
    assert count > 100


def comes_to(term: str, across: int, **given: str) -> float:
    """What a length of the style comes to in a window so many pixels wide, with these names given."""
    while found := re.search(r"var\(--([\w-]+)", term):
        depth, end = 1, found.end()
        while depth:
            depth, end = depth + {"(": 1, ")": -1}.get(term[end], 0), end + 1
        term = f"{term[:found.start()]}({given.get(found[1]) or term[found.end():end - 1].lstrip(',')}){term[end:]}"
    term = re.sub(r"([\d.]+)(vw|px)", lambda length: str(float(length[1]) * (across / 100 if length[2] == "vw" else 1)), term)
    return eval(term.replace("calc", ""), {"__builtins__": {}, "min": min, "max": max, "clamp": lambda least, wanted, most: max(least, min(wanted, most))})   # the term is our own style's


def bar_on_a_strip(starts: float, long: float, says: float = 0, **more: str) -> float:
    """How wide the bar is in a window 1440 px wide under a word that starts there and is so long, and under a sentence so long, 0 for one that stands elsewhere.
    The page's edge is 46 px, the credits leave 1048 px, and a sentence of 20 px takes a second line at 600 px."""
    rule = re.search(r'\[data-frame="paper"\] \.sound\{(--most[^}]+)\}', PLAIN["composed-where.css"])[1]
    if says:
        rule += ";" + re.search(r'\[data-frame="paper"\]\[data-sentence="bar"\] \.sound\{([^}]+)\}', PLAIN["composed-where.css"])[1]
    terms = dict(part.removeprefix("--").split(":", 1) for part in rule.split(";"))
    return comes_to(terms["width"], 1440, **{**terms, "edge": "46px", "small": "15px", "left": f"{starts}px", "type": "100px", "wl": str(long / 100), "say": "20px", "sl": str(says / 20), **more})


@pytest.mark.parametrize("starts, long, says, bar, why", [
    (46, 560, 0, 560, "under the last letter"),
    (460, 560, 0, 974, "under the last letter of a word that starts further in"),
    (1000, 394, 0, 954, "under the first letter, where the last one stands over the credits"),
    (46, 1300, 0, 1048, "before the credits, where both ends of the word are out of reach"),
    (1200, 180, 0, 1048, "before the credits, where the whole word stands over them"),
    (46, 100, 0, 240, "long enough to be used under a short word"),
    (46, 560, 507, 560, "under the word, which runs farther than the sentence"),
    (46, 250, 507, 507, "under the sentence, which runs farther than the word"),
    (1000, 394, 507, 954, "under the first letter, which stands farther than the sentence ends"),
    (446, 900, 507, 507, "under the sentence, where the word begins before its end and ends over the credits"),
    (46, 250, 620, 250, "under the word, where the sentence takes two lines")])
def test_the_bar_on_a_strip_ends_where_the_words_over_it_give_it_an_edge(starts, long, says, bar, why):
    assert bar_on_a_strip(starts, long, says) == pytest.approx(bar), why


def test_the_page_knows_how_long_its_sentence_is_on_one_line_upright_and_slanted():
    lengths = []
    for font in ("corm", "corm_i"):
        record = night()
        for line in record["lines"]["phrase"]:
            line["font"] = font
        lengths.append(float(re.search(r"--sl:([^;]+);", night_css(read_night(record), read(copy.deepcopy(SOTTO_VOCE))))[1]))
    letters = len(record["phrase"])
    assert .3 * letters < lengths[1] < lengths[0] < .55 * letters


def test_a_bar_that_counts_in_strokes_keeps_its_own_width_on_a_strip():
    """Under a short word its strokes would stand too close to be told apart."""
    assert '[data-bar="strokes"]{--row:66vw;' in PLAIN["composed-when.css"] and '[data-bar="strokes"] .title{width:auto}' in PLAIN["composed-when.css"]
    assert bar_on_a_strip(46, 100, row="66vw") == pytest.approx(950.4)


def test_a_phone_held_sideways_and_an_upright_window_know_nothing_of_that_edge():
    """There the bar has a column of its own, and a title as wide as the window would be cut off."""
    only = re.search(r"@media not all and \(max-aspect-ratio:1/1\)\{\s*@media \(min-height:481px\)\{(.*?)\n  \}\n\}", PLAIN["composed-where.css"], re.S)[1]
    assert "--most" in only and ".title{width:max-content" in only
    assert (only.count("--most:"), only.count("max-content")) == (PLAIN["composed-where.css"].count("--most:"), len(re.findall(r"\.title\{width:max-content", PLAIN["composed-where.css"])))


def box_of(rule: str, across: int, **given: str) -> list[float]:
    """left, top, right and bottom of what a rule places."""
    terms = dict(part.split(":", 1) for part in rule.split(";") if ":" in part)
    left, top, wide, high = (comes_to(terms[side], across, **given) for side in ("left", "top", "width", "height"))
    return [left, top, left + wide, top + high]


def test_the_photographs_own_edge_never_shows():
    """The picture service leaves a dark row at the edge of some sizes. The page keeps the outermost row out of the window on every side, and in the smallest size half a row more, because a browser that enlarges it smears the row into the next."""
    rule, trim = (re.search(pattern, PLAIN["composed-where.css"], re.M)[1] for pattern in (r"^figure img\{([^}]+)\}", r"--trim:([\d.]+);"))
    shape, high = 1.5, 600
    left, top, right, bottom = box_of(rule, 900, X="0px", Y="0px", W=f"{high * shape}px", H=f"{high}px", trim=trim)
    row = high / (min(PHOTO_WIDTHS) / shape)
    assert all(1.5 * row < out < 2 * row for out in (-top, bottom - high)) and all(1.5 * row < out < 3 * row for out in (-left, right - high * shape))
    assert float(trim) <= .003, "more than that is a cut that a visitor could notice"
    assert (right - left) / (bottom - top) == pytest.approx(shape), "it keeps its shape"


def test_a_photograph_under_its_drawing_keeps_its_edge():
    """There every line lies on what it was drawn from."""
    assert '[data-asked="drawing"] body{--trim:0}' in PLAIN["composed-picture.css"]
    rule = re.search(r"^figure img\{([^}]+)\}", PLAIN["composed-where.css"], re.M)[1]
    assert box_of(rule, 900, X="-20px", Y="0px", W="900px", H="600px", trim="0") == [-20, 0, 880, 600]


@pytest.mark.parametrize("across, small", [(700, 17), (744, 17.112), (820, 18.86), (1024, 20)])
def test_the_small_lines_of_an_upright_tablet_are_larger_than_those_of_a_phone(across, small):
    """A tablet has a phone's order, and its word and sentence grow with the window. The date, the credits and the bar's own words grow too, and stay below the sentence."""
    css = PLAIN["composed-where.css"]
    order = re.search(r"\[data-phone\] body:not\(#_\)\{([^}]+)\}", css)[1]
    tablet = re.search(r"@media \(max-aspect-ratio:1/1\) and \(min-width:700px\)\{\s*\[data-phone\] body:not\(#_\)\{--small:([^}]+)\}", css)
    assert "--small:15px" in order and tablet.start() > css.index(order), "it comes behind the rule that it changes"
    here = comes_to(tablet[1], across)
    assert here == pytest.approx(small)
    assert 1.27 * here < comes_to(re.search(r"--say:([^;]+)", order)[1], across), "the piece never speaks louder than the sentence"


def on_a_computer() -> str:
    """The rules of the bar for a wide window that isn't low."""
    return re.search(r"@media not all and \(max-aspect-ratio:1/1\)\{\s*@media \(min-height:481px\)\{(.*?)\n  \}\n\}", PLAIN["composed.css"], re.S)[1]


@pytest.mark.parametrize("across, small, say, sign", [(1024, 15, 20, 18), (1440, 15, 28.08, 25.272), (1920, 18.05, 34, 30.6)])
def test_on_a_computer_the_play_sign_is_as_strong_as_the_sentence(across, small, say, sign):
    """A visitor finds it with the sentence and not after it. The words and the line of the bar stay as small as they are."""
    size = re.search(r"\.bar\{[^}]*--sign:([^;}]+)", on_a_computer())[1]
    here = comes_to(size, across, small=f"{small}px", say=f"{say}px")
    capital = .63 * say   # of Cormorant
    assert here == pytest.approx(sign) and capital < here < 1.5 * capital + 1
    assert comes_to(size, across, small="19px", say="20px") == pytest.approx(1.14 * 19), "never smaller than elsewhere"


@pytest.mark.parametrize("sign, press", [(17, 44), (30, 44), (70, 70)])
def test_a_press_on_any_part_of_the_play_sign_counts(sign, press):
    rule = dict(part.split(":", 1) for part in re.search(r"^\.mark\{([^}]+)\}", PLAIN["composed.css"], re.M)[1].split(";"))
    given = {"sign": f"{sign}px", "press": rule["--press"]}
    above, right, below, left = (comes_to(side, 1440, **given) for side in re.split(r" (?=calc)", rule["margin"]))
    assert comes_to(rule["width"], 1440, **given) == comes_to(rule["height"], 1440, **given) == press
    assert left + press / 2 == pytest.approx(sign / 2), "the sign begins at the word's own edge"
    assert left + press + right == pytest.approx(sign + 1.5) and above + press + below == pytest.approx(40), "and takes its own room in the bar, no more"


def test_on_a_computer_the_title_begins_where_the_line_begins():
    """Over a sign of that size its letters would touch it. Elsewhere the title keeps the whole width."""
    assert 'grid-template:". title title" auto "mark track time" 40px/' in on_a_computer()
    assert PLAIN["composed.css"].count('"title title title"') == 1 and '"title title title"' not in on_a_computer()
    longest = re.search(r'\[data-frame="paper"\] \.title\{width:max-content;max-width:([^}]+)\}', PLAIN["composed-where.css"])[1]
    room = comes_to(longest, 1440, edge="46px", small="15px", sign="25px")
    assert room == pytest.approx(1440 - 2 * 46 - 20 * 15 - (25 + 1.5 + 18)), "a long one still ends before the credits"


def test_while_the_piece_plays_its_sign_is_as_quiet_as_the_bar():
    """The large sign is there to be found. Once it is pressed the page belongs to the photograph and the word, and what moves in the bar stays small."""
    assert '.bar[data-state=plays] .mark svg{width:calc(var(--small)*1.14);height:calc(var(--small)*1.14*14/13)}' in PLAIN["composed-when.css"]


def credits_of(**more) -> dict[str, str]:
    """Each line of the credits by its label, as it stands on a composed page."""
    record = night()
    record["piece"] |= {name: value for name, value in more.items() if name != "name"}
    record["photo"] |= {name: value for name, value in more.items() if name == "name"}
    html = ComposedPage(read_night(record), read(copy.deepcopy(SOTTO_VOCE)), {}).html(dict.fromkeys(("composed.css", "composed.js", "bar.js", "icon.svg", *(font for _, _, font in composed_look.FONTS.values())), "/a/x"), {"night.css": "night.css"})
    return dict(re.findall(r'<dt class="caps">([^<]*)</dt>(<dd.*?</dd>)', html))


@pytest.mark.parametrize("maker, long", [("Sample Ensemble", False), ("Sample Ensemble Trio", True), ("The Philharmonic Ensemble of Somewhere", True), ("Ann & the Very Long Chamber Players", True), ("iiiiiiiiiiiiiiiiiiiiiiii", False)])
def test_a_label_never_stands_alone_beside_a_long_name(maker, long):
    """The credits are twenty letters' sizes wide. What doesn't fit there breaks behind the name and not before it. Letters are measured and not counted."""
    lines = credits_of(maker=maker)
    assert lines["Music:"].startswith('<dd class="long">' if long else "<dd>") and lines["Photograph:"].startswith("<dd>")


def test_a_photographer_with_a_long_name_stands_beside_the_label_too():
    line = credits_of(name="Maximiliane Hohenstein-Wittelsbach")["Photograph:"]
    assert line.startswith('<dd class="long">') and re.search(r'</a> <span class="end"><span class="dot">[^<]*</span><a [^>]*>Unsplash</a></span></dd>', line)


def test_what_comes_behind_a_long_name_has_a_line_of_its_own_and_no_dot_before_it():
    css = PLAIN["composed.css"]
    assert "footer dl dd.long{display:inline}.long .end{display:block}.long .dot{display:none}" in css
    assert css.index("footer dl dd{display:inline-block") < css.index("footer dl dd.long{")


def test_a_bar_that_counts_keeps_its_own_play_sign():
    assert '[data-bar="strokes"] .bar{--sign:calc(var(--small)*1.14);' in PLAIN["composed-when.css"]


def test_what_the_files_of_the_style_need_from_each_other_is_written_down():
    sets = {name: set(re.findall(r"--([A-Za-z-]+)(?=[:{])", css)) for name, css in PLAIN.items()}
    for name, css in PLAIN.items():
        others = set().union(*(names for other, names in sets.items() if other != name))
        assert (set(re.findall(r"var\(--([A-Za-z-]+)", css)) - sets[name]) & others == set(READS[name].split()), name


def test_the_style_never_takes_a_name_that_the_night_has_given():
    given = {name for file in (SOTTO_VOCE, GAUDETE) for name in re.findall(r"--[a-z-]+(?=:)", night_css(read_night(night()), read(copy.deepcopy(file))))}
    assert not given & set(re.findall(r"--[a-z-]+(?=:)", STYLE))   # which of the word's two colors holds has a name of its own (--now)


def test_every_name_that_the_style_asks_for_is_set_somewhere():
    given = {name for file in (SOTTO_VOCE, GAUDETE) for name in re.findall(r"--[a-z-]+(?=:)", night_css(read_night(night()), read(copy.deepcopy(file))), re.I)}
    named = given | set(re.findall(r"--[a-z-]+(?=:)", STYLE, re.I)) | set(re.findall(r"@property (--[a-z-]+)", STYLE))
    scripts = "".join((ASSETS / name).read_text("utf-8") for name in ("composed.js", "bar.js", "page.css"))
    assert {name for name in re.findall(r"var\((--[a-z-]+)\)", STYLE, re.I) if name not in named and name not in scripts} == {"--keep-at"}   # given to a night whose word stands over the small photograph
    assert not {name for name in re.findall(r"--[a-z-]+(?=:)", STYLE, re.I) if name not in re.findall(r"var\((--[a-z-]+)", STYLE + scripts, re.I)}   # and nothing is set that nobody asks for


@SHAPED
def test_a_word_over_the_photograph_and_a_phone_with_its_own_crop(tmp_path, plates):  # noqa: F811
    file = copy.deepcopy(SOTTO_VOCE)
    file["word"]["phone"], file["frame"]["phone"] = "head", [.2, .6]
    _, folder, html = built(tmp_path, plates, file)
    assert 'data-phone="head"' in html
    style = night_css(read_night(night()), read(file))
    assert "--pfx:0.2;--pfy:0.6;" in style and "--wfx:0.2;" not in style


@pytest.mark.parametrize("stands, light, crop, falls", [
    ("foot", (.7, .1, .9, .3), .5, "right"), ("foot", (.1, .1, .3, .3), .5, "left"), ("foot", (.5, .1, .7, .3), .8, "above"), ("head", (.4, .3, .6, .5), .5, "below"),
    ("on it", (.7, .1, .9, .3), .5, "right"), ("on it", (.1, .1, .5, .3), .5, "left")])
def test_the_light_falls_on_a_word_from_where_a_phone_shows_it(stands, light, crop, falls):
    page = replace(read(SOTTO_VOCE), frame="window", light=light, stands=stands, phone=(.1, .5, .5, .6) if stands == "on it" else None, focus_phone=(crop, .5))
    assert composed_where.light_from(read_night(night()), page) == falls


def test_a_word_at_the_foot_of_a_phone_has_no_place_on_the_photograph(tmp_path, plates):  # noqa: F811
    file = copy.deepcopy(SOTTO_VOCE)
    file["word"]["phone"] = "foot"
    _, _, html = built(tmp_path, plates, file)
    assert 'data-phone="foot"' in html and 'data-tablet' not in html
    assert not re.search("data-(phone|tablet)", built(tmp_path, plates, SOTTO_VOCE, "other")[2])
    colours = read(file).colours
    lit = int(re.search(r"--foot-lit:(\d+)%", night_css(read_night(night()), read(file)))[1])
    assert contrast(composed_look._mix(colours["word"], colours["ground"], lit / 100), colours["ground"]) >= 4.5   # all of it can be read before its light has come


@pytest.mark.parametrize("light, falls", [((.7, .1, .9, .3), "right"), ((.4, .1, .6, .3), "above"), (None, "")])
def test_a_word_on_the_photograph_on_a_phone_stands_at_its_foot_on_an_upright_tablet(light, falls):
    """On the photograph it would be hardly larger than its sentence there."""
    page, tonight = replace(read(SOTTO_VOCE), frame="window", light=light, phone=(.1, .5, .5, .6), focus_phone=(.5, .5)), read_night(night())
    assert composed.state(tonight, page)["tablet"] == falls and "phone" not in composed.state(tonight, page)
    assert "tablet" not in composed.state(tonight, replace(page, frame="small")), "a small photograph has its word on the ground in every window"


@SHAPED
def test_a_word_in_the_lines_keeps_inside_what_a_phone_with_its_own_crop_shows():
    file = copy.deepcopy(GAUDETE)
    middle = seat(read_night(night()), read(file), "upright")
    file["frame"]["phone"] = [.75, .5]
    crop = seat(read_night(night()), read(file), "upright")
    assert crop != middle and seat(read_night(night()), read(file), "wide") == seat(read_night(night()), read(GAUDETE), "wide")
