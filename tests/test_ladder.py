"""What goes up when the finished page fails its last check. Invented pages only."""
import copy
import itertools

import pytest

from src.site_publish.composition import ARRIVALS, BARS, FRAMES, MOVES, PICTURES, SENTENCES, Impossible, read
from src.site_publish.ladder import land, simplest
from src.sound.composed import unbuilt
from tests.test_composition import SOTTO_VOCE


def tried(*bad):
    seen = []

    def attempt(page):
        seen.append(page)
        if page in bad:
            raise RuntimeError(f"the walk: {page}")
        return f"built {page}"
    return attempt, seen


def test_the_page_that_was_chosen_goes_up_when_it_passes():
    attempt, seen = tried()
    landed = land(["first", "second"], attempt, lambda page: "simple " + page)
    assert (landed.built, landed.rung, landed.failed, seen) == ("built first", "chosen", [], ["first"])


def test_another_finished_page_comes_before_a_simpler_form_that_no_eye_has_judged():
    attempt, seen = tried("first")
    landed = land(["first", "second", "third"], attempt, lambda page: "simple " + page)
    assert (landed.built, landed.rung, seen) == ("built second", "finished", ["first", "second"])
    assert landed.failed == ["chosen: the walk: first"]


def test_the_simplest_form_is_the_chosen_page_and_comes_last():
    attempt, seen = tried("first", "second")
    landed = land(["first", "second"], attempt, lambda page: "simple " + page)
    assert (landed.built, landed.rung, seen) == ("built simple first", "simple", ["first", "second", "simple first"])


@pytest.mark.parametrize("simple", [None, "first", "simple first"], ids=["none", "the same page", "it fails too"])
def test_when_nothing_passes_no_page_goes_up_and_every_reason_is_kept(simple):
    attempt, seen = tried("first", "simple first")
    landed = land(["first"], attempt, lambda page: simple)
    assert landed.built is None and landed.rung == "last page stays"
    assert len(landed.failed) == len(seen) == (2 if simple == "simple first" else 1)


def test_without_a_finished_page_nothing_is_tried():
    attempt, seen = tried()
    assert land([], attempt, lambda page: page).built is None and not seen


def test_a_stop_from_outside_is_not_taken_for_a_faulty_page():
    def killed(page):
        raise KeyboardInterrupt
    with pytest.raises(KeyboardInterrupt):
        land(["first", "second"], killed, lambda page: page)


def test_the_simplest_form_of_every_page_that_can_be_built_can_be_built():
    """All pages that the file's words allow, each read as the builder reads it."""
    some = 0
    for picture, frame, moves, sentence, bar, arrival in itertools.product(PICTURES, FRAMES, MOVES, SENTENCES, BARS, ARRIVALS):
        file = copy.deepcopy(SOTTO_VOCE)
        file["act"]["by"] = moves if moves in ("light", "color") else "bar"
        file |= {"picture": {"kind": picture, "starts": [0, .6, 1, .7] if moves == "color" else None}, "frame": {"kind": frame, "focus": [.45, .45], "shows": None},
                 "moves": {"kind": moves, "light": file["moves"]["light"] if moves == "light" else None}, "sentence": sentence, "bar": bar, "arrival": arrival}
        before = copy.deepcopy(file)
        try:
            page = read(file)
        except Impossible:
            continue
        simple = simplest(file)
        assert file == before
        if simple is None:
            assert (moves, bar) == ("nothing", "line")
            continue
        some += 1
        plain = read(simple)
        assert (plain.moves, plain.bar) == ("nothing", "line") and simplest(simple) is None
        assert (plain.picture, plain.frame, plain.wide, plain.phone, plain.colours, plain.icon) == (page.picture, page.frame, page.wide, page.phone, page.colours, page.icon)
        assert unbuilt(page) or not unbuilt(plain)
    assert some > 40
