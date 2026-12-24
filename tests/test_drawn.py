"""The layout of the drawn page and the drawing made for it. Each row of the specification and its test; generated pictures only.

1  Almost no colour in the picture: the photograph page                                  test_a_picture_almost_without_colour_...
2  An open sky over something that stands, and a centred lettering: in the sky           test_the_layout_follows_the_picture
3  A dark picture with one calm, lit place wide enough for the word: left free           test_the_layout_follows_the_picture
4  An empty place and a short word: inside                                               test_the_layout_follows_the_picture
5  All others: under, and the word at most two thirds as wide as the picture             test_the_layout_follows_the_picture, test_a_long_word_...
6  A word in the picture stands whole in its place                                       test_a_word_in_the_picture_stands_in_its_place
7  Letters that cannot be measured as a browser sets them get no place in the picture    test_without_the_measure_of_the_letters_...
8  The same picture and words give the same layout, and the same files                   test_the_same_night_gives_the_same_files
9  Every stroke that passes the word is cut first; near the letters the strokes are full test_the_strokes_round_the_word_...
10 Whatever goes wrong gives the photograph page with the reason and leaves no file      test_a_night_that_gives_no_drawing_...
11 The page builder takes the files as they are written                                  test_the_builder_takes_the_files_...
12 A machine that cannot measure letters still gives a whole page, and its log says why  test_a_machine_that_cannot_measure_letters_...
"""
import json

import numpy as np
from PIL import Image, ImageDraw, ImageFilter
import pytest

from src.sound import drawn, engrave
from src.sound.drawn import Lettering, choose_layout, draw_night, set_round_the_word
from src.sound.edition import read_night
from src.sound.listen_page import DRAWN, plan_picture, read_drawn
from tests import listen_records
from tests.shaping import SHAPED
from tests.test_engrave import encoded

WORD = Lettering("Lantern", "A light kept for whoever comes late.", "caslond", 400, 0, "corm_i", True)


def picture(ground, *shapes, soft=2):
    """Plain forms on a ground, 1350 x 900: (what, box, colour)."""
    image = Image.new("RGB", (1350, 900), ground)
    pencil = ImageDraw.Draw(image)
    for what, box, colour in shapes:
        getattr(pencil, what)(box, fill=colour)
    return image.filter(ImageFilter.GaussianBlur(soft))


def crowded(ground=(40, 30, 25)):
    """Small coloured forms everywhere: no place is calm."""
    rng = np.random.default_rng(5)
    shapes = []
    for _ in range(420):
        x, y, r = int(rng.integers(0, 1350)), int(rng.integers(0, 900)), int(rng.integers(14, 40))
        shapes.append(("ellipse", (x - r, y - r, x + r, y + r), tuple(int(value) for value in rng.integers(0, 200, 3))))
    return picture(ground, *shapes)


SCREEN = picture((22, 14, 12), ("rectangle", (240, 120, 1110, 480), (205, 180, 150)), ("rectangle", (60, 600, 1290, 860), (60, 30, 24)))
SKY = picture((90, 140, 180), ("polygon", [(0, 900), (0, 520), (675, 260), (1350, 520), (1350, 900)], (70, 28, 16)),
              ("rectangle", (300, 600, 420, 900), (20, 10, 8)), ("rectangle", (900, 600, 1020, 900), (20, 10, 8)))
PAPER = picture((240, 236, 226), ("ellipse", (90, 120, 560, 760), (150, 60, 40)), ("ellipse", (430, 80, 640, 300), (40, 90, 130)))


@pytest.mark.parametrize("name, image, word, kind, ground", [
    pytest.param("screen", SCREEN, WORD, "left free", "night", marks=SHAPED), pytest.param("sky", SKY, WORD, "in the sky", "night", marks=SHAPED),
    pytest.param("paper", PAPER, WORD, "inside", "paper", marks=SHAPED), ("crowded", crowded(), WORD, "under", "night"),
])
def test_the_layout_follows_the_picture(name, image, word, kind, ground):
    layout = choose_layout(image, word)
    assert (layout.kind, layout.ground) == (kind, ground), (name, layout)
    assert layout.reason and layout.size > 0


def test_a_picture_almost_without_colour_is_shown_as_the_photograph():
    grey = SCREEN.convert("L").convert("RGB")
    assert choose_layout(grey, WORD).kind == "photograph" and choose_layout(grey, WORD).reason == "almost no colour in it"


def test_a_long_word_stands_under_the_picture_and_is_at_most_two_thirds_as_wide():
    word = Lettering("COUNTERBALANCE", WORD.phrase, "corm", 500, .2, "corm_i", False)
    layout = choose_layout(PAPER, word)
    assert layout.kind == "under" and layout.width <= 638.01
    assert "long" in layout.reason


