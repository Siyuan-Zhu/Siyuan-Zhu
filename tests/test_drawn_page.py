"""The drawn page. Each row of its specification and the test that holds it; invented words and files only.

1  The answer holds the photograph page; the page's own script turns it into the drawn one    test_the_answer_is_the_photograph_page_...
2  The numbers and the one ground of the night are in night.css, nothing is inline            test_the_numbers_of_the_layout_...
3  A layout that is missing, broken, of another night or lettering: the photograph page       test_a_layout_that_does_not_fit_...
4  The style and scripts of the drawing are published and named only for a drawn night        test_a_site_without_a_drawing_...
5  The photograph is not loaded while the drawing stands                                      test_the_photograph_under_a_drawing_waits
6  Credits: the same words on every template, the date and the name once on each page         test_the_credits_of_a_drawn_night_...
7  Every template may be drawn; a night without files is the photograph page and says why     test_every_template_may_be_drawn
8  A browser asks again for a drawing that was made anew                                      test_the_host_lets_no_browser_keep_an_old_drawing
9  The command takes the folder of the drawings                                               test_the_command_takes_the_folder_of_the_drawings
10 The way back of a drawn night is the whole photograph                                      test_the_way_back_of_a_drawn_night_...
11 No word is larger than on the page that was chosen for its night, or for its kind             test_no_word_is_larger_...
12 On a narrow screen nothing under the drawing stands at the right                             test_on_a_narrow_screen_...
13 The widest word of each layout stands whole in every window                                  test_the_widest_word_of_each_layout_...
14 A drawn night has bar 3, or its template's own bar when the build asks for that              test_a_drawn_night_has_the_bar_of_its_template_...
15 On a narrow screen the word and what must be seen of the photograph are in view together      test_what_must_be_seen_..., test_the_built_page_...
16 Where a phone cannot hold both, or only with a small word, the layout is not offered          test_a_layout_that_a_phone_cannot_hold_...
What only a browser can show (arrival, colour, failures, widths, paper, calm) is in tests/test_drawn_browser.
"""
import gzip
import hashlib
import json
import re
from dataclasses import replace

import pytest

from src.sound.edition import read_night
from src.sound.listen_page import ASSETS, BARS, DRAWN, TEMPLATE_KINDS, SealedFiles, _axis, build_site, drawn_css, fits_a_phone, lettering_of, main
from src.sound.space import PhotoFacts
from tests.listen_records import TEMPLATES
from tests.test_listen_page import Page, marked, night, plates, sealed  # noqa: F401

DATE = "2030-02-03"
NUMBERS = {"x": 400.0, "base": 300.0, "size": 130.0, "width": 500.0, "cap": 90.0, "left": 0.0, "block": 0.0, "bearing": 0.02, "middle": 0.3}


def drawn(record, kind="under", ground="night", **changes):
    """An invented sealed pair with a layout, as draw_night() writes them."""
    import hashlib

    pair = sealed()
    layout = {"kind": kind, "reason": "invented", "ground": ground, **NUMBERS, "lettering": lettering_of(read_night(record)),
              "sha256": hashlib.sha256(pair.data).hexdigest()} | changes
    return SealedFiles(pair.data, pair.ink, {name: value for name, value in layout.items() if value is not ...})


def built(tmp_path, plates, record, given):  # noqa: F811
    report = build_site([record], plates, tmp_path / "site", templates={DATE: given} if given else {})
    folder = tmp_path / "site" / DATE
    return report.pictures[DATE], (folder / "index.html").read_text("utf-8"), marked(folder, "night.css").read_text("utf-8")


@pytest.mark.parametrize("kind, slug", [("under", "under"), ("inside", "inside"), ("left free", "free"), ("in the sky", "sky")])
def test_the_answer_is_the_photograph_page_and_names_the_drawing(kind, slug, tmp_path, plates):  # noqa: F811
    note, html, _ = built(tmp_path, plates, night(), drawn(night(), kind))
    page = Page(html)
    root = page.all("html")[0]
    assert root["data-space"] == "whole" and "data-layout" not in root and root["data-template"] == "S1_PLATE" and root["data-drawing"] == slug
    assert "images.unsplash.com" in page.all("img")[0]["src"] and note["template"] == "drawing.bin" and note["reason"] is None
    scripts = [script["src"].split(".")[0] for script in page.all("script")]
    assert scripts == ["/a/drawn", "/a/engraving", "/a/picture", "/a/bar"]
    assert "defer" not in page.all("script")[0], "the page must be a drawn one before the first paint"


