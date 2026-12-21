"""The whole photograph is refused on a night when its word or its sentence would stand below the first screen (fold.py, compose.py).

The rule of PR 155 stays as it is: the whole photograph is clearly larger than in the README in every window. On the nights when that rule
pushes the word or the sentence out of the first screen of one of fold.WINDOWS, compose takes another layout, and says why in its record.
Invented words and sentences only.
"""
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from src.sound import compose, fold
from src.sound.compose import Candidate, compose_nights, fixed_choice
from src.sound.edition import read_night
from src.sound.listen_page import ASSETS
from tests.test_listen_page import night as record, plates  # noqa: F401
from tests.test_listen_space import test_the_whole_photograph_is_clearly_larger_than_in_the_readme_in_every_window as floor_rule

DATE = "2030-02-03"
WHOLE, EDGE, WINDOW, UNDER, SKY = "space: whole", "space: edge", "space: window", "drawn: under", "drawn: in the sky"
LONG = "A lamp left burning in the upper window for the ones who walk home late across the fields."
SHORT = "Snow on the step."
TALL, WIDE = (600, 900), (1200, 450)
CHROME = os.environ.get("CHROME", "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
HERE = Path(__file__).resolve().parent


def with_words(sentence, shape, music=True, template="S1_PLATE"):
    """The invented record with this sentence and a photograph of this shape (in units of the 1200 grid)."""
    given = record(template)
    given["phrase"], given["lines"]["phrase"] = sentence, given["lines"]["phrase"][:1]
    given["lines"]["phrase"][0]["text"] = sentence
    given["photo_width"], given["photo_height"] = shape
    return given if music else given | {"piece": None, "recording": None}


def named(*names):
    return [Candidate(name, Path("x") if name.startswith("drawn") else None, "invented") for name in names]


def composed(tmp_path, plates, given, found, monkeypatch):  # noqa: F811
    """compose_nights for one night whose candidates are found (the drawings are not made here)."""
    monkeypatch.setattr(compose, "candidates", lambda *_: found)
    (tmp_path / "photographs").mkdir()
    (tmp_path / "photographs" / f"{DATE}.jpg").write_bytes(b"a photograph")
    return compose_nights([given], plates, tmp_path / "photographs", None, tmp_path / "work").choices[DATE]


BAR_TITLE = " ".join(["Wow"] * 29)


def test_the_four_windows_are_named():
    assert fold.WINDOWS == ((1440, 900), (1280, 720), (1024, 768), (390, 844))


def test_a_long_sentence_with_a_tall_photograph_refuses_the_whole_photograph_and_another_layout_wins(tmp_path, plates, monkeypatch):  # noqa: F811
    given = with_words(LONG, TALL)
    assert "1280x720" in fold.below(read_night(given))
    said = composed(tmp_path, plates, given, named(WHOLE, EDGE), monkeypatch)
    assert said["pick"] == EDGE
    assert said["refused"] == {WHOLE: {"code": "whole_below_fold", "windows": fold.below(read_night(given))}}
    # A drawing under the picture is taken before the edge, and the drawings in the picture before both; the whole window is never taken.
    assert fixed_choice(named(UNDER, WHOLE, WINDOW), {WHOLE}).name == UNDER
    assert fixed_choice(named(SKY, UNDER, WHOLE), {WHOLE}).name == SKY
    assert fixed_choice(named(WHOLE, EDGE), {WHOLE}).name == EDGE


def test_a_short_sentence_with_a_wide_photograph_keeps_the_whole_photograph(tmp_path, plates, monkeypatch):  # noqa: F811
    given = with_words(SHORT, WIDE, music=False)
    assert fold.below(read_night(given)) == []
    said = composed(tmp_path, plates, given, named(WHOLE, WINDOW), monkeypatch)
    assert said["pick"] == WHOLE and "refused" not in said


def test_the_floor_of_the_whole_photograph_is_unchanged():
    floor_rule()


def test_when_every_other_layout_is_refused_the_night_keeps_the_whole_photograph_as_today(tmp_path, plates, monkeypatch):  # noqa: F811
    # The fixed rule never takes the whole window, so with only the whole photograph and the window, the whole photograph is the way back.
    given = with_words(LONG, TALL, music=False)
    said = composed(tmp_path, plates, given, named(WHOLE, WINDOW), monkeypatch)
    assert said["pick"] == WHOLE and said["refused"][WHOLE]["code"] == "whole_below_fold"
    assert "nothing else can be taken" in said["reason"]


def test_a_sentence_column_narrower_than_its_longest_word_counts_as_below():
    # The bar takes the room beside the sentence, so at 1024x768 the column is narrower than "Footprints"; Chrome breaks inside such a word, which fold.py cannot count.
    given = with_words("Footprints in snow.", (1200, 700), template="S1_ENTRY")
    given["piece"] = given["piece"] | {"title": BAR_TITLE}
    night = read_night(given)
    assert fold.bottom(night, 1024, 768) < 768 - 1
    assert "1024x768" in fold.below(night)
    assert "1024x768" not in fold.below(read_night(with_words("Footprints in snow.", (1200, 700), template="S1_ENTRY")))


@pytest.mark.parametrize("gap, windows", [(2.0, []), (1.0, []), (0.99, "all"), (0.5, "all"), (0.0, "all"), (-5.0, "all")])
def test_the_last_baseline_must_stand_a_pixel_above_the_bottom_of_the_window(gap, windows, monkeypatch):
    # Chrome can read 0.1 px below fold.py, so a baseline within 1 px of the bottom of the window is below it.
    monkeypatch.setattr(fold, "bottom", lambda night, vw, vh: vh - gap)
    night = read_night(with_words(SHORT, WIDE, music=False))
    assert fold.below(night) == ([f"{vw}x{vh}" for vw, vh in fold.WINDOWS] if windows == "all" else windows)


def test_a_pick_by_name_still_takes_the_whole_photograph(tmp_path, plates, monkeypatch):  # noqa: F811
    given = with_words(LONG, TALL)
    monkeypatch.setattr(compose, "candidates", lambda *_: named(WHOLE, WINDOW))
    (tmp_path / "photographs").mkdir()
    (tmp_path / "photographs" / f"{DATE}.jpg").write_bytes(b"a photograph")
    said = compose_nights([given], plates, tmp_path / "photographs", None, tmp_path / "work", [WHOLE]).choices[DATE]
    assert said["pick"] == WHOLE and said["refused"][WHOLE]["code"] == "whole_below_fold"


def test_the_measure_follows_space_css():
    # fold.py copies these numbers from space.css and page.css; when one of them changes, fold.py must change with it.
    space, page = (ASSETS / "space.css").read_text("utf-8"), (ASSETS / "page.css").read_text("utf-8")
    for rule in ("--m:clamp(20px,3vw,52px)", "--phrase:max(17px,calc(clamp(22px,2vw,38px)*var(--pf,46)/46))", "--t:clamp(15px,1.12vw,18px)",
                 "--big:1.15", "--W:min(var(--col),max(280px,var(--floor,0px),calc((100svh - var(--m) - var(--below))*var(--ar))))",
                 "--block:max(var(--W),min(var(--col),calc(var(--phrase)*24)))", "[data-space] .word{font-size:min(var(--face),calc(var(--fit)/var(--wl,6)));margin-block:calc(var(--phrase)*1.2) 0",
                 "[data-space] .phrase{margin-top:calc(var(--phrase)*1.07)", '[data-space="whole"] body{--below:calc(var(--phrase)*(var(--wr,2)*.95 + 1.9));--floor:min(calc(var(--pw)*.882px),calc(100svh*var(--ar)))}',
                 '[data-space="whole"][data-place="on"] body{--below:calc(var(--t)*3 + var(--m)*1.5);--block:var(--W);--u:calc(var(--W)/1200)}',
                 '[data-space="whole"] body{--W:min(100vw,calc(76svh*var(--ar)));--block:var(--col);--fit:var(--col)}',
                 "@media screen and (max-width:700px)", '[data-space="whole"][data-side="apart"] .plate-in{padding-top:0}',
                 "column-gap:calc(var(--phrase)*2)", '[data-space][data-place="above"] .word{margin-block:0 calc(var(--phrase)*.95)}',
                 '[data-space][data-place="above"] .phrase{margin-top:var(--phrase)}', '[data-space][data-side="centre"] .phrase{padding-inline:var(--m)}'):
        assert rule in space, rule
    for rule in ("font:var(--ww,400) calc(var(--phrase)*var(--wr,2))/1.04", "font:400 var(--phrase)/1.28 Corm", "text-box:trim-both cap alphabetic",
                 "column-gap:max(.6em,18px)", "width:44px;height:44px;padding:0;margin:-12px -15.5px", "font:500 15px/1 Corm"):
        assert rule in page, rule


@pytest.mark.skipif(not (Path(CHROME).exists() and shutil.which("node")), reason="needs headless Chrome and node")
def test_fold_py_agrees_with_chrome(tmp_path):
    # The same commands run on ubuntu in .github/workflows/whole_fold.yml.
    run = lambda *words: subprocess.run(words, cwd=HERE.parent, check=True, capture_output=True, text=True)  # noqa: E731
    run(sys.executable, "-m", "tests.test_whole_fold_agreement.make_site", str(tmp_path))
    run("node", "tests/test_whole_fold_agreement/measure.mjs", str(tmp_path))
    table = subprocess.run([sys.executable, "-m", "tests.test_whole_fold_agreement.compare", str(tmp_path)], cwd=HERE.parent, capture_output=True, text=True)
    assert table.returncode == 0, table.stdout[-4000:]
