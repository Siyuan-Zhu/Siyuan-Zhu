"""Tests for the photograph facts that the listening page needs (invented names, addresses and texts)."""

from __future__ import annotations

import pytest

from src.sound.edition import _link as _reader_link, _text as _reader_text, read_night
from src.zeitgeist.listen_handover import PHRASE_LIMIT, WORD_LIMIT, NoHalf, _link, _plain, clean_text, photo_facts
from tests.listen_records import IXID, PHOTO_SRC, night

RAW = (PHOTO_SRC +
       "&w=2400&h=1600&fit=crop&crop=entropy,edges&q=90&fm=jpg")
ATTRIBUTION = {"photographer_name": "Avery Example", "photographer_url": "https://unsplash.com/@averyexample",
               "unsplash_url": "https://unsplash.com/photos/exampleid", "raw_crop_url": RAW}
ZERO_WIDTH = chr(0x200B)
LINE_SEPARATOR = chr(0x2028)
BELL = chr(7)


def _facts(alt="A lamp in a window at dusk.", attribution=None, medium="PHOTOGRAPHY", key="") -> dict:
    return photo_facts(medium, ATTRIBUTION if attribution is None else attribution, alt, "Lantern", key)


def test_the_address_loses_four_values_and_keeps_the_rest() -> None:
    assert _facts()["src"] == PHOTO_SRC + "&fit=crop&crop=entropy,edges"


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


def _page_reads(**photo) -> bool:
    """Whether the page's reader accepts a record whose photograph facts are changed by photo."""
    record = night("S1_PLATE")
    record["photo"].update(photo)
    try:
        read_night(record)
    except ValueError:
        return False
    return True


ACCENT = chr(233)
BAD_PROFILES = [
    "http://unsplash.com/@averyexample", "https://example.com/@averyexample", "https://unsplash.com:443/@averyexample",
    "https://user@unsplash.com/@averyexample", "https://www.unsplash.com/@averyexample",
    "https://unsplash.com/@averyexample#top", "https://unsplash.com/@averyexample?ref=x", "https://unsplash.com/@avery example", "https://unsplash.com/@avery" + ACCENT,
    "https://unsplash.com/@" + "a" * 600,
]


@pytest.mark.parametrize("profile", BAD_PROFILES)
def test_a_profile_or_page_the_page_would_refuse_gives_no_half(profile) -> None:
    assert not _page_reads(profile=profile) and not _page_reads(page=profile)
    for field in ("photographer_url", "unsplash_url"):
        with pytest.raises(NoHalf) as caught:
            _facts(attribution={**ATTRIBUTION, field: profile})
        assert caught.value.reason == "no_credit"


@pytest.mark.parametrize("raw", [
    "https://images.unsplash.com:443/photo-0000000000000-example?ixid=abc",
    "https://user@images.unsplash.com/photo-0000000000000-example?ixid=abc",
    "https://images.unsplash.com/photo-0000000000000-ex" + ACCENT + "mple?ixid=abc",
    "https://images.unsplash.com/photo;0000?ixid=abc",
    "https://images.unsplash.com/photo-0000000000000-example?ixid=abc&ref=averyexample",
    "https://images.unsplash.com/photo-0000000000000-example?ixid=abc&ixid=def",
    "https://images.unsplash.com/photo-" + "a" * 600,
])
def test_an_address_the_page_would_refuse_gives_no_half(raw) -> None:
    assert not _page_reads(src=raw)
    with pytest.raises(NoHalf) as caught:
        _facts(attribution={**ATTRIBUTION, "raw_crop_url": raw})
    assert caught.value.reason == "no_address"


@pytest.mark.parametrize("field, value", [
    ("raw_crop_url", "https://images.unsplash.com/photo-0000000000000-the-text-of-a-post"),
    ("raw_crop_url", "https://images.unsplash.com/photo-0000000000000-0123456789ab/the-text-of-a-post"),
    ("raw_crop_url", "https://images.unsplash.com/photo-0000000000000-0123456789ab?ixid=" + "dGhlIHRleHQ"),
    ("photographer_url", "https://unsplash.com/@averyexample/the-text-of-a-post"),
    ("unsplash_url", "https://unsplash.com/photos/exampleid/the-text-of-a-post"),
])
def test_a_text_inside_an_address_gives_no_half(field, value) -> None:
    with pytest.raises(NoHalf) as caught:
        _facts(attribution={**ATTRIBUTION, field: value})
    assert caught.value.reason == ("no_address" if field == "raw_crop_url" else "no_credit")


@pytest.mark.parametrize("padding", ["", "%3D", "="])
def test_the_mark_of_the_photograph_may_carry_the_padding_that_its_coding_needs(padding) -> None:
    raw = PHOTO_SRC.replace(IXID, IXID + padding)
    assert len(IXID) % 4 == 3 and _facts(attribution={**ATTRIBUTION, "raw_crop_url": raw})["src"]