@SHAPED
def test_the_tip_of_the_subject_may_rise_between_two_letters_but_no_letter_loses_its_shape():
    spire = SKY.copy()
    ImageDraw.Draw(spire).rectangle((670, 90, 680, 300), fill=(70, 28, 16))
    layout = choose_layout(spire, WORD)
    starts, width, _ = WORD.places(layout.size)
    assert layout.kind == "in the sky"
    sky = np.asarray(spire.convert("L"), float)
    letters = np.asarray(drawn._stamp(WORD, layout.size, layout.x, layout.base, (1350, 900)), float) / 255
    assert (letters * (sky < 60)).sum() < .012 * letters.sum()


@SHAPED
@pytest.mark.parametrize("word, tracking", [("Lantern", 0), ("Ease", 0), ("Counterbalance", 0), ("ECHO", .2)])
def test_no_word_is_larger_than_the_pages_that_the_owner_chose(word, tracking):
    lettering = Lettering(word, WORD.phrase, "caslond", 400, tracking, "corm_i", True)
    for image in (SCREEN, SKY, PAPER):
        layout = choose_layout(image, lettering)
        size, width, cap = {"in the sky": (999, 580, 126), "left free": (138.1 if tracking else 177.3, 1350, 999)}.get(layout.kind, (131.4, 638.1, 999))
        assert layout.size <= size and layout.width <= width and layout.cap <= cap, (word, layout)


@SHAPED
def test_a_sky_is_given_only_to_a_lettering_on_the_middle_line():
    import dataclasses
    assert choose_layout(SKY, dataclasses.replace(WORD, centred=False)).kind != "in the sky"


@SHAPED
@pytest.mark.parametrize("image, place", [(SCREEN, (240, 120, 1110, 480)), (SKY, (0, 0, 1350, 520)), (PAPER, (560, 0, 1350, 900))])
def test_a_word_in_the_picture_stands_in_its_place(image, place):
    layout = choose_layout(image, WORD)
    left, top, right, bottom = place
    assert left <= layout.x and layout.x + layout.width <= right and top <= layout.base - layout.cap and layout.base <= bottom


def test_without_the_measure_of_the_letters_the_word_stands_under_the_picture(monkeypatch):
    monkeypatch.setattr(drawn, "can_shape", lambda: False)
    drawn._font.cache_clear(), drawn._spread.cache_clear()
    try:
        assert {choose_layout(image, WORD).kind for image in (SCREEN, SKY, PAPER)} == {"under"}
    finally:
        drawn._font.cache_clear(), drawn._spread.cache_clear()


@pytest.mark.parametrize("shaped", [False, pytest.param(True, marks=SHAPED)])
def test_a_machine_that_cannot_measure_letters_gives_a_whole_page_and_says_so(shaped, monkeypatch, tmp_path, capsys):
    if not shaped:
        monkeypatch.setattr(drawn, "can_shape", lambda: False)
    drawn._font.cache_clear(), drawn._spread.cache_clear()
    try:
        layout = draw_night(encoded(SCREEN), night(), tmp_path)
    finally:
        drawn._font.cache_clear(), drawn._spread.cache_clear()
    said = capsys.readouterr().err
    assert (layout.kind, "raqm" in said and "2030-02-03" in said) == (("left free", False) if shaped else ("under", True))
    assert len(list(tmp_path.iterdir())) == 3


@SHAPED
def test_the_letters_are_measured_with_their_kerning_and_spacing():
    plain = Lettering("AVA", "x", "caslond", 400, 0, "corm", True)
    font = drawn._font("caslond", 400, 1000)
    assert plain.places(1000)[0][1] < font.getlength("A") - font.getbbox("A", anchor="ls")[0]
    wide = Lettering("AVA", "x", "caslond", 400, .1, "corm", True)
    assert wide.places(1000)[1] == pytest.approx(plain.places(1000)[1] + 200)


def raw_strokes(*ways):
    """The bytes of a few straight strokes, as pack_strokes() writes them: each from (x, y) in steps of 12 to the right, with one tone."""
    n, steps = len(ways), 20
    heads = np.array([[(x + 16) * 32 for x, _, _ in ways], [(y + 16) * 32 for _, y, _ in ways], [steps] * n, [0] * n, [0] * n, [30000] * n], "<u2")
    dx, dy = np.full((n, steps), 96, "i1"), np.zeros((n, steps), "i1")
    dx[:, 0] = 0
    tones = np.repeat(np.array([tone for _, _, tone in ways], "u1"), 4 * (steps - 1) + 1)
    return (np.array([n, n * steps], "<u4").tobytes() + heads.tobytes() + dx.tobytes() + dy.tobytes() + np.full((3, n * steps), 40, "u1").tobytes() + tones.tobytes())


