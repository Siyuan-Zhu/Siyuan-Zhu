"""The three compositional pages: which of them a photograph and a word allow, and what each edition's page says about itself."""
from dataclasses import replace
import re

from PIL import Image, ImageFont
import pytest

from src.sound.edition import FONTS, contrast, read_night, whole_font
from src.sound.listen_page import ASSETS, build_site, night_css, night_html
from src.sound.space import (
    CLEAR, DEFAULT_SPACE, FRAMES, SEEN_LEAST, SPACES, PhotoFacts, allowed, ems, hold, page_place, page_side, pick_space, tones, veil,
)
from tests.listen_records import TEMPLATES
from tests.test_listen_page import Files, Page, night, plates, silent  # noqa: F401

STYLE = (ASSETS / "space.css").read_text("utf-8")
CALM = PhotoFacts()


def edition(template="S1_PLATE", **changes):
    return replace(read_night(night(template)), **changes)


def test_the_whole_photograph_is_the_page_when_no_other_is_named_or_allowed():
    assert DEFAULT_SPACE == "whole" and SPACES == ("whole", "edge", "window")
    for asked in (None, "", "diagonal", "window", 3, ["edge"]):
        assert pick_space(edition(), asked, None) == "whole"
    assert pick_space(edition(), "window", CALM) == "window"
    assert 'data-space="whole"' in night_html(edition(), Files(), True)
    assert 'data-space="whole"' in night_html(edition(), Files(), True, space="window")


def test_without_facts_only_the_whole_photograph_is_allowed():
    assert allowed(edition(), None) == ("whole",)
    assert allowed(edition(), CALM) == SPACES


@pytest.mark.parametrize("box, expected", [
    ((0.4, 0.1, 0.6, 0.4), ("whole", "edge", "window")),   # a face high in the middle
    ((0.0, 0.1, 0.2, 0.4), ("whole", "edge", "window")),   # at the side: the photograph is held there
    ((0.4, 0.6, 0.6, 0.9), ("whole", "edge")),             # low: the letters of the whole window would cover it
    ((0.1, 0.1, 0.9, 0.4), ("whole",)),                    # a wide group: a phone would cut it
    ((0.4, 0.0, 0.6, 1.0), ("whole",)),                    # from top to bottom: a wide window would cut it
])
def test_a_face_that_would_be_cut_or_covered_rules_the_layout_out(box, expected):
    assert allowed(edition(), PhotoFacts(keep=(box,))) == expected


def test_several_faces_count_together():
    assert allowed(edition(), PhotoFacts(keep=((0.0, 0.1, 0.1, 0.2), (0.9, 0.1, 1.0, 0.2)))) == ("whole",)


def test_an_upright_picture_is_only_shown_whole():
    assert allowed(edition(photo_width=600, photo_height=900), CALM) == ("whole",)


def test_a_long_word_or_phrase_is_not_set_on_the_whole_window():
    word = edition().word_line
    for text in ("Counterrevolutionary", "The very long word of a night"):
        assert "window" not in allowed(edition(word=text, word_line=replace(word, text=text)), CALM)
    phrase = "One line that goes on and on, " * 5
    assert allowed(edition(phrase=phrase.strip()), CALM) == ("whole", "edge")


@pytest.mark.parametrize("space", FRAMES)
@pytest.mark.parametrize("ratio", [1.0, 1.25, 1.5, 1.78])
def test_what_must_be_seen_stays_in_the_frame_at_every_crop(space, ratio):
    narrow, wide = FRAMES[space]
    boxes = [(x / 20, y / 20, (x + w) / 20, (y + h) / 20) for x in range(0, 19, 3) for y in range(0, 19, 3)
             for w in (2, 5, 9) for h in (2, 5, 9) if x + w <= 20 and y + h <= 20]
    held = 0
    for box in boxes:
        place = hold(space, ratio, PhotoFacts(keep=(box,)))
        if place is None:
            continue
        held += 1
        for frame in [narrow + (wide - narrow) * step / 12 for step in range(13)]:
            across, down = min(1, frame / ratio), min(1, ratio / frame)
            left, top = place[0] * (1 - across), place[1] * (1 - down)
            assert left <= box[0] + 1e-6 and box[2] <= left + across + 1e-6, (box, frame)
            assert top <= box[1] + 1e-6 and box[3] <= top + down * CLEAR[space] + 1e-6, (box, frame)
    # A wide photograph would show less than a third of itself on a phone under letters that stand on it: never that.
    assert held > 20 if narrow / ratio >= SEEN_LEAST else held == 0


