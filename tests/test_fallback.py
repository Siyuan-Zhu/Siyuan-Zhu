"""The settled layout for a night whose own page didn't come about."""
import random

import pytest

from src.sound import compose
from src.sound.compose import BY_NAME_ONLY, DRAWN, MIDDLE_RESTS, RESTING, RESTS, SPACE_REASONS, Candidate, fallback
from src.sound.edition import read_night
from src.sound.space import COMPOSED, PLAIN_MIDDLE, composition, composition_of
from src.site_publish.composition import FRAMES
from src.site_publish.director import Page, plain
from tests import listen_records

NIGHT = read_night(listen_records.night())
EVERY = [f"drawn: {kind}" for kind in DRAWN] + [f"space: {space}" for space in SPACE_REASONS]


def of(*names):
    return [Candidate(name, None, "") for name in names]


def seen(name):
    return composition(compose._marks_of(NIGHT, Candidate(name, None, "")))


def took(names, lately=()):
    page = fallback(NIGHT, of(*names), lately)
    return page and page.name


def test_what_rests_can_be_had_and_says_why_and_what_brings_it_back():
    assert set(RESTING) <= {f"space: {space}" for space in SPACE_REASONS} & set(BY_NAME_ONLY)
    assert all(why and back for why, back in RESTING.values())


def test_a_resting_layout_is_never_taken_not_even_alone():
    assert all(took([name]) is None for name in RESTING)
    lot, up = random.Random(3), []
    for _ in range(400):
        name = took(lot.sample(EVERY, lot.randint(1, 6)), up)
        assert name not in RESTING
        up = [seen(name) if name else None, *up][:MIDDLE_RESTS]


def test_what_visitors_have_just_seen_stays_away_and_the_plain_middle_for_a_week():
    room = seen("space: room")
    assert took(["space: room", "space: whole"], [room]) == "space: whole"
    assert took(["space: room"], [None] * (RESTS - 1) + [room]) is None
    assert took(["space: room"], [None] * RESTS + [room]) == "space: room"
    for name in ("space: whole", "drawn: under"):
        assert seen(name) == PLAIN_MIDDLE
        assert took([name], [None] * (MIDDLE_RESTS - 1) + [PLAIN_MIDDLE]) is None
        assert took([name], [None] * MIDDLE_RESTS + [PLAIN_MIDDLE]) == name


def test_two_nights_that_allow_only_the_plain_page_get_it_once():
    first = took(["space: whole"])
    assert first == "space: whole" and took(["space: whole"], [seen(first)]) is None


def test_the_one_away_longest_comes_and_of_several_the_word_in_the_picture_first():
    lately = [None] * 4 + [seen("space: spine"), seen("space: room")]
    assert took(["space: spine", "space: room"], lately) == "space: room"
    assert took(["space: spine", "space: room", "space: corner"], lately) == "space: corner"
    assert took(["space: whole", "drawn: in the sky"]) == "drawn: in the sky"
    assert took([]) is None


@pytest.mark.parametrize("frame, same", [("window", "window, words in it"), ("side", "window, words in it"), ("small", "small, words in it"), ("paper", "over a strip, words in it")])
def test_a_composed_page_is_told_in_the_same_words(frame, same):
    assert set(COMPOSED) == set(FRAMES)
    assert composition_of(f'<!doctype html><html lang="en" data-layout="composed" data-picture="photograph" data-frame="{frame}">') == same


def test_the_old_way_out_takes_no_resting_page_either():
    pages = [Page(name, seen(name), b"") for name in ("space: across", "space: aside", "space: whole")]
    assert plain(pages, []).name == "space: whole" and plain(pages[:2], []) is None