@pytest.mark.parametrize("ground, theme", [("night", "dark"), ("paper", "light")])
def test_the_numbers_of_the_layout_and_one_ground_are_in_the_night_s_style(ground, theme, tmp_path, plates):  # noqa: F811
    record = night()
    _, html, css = built(tmp_path, plates, record, drawn(record, "left free", ground))
    block = re.search(r'\[data-layout="drawn"\]\{([^}]*)\}', css)[1]
    values = dict(rule.split(":", 1) for rule in block.split(";"))
    assert values["--x"] == "400" and values["--base"] == "300" and values["--size"] == "130"
    assert values["--bg"] == values["--bg2"] == record["colours"][theme]["bg"] and values["--ink"] == record["colours"][theme]["ink"]
    assert values["color-scheme"] == theme
    assert "style=" not in html and "<style" not in html


@pytest.mark.parametrize("changes, reason", [
    ({"x": "400"}, "damaged"), ({"x": float("nan")}, "damaged"), ({"size": 9000}, "damaged"), ({"base": ...}, "damaged"), ({"kind": "upside down"}, "damaged"),
    ({"kind": ["under"]}, "damaged"), ({"ground": "red"}, "damaged"), ({"sha256": "0" * 64}, "other drawing"), ({"lettering": ["Lamp", "corm", 400, 0, False]}, "other lettering"),
])
def test_a_layout_that_does_not_fit_gives_the_photograph_page_and_says_why(changes, reason, tmp_path, plates):  # noqa: F811
    note, html, css = built(tmp_path, plates, night(), drawn(night(), **changes))
    assert note["template"] == "photograph" and note["reason"] == reason
    assert "data-drawing" not in html and "drawn" not in css and f'data-fallback="{reason}"' in html
    assert not (tmp_path / "site" / DATE / "drawing.bin").exists()


def test_a_drawing_without_a_layout_gives_the_photograph_page(tmp_path, plates):  # noqa: F811
    note, html, _ = built(tmp_path, plates, night(), sealed())
    assert note["reason"] == "damaged" and "data-drawing" not in html


def test_a_site_without_a_drawing_has_none_of_its_files(tmp_path, plates):  # noqa: F811
    _, plain, _ = built(tmp_path, plates, night(), None)
    names = {path.name.split(".")[0] for path in (tmp_path / "site/a").iterdir()}
    assert not names & {"drawn", "engraving"} and "drawn" not in plain and "engraving" not in plain


def test_every_file_that_a_drawn_page_names_is_there_and_is_ours(tmp_path, plates):  # noqa: F811
    _, html, _ = built(tmp_path, plates, night(), drawn(night()))
    site, page = tmp_path / "site", Page(html)
    named = [attrs[name] for _, attrs in page.tags for name in ("href", "src", "data-file", "data-ink") if (attrs.get(name) or "").startswith("/")]
    assert all((site / path.split("?")[0][1:]).is_file() for path in named if not path.split("?")[0].endswith("/"))
    assert f"/{DATE}/{marked(site / DATE, 'drawing.bin').name}" in named and f"/{DATE}/{marked(site / DATE, 'drawing-ink.webp').name}" in named
    for script in site.glob("a/*.js"):
        assert "http" not in re.sub(r"http://www\.w3\.org\S*", "", script.read_text("utf-8")), script


def test_the_photograph_under_a_drawing_waits(tmp_path, plates):  # noqa: F811
    image = Page(built(tmp_path, plates, night(), drawn(night()))[1]).all("img")[0]
    assert image["loading"] == "lazy" and "fetchpriority" not in image