@pytest.mark.parametrize("font", sorted(FONTS))
def test_no_word_is_wider_than_its_estimate(font):
    face = ImageFont.truetype(str(ASSETS / "fonts" / whole_font(FONTS[font][2])), 200)
    for word in ("Harvest", "Mmmm", "WWW", "Lantern", "Illimitable", "Candlemaker", "Watercolour", "Counterrevolutionary", "Orchard", "O", "Çédille", "Wirrwarr", "Jamboree"):
        for text, upper in ((word, False), (word.upper(), True)):
            real = face.getlength(text) / 200
            assert real <= ems(text, upper, 0.0) + 1e-6 and ems(text, upper, 0.0) <= real * 2.1, text


@pytest.mark.parametrize("theme, ground", [("light", 0), ("dark", 255), ("light", 120), ("dark", 60)])
def test_the_veil_gives_every_ink_its_contrast(theme, ground):
    colours = edition().colours[theme]
    for names in (("word", "ink"), ("ink", "quiet", "accent")):
        inks = [colours[name] or colours["ink"] for name in names]
        part = veil(colours["bg"], inks, ground / 255)
        mixed = [round(part * int(colours["bg"][start:start + 2], 16) + (1 - part) * ground) for start in (1, 3, 5)]
        assert min(contrast(ink, "#%02x%02x%02x" % tuple(mixed)) for ink in inks) >= 4.5
    assert veil(colours["bg"], [colours["ink"]], 0.0 if theme == "dark" else 1.0) <= 0.6


def test_the_tones_are_read_where_the_letters_stand():
    picture = Image.new("RGB", (300, 200), "white")
    picture.paste((0, 0, 0), (0, 90, 300, 200))
    darkest, middle, lightest = tones(picture)
    assert darkest == 0 and middle < 0.2 and lightest < 0.2
    assert tones(Image.new("L", (30, 20), 255)) == (1.0, 1.0, 1.0)


SIDES = {"S1_PLATE": ("under", "centre"), "S1_SLEEVE": ("above", "left"), "S1_WALL": ("under", "left"), "S1_BLEED": ("under", "left"),
         "S1_ENTRY": ("under", "left"), "S1_FRAME": ("on", "centre"), "S1_SUBTITLE": ("on", "centre"), "S1_CAESURA": ("on", "left")}


@pytest.mark.parametrize("space", SPACES)
@pytest.mark.parametrize("music", [True, False])
@pytest.mark.parametrize("template", TEMPLATES)
def test_each_plate_gives_each_layout(template, music, space):
    record = night(template) if music else silent(template)
    html = night_html(read_night(record), Files(), True, space=space, facts=CALM)
    built, page = Page(html), Page(html).all("html")[0]
    text = " ".join(re.sub(r"<[^>]+>", " ", html.split("<main>")[1]).split())
    assert (page["data-space"], page["data-place"], page["data-side"]) == (space, *SIDES[template])
    assert "data-layout" not in page
    # The words of the credits are the same on every template, and each is there once.
    assert text.count("3 February 2030") == 1 and text.count("Avery Example · Unsplash") == 1
    assert len(built.classed("sound")) == len(built.all("audio")) == int(music)
    assert [link["href"] for link in built.all("link") if link.get("rel") == "stylesheet"] == ["/a/page.css", "/a/space.css", "/2030-02-03/night.css"]


def test_the_split_band_keeps_its_two_sides():
    bleed = edition("S1_BLEED")
    phrase = (replace(bleed.phrase_lines[0], align="right", x=1142.0),)
    assert page_side(replace(bleed, phrase_lines=phrase)) == "apart"
    assert page_side(replace(bleed, centred=True, phrase_lines=phrase)) == "centre"
    assert page_place(bleed) == "under"


def test_a_dark_photograph_gives_the_whole_window_its_dark_ground_for_every_reader():
    dark, light = PhotoFacts(tones=(0.0, 0.05, 0.4)), PhotoFacts(tones=(0.3, 0.7, 1.0))
    css = night_css(edition(), "window", dark)
    assert "--bg:#170d0c" in css and "#fcefee" not in css
    assert "--bg:#fcefee" in night_css(edition(), "window", light) and "--bg:#fcefee" in night_css(edition(), "edge", dark)
    html = night_html(edition(), Files(), True, space="window", facts=dark)
    assert "#fcefee" not in html and "plate-dark.webp" in html and "plate.webp" not in html