@pytest.mark.parametrize("kind", ["left free", "in the sky"])
def test_the_strokes_round_the_word_are_cut_first_and_are_full_near_the_letters(kind):
    layout = drawn.Layout(kind, "", x=500, base=300, size=130, width=380, cap=90)
    raw = raw_strokes((500, 260, 120), (500, 700, 120), (500, 260, 10))
    made = set_round_the_word(raw, WORD, layout)
    assert len(made) == len(raw)
    lay = np.frombuffer(made, "<u2", 18, 8).reshape(6, 3)[5] / 65535
    assert lay[0] == 0 and lay[1] == pytest.approx(.22 + .78 * 30000 / 65535, abs=1e-4)
    tones = np.frombuffer(made, "u1", -1, 8 + 12 * 3 + 5 * 60).reshape(3, -1)
    assert tones[0].max() > 180 and (tones[1] == 120).all()
    assert tones[2].max() > 120, "a dark gap stays beside a letter"  # until 22 Dec 2026 only a sky closed it
    untouched = slice(8 + 12 * 3, 8 + 12 * 3 + 5 * 60)
    assert made[untouched] == raw[untouched] and made[8:8 + 10 * 3] == raw[8:8 + 10 * 3]


def test_round_a_word_that_the_page_sets_itself_the_strokes_grow_thin():
    layout = drawn.Layout("left free", "", x=500, base=300, size=130, width=380, cap=90)
    raw = raw_strokes((500, 260, 200), (500, 700, 200), (500, 260, 20))
    tones = np.frombuffer(set_round_the_word(raw, WORD, layout, calm=True), "u1", -1, 8 + 12 * 3 + 5 * 60).reshape(3, -1)
    hair = round(drawn.HAIR * 255)
    assert tones[0].min() == hair and tones[0].max() <= 200 and (tones[1] == 200).all()
    assert (tones[2] == 20).all(), "a stroke that is a hair already stays one"


def night(**changes):
    return read_night(listen_records.night() | changes)


@pytest.fixture(scope="module")
def written(tmp_path_factory):
    folder = tmp_path_factory.mktemp("drawings")
    return folder, draw_night(encoded(SCREEN), night(), folder)


def test_the_builder_takes_the_files_as_they_are_written(written):
    folder, layout = written
    given = read_drawn("2030-02-03", folder)
    assert sorted(path.name for path in folder.iterdir()) == ["2030-02-03-ink.webp", "2030-02-03.bin", "2030-02-03.json"]
    picture_ = plan_picture(night(), {"S1_PLATE": DRAWN}, {"2030-02-03": given})
    assert picture_.reason is None and picture_.layout["kind"] == layout.kind != "photograph"


def test_the_same_night_gives_the_same_files(written, tmp_path):
    folder, _ = written
    draw_night(encoded(SCREEN), night(), tmp_path)
    for path in folder.iterdir():
        assert (tmp_path / path.name).read_bytes() == path.read_bytes()


@pytest.mark.parametrize("photograph, reason", [(b"not a picture", "not_a_picture"), (encoded(SCREEN.convert("L")), "almost no colour in it"),
                                                (encoded(SCREEN)[:4000], "damaged")])
def test_a_night_that_gives_no_drawing_is_a_photograph_with_the_reason_and_leaves_no_file(photograph, reason, tmp_path):
    for ending in (".bin", "-ink.webp", ".json"):
        (tmp_path / f"2030-02-03{ending}").write_bytes(b"of an earlier run")
    layout = draw_night(photograph, night(), tmp_path)
    assert (layout.kind, layout.reason) == ("photograph", reason)
    assert not list(tmp_path.iterdir()) and read_drawn("2030-02-03", tmp_path) is None


@pytest.mark.parametrize("fault", [engrave.NoDrawing("child_died"), MemoryError(), OSError("the disk is full"), ValueError("not foreseen")])
def test_a_fault_while_drawing_or_writing_gives_the_photograph_and_no_file(fault, tmp_path, monkeypatch):
    def fail(*_, **__):
        raise fault
    monkeypatch.setattr(engrave, "draw_photograph", fail)
    assert draw_night(encoded(SCREEN), night(), tmp_path).kind == "photograph" and not list(tmp_path.iterdir())


def test_a_fault_while_writing_leaves_no_file(written, tmp_path, monkeypatch):
    def fail(*_):
        raise OSError("the disk is full")
    monkeypatch.setattr(engrave, "write_whole", fail)
    assert draw_night(encoded(SCREEN), night(), tmp_path).kind == "photograph" and not list(tmp_path.iterdir())


def test_a_drawing_whose_layout_file_is_gone_or_torn_is_not_read(written, tmp_path):
    for path in written[0].iterdir():
        (tmp_path / path.name).write_bytes(path.read_bytes())
    layout = tmp_path / "2030-02-03.json"
    layout.write_bytes(layout.read_bytes()[:40])
    assert read_drawn("2030-02-03", tmp_path) is None
    assert json.loads((written[0] / "2030-02-03.json").read_text())["kind"]