def test_the_way_back_of_a_drawn_night_is_the_whole_photograph_whatever_layout_is_named(tmp_path, plates):  # noqa: F811
    facts = {DATE: PhotoFacts()}
    for name, given, space in (("plain", {}, "edge"), ("drawn", {DATE: drawn(night())}, "whole")):
        report = build_site([night()], plates, tmp_path / name, templates=given, spaces={DATE: "edge"}, facts=facts)
        assert report.pictures[DATE]["space"] == space and f'data-space="{space}"' in (tmp_path / name / DATE / "index.html").read_text("utf-8")


@pytest.mark.parametrize("template", TEMPLATES)
def test_the_credits_of_a_drawn_night_hold_the_date_and_the_name_for_both_pages(template, tmp_path, plates):  # noqa: F811
    record = night(template)
    _, html, _ = built(tmp_path, plates, record, drawn(record))
    body = html[html.index("<main>"):].replace("<br>", " ")
    credits, whole = "".join(Page(body[body.index("<footer>"):]).text).replace("\u00a0", " "), "".join(Page(body).text)
    assert credits.count("3 February 2030") == 1 and whole.count("3 February 2030") == 1
    assert "Photograph:Avery Example · Unsplash" in credits and "Music:Sample Ensemble · Jamendo · CC BY 3.0" in credits
    assert "Drawing" not in credits and "drawn" not in credits


def test_every_template_may_be_drawn(tmp_path, plates):  # noqa: F811
    assert dict(TEMPLATE_KINDS) == {template: DRAWN for template in TEMPLATES}
    note, html, _ = built(tmp_path, plates, night(), None)
    assert note["template"] == "photograph" and note["reason"] == "missing" and 'data-picture="photograph"' in html


def test_a_browser_keeps_a_drawing_only_under_a_name_that_changes_with_it(tmp_path, plates):  # noqa: F811
    built(tmp_path, plates, night(), drawn(night()))
    site = tmp_path / "site"
    rules = re.findall(r'<FilesMatch "([^"]+)">\s*Header set Cache-Control "([^"]+)"', (site / ".htaccess").read_text("utf-8"))
    for name in ("drawing.bin", "drawing-ink.webp", "night.css"):
        path = marked(site / DATE, name)
        assert path.name.split(".")[-2] == hashlib.sha256(path.read_bytes()).hexdigest()[:10]
        # The last rule that names a file sets its answer, as on the host.
        assert [value for pattern, value in rules if re.search(pattern, path.name)][-1] == "public, max-age=31536000, immutable"
        assert [value for pattern, value in rules if re.search(pattern, name)][-1] == "no-cache"


def test_the_command_takes_the_folder_of_the_drawings(tmp_path, plates):  # noqa: F811
    records, drawings, given = tmp_path / "records", tmp_path / "drawings", drawn(night())
    records.mkdir(), drawings.mkdir()
    (records / f"{DATE}.json").write_text(json.dumps(night()))
    for ending, data in ((".bin", given.data), ("-ink.webp", given.ink), (".json", json.dumps(given.layout).encode())):
        (drawings / f"{DATE}{ending}").write_bytes(data)
    assert main(["--records", str(records), "--plates", str(plates), "--out", str(tmp_path / "site"), "--drawings", str(drawings)]) == 0
    # A reader gets the drawing packed; engraving.js unpacks it before it checks it.
    assert gzip.decompress(marked(tmp_path / "site" / DATE, "drawing.bin").read_bytes()) == given.data