def test_the_ground_stays_as_it_is_when_the_piece_plays():
    for space in SPACES:
        html = night_html(edition(), Files(), True, space=space, facts=PhotoFacts(tones=(0.3, 0.7, 1.0)))
        assert re.findall(r'content="(#\w+)" data-play="(#\w+)"', html) == [("#fcefee", "#fcefee"), ("#170d0c", "#170d0c")]


def test_letters_on_the_whole_photograph_keep_their_measured_place():
    # In every layout, because the browser itself goes to the whole photograph when the picture fails; the rules say that they are for that page only.
    for space in SPACES:
        css = night_css(edition("S1_SUBTITLE"), space, CALM)
        assert 'html[data-space="whole"][data-place="on"] .word{top:' in css and "right:4.8333%" in css
        assert all('[data-space="whole"]' in rule for rule in css.splitlines() if "{top:" in rule)


def test_the_photograph_leaves_room_for_every_line_and_for_the_bar():
    for template, lines in (("S1_PLATE", 1), ("S1_SLEEVE", 2)):
        assert f"--pl:{lines};" in night_css(edition(template))
    below = re.search(r"--lines:[^;]+;--below:[^;]+;", STYLE)[0]
    assert all(name in below for name in ("--face", "--phrase", "--pl", "--sound", "--rise"))


def test_the_whole_photograph_leaves_room_for_the_sentence_in_the_first_window():
    # Two readers of 17 past nights, 22 Dec 2026: on a wide screen the sentence was cut by the lower edge, or stood below it.
    wide = block("screen and (min-width:701px)")
    for rule in re.findall(r'\[data-space="whole"\](?:\[data-side="\w+"\])? body\{([^}]*)\}', wide):
        assert "--below" not in rule or all(name in rule for name in ("--phrase", "--face", "--lines")), rule


def test_the_title_of_the_piece_grows_with_the_sentence():
    # A reader of past nights, 22 Dec 2026: beside a sentence of 29 px and more a title of 16 px was called tiny.
    def size(name, window):
        least, share, most = map(float, re.search(name + r"clamp\(([\d.]+)px,([\d.]+)vw,([\d.]+)\*var\(--unit\)\)", STYLE).groups())
        return min(max(least, share * window / 100), most)

    for window in (1280, 1440, 1920):
        assert size(r"--t:", window) >= .57 * size(r"--phrase:max\(17px,calc\(", window)
    assert size("--t:", 390) == 16
    # The time beside the title grows with it, in each way that a bar is drawn.
    times = re.findall(r"\.time\{[^}]*?font(?:-size)?:([^;}]+)", (ASSETS / "page.css").read_text("utf-8"))
    assert len(times) == 5 and all("em" in each for each in times), times


def test_no_size_stops_growing_on_a_large_screen():
    # A page keeps its proportions. The word grew with the window once, while the sentence and the credits stood still.
    assert re.search(r":root\{--unit:1px;--fine:0px\}.*?@media screen and \(min-height:1081px\) and \(min-aspect-ratio:1/1\)\{:root\{--unit:calc\(100svh/1080\)", STYLE, re.S)
    wide, small, depth = [], None, 0
    for piece in re.findall(r"[^{}]*[{}]", re.sub(r"/\*.*?\*/", "", STYLE, flags=re.S)):   # without the blocks for phones, low windows and upright ones
        depth += 1 if piece[-1] == "{" else -1
        if small is None and re.search(r"@media[^{]*(?:portrait|max-)", piece):
            small = depth
        elif small is None:
            wide.append(piece)
        elif depth < small:
            small = None
    stops = [(who, what) for who, rule in re.findall(r"([^{}]+)\{([^{}]*)\}", "".join(wide)) for what in re.findall(r"[\w-]+:clamp\([^;]*,[1-9][\d.]*px\)", rule)]
    assert not [each for each in stops if not re.search(r'data-space="(?:aside|facing|across)"', each[0])]


def test_what_follows_the_song_reads_the_place_that_the_script_sets():
    assert "root.style.setProperty('--reach'" in (ASSETS / "bar.js").read_text("utf-8")
    assert "{--step:round(var(--reach,0),.02)}" in STYLE and "{--fill:round(var(--reach,0),.004)" in STYLE
    assert not re.search(r"--reach:", STYLE)          # no layout gives that name to a length of its own


