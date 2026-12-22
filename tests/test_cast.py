"""The light that a photograph throws on its page: it stays dark enough for the inks, it is small, and only a night that asks for it has it."""
from dataclasses import replace
import io
import json
import re

from PIL import Image, ImageDraw
import pytest

from src.sound import compose, drawn
from src.sound.cast import BRIGHTEST, MAX_BYTES, OVER, SCALE, ACROSS, SIDE, UNDER, brightest, cast, is_night
from src.sound.compose import NOT_POSSIBLE, candidates, compose_nights, fixed_choice
from src.sound.edition import TEXT_CONTRAST, contrast
from src.sound.listen_page import ASSETS, build_site, main, night_html
from src.sound.space import LIGHT, PhotoFacts, allowed, is_dark, pick_space, takes_light
from tests.listen_records import TEMPLATES
from tests.test_listen_page import Files, night, plates  # noqa: F401
from tests.test_listen_space import edition

DATE = "2030-02-03"
STYLE = (ASSETS / "space.css").read_text("utf-8")
DARK = {"bg": "#0b1018", "ink": "#e3e6ec", "quiet": "#818690", "accent": "#6586bf", "word": None}


def photograph(size=(600, 400), ground=(12, 14, 20), lamp=(255, 210, 120), form="JPEG"):
    picture = Image.new("RGB", size, ground)
    ImageDraw.Draw(picture).ellipse((size[0] * .4, size[1] * .4, size[0] * .55, size[1] * .7), fill=lamp)
    kept = io.BytesIO()
    picture.save(kept, form)
    return kept.getvalue()


