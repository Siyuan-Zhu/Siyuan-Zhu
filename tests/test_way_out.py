"""A way out of a refusal is told only when code has tried it."""
import copy

import pytest

from src.site_publish.composition import Impossible
from src.site_publish.way_out import TRIED, way_out

PAGE = {"word": {"place": "wall", "wide": "a", "phone": "b"}, "frame": {"kind": "window", "focus": [500, 500], "phone": None}, "sentence": "bar"}
KEEP = [(.1, .2, .3, .6)]


def only(way, value):
    def holds(page):
        inner = page
        for step in way:
            inner = inner[step]
        if inner != value:
            raise Impossible("no")
    return holds


@pytest.mark.parametrize("way, value, said", [(("frame", "phone"), [500, 200], "frame.phone [500, 200]"), (("word", "phone"), "head", "word.phone head"), (("word", "phone"), "a", "word.phone a"), (("sentence",), "word", "sentence word")])
def test_the_first_change_that_holds_is_told_and_the_page_stays_as_it_was(way, value, said):
    page = copy.deepcopy(PAGE)
    assert way_out(page, KEEP, 3, only(way, value)) == said
    assert page == PAGE


def test_nothing_is_told_when_nothing_holds_and_the_tries_are_few():
    tried = []

    def never(page):
        tried.append(page)
        raise Impossible("no")
    assert way_out(PAGE, KEEP, 10, never) == ""
    assert len(tried) == TRIED and all(page != PAGE for page in tried)


def test_what_is_no_page_gets_no_way_out():
    for broken in ({}, None, {"word": None}):
        assert way_out(broken, KEEP, 3, lambda page: None) == ""
