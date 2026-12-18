"""Tests for the photograph facts that the listening page needs (invented names, addresses and texts)."""

from __future__ import annotations

import pytest

from src.sound.edition import read_night
from src.zeitgeist.listen_handover import NoHalf, clean_text, photo_facts
from tests.listen_records import night

RAW = ("https://images.unsplash.com/photo-0000000000000-example?ixid=abc&ixlib=rb-4.1.0"
       "&w=2400&h=1600&fit=crop&crop=entropy,edges&q=90&fm=jpg")
ATTRIBUTION = {"photographer_name": "Avery Example", "photographer_url": "https://unsplash.com/@averyexample",
               "unsplash_url": "https://unsplash.com/photos/exampleid", "raw_crop_url": RAW}
ZERO_WIDTH = chr(0x200B)
LINE_SEPARATOR = chr(0x2028)
BELL = chr(7)


def _facts(alt="A lamp in a window at dusk.", attribution=None, medium="PHOTOGRAPHY", key="") -> dict:
    return photo_facts(medium, ATTRIBUTION if attribution is None else attribution, alt, "Lantern", key)


def test_the_address_loses_four_values_and_keeps_the_rest() -> None:
    assert _facts()["src"] == ("https://images.unsplash.com/photo-0000000000000-example"
                               "?ixid=abc&ixlib=rb-4.1.0&fit=crop&crop=entropy,edges")


def test_name_and_links_come_from_the_attribution() -> None:
    facts = _facts()
    assert (facts["name"], facts["profile"], facts["page"]) == (
        "Avery Example", "https://unsplash.com/@averyexample", "https://unsplash.com/photos/exampleid")


def test_the_facts_fit_a_record_the_page_accepts() -> None:
    facts = _facts()
    record = night("S1_PLATE")
    record["alt"] = facts.pop("alt")
    record["photo"] = facts
    assert read_night(record).photo_src == facts["src"]


@pytest.mark.parametrize("medium", ["IMAGEN_3", "BESPOKE_SVG", "", None])
def test_anything_but_a_photograph_gives_no_photograph(medium) -> None:
    with pytest.raises(NoHalf) as caught:
        _facts(medium=medium)
    assert caught.value.reason == "no_photograph"


@pytest.mark.parametrize("attribution", [
    {}, {**ATTRIBUTION, "raw_crop_url": None}, {**ATTRIBUTION, "raw_crop_url": "http://images.unsplash.com/a?w=1"},
    {**ATTRIBUTION, "raw_crop_url": "https://example.com/a?w=1"}, {**ATTRIBUTION, "photographer_name": " "},
])
def test_an_unusable_address_or_name_is_refused_by_name(attribution) -> None:
    with pytest.raises(NoHalf) as caught:
        _facts(attribution=attribution)
    assert caught.value.reason in {"no_address", "no_credit"}


def test_an_address_holding_the_access_key_is_refused() -> None:
    with pytest.raises(NoHalf) as caught:
        _facts(attribution={**ATTRIBUTION, "raw_crop_url": RAW + "&token=sekrit-key-1"}, key="sekrit-key-1")
    assert caught.value.reason == "no_address"


@pytest.mark.parametrize("written", [
    "&token=sekrit%2Dkey%2D1",  # the key is whole only once the query is written again
    "&token=%73ekrit-key-1",  # the key is whole only once decoded
    "&token=%2573ekrit-key-1",  # decoded twice
])
def test_an_address_holding_the_key_in_another_writing_is_refused(written) -> None:
    with pytest.raises(NoHalf) as caught:
        _facts(attribution={**ATTRIBUTION, "raw_crop_url": RAW + written}, key="sekrit-key-1")
    assert caught.value.reason == "no_address"


def test_an_address_holding_the_key_in_its_path_is_refused() -> None:
    raw = "https://images.unsplash.com/photo-%73ekrit-key-1?ixid=abc"
    with pytest.raises(NoHalf):
        _facts(attribution={**ATTRIBUTION, "raw_crop_url": raw}, key="sekrit-key-1")


@pytest.mark.parametrize("alt", [None, "", "   ", ZERO_WIDTH * 2, 42])
def test_a_missing_or_empty_alt_text_gives_the_plain_sentence(alt) -> None:
    assert _facts(alt)["alt"] == "The photograph for Lantern, by Avery Example."


def test_hidden_characters_and_breaks_are_cleaned() -> None:
    dirty = f"A lamp\nin a{ZERO_WIDTH} window\r\n\tat{LINE_SEPARATOR}dusk.{BELL}  "
    assert _facts(dirty)["alt"] == "A lamp in a window at dusk."


def test_a_long_alt_text_is_cut_at_a_word_within_400() -> None:
    cut = _facts(" ".join(["lantern"] * 100))["alt"]
    assert len(cut) <= 400 and len(cut) > 380
    assert set(cut.split()) == {"lantern"}


def test_one_very_long_word_is_cut_hard() -> None:
    assert len(_facts("x" * 900)["alt"]) == 400


def test_the_name_is_cleaned_but_not_cut() -> None:
    attribution = {**ATTRIBUTION, "photographer_name": f"Avery{ZERO_WIDTH}  \nExample"}
    assert _facts(attribution=attribution)["name"] == "Avery Example"


def test_clean_text_leaves_plain_text_alone() -> None:
    assert clean_text("A plain line.") == "A plain line."