def test_what_the_whole_page_is_given_has_a_name_of_its_own():
    # A name given to the whole page reaches every rule that reads it, and takes the place of the value that the rule falls back on. "--px" was once the size of
    # a pixel here, and the place of the photograph for the light over it: the light widened the page.
    given = set(re.findall(r"--([\w-]+):", " ".join(re.findall(r":root\{([^}]*)\}", STYLE))))
    assert given == {"unit", "fine", "press-in"}
    others = "".join((ASSETS / name).read_text("utf-8") for name in ("page.css", "drawn.css", "touch.css"))
    pages = "".join(path.read_text("utf-8") for path in ASSETS.parent.glob("*.py"))
    for name in given:
        assert not re.search(rf"--{name}\b", others) and f'"{name}":' not in pages, name
    lights = " ".join(re.findall(r"[^{}]*\.glow[^{}]*\{([^}]*)\}", STYLE))
    set_here = set(re.findall(r"--([\w-]+):", STYLE)) - set(re.findall(r"--([\w-]+):", lights))
    assert not set(re.findall(r"var\(--([\w-]+),", lights)) & set_here


def test_from_edge_to_edge_the_photograph_takes_the_height_that_is_left_and_not_its_own_shape():
    # page.css gives every figure the photograph's shape, so that nothing moves when the photograph comes.
    assert "aspect-ratio:auto" in re.search(r'\[data-space="edge"\] figure\{[^}]+\}', STYLE)[0]


def test_on_a_phone_the_photograph_is_not_cut_to_a_strip_and_no_page_shows_above_it():
    # Two faults of the first phone pages: from edge to edge a phone saw 41 per cent of a 3:2 photograph, and the whole photograph had
    # 20 px of page above it.
    assert FRAMES["edge"][0] / 1.5 >= .53
    phone = block("screen and (max-width:700px)")
    rule = re.search(r'\[data-space="whole"\] \.plate-in\{([^}]*)\}', phone)[1]
    assert "align-content:start" in rule and '[data-space="whole"]:not([data-place="above"]) .plate-in{padding-top:0}' in phone
    # The photograph's row is as high as the photograph: a row that stretches left 80 px of empty page between it and the word.
    edge = re.search(r'\[data-space="edge"\]:not\(\[data-place="on"\]\) \.plate-in\{([^}]*)\}', phone)[1]
    assert "min-height:0" in edge and re.search(r'\[data-space="edge"\]:not\(\[data-place="on"\]\) figure\{height:clamp\(', phone)


def test_without_music_no_room_is_kept_for_a_bar():
    assert '[data-space][data-bar="0"] body{--sound:0px;--rise:0px}' in STYLE
    html = night_html(read_night(silent()), Files(), True, space="window", facts=CALM)
    assert 'data-bar="0"' in html and "sound" not in html.split("<main>")[1].split("</main>")[0]


def test_when_the_photograph_fails_the_page_is_the_whole_one():
    script = (ASSETS / "picture.js").read_text("utf-8")
    for state in ("plate", "none"):
        assert re.search(rf"root\.dataset\.photo = '{state}';\s*leave\(\);", script)
    assert "const leave = () => { root.dataset.space = 'whole';" in script


def block(query, style=STYLE):
    """The first @media block of the style with this query, whole."""
    start, depth = style.index("@media " + query + "{"), 0
    for index in range(start, len(style)):
        depth += {"{": 1, "}": -1}.get(style[index], 0)
        if style[index] == "}" and depth == 0:
            return style[start:index + 1]
    raise AssertionError(query)


def test_paper_calm_and_no_script():
    moving = block("screen and (prefers-reduced-motion:no-preference)")
    rest = STYLE.replace(moving, "")
    assert "animation" in moving and "animation" not in rest and "transition" not in rest
    assert "@media (scripting:none){.sound,.music-credit{display:none!important}}" in STYLE
    # Every rule that lays letters on the photograph or cuts it is for a screen, so paper has the plain stack.
    paper = rest
    for query in re.findall(r"@media (screen[^{]*)\{", rest):
        paper = paper.replace(block(query, paper), "")
    assert "object-fit" not in paper and "position:absolute" not in paper


