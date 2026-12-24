"""The builder that composer.py calls: a page that passes gives its pictures and a fingerprint, any other one a sentence. The browser is replaced here."""
from contextlib import nullcontext
import copy
from dataclasses import replace
from functools import partial
import io
import json
from pathlib import Path
import time
from unittest import mock

import numpy as np
from PIL import Image, ImageChops, ImageFilter
import pytest

from src.site_publish import composed_build as made
from src.site_publish.composed_build import Builder, fingerprint, kept
from src.site_publish.composer import Stop
from src.site_publish.composition import Impossible, read
from src.site_publish.measure import Fault
from src.site_publish.untouched import SHEET
from src.sound import engrave
from src.sound.edition import read_night
from tests.test_composition import GAUDETE, SOTTO_VOCE
from tests.test_listen_page import night, plates  # noqa: F401 (plates is a fixture)

SIZES = {"phone": (390, 844), "phone-flat": (844, 390), "tablet": (820, 1180), "tablet-flat": (1194, 754), "wide": (1440, 900), "large": (1920, 1080)}


def photograph(across=600, down=400) -> bytes:
    data = io.BytesIO()
    Image.fromarray(np.random.default_rng(3).integers(40, 200, (down // 50, across // 50, 3), dtype=np.uint8)).resize((across, down), Image.BICUBIC).save(data, "PNG")
    return data.getvalue()


@pytest.fixture
def builder(tmp_path, plates):  # noqa: F811
    return Builder(night(), plates, photograph(), tmp_path / "work", time.monotonic() + 60)


def lamp(size, sheet, placed, warm=(60, 40, 20)):
    """A soft warm light over the door of SOTTO_VOCE, as the page's own light lies there."""
    across, down = placed[2] - placed[0], placed[3]
    y, x = np.mgrid[:sheet.height, :sheet.width]
    glow = np.exp(-(((x - placed[0] - .45 * across) / (.05 * across)) ** 2 + ((y - .45 * down) / (.25 * down)) ** 2))[..., None] * warm
    sheet.paste(Image.fromarray((np.asarray(sheet, float) + glow).astype(np.uint8)))


def photographed(seen, sizes, piece=True, comes=lambda number: Image.new("RGB", (1440, 900), (number * 40, 0, 0))):
    """What measure.mjs takes besides: the arrival, the piece and a visitor's hand, each moment in a shade of its own."""
    for number in (1, 2, 3, 4):
        comes(number).save(seen / f"wide-arrival-{number}.png")
    for name, size, many in (("wide-piece", (1440, 900), 6), *((f"phone-touch-{kind}", (390, 1004), 3) for kind in ("play", "picture", "credit"))):
        for number in range(1, many + 1):
            Image.new("RGB", size, (number * 40, 0, 0)).save(seen / f"{name}-{number}.png")
    moments = [{"what": "at rest", "second": None, "loudness": None}, *({"what": "a place", "second": 61.5, "loudness": 40} for _ in range(5))]
    (seen / "measured.json").write_text(json.dumps({"sizes": sizes, "arrival": [.4, 1.1, 2.04, 4.5], "piece": moments if piece else None, "touch": {"play": "Play", "picture": "Show", "credit": "A name"}}))


def browser(spoiled=lambda size, kind, picture: None, lights=lamp, comes=lambda number: Image.new("RGB", (1440, 900), (number * 40, 0, 0))):
    """look() without a browser: the photograph fills every window, as it was taken, and nothing moves. Each look leaves only its own pictures."""
    def look(work, date, photograph, seconds, only):
        (work / "seen").mkdir(exist_ok=only == "piece")
        kinds = {"rest": ("shown", "bare", "sheet"), "piece": ("loud", "loud-bare", "loud-sheet")}[only]
        sizes = {}
        for size, (wide, high) in SIZES.items():
            across = max(wide, round(high * 1.5))
            left = -round((across - wide) * .45)   # an upright window keeps the door in view
            box = [left, 0, left + across, round(across / 1.5)]
            with Image.open(photograph) as opened:
                page = opened.convert("RGB").resize((across, box[3]), Image.LANCZOS).crop((-left, 0, wide - left, high))
            for kind in kinds[:2]:
                shot = page.copy()
                spoiled(size, kind, shot)
                shot.save(work / "seen" / f"{size}-{kind}.png")
            for kind in kinds[2:]:
                shot = Image.new("RGB", (wide, high), SHEET)
                if kind == "loud-sheet":
                    lights(size, shot, box)
                spoiled(size, kind, shot)
                shot.save(work / "seen" / f"{size}-{kind}.png")
            sizes[size] = {"figure": [0, 0, wide, high], "picture": box, "texts": [{"part": "credits", "lines": [[20, high - 40, 120, high - 20]]}], "sound": None, "music": True, "light": [100, 100, 200, 200]}
            sizes[size] |= {"page": [wide, high], "width": wide, "height": high}
        if only == "piece":
            photographed(work / "seen", sizes, comes=comes)
        return sizes
    return look


def built(builder, file=SOTTO_VOCE, faults=(), spoiled=lambda *_: None, lights=lamp, **more):
    with mock.patch.object(made, "look", browser(spoiled, lights, **more)), mock.patch.object(made, "faults", return_value=list(faults)), mock.patch.object(made, "icons", return_value={}), \
            mock.patch.object(made, "foreign", return_value=[]):   # the photograph here is only gray noise
        return builder(read(copy.deepcopy(file)))


def test_a_page_that_passes_gives_pictures_that_the_guard_admits_and_the_same_fingerprint_each_time(builder):
    first, again = built(builder), built(builder)
    for data in first.pictures.values():
        with Image.open(io.BytesIO(data)) as picture:
            assert picture.format == "JPEG" and max(picture.size) <= 1600
    with Image.open(io.BytesIO(first.pictures["arrival"])) as picture:   # two in a row, in reading order
        assert [round(picture.getpixel(place)[0] / 40) for place in ((400, 300), (1200, 300), (400, 800), (1200, 800))] == [1, 2, 3, 4]
    assert first.files == again.files and len(first.files) == 64
    other = copy.deepcopy(SOTTO_VOCE)
    other["frame"]["focus"] = [.5, .45]
    assert built(builder, other).files != first.files


def test_every_fault_is_named_once_with_its_windows_and_the_refused_page_is_shown(builder):
    with pytest.raises(Impossible) as caught:
        built(builder, faults=[*(Fault("phone", "whole", f"fault {number}") for number in range(5)), Fault("tablet", "whole", "fault 0"), Fault("page", "carried", "a file is missing")])
    assert str(caught.value) == "on a phone and a tablet, fault 0; on a phone, fault 1; on a phone, fault 2; on a phone, fault 3; on a phone, fault 4; a file is missing"
    with Image.open(io.BytesIO(*caught.value.pictures)) as shown:
        assert shown.width < shown.height   # the phone, where the first fault is


def test_only_a_page_without_a_fault_at_rest_is_looked_at_with_its_piece(builder):
    looks, asked = [], []

    def look(work, date, photograph, seconds, only):
        looks.append(only)
        return browser()(work, date, photograph, seconds, only)

    def judged(at, seen, facts, size, site, judged):
        asked.append(judged)
        return [Fault("phone", "whole", "no word")] if judged == (at,) else []
    for at, taken in (("rest", ["rest"]), ("piece", ["rest", "piece"]), (None, ["rest", "piece"])):
        with mock.patch.object(made, "look", look), mock.patch.object(made, "faults", partial(judged, at)), mock.patch.object(made, "icons", return_value={}), mock.patch.object(made, "foreign", return_value=[]):
            with pytest.raises(Impossible, match="no word") if at else nullcontext():
                builder(read(SOTTO_VOCE))
        assert (looks, asked) == (taken, [(one,) for one in taken]), at   # each look is judged by itself, and none is left out
        looks.clear(), asked.clear()


def test_when_the_time_ends_between_the_two_looks_the_page_does_not_pass(builder):
    def look(work, date, photograph, seconds, only):
        builder.until = time.monotonic()
        return browser()(work, date, photograph, seconds, only)
    with mock.patch.object(made, "look", look), mock.patch.object(made, "faults", return_value=[]), mock.patch.object(made, "icons", return_value={}), mock.patch.object(made, "foreign", return_value=[]):
        with pytest.raises(Stop) as caught:
            builder(read(SOTTO_VOCE))
    assert caught.value.why == "no_time"


def test_a_photograph_that_was_changed_on_one_window_is_found(builder):
    def red(size, kind, picture):
        if size == "tablet" and kind == "shown":
            picture.paste((255, 0, 0), (300, 300, 380, 380))
    with pytest.raises(Impossible, match="on a tablet, a part of the photograph is not as it was taken"):
        built(builder, spoiled=red)


def test_a_large_letter_may_reach_further_out_of_its_line_than_a_small_one(builder):
    def word(high):
        return {"texts": [{"part": "word", "lines": [[305, 720 - high, 945, 720]]}], "sound": None}
    assert made._letters(word(340)) == [[288, 376, 962, 724]]
    assert made._letters(word(30)) == [[301, 686, 949, 724]]


@pytest.mark.parametrize("warm, why", [((10, 20, 60), "turns cold"), ((-30, -30, -30), "goes down")])
def test_a_light_that_turns_cold_or_goes_out_is_found(builder, warm, why):
    with pytest.raises(Impossible, match=why):
        built(builder, lights=lambda size, sheet, placed: lamp(size, sheet, placed, warm))


def test_a_thing_that_only_the_plain_sheet_shows_is_found(builder):
    """A wire in the ground's own colour: on a dark photograph nobody could tell it from the picture."""
    def wire(size, kind, picture):
        if kind in ("sheet", "loud-sheet") and size == "wide":
            picture.paste((1, 1, 1), (700, 0, 712, 900))
    with pytest.raises(Impossible, match="on a computer, "):
        built(builder, spoiled=wire)


def coming(change=lambda picture: picture, spread=False):
    """The four moments of a page: its photograph out of the ground, evenly or from one side, and at the second moment with something done to it."""
    whole = Image.open(io.BytesIO(photograph(1440, 900))).convert("RGB")
    ground = np.array([int(read(copy.deepcopy(SOTTO_VOCE)).colours["ground"][at:at + 2], 16) for at in (1, 3, 5)], float)

    def comes(number):
        share = np.clip(number / 4 + (np.linspace(.5, -.5, 1440)[None, :, None] if spread and number < 4 else 0), 0, 1)
        now = np.asarray(change(whole) if number == 2 else whole, float)
        return Image.fromarray(np.round(ground + (now - ground) * share).astype(np.uint8))
    return comes


def on_its_way(tmp_path, comes, file=SOTTO_VOCE, texts=()):
    (tmp_path / "seen").mkdir()
    for number in (1, 2, 3, 4):
        comes(number).save(tmp_path / f"seen/wide-arrival-{number}.png")
    (tmp_path / "seen/measured.json").write_text(json.dumps({"arrival": [.4, 1.1, 2.04, 4.5]}))
    return made.arriving(read(copy.deepcopy(file)), {"wide": {"figure": [0, 0, 1440, 900], "texts": list(texts), "sound": None}}, tmp_path / "seen")


BLURRED = coming(lambda picture: picture.filter(ImageFilter.GaussianBlur(14)))


@pytest.mark.parametrize("spread", [False, True])
def test_a_photograph_may_come_out_of_the_ground_all_at_once_or_like_a_light_that_spreads(tmp_path, spread):
    assert on_its_way(tmp_path, coming(spread=spread)) == []


@pytest.mark.parametrize("comes", [BLURRED, coming(lambda picture: picture.convert("L").convert("RGB")), coming(lambda picture: picture.resize((1512, 945)).crop((36, 22, 1476, 922))),
                                   coming(lambda picture: ImageChops.offset(picture, 12, 0))], ids=["blurred", "without its colours", "nearer", "moved"])
def test_what_is_done_to_a_photograph_while_it_arrives_is_found(tmp_path, comes):
    [fault] = on_its_way(tmp_path, comes)
    assert fault.window == "a computer" and "after 1.1 seconds" in fault.what and "blurred, moved or in other colours" in fault.what


def test_letters_and_a_drawing_arrive_in_their_own_way(tmp_path):
    def comes(number):
        picture = coming()(number)
        if number > 1:
            picture.paste((255, 255, 255), (300, 300, 700, 400))
        return picture
    assert on_its_way(tmp_path, comes, texts=[{"lines": [[300, 300, 700, 400]]}]) == []
    (tmp_path / "again").mkdir()
    assert on_its_way(tmp_path / "again", BLURRED, GAUDETE) == []


def test_the_builder_asks_how_the_photograph_arrives(builder):
    with pytest.raises(Impossible, match=r"on a computer, the photograph is blurred, moved.* after 1\.1 seconds"):
        built(builder, comes=BLURRED)


def test_a_photograph_without_a_named_light_stays_the_same_while_the_piece_plays(builder):
    still = copy.deepcopy(SOTTO_VOCE) | {"moves": {"kind": "nothing", "light": None}, "arrival": "word"}
    still["act"]["by"] = "word"
    assert built(builder, still, lights=lambda *_: None).files
    with pytest.raises(Impossible, match="names no light"):
        built(builder, still)


def test_a_colour_that_is_nowhere_in_the_photograph_is_named_with_the_nearest_one_that_is(builder):
    page, colours = read(copy.deepcopy(SOTTO_VOCE)), {"ground": "#010101", "ink": "#d6c4b0", "accent": "#dea664", "word": "#ffe8c8"}
    page = replace(page, colours=colours)
    picture = Image.new("RGB", (600, 400), "#010101")
    for number, colour in enumerate(("#d6c4b0", "#dea664", "#ffe8c8")):
        picture.paste(colour, (number * 20, 0, number * 20 + 16, 16))   # a small place is enough
    assert made.foreign(page, picture) == []
    strange = made.foreign(replace(page, colours=colours | {"accent": "#4060ff"}), picture)
    assert len(strange) == 1 and strange[0].startswith("the accent's colour #4060ff is nowhere in the photograph; the nearest there is #")
    picture.paste("#010101", (20, 0, 36, 16))
    assert "the accent's" in made.foreign(page, picture)[0]
    with pytest.raises(Impossible, match="nowhere in the photograph"):
        builder(page)
    assert not list(builder.work.glob("*/site"))   # nothing is built for it


def test_another_file_than_the_chosen_one_is_found(builder):
    other = made.other_piece
    page = '<audio class="plain" preload="metadata" src="https://a.example/?trackid=1&amp;format=mp32"></audio>'
    assert other(page, "https://a.example/?trackid=1&format=mp32") == [] and other("<p>quiet</p>", None) == []
    assert other(page, "https://a.example/?trackid=2&format=mp32") and other(page, None) and other(page + page, "https://a.example/?trackid=1&format=mp32")
    builder.night = replace(builder.night, audio="https://a.example/another.mp3")
    with mock.patch.object(Builder, "site", lambda self, page, out: out.mkdir(parents=True) or (out / "index.html").write_text(html_of(page)) and out):
        with pytest.raises(Impossible, match="doesn't play the file that was chosen"):
            built(builder)


def html_of(page) -> str:
    return '<audio class="plain" src="https://a.example/chosen.mp3"></audio>'


def test_a_part_of_the_photograph_is_found_again_in_what_a_window_shows():
    assert made._on_the_sheet((.5, .5, .75, 1), (-200, 0, 1000, 800), (800, 600)) == pytest.approx((.5, 2 / 3, .875, 4 / 3))


def test_what_has_no_page_yet_comes_back_as_a_sentence(builder):
    with pytest.raises(Impossible, match="beside the photograph"):
        built(builder, SOTTO_VOCE | {"word": {**SOTTO_VOCE["word"], "place": "page", "wide": None, "phone": None}})


def test_when_the_time_is_over_nothing_more_is_begun(builder):
    builder.until = time.monotonic()
    with pytest.raises(Stop) as caught:
        built(builder)
    assert caught.value.why == "no_time" and not list(builder.work.glob("*/site"))


def test_a_photograph_of_another_shape_is_not_drawn(tmp_path, plates):  # noqa: F811
    square = Builder(night(), plates, photograph(500, 400), tmp_path / "work", time.monotonic() + 60)
    with pytest.raises(Impossible, match="three wide by two high"):
        built(square, GAUDETE)


def test_a_photograph_without_lines_is_a_sentence_and_a_machine_that_fails_is_not(builder):
    with mock.patch.object(engrave, "draw_photograph", side_effect=engrave.NoDrawing("flat")), pytest.raises(Impossible, match="make no lines"):
        built(builder, GAUDETE)
    with mock.patch.object(engrave, "draw_photograph", side_effect=OSError("disk")), pytest.raises(OSError):
        built(builder, GAUDETE)


def windows(**boxes):
    return {size: {"figure": [0, 0, across, down], "width": across, "height": down, **{name: box(across, down) for name, box in boxes.items()}} for size, (across, down) in SIZES.items()}


def test_what_must_be_seen_is_asked_of_every_window_but_a_phone_on_its_side_also_in_a_drawing():
    at, page = read_night(night()), read(SOTTO_VOCE)
    above = windows(picture=lambda across, down: [0, -1.5 * down, across, .5 * down])   # the door's upper part is cut off
    assert {one.window for one in kept(at, page, above)} == {made.NAMES[size] for size in SIZES if size != "phone-flat"}
    drawn = read(GAUDETE)
    hidden = windows(picture=lambda *_: [0, 0, 0, 0])
    assert [one.window for one in kept(at, drawn, hidden)] == ["a phone"]   # it shows the word's place there, and not the tree
    drawn = replace(drawn, phone=None, stands="foot", focus_phone=(.3, .5))
    assert kept(at, drawn, hidden) == []
    assert [(one.part, one.window) for one in kept(at, drawn, hidden | {"wide": hidden["wide"] | {"figure": [0, 0, 2700, 500]}})] == [("thing 1 that must be seen", "a computer")]


def test_an_upright_window_may_cut_a_thing_but_leaves_a_quarter_of_it():
    at, page = read_night(night()), replace(read(SOTTO_VOCE), phone=None, stands="foot", keep=((.4, .1, .6, .5),))
    for share, told in ((.2, True), (.3, False)):
        left = lambda across: across - (.4 + .2 * share) * 4 * across   # the photograph is four windows wide, and so much of the thing is inside at the right
        sizes = windows(picture=lambda across, down: [left(across), 0, left(across) + 4 * across, down])
        assert any(one.window == "a phone" for one in kept(at, page, sizes)) == told, share


def test_the_fingerprint_knows_names_and_contents(tmp_path):
    def of(**files):
        folder = Path(tmp_path / str(len(list(tmp_path.iterdir()))))
        folder.mkdir()
        for name, text in files.items():
            (folder / name).write_text(text)
        return fingerprint(folder)
    assert of(a="1", b="2") == of(b="2", a="1") and len({of(a="1", b="2"), of(a="2", b="1"), of(a="12", b=""), of(a="1", c="2")}) == 4