# The nights that were drawn while the page was designed, as numbers: the layout, its ground, the size and the width of the word in the sheet, and
# the largest size in pixels at 1440 x 900 and at 390 x 844. That is the size on the page as it was designed for the night, or else for its kind.
CHOSEN = [
    ("under", "night", 81.16, 616.96, 131.4, 84),
    ("under", "paper", 129.46, 638, 131.4, 66.4),
    ("left free", "night", 73.04, 544.89, 189.1, 102.5),
    ("under", "paper", 81.16, 613.47, 131.4, 66.4),
    ("under", "night", 131.32, 410.23, 131.4, 84),
    ("under", "paper", 118.9, 638, 131.4, 66.4),
    ("under", "night", 81.16, 557.88, 131.4, 84),
    ("under", "night", 131.32, 578.84, 131.4, 84),
    ("inside", "night", 81.16, 275.29, 131.4, 66.4),
    ("under", "night", 81.16, 460.57, 131.4, 84),
    ("left free", "night", 118.18, 296.41, 189.1, 102.5),
    ("under", "paper", 120.92, 638, 131.4, 66.4),
    ("inside", "paper", 131.32, 463.02, 131.4, 66.4),
    ("under", "night", 110.69, 638, 131.4, 84),
    ("under", "night", 81.16, 618.99, 131.4, 84),
    ("under", "paper", 131.32, 615.87, 131.4, 66.4),
    ("in the sky", "night", 167.68, 580, 128.2, 84.8),
    ("left free", "night", 137.97, 541.66, 147.2, 79.8),
    ("under", "night", 81.16, 513.57, 131.4, 84),
    ("under", "night", 71.77, 638, 131.4, 84),
    ("inside", "night", 131.32, 372.94, 131.4, 66.4),
    ("under", "night", 81.16, 569.81, 131.4, 84),
    ("under", "night", 68.05, 638, 131.4, 84),
    ("under", "night", 81.16, 385.66, 131.4, 84),
    ("left free", "night", 177.28, 508.61, 189.1, 102.5),
    ("under", "night", 131.32, 389.75, 131.4, 84),
    ("under", "paper", 131.32, 247.27, 131.4, 66.4),
]


def pixels(css, text, values, width, height):
    """What a length of the style is in a window: calc, min, max and clamp, with the custom properties put in."""
    while found := re.search(r"var\((--[\w-]+)\)", text):
        text = text.replace(found[0], f"({values[found[1]]})")
    for unit, size in (("svh", height / 100), ("vw", width / 100), ("px", 1)):
        text = re.sub(rf"(?<=\d){unit}\b", f"*{size}", text)
    assert re.fullmatch(r"(?:calc|clamp|min|max|[\d.,()+*/\s-])+", text), text
    return eval(text, {"__builtins__": {}}, {"calc": float, "min": min, "max": max, "clamp": lambda low, value, high: max(low, min(value, high))})


def word_place(night_style, slug, axis, width, height):
    """The size of the word, and where the picture stands that holds it, as drawn.css sets them: the rules for every window, then those for a wide
    or a narrow one, the later over the earlier. The size, the scale of the picture and its corner, in pixels."""
    css = re.sub(r"/\*.*?\*/", "", (ASSETS / "drawn.css").read_text("utf-8"), flags=re.S)
    heads = {True: "@media screen and (min-width:960px) and (min-aspect-ratio:13/10){", False: "@media print,(max-width:959.98px),(max-aspect-ratio:13/10){"}
    blocks = [css[:css.index("@media")], css.split(heads[width >= 960 and width / height >= 1.3], 1)[1].split("\n}", 1)[0]]
    blocks += [rules for most, rules in re.findall(r"(?m)^  @media \(max-width:([\d.]+)px\)\{(.*\})\}", blocks[1]) if width <= float(most)]
    marks, values, size = {"drawing": slug, "axis": axis}, dict(each.split(":", 1) for each in re.search(r"\{(.*)\}", night_style)[1].split(";")), None
    for block in blocks:
        for conditions, part, rules in re.findall(r'(?m)^\s*\[data-layout="drawn"\]((?:\[[^\]]*\]|:not\([^()]*\))*) (body|\.word)\{([^{}]*)\}', block):
            asked = re.findall(r'(:not\()?\[data-([\w-]+)="(\w+)"\]', conditions)
            if all((marks.get(name) == value) != bool(no) for no, name, value in asked):
                for name, value in (each.strip().split(":", 1) for each in rules.split(";") if each.strip()):
                    if part == "body" and name.startswith("--"):
                        values[name] = value
                    elif part == ".word" and name == "font-size":
                        size = value
    return [pixels(css, text, values, width, height) for text in (size, "calc(var(--s))", "calc(var(--fx))", "calc(var(--fy))")]