# "I want", and the letters ksha kept apart: without the joiner both are spelt wrong.
PERSIAN = "می" + chr(0x200C) + "خواهم"
HINDI = "क्" + chr(0x200D) + "ष"


@pytest.mark.parametrize("name", [PERSIAN, HINDI])
def test_a_persian_or_hindi_name_keeps_its_spelling(name) -> None:
    facts = _facts(name, attribution={**ATTRIBUTION, "photographer_name": name})
    assert facts["name"] == name and facts["alt"] == name and _page_reads(name=name, alt=name)


@pytest.mark.parametrize("hidden", [chr(0x200C), chr(0x200D), chr(0xFE0F), chr(0xE0100), chr(0xE0041), chr(0xAD), chr(0x3164), chr(0xE000)])
def test_an_invisible_character_is_cleaned_away_and_refused_by_the_reader(hidden) -> None:
    assert clean_text("Ave" + hidden + "ry") == "Avery" and not _page_reads(name="Ave" + hidden + "ry")
    for text in (PERSIAN + hidden, hidden + PERSIAN, PERSIAN.replace(chr(0x200C), chr(0x200C) + hidden)):
        assert not _page_reads(name=text) and _page_reads(name=clean_text(text))


def test_a_name_of_120_characters_is_kept_and_one_of_121_gives_no_half() -> None:
    assert _page_reads(name="a" * 120) and not _page_reads(name="a" * 121)
    assert _facts(attribution={**ATTRIBUTION, "photographer_name": "a" * 120})["name"] == "a" * 120
    with pytest.raises(NoHalf) as caught:
        _facts(attribution={**ATTRIBUTION, "photographer_name": "a" * 121})
    assert caught.value.reason == "no_credit"


@pytest.mark.parametrize("field, part, value", [
    ("photographer_url", "profile", "https://unsplash.com/averyexample"),
    ("photographer_url", "profile", "https://unsplash.com/photos/averyexample"),
    ("unsplash_url", "page", "https://unsplash.com/@averyexample"),
    ("unsplash_url", "page", "https://unsplash.com/"),
])
def test_a_link_to_another_kind_of_page_gives_no_half(field, part, value) -> None:
    assert not _page_reads(**{part: value})
    with pytest.raises(NoHalf) as caught:
        _facts(attribution={**ATTRIBUTION, field: value})
    assert caught.value.reason == "no_credit"


def _reader_takes_text(word: str, phrase: str) -> bool:
    record = night("S1_PLATE")
    record["word"] = record["piece"]["word"] = record["lines"]["word"]["text"] = word
    record["phrase"] = record["lines"]["phrase"][0]["text"] = phrase
    return _reader_takes(read_night, record)


def test_the_word_and_phrase_limits_are_the_readers() -> None:
    for text in ("a" * WORD_LIMIT, "a" * (WORD_LIMIT + 1)):
        assert _reader_takes_text(text, "A phrase.") is _plain(text, WORD_LIMIT)
    for text in ("a" * PHRASE_LIMIT, "a" * (PHRASE_LIMIT + 1)):
        assert _reader_takes_text("Lantern", text) is _plain(text, PHRASE_LIMIT)
    assert _reader_takes_text("a" * WORD_LIMIT, "A phrase.") and not _reader_takes_text("a" * 61, "A phrase.")
    assert _reader_takes_text("Lantern", "a" * PHRASE_LIMIT) and not _reader_takes_text("Lantern", "a" * 201)


def _reader_takes(check, *arguments) -> bool:
    try:
        check(*arguments)
    except ValueError:
        return False
    return True


@pytest.mark.parametrize("text, limit", [
    ("", 5), ("a", 5), ("a" * 5, 5), ("a" * 6, 5), (" a", 5), ("a ", 5), (chr(160) + "a", 5), ("a b", 5), ("a  b", 5),
    ("a" + ZERO_WIDTH + "b", 5), ("a" + LINE_SEPARATOR + "b", 5), ("a" + BELL + "b", 5), ("a\nb", 5), (7, 5), (None, 5),
])
def test_the_text_rule_is_the_readers(text, limit) -> None:
    assert _plain(text, limit) is _reader_takes(_reader_text, {"value": text}, "value", limit)


@pytest.mark.parametrize("address", [
    "https://unsplash.com/@averyexample", "https://unsplash.com/", "https://unsplash.com", "http://unsplash.com/a",
    "https://unsplash.com./a", "https://unsplash.com/a#b", "https://unsplash.com/a?b=c&d=%41", "https://unsplash.com/a{b}",
    "https://unsplash.com/a|b", "https://unsplash.com:443/a", "https://u@unsplash.com/a", " https://unsplash.com/a",
    "https://unsplash.com/" + "a" * 579, "https://unsplash.com/" + "a" * 580, "https://unsplash.com/a" + ACCENT,
])
def test_the_link_rule_is_the_readers(address) -> None:
    assert _link(address, "unsplash.com") is _reader_takes(_reader_link, {"value": address}, "value", "unsplash.com")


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