def lightest(data):
    """The lightest colour in the picture, after the grain is taken out."""
    picture = Image.open(io.BytesIO(data)).convert("RGB")
    small = picture.resize((picture.width // 6, picture.height // 6), Image.Resampling.BOX)
    colours = {small.getpixel((x, y)) for x in range(small.width) for y in range(small.height)}
    return max(("#%02x%02x%02x" % each for each in colours), key=lambda each: contrast(each, "#000000"))


@pytest.mark.parametrize("given", [photograph(), photograph(ground=(250, 250, 250)), photograph(ground=(255, 0, 0)), photograph(ground=(0, 0, 0), lamp=(0, 0, 0)),
                                   photograph(size=(900, 400))], ids=["lamp", "white", "red", "black", "wide"])
@pytest.mark.parametrize("colours", [DARK, DARK | {"bg": "#150e07", "word": "#7a8a99"}, DARK | {"bg": "#1c2430", "ink": "#c9d0dc"}], ids=["night", "dim word", "lighter ground"])
def test_the_word_and_the_ink_are_read_on_the_brightest_place(given, colours):
    worst = lightest(cast(given, colours))
    for ink in filter(None, (colours["ink"], colours["word"])):
        assert contrast(ink, worst) >= TEXT_CONTRAST, (ink, worst)


def test_a_lamp_lights_the_page_under_it_and_the_edges_are_the_ground():
    data = cast(photograph(), DARK)
    picture = Image.open(io.BytesIO(data)).convert("RGB")
    high = round(ACROSS * 400 / 600)
    assert picture.size == (round((1 + 2 * SIDE) * ACROSS) * SCALE, (round(OVER * ACROSS) + high + round(UNDER * ACROSS)) * SCALE)
    under = picture.crop((640, (56 + high + 20) * SCALE, 800, (56 + high + 60) * SCALE)).resize((1, 1), Image.Resampling.BOX).getpixel((0, 0))
    assert under[0] > under[2] and contrast("#%02x%02x%02x" % under, DARK["bg"]) > 1.15  # warm, as the lamp is
    for x, y in ((0, 0), (picture.width - 1, 0), (0, picture.height - 1), (picture.width - 1, picture.height - 1), (720, picture.height - 1)):
        assert all(abs(a - b) <= 2 for a, b in zip(picture.getpixel((x, y)), (0x0B, 0x10, 0x18)))


def test_the_picture_is_small_and_the_same_every_time():
    first = cast(photograph(), DARK)
    assert first == cast(photograph(), DARK) and len(first) <= MAX_BYTES


def test_a_dim_ink_lowers_the_light_and_a_file_that_is_no_photograph_is_refused():
    assert brightest(DARK) == BRIGHTEST > brightest(DARK | {"ink": "#8d857c"}) > 0
    for given in (b"", b"no picture", photograph()[:200]):
        with pytest.raises(ValueError):
            cast(given, DARK)


def test_a_word_in_a_dim_colour_keeps_a_margin_over_the_rule():
    # The golden word of 14 Dec 2026 fell to 4.46 on a zoomed phone, where the browser's scaling lifts single places of the light.
    dim = DARK | {"word": "#d1ae3d"}
    most = brightest(dim)
    assert most < BRIGHTEST
    grey = round(255 * (1.055 * most ** (1 / 2.4) - 0.055))
    assert contrast(dim["word"], f"#{grey:02x}{grey:02x}{grey:02x}") >= TEXT_CONTRAST + 0.2


def test_a_night_with_short_words_and_a_wide_photograph_may_have_the_light():
    calm = edition(photo_width=1200, photo_height=800)
    assert takes_light(calm) and pick_space(calm, "light", None) == LIGHT and "light" not in allowed(calm, PhotoFacts())
    assert pick_space(edition(photo_width=800, photo_height=800), "light", None) == "whole"
    long = edition(photo_width=1200, photo_height=800, phrase="word " * 18 + "end.")
    assert pick_space(long, "light", None) == "whole"

    def called(text):
        return replace(calm, word=text, word_line=replace(calm.word_line, text=text, upper=True, tracking=0.12))

    assert takes_light(called("Convocation")) and "window" not in allowed(called("Convocation"), PhotoFacts())
    assert not takes_light(called("Counterrevolutionary"))


@pytest.mark.parametrize("template", TEMPLATES)
def test_in_the_light_every_plate_is_dark_with_its_words_under_the_photograph_on_the_middle_line(template):
    wide = edition(template, photo_width=1200, photo_height=800)
    html = night_html(wide, Files(), True, space="light")
    assert is_dark(wide, LIGHT, None) and 'data-space="light" data-place="under" data-side="centre"' in html and 'data-credits="centre"' in html
    assert re.findall(r'<meta name="theme-color"[^>]+content="([^"]+)"', html) == [wide.colours["dark"]["bg"]] * 2


def shown(site, date=DATE):
    return re.search(r'data-space="(\w+)"', (site / date / "index.html").read_text("utf-8"))[1]


def test_the_site_puts_the_light_beside_its_night_and_without_it_the_page_is_the_whole_photograph(tmp_path, plates):
    given = cast(photograph(), DARK)
    lit = build_site([night()], plates, tmp_path / "lit", spaces={DATE: "light"}, casts={DATE: given})
    assert lit.pictures[DATE]["space"] == shown(tmp_path / "lit") == "light"
    (kept,) = (tmp_path / "lit" / DATE).glob("cast.*.webp")
    (css,) = (tmp_path / "lit" / DATE).glob("night.*.css")
    assert kept.read_bytes() == given and f"--cast:url(/{DATE}/{kept.name})" in css.read_text("utf-8")

    def built(name, **more):
        build_site([night()], plates, tmp_path / name, **more)
        return {path.relative_to(tmp_path / name): path.read_bytes() for path in (tmp_path / name).rglob("*") if path.is_file()}

    plain = built("plain")
    assert built("none", spaces={DATE: "light"}) == plain and built("unasked", casts={DATE: given}) == plain


@pytest.mark.parametrize("given, dark", [
    (photograph(), True),                                                   # a lamp in the dark
    (photograph(ground=(70, 70, 70)), True),
    (photograph(ground=(100, 100, 100)), False),                            # an even gray wall
    (photograph(ground=(235, 238, 240), lamp=(20, 20, 20)), False),         # something dark on a pale ground
])
def test_only_a_photograph_that_is_mostly_dark_is_offered_the_light(given, dark, tmp_path, undrawn):
    assert is_night(given) is dark
    named = [each.name for each in candidates(edition(photo_width=1200, photo_height=800), given, None, tmp_path, with_light=True)]
    assert ("space: light" in named) is dark


@pytest.fixture
def undrawn(monkeypatch):
    """No drawing is possible on this night, so that the spaces alone are asked (a drawing takes seconds)."""
    monkeypatch.setattr(drawn, "can_shape", lambda: True)
    monkeypatch.setattr(drawn, "draw_night", lambda photograph, night, folder, kind: drawn.Layout("photograph", f"{kind} {NOT_POSSIBLE}"))


def test_the_light_is_named_only_when_asked_for_and_taken_only_by_name(tmp_path, undrawn):
    calm, seen = edition(photo_width=1200, photo_height=800), photograph()
    before = candidates(calm, seen, None, tmp_path / "a")
    after = candidates(calm, seen, None, tmp_path / "b", with_light=True)
    more = [each.name for each in after[len(before):]]
    assert after[:len(before)] == before and sorted(more) == ["space: across", "space: aside", "space: facing", "space: light"]
    assert fixed_choice(after).name == fixed_choice(before).name != "space: light" != fixed_choice(after, window_first=True).name


def test_a_picked_night_gets_its_light_from_its_own_photograph(tmp_path, plates, undrawn):
    photographs = tmp_path / "photographs"
    photographs.mkdir()
    (photographs / f"{DATE}.jpg").write_bytes(photograph())
    record = night()
    made = compose_nights([record], plates, photographs, None, tmp_path / "work", ["space: light"], with_light=True)
    assert made.spaces == {DATE: "light"} and made.casts == {DATE: cast(photograph(), record["colours"]["dark"])}
    with pytest.raises(ValueError, match="no candidate named 'space: light'"):
        compose_nights([record], plates, photographs, None, tmp_path / "again", ["space: light"])
    records = tmp_path / "records"
    records.mkdir()
    (records / "a.json").write_text(json.dumps(record))
    words = ["--records", str(records), "--plates", str(plates), "--out", str(tmp_path / "site"), "--photographs", str(photographs), "--pick", "space: light"]
    assert main(words) == 2
    assert main([*words, "--with-light"]) == 0 and shown(tmp_path / "site") == "light"


def test_a_light_that_cannot_be_made_gives_the_whole_photograph_and_the_record_says_so(tmp_path, plates, undrawn, monkeypatch):
    def refused(photograph, colours):
        raise ValueError("the picture of the light is too big (20001 bytes)")

    folders = {name: tmp_path / name for name in ("records", "photographs", "site", "work")}
    for name in ("records", "photographs"):
        folders[name].mkdir()
    for date in (DATE, "2030-02-04"):
        (folders["records"] / f"{date}.json").write_text(json.dumps(night(date=date)))
        (folders["photographs"] / f"{date}.jpg").write_bytes(photograph() if date == DATE else photograph(size=(660, 440)))
    small = len(photograph())
    monkeypatch.setattr(compose, "cast", lambda given, colours: refused(given, colours) if len(given) == small else cast(given, colours))
    assert main(["--records", str(folders["records"]), "--plates", str(plates), "--out", str(folders["site"]), "--photographs", str(folders["photographs"]),
                 "--candidates", str(folders["work"]), "--pick", "space: light", "--with-light"]) == 0
    assert (shown(folders["site"]), shown(folders["site"], "2030-02-04")) == ("whole", "light")
    kept = json.loads((folders["work"] / "choices.json").read_text())
    assert kept[DATE]["fell back"] is True and "fell back" not in kept["2030-02-04"]


def test_the_light_needs_the_photographs(tmp_path):
    with pytest.raises(SystemExit):
        main(["--records", str(tmp_path), "--plates", str(tmp_path), "--out", str(tmp_path / "site"), "--with-light"])


def test_the_words_in_the_light_have_the_ink_and_the_light_lies_where_the_style_puts_it():
    assert re.search(r'\[data-space="light"\] \.sound\{--quiet:var\(--ink\);--accent:var\(--ink\)', STYLE)
    across = f"width:{round((1 + 2 * SIDE) * 100)}%"
    assert f"left:-{round(SIDE * 100)}%;top:calc(var(--W)*-{str(OVER).lstrip('0')});{across};height:calc(var(--W)*({OVER + UNDER:g} + 1/var(--ar)))" in STYLE


def test_without_a_piece_the_photograph_is_larger_and_the_lower_end_of_the_light_fades():
    assert '[data-space="light"][data-bar="0"] body{--high:max(53svh,min(62svh,100svh - 304px))}' in STYLE
    assert "--high:53svh;" in STYLE and "var(--high)*var(--ar)" in STYLE
    assert "mask:linear-gradient(#000 60%,#0000)" in re.search(r'\[data-space="light"\] figure::before\{content:"".*?\}', STYLE, re.S)[0]