def word_size(night_style, slug, width, height):
    return word_place(night_style, slug, "mid", width, height)[0]


@pytest.mark.parametrize("kind, ground, size, width, wide, narrow", CHOSEN)
def test_no_word_is_larger_than_on_the_page_that_was_chosen(kind, ground, size, width, wide, narrow):
    style = drawn_css(read_night(night()), {"kind": kind, "ground": ground, **NUMBERS, "size": size, "width": width})
    slug = {"left free": "free", "in the sky": "sky"}.get(kind, kind)
    assert 30 < word_size(style, slug, 1440, 900) <= wide and 30 < word_size(style, slug, 390, 844) <= narrow


@pytest.mark.parametrize("kind, ground, size, width, wide, narrow", CHOSEN)
def test_on_a_narrow_screen_nothing_under_the_drawing_stands_at_the_right(kind, ground, size, width, wide, narrow):
    """Wherever the word is in the picture, the lines under it are centred or begin at the left margin."""
    css = re.sub(r"/\*.*?\*/", "", (ASSETS / "drawn.css").read_text("utf-8"), flags=re.S)
    block = css.split("@media print,(max-width:959.98px),(max-aspect-ratio:13/10){", 1)[1].split("\n}", 1)[0]
    for template in TEMPLATES:
        for x in (0, 1350 - width):
            axis = _axis(read_night(night(template)), {"kind": kind, "x": x, "width": width})
            values = {}
            for selector, rules in re.findall(r"(?m)^\s*(\[data-layout=\"drawn\"\][^{]*) body\{([^{}]*)\}", block):
                if "data-axis" not in selector or f'data-axis="{axis}"' in selector:
                    values |= dict(each.strip().split(":", 1) for each in rules.split(";") if each.strip())
            assert (values["align-items"], values["text-align"]) == (("center", "center") if axis == "mid" else ("flex-start", "left"))
    assert not re.search(r"text-align:(right|end)|(align-items|justify-self|align-self):(flex-)?end", block)


PHONES = [(320, 568), (360, 640), (390, 664), (390, 844), (412, 785), (412, 915), (820, 1180)]
WINDOWS = [(960, 700), (1040, 800), (1180, 800), (1280, 600), (1366, 650), (1440, 900), (1920, 1080), (2560, 1080)]


# The widest word of each layout (drawn.py), the first and the last place where it may begin, and the highest place of its capitals.
@pytest.mark.parametrize("kind, width, first, last, top", [
    ("under", 638, 0, 0, 0), ("inside", 540, 90, 1350 - 90 - 540, 80), ("in the sky", 580, 60, 1350 - 60 - 580, 46), ("left free", 1190, 80, 80, 70),
    ("left free", 1000, 80, 1350 - 80 - 1000, 70), ("left free", 700, 80, 1350 - 80 - 700, 70)])
@pytest.mark.parametrize("template", ["S1_PLATE", "S1_ENTRY"])
def test_the_widest_word_of_each_layout_stands_whole_in_every_window(kind, width, first, last, top, template):
    record, slug = read_night(night(template)), {"left free": "free", "in the sky": "sky"}.get(kind, kind)
    for x in (first, last):
        size = width / 7
        numbers = NUMBERS | {"kind": kind, "ground": "night", "x": x, "width": width, "size": size, "cap": size * .7, "base": top + size * .7}
        for across, down in PHONES + WINDOWS:
            letters, scale, left, above = word_place(drawn_css(record, numbers), slug, _axis(record, numbers), across, down)
            if kind == "under":
                assert letters * width / size <= across - 2 * 20 + .01, (across, down)
            else:
                assert left + x * scale >= 8 and left + (x + width) * scale <= across - 8, (x, across, down, left + x * scale, left + (x + width) * scale)
                assert above + top * scale >= 0, (across, down, above + top * scale)
            if kind == "left free":  # the picture is the window: no edge of it shows
                assert left <= .01 and left + 1350 * scale >= across - .01 and above <= .01, (across, down)