def test_the_photograph_arrives_over_the_evenings_own_ground():
    # The owner, 19 Dec 2026, 16:37: the page opens in the night's ground colour and the photograph fades in over it.
    page = (ASSETS / "page.css").read_text("utf-8")
    assert "figure img,figure .blank{display:block;width:100%;height:100%;object-fit:cover;background:var(--bg)}" in page
    fades = re.findall(r"figure img\{animation:show ([\d.]+)s", block("screen and (prefers-reduced-motion:no-preference)"))
    assert len(fades) >= 3 and all(1 <= float(seconds) <= 1.6 for seconds in fades)


def test_the_style_and_the_rule_count_with_the_same_frames():
    places = {"edge": '[data-space="edge"]', "edge, on": '[data-space="edge"][data-place="on"]', "window": '[data-space="window"]'}
    assert set(places) == set(FRAMES)
    for space, (narrow, wide) in FRAMES.items():
        assert f"{places[space]} body{{--narrow:{narrow};--wide:{wide};" in STYLE


def test_the_ground_under_letters_that_stand_on_the_photograph_is_only_as_strong_as_they_need():
    photo, dark = edition("S1_FRAME"), PhotoFacts(tones=(0.0, 0.05, 0.3), dark=True)
    strength = {space: [float(value) for value in re.findall(r"--(?:veil|foot):([\d.]+)", night_css(photo, space, dark))] for space in ("edge", "window")}
    assert max(strength["edge"]) <= 0.3 < 0.6 <= min(strength["window"])


def test_the_browser_is_told_the_size_that_the_layout_shows():
    sizes = {space: re.search(r'sizes="([^"]+)"', night_html(edition(), Files(), True, space=space, facts=CALM))[1] for space in SPACES}
    assert sizes["edge"] == sizes["window"] == "(max-width:760px) 110vw, max(100vw,150vh)"
    assert sizes["whole"] == "(max-width:760px) 100vw, min(100vw,150vh)"


def test_the_site_takes_a_layout_for_a_night_and_falls_back_by_itself(tmp_path, plates):
    records = [night(), night("S1_FRAME", "2030-02-04"), night("S1_SLEEVE", "2030-02-05")]
    report = build_site(records, plates, tmp_path / "site", spaces={"2030-02-03": "window", "2030-02-04": "edge"}, facts={"2030-02-03": CALM})
    shown = {date: re.search(r'data-space="(\w+)"', (tmp_path / "site" / date / "index.html").read_text("utf-8"))[1] for date in report.nights}
    assert shown == {"2030-02-03": "window", "2030-02-04": "whole", "2030-02-05": "whole"}
    assert {date: note["space"] for date, note in report.pictures.items()} == shown



# A raised hand in a crowd: the heart of the picture, and the hand below it. What must be seen whole is both together.
HEART, HAND = (0.36, 0.38, 0.64, 0.5), (0.41, 0.6, 0.5, 0.74)
NAMED = (min(HEART[0], HAND[0]), min(HEART[1], HAND[1]), max(HEART[2], HAND[2]), max(HEART[3], HAND[3]))


def raised_hand():
    """A heart lies inside its named part (the photograph's reply refuses one outside), so a heart labelled above its hand widens the part."""
    return PhotoFacts(keep=(NAMED,), heart=(HEART,))


def on_photograph(template="S1_SUBTITLE"):
    return edition(template, photo_width=1200, photo_height=800)


def test_a_heart_is_one_box_inside_each_named_part_and_without_one_the_heart_is_the_whole_part():
    assert PhotoFacts(keep=(NAMED,)).heart == (NAMED,)
    assert raised_hand().heart == (HEART,) and PhotoFacts().heart == ()
    for keep, heart in (((NAMED,), (HEART, HEART)), ((NAMED, HAND), (HEART,)), ((HEART,), (NAMED,)), ((NAMED,), ((0.5, 0.5, 0.4, 0.6),)),
                        ((), (HEART,))):
        with pytest.raises(ValueError):
            PhotoFacts(keep=keep, heart=heart)


