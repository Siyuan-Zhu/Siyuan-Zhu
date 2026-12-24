"""The pictures of a finished page that the fresh eyes get: which there are, what each shows, and that the spending guard admits them."""
import io
import json

from PIL import Image
import pytest

from src.site_publish import page_pictures, principles
from src.site_publish.page_pictures import GAP, GLANCE, LABEL, TWICE, _corners, shown, twice
from tests.test_composed_build import photographed

SIZES = {"wide": (1440, 900), "phone": (390, 1004)}


def line(part, *box):
    return {"part": part, "lines": [list(box)]}


@pytest.fixture
def seen(tmp_path):
    for name, size in SIZES.items():
        for kind in ("shown", "loud"):
            Image.new("RGB", size, (0, 0, 200)).save(tmp_path / f"{name}-{kind}.png")
    return tmp_path


def sizes(**more):
    texts = [line("word", 200, 100, 700, 180), line("sentence", 200, 200, 600, 230), line("bar", 200, 800, 300, 820), line("credits", 1100, 780, 1300, 800)]
    return {name: {"figure": [0, 0, *size], "page": list(size), "texts": texts, **more} for name, size in SIZES.items()}


def opened(data):
    return Image.open(io.BytesIO(data))


def test_every_picture_that_a_reviewer_asks_for_is_there_and_small_enough_for_the_guard(seen):
    photographed(seen, sizes())
    made = shown(seen)
    asked = {name for one in principles.load()["reviewer"] for name in one["pictures"]}
    assert asked - set(made) == {"loud"}   # that one is director_pages.picture
    for name, data in made.items():
        assert opened(data).format == "JPEG" and max(opened(data).size) <= 1600, name


def test_the_moments_stand_in_reading_order(seen):
    photographed(seen, sizes())
    made = shown(seen)
    piece, hand = opened(made["piece"]), opened(made["touch-picture"])
    shades = [round(piece.getpixel((piece.width * (1 + 2 * (number % 2)) // 4, (piece.height + GAP) * (2 * (number // 2) + 1) // 6 - LABEL))[0] / 40) for number in range(6)]
    assert shades == [1, 2, 3, 4, 5, 6]
    assert [round(hand.getpixel((195 + number * (390 + GAP), 500))[0] / 40) for number in range(3)] == [1, 2, 3]


def test_the_picture_of_a_hand_says_when_it_was_one_that_rests(seen, monkeypatch):
    photographed(seen, sizes())
    said = []
    monkeypatch.setattr(page_pictures, "_label", lambda sheet, at, words, *more: said.append(words))
    for rests in (False, True):
        said.clear()
        measured = json.loads((seen / "measured.json").read_text("utf-8")) | {"rests": rests}
        (seen / "measured.json").write_text(json.dumps(measured))
        shown(seen)
        told = [words for words in said if words.startswith("What the visitor does")]
        assert ("What the visitor does: a finger that stays on the picture" in told) is rests
        assert ("What the visitor does: a press on the picture" in told) is not rests
        assert "What the visitor does: a press on the play sign" in told


def test_a_page_without_a_piece_has_no_picture_of_one(seen):
    photographed(seen, sizes(), piece=False)
    assert "piece" not in shown(seen)


def test_the_word_and_its_sentence_come_first_and_the_picture_s_own_edges_next():
    saw = sizes()["wide"]
    assert list(_corners(saw))[:2] == [(200, 190), (200, 800)]   # a picture that fills the window has no edge in it
    small = list(_corners({**saw, "figure": [300, 200, 900, 700]}))
    assert small[1:3] == [(300, 700), (900, 200)]
    far = [line("word", 200, 100, 700, 180), line("sentence", 200, 200 + TWICE[1], 600, 460)]
    assert next(iter(_corners({**saw, "texts": far}))) == (200, 180)   # nothing meets there: the word's own corner


@pytest.mark.parametrize("window, size, at", [("wide", (1440, 300 + GAP + 900), (0, 300 + GAP)), ("phone", (195 + GAP + 390, 1004), (195 + GAP, 0))])
def test_a_page_shown_twice_is_small_first_and_then_as_large_as_it_is(seen, window, size, at):
    half = Image.new("RGB", SIZES[window], (200, 0, 0))
    half.paste((0, 0, 200), (SIZES[window][0] // 2, 0, *SIZES[window]))
    half.save(seen / f"{window}-shown.png")
    both = opened(twice(seen, window))
    assert both.size == size
    middle = [at[0] + SIZES[window][0] // 2, round(SIZES[window][0] * GLANCE[window]) // 2]
    for line, edge in ((at[1] + 400, middle[0]), (100, middle[1])):
        assert both.getpixel((edge - 12, line))[0] > 150 and both.getpixel((edge + 12, line))[2] > 150