# The word at one side of the picture and what must be seen at the other or above it, as shares of the photograph (900 x 600, the shape of the sheet).
FAR_APART = [(700.0, 560.0, (.0, .0, 1.0, 1.0)), (700.0, 560.0, (.24, .41, .47, .85)), (100.0, 400.0, (.6, .3, .8, .7)), (400.0, 500.0, (.3, .5, .4, .9)), (300.0, 420.0, (.05, .5, .2, .8))]


@pytest.mark.parametrize("x, width, box", FAR_APART)
@pytest.mark.parametrize("kind, slug", [("left free", "free"), ("in the sky", "sky"), ("inside", "inside")])
@pytest.mark.parametrize("template", ["S1_PLATE", "S1_ENTRY"])
def test_what_must_be_seen_stays_in_a_narrow_window_with_the_word(x, width, box, kind, slug, template):
    # 19 December 2026 on a phone: the word stood at the right margin, and the figure that its sentence is about was cut away.
    record = replace(read_night(night(template)), photo_width=900, photo_height=600)
    numbers = NUMBERS | {"kind": kind, "ground": "night", "x": x, "width": width, "size": width / 7, "cap": width / 10}
    for across, down in PHONES:
        _, scale, left, _ = word_place(drawn_css(record, numbers, PhotoFacts(keep=(box,))), slug, _axis(record, numbers), across, down)
        for start, end in ((box[0] * 1350, box[2] * 1350), (x, x + width)):
            assert left + start * scale >= -.01 and left + end * scale <= across + .01, (across, down, start, left, scale)
        assert left + x * scale >= 8 and left + (x + width) * scale <= across - 8, "the word touches the edge"
        if kind != "inside":  # the drawing with the word inside runs out into the page; of the others no edge may show
            assert left <= .01 and left + 1350 * scale >= across - .01, (across, down)


@pytest.mark.parametrize("kind", ["under", "left free", "in the sky", "inside"])
def test_without_facts_the_page_is_the_same_as_before(kind):
    record, numbers = read_night(night()), NUMBERS | {"kind": kind, "ground": "night"}
    assert drawn_css(record, numbers) == drawn_css(record, numbers, None) == drawn_css(record, numbers, PhotoFacts())


@pytest.mark.parametrize("numbers, box, expected", [
    ({"x": 700.0, "width": 560.0, "cap": 76.0}, (.24, .41, .47, .85), True),
    ({"x": 900.0, "width": 400.0, "cap": 76.0}, (.0, .4, .1, .6), True),      # the word at one end and the face at the other: the whole drawing is shown
    ({"x": 900.0, "width": 400.0, "cap": 60.0}, (.0, .4, .1, .6), False),     # the same, and the word would be smaller than can be read calmly
    ({"x": 700.0, "width": 560.0, "cap": 46.0}, (.2, .41, .47, .85), False),
    ({"x": 700.0, "width": 560.0, "cap": 46.0}, None, True),
])
@pytest.mark.parametrize("kind", ["left free", "in the sky", "inside"])
def test_a_layout_that_a_phone_cannot_hold_is_not_offered(numbers, box, expected, kind):
    record = replace(read_night(night()), photo_width=900, photo_height=600)
    facts = PhotoFacts(keep=(box,)) if box else None
    assert fits_a_phone(record, NUMBERS | {"kind": kind} | numbers, facts) is expected
    assert fits_a_phone(record, NUMBERS | {"kind": "under"} | numbers, facts), "under the picture the whole drawing is shown"


def test_the_built_page_knows_what_must_be_seen(tmp_path, plates):  # noqa: F811
    record = night()
    facts = {DATE: PhotoFacts(keep=((.05, .4, .15, .6),))}
    build_site([record], plates, tmp_path / "site", templates={DATE: drawn(record, "left free")}, facts=facts)
    assert "--from:400;" not in marked(tmp_path / "site" / DATE, "night.css").read_text("utf-8")