# Positions that the rule gave before a heart could be named; a night without a heart is held exactly as then.
BEFORE_THE_HEART = [
    ('edge', 1.5, ((0.4, 0.1, 0.6, 0.4),), (0.5, 0.0)),
    ('edge, on', 1.5, ((0.4, 0.1, 0.6, 0.4),), (0.5, 0.18181818181818188)),
    ('window', 1.5, ((0.4, 0.1, 0.6, 0.4),), (0.5, 0.2159090909090909)),
    ('window', 1.25, ((0.0, 0.1, 0.2, 0.3),), (0.0, 0.13055555555555556)),
    ('edge, on', 1.0, ((0.05, 0.1, 0.15, 0.2), (0.2, 0.3, 0.35, 0.5)), None),
    ('edge', 1.78, ((0.7, 0.2, 0.8, 0.9),), None),
    ('window', 1.0, ((0.8, 0.0, 0.95, 0.2),), (1.0, 0.0)),
    ('edge, on', 1.25, ((0.3, 0.35, 0.5, 0.55),), (0.3310810810810811, 0.5888888888888889)),
    ('edge, on', 1.5, ((0.41, 0.6, 0.5, 0.74),), None),
    ('window', 1.5, ((0.4, 0.6, 0.6, 0.9),), None),
]


def test_without_a_heart_every_page_is_held_as_before():
    for frame, ratio, keep, place in BEFORE_THE_HEART:
        assert hold(frame, ratio, PhotoFacts(keep=keep)) == place, (frame, keep)
        assert hold(frame, ratio, PhotoFacts(keep=keep, heart=keep)) == place, (frame, keep)
    for template in TEMPLATES:
        for keep in (FACES, ((NAMED,),)):
            for boxes in keep:
                plain, hearted = PhotoFacts(keep=boxes), PhotoFacts(keep=boxes, heart=boxes)
                assert allowed(edition(template), plain) == allowed(edition(template), hearted)
                for space in SPACES:
                    assert night_css(edition(template), space, plain) == night_css(edition(template), space, hearted)


def test_window_keeps_every_named_part_clear_of_the_words():
    night = on_photograph()
    assert "window" in allowed(night, CALM)
    # The heart alone would fit above the letters of the whole window; the hand would lie under them.
    assert "window" in allowed(night, PhotoFacts(keep=(HEART,)))
    assert "window" not in allowed(night, raised_hand()) and pick_space(night, "window", raised_hand()) == "whole"
    # The window reads the named parts, never the heart.
    for frame, ratio, keep, _ in BEFORE_THE_HEART:
        if frame == "window":
            for heart in ((tuple((box[0], box[1], box[2], (box[1] + box[3]) / 2) for box in keep)), keep):
                assert hold("window", ratio, PhotoFacts(keep=keep, heart=heart)) == hold("window", ratio, PhotoFacts(keep=keep))


def test_words_on_the_edge_photograph_may_cover_the_minor_part_but_never_the_heart():
    night = on_photograph()
    assert page_place(night) == "on"
    # Read strictly, the hand would rule this page out; the heart stands clear of the letters, so the page is allowed.
    assert "edge" not in allowed(night, PhotoFacts(keep=(NAMED,)))
    assert "edge" in allowed(night, raised_hand()) and pick_space(night, "edge", raised_hand()) == "edge"
    # A heart where the letters stand rules the page out, however small it is.
    low = PhotoFacts(keep=((0.4, 0.3, 0.6, 0.75),), heart=((0.45, 0.62, 0.55, 0.72),))
    assert "edge" not in allowed(night, low)


def test_words_on_the_edge_photograph_are_steered_by_the_heart_not_the_middle_of_the_named_part():
    # Down, the photograph is held so that the heart (middle 0.44) stands in the clear part; the named part's middle would be 0.56.
    assert hold("edge, on", 1.5, raised_hand()) == pytest.approx((0.5, 0.6309090909090909))


def test_a_space_the_rule_table_does_not_name_as_heart_is_read_strictly(monkeypatch):
    import src.sound.space as space
    night = on_photograph()
    monkeypatch.setitem(space.WORDS_CLEAR_OF, "edge, on", "Heart")       # a slip in the table must never loosen the rule
    assert "edge" not in allowed(night, raised_hand())


def test_a_heart_that_meets_its_named_part_only_by_rounding_is_inside_it():
    facts = PhotoFacts(keep=((0.3, 0.3, 0.6, 0.7),), heart=((0.30000000001, 0.4, 0.6000000000001, 0.5),))
    assert len(facts.heart) == 1


def test_the_edge_photograph_under_or_above_its_words_is_held_by_the_named_parts_alone():
    for template in ("S1_PLATE", "S1_SLEEVE"):
        night = edition(template, photo_width=1200, photo_height=800)
        assert page_place(night) != "on"
        assert "edge" in allowed(night, raised_hand()) and "edge" in allowed(night, PhotoFacts(keep=(NAMED,)))
        assert hold("edge", 1.5, raised_hand()) == hold("edge", 1.5, PhotoFacts(keep=(NAMED,)))


def test_the_whole_photograph_is_never_cut_whatever_is_named():
    for template in TEMPLATES:
        for facts in (None, CALM, raised_hand(), PhotoFacts(keep=((0.0, 0.0, 1.0, 1.0),))):
            assert allowed(edition(template), facts)[0] == "whole"
            css = night_css(edition(template), "whole", facts)
            assert "--fx:" not in css and "--fy:" not in css


FACES = [((0.4, 0.1, 0.6, 0.4),), ((0.0, 0.1, 0.2, 0.4),), ((0.4, 0.6, 0.6, 0.9),), ((0.0, 0.1, 0.1, 0.2), (0.9, 0.1, 1.0, 0.2))]
def hearted():
    """Named parts with hearts in them: none, the top, the middle, the bottom of each."""
    return [PhotoFacts(keep=(box,), heart=heart) for x in range(0, 19, 3) for y in range(0, 19, 3) for w in (2, 5, 9) for h in (3, 6, 10)
               if x + w <= 20 and y + h <= 20 for box in [(x / 20, y / 20, (x + w) / 20, (y + h) / 20)]
               for heart in ((box,), ((box[0], box[1], box[2], box[1] + (box[3] - box[1]) / 3),),
                             ((box[0] + (box[2] - box[0]) / 4, box[1] + (box[3] - box[1]) / 3, box[2] - (box[2] - box[0]) / 4, box[3] - (box[3] - box[1]) / 3),),
                             ((box[0], box[3] - (box[3] - box[1]) / 3, box[2], box[3]),))] + [raised_hand()]


def _shown(place, ratio, frame):
    """The part of the photograph in a frame of this shape, and the height of that part that the letters leave clear."""
    across, down = min(1, frame / ratio), min(1, ratio / frame)
    return place[0] * (1 - across), place[1] * (1 - down), across, down


@pytest.mark.parametrize("space", FRAMES)
@pytest.mark.parametrize("ratio", [1.0, 1.25, 1.5, 1.78])
def test_no_space_ever_crops_a_named_part(space, ratio):
    narrow, wide = FRAMES[space]
    held = 0
    for facts in hearted():
        place = hold(space, ratio, facts)
        if place is None:
            continue
        held += 1
        words = facts.keep if space == "window" else facts.heart
        for frame in [narrow + (wide - narrow) * step / 12 for step in range(13)]:
            left, top, across, down = _shown(place, ratio, frame)
            for box in facts.keep:
                assert left - 1e-6 <= box[0] and box[2] <= left + across + 1e-6 and top - 1e-6 <= box[1] and box[3] <= top + down + 1e-6, (facts, frame)
            for box in words:
                assert box[3] <= top + down * CLEAR[space] + 1e-6, (facts, frame)
    assert held > 20 if narrow / ratio >= SEEN_LEAST else held == 0


@pytest.mark.parametrize("width, height", [(390, 844), (1024, 768), (1440, 900)])
def test_no_named_part_is_cut_on_a_phone_a_small_or_a_large_window(width, height):
    # space.css: the photograph's row is at least max(46svh, 100vw / wide) high and at most 100vw / narrow, and no frame is wider than wide.
    cases = [(template, facts) for template in TEMPLATES for facts in hearted()[::7] + [raised_hand()] + [PhotoFacts(keep=boxes) for boxes in FACES]]
    for template, facts in cases:
        night = edition(template, photo_width=1200, photo_height=800)
        ratio = night.photo_width / night.photo_height
        for space in allowed(night, facts)[1:]:
            frame = "edge, on" if space == "edge" and page_place(night) == "on" else space
            narrow, wide = FRAMES[frame]
            widest = min(wide, width / max(0.46 * height, width / wide)) if space == "edge" else wide
            place = hold(frame, ratio, facts)
            for shape in [narrow + (widest - narrow) * step / 8 for step in range(9)]:
                left, top, across, down = _shown(place, ratio, shape)
                for box in facts.keep:
                    assert left - 1e-6 <= box[0] and box[2] <= left + across + 1e-6 and top - 1e-6 <= box[1] and box[3] <= top + down + 1e-6