def test_the_style_of_the_drawn_page_never_touches_the_photograph_page():
    """Without a script, and after a failure, data-layout is not "drawn" and data-in is not there: then no rule of the file may hold."""
    css = re.sub(r"/\*.*?\*/", "", (ASSETS / "drawn.css").read_text("utf-8"), flags=re.S)
    css = re.sub(r"@keyframes \w+\{[^{}]*\{[^{}]*\}\}", "", css)
    selectors = [each.strip() for head in re.findall(r"(?:^|[{};])([^{};@]+)\{", css) for each in re.split(r",(?![^()]*\))", head) if each.strip()]
    assert len(selectors) > 60
    loose = [each for each in selectors if not re.match(r'\[data-layout="drawn"\]|\[data-in="|:is\(\[data-in="', each)]
    assert not loose


def test_an_upper_case_word_under_a_drawing_stands_on_the_middle_with_its_letters_not_its_last_space():
    # Found by the walk of 19 Dec 2026: PROSCENIUM stood 5.6 px left of the middle at 1440, because a margin rule under the drawing
    # took back the negative right margin with which page.css gives an upper-case word its trailing letter-spacing back.
    css = re.sub(r"/\*.*?\*/", "", (ASSETS / "drawn.css").read_text("utf-8"), flags=re.S)
    rules = re.findall(r'\[data-layout="drawn"\]\[data-drawing="under"\] \.word\{([^}]*)\}', css)
    assert rules and not any(re.search(r"(^|;)margin(-right|-inline)?:", rule) for rule in rules)
    assert ".word[data-upper]{text-transform:uppercase;margin-right:calc(var(--wt,0)*-1)}" in (ASSETS / "page.css").read_text("utf-8")


@pytest.mark.parametrize("template", sorted(BARS))
def test_a_drawn_night_has_the_bar_of_its_template_only_when_asked(template, tmp_path, plates):  # noqa: F811
    record = night(template)

    def root(name, given, **more):
        build_site([record], plates, tmp_path / name, templates={DATE: given} if given else {}, **more)
        return Page((tmp_path / name / DATE / "index.html").read_text("utf-8")).all("html")[0]

    assert root("off", drawn(record))["data-bar"] == "3" and "data-line" not in root("off-again", drawn(record), template_bar=False)
    on = root("on", drawn(record), template_bar=True)
    assert on["data-bar"] == str(BARS[template]) and ("data-line" in on) == (BARS[template] == 1)
    assert root("photograph", None, template_bar=True) == root("photograph-off", None)


def test_the_command_can_ask_for_the_templates_bar(tmp_path, plates, monkeypatch):  # noqa: F811
    from src.sound import listen_page

    asked = []
    monkeypatch.setattr(listen_page, "build_site", lambda *a, **more: asked.append(more["template_bar"]) or listen_page.SiteReport())
    (tmp_path / "records").mkdir()
    for flags in ([], ["--template-bar"]):
        assert main(["--records", str(tmp_path / "records"), "--plates", str(plates), "--out", str(tmp_path / "out"), *flags]) == 0
    assert asked == [False, True]


# 200% zoom of a 390 px phone is a 195 px window: there the word keeps a readable size (WCAG 1.4.4) and may break onto a second line. A wider
# window holds the whole word on one line, so a long word is never cut on a small phone, and a wider fallback font does not break it.
@pytest.mark.parametrize("window, whole", [(195, False), (299, False), (300, True), (320, True), (360, True), (390, True)])
def test_the_word_under_a_drawing_is_readable_when_zoomed_and_whole_on_every_phone(window, whole):
    record, width = read_night(night("S1_ENTRY")), 638
    numbers = NUMBERS | {"kind": "under", "ground": "night", "x": 0, "width": width, "size": width / 16}   # a long word: 16 times as wide as its size
    style, axis = drawn_css(record, numbers), _axis(record, numbers)
    size = word_place(style, "under", axis, window, 2 * window)[0]
    assert size * 16 <= window if whole else size >= 24
    rule = re.search(r'@media \(max-width:299\.98px\)\{\[data-layout="drawn"\]\[data-drawing="under"\] \.word\{([^}]*)\}', (ASSETS / "drawn.css").read_text("utf-8"))[1]
    assert "white-space:normal" in rule and "-wrap:anywhere" in rule
