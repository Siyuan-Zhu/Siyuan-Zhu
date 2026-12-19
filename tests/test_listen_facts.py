"""Tests for the photograph's address and the one rule for texts (invented names and addresses)."""

from __future__ import annotations

import base64

import pytest

from src.sound.edition import read_night
from src.zeitgeist.listen_handover import NoHalf, crop_address
from src.zeitgeist.soundtrack import clean_text
from tests.listen_records import IXID, PHOTO_SRC, night

RAW = (PHOTO_SRC +
       "&w=2400&h=1600&fit=crop&crop=entropy,edges&q=90&fm=jpg")
PHOTO = PHOTO_SRC.partition("?")[0]
ACCENT = chr(233)


def _page_reads(**photo) -> bool:
    """Whether the page's reader accepts a record whose photograph facts are changed by photo."""
    record = night("S1_PLATE")
    record["photo"].update(photo)
    try:
        read_night(record)
    except ValueError:
        return False
    return True


def _mark(text: str) -> str:
    return base64.urlsafe_b64encode(text.encode()).decode().rstrip("=")


def test_the_address_loses_four_values_and_keeps_the_rest() -> None:
    assert crop_address(RAW) == PHOTO_SRC + "&fit=crop&crop=entropy,edges" and _page_reads(src=crop_address(RAW))


@pytest.mark.parametrize("raw", [
    None, "", 5, "http://images.unsplash.com/a?w=1", "https://example.com/a?w=1",
    "https://images.unsplash.com:443/photo-0000000000000-0123456789ab", "https://user@images.unsplash.com/photo-0000000000000-0123456789ab",
    "https://images.unsplash.com/photo-0000000000000-01234567" + ACCENT, "https://images.unsplash.com/photo;0000",
    PHOTO + "?ref=averyexample", PHOTO_SRC + "&ixid=" + IXID, PHOTO_SRC + "&client_id=sekrit-key-1", PHOTO_SRC + "&token=%73ekrit-key-1",
    PHOTO + "-the-text-of-a-post", PHOTO + "/the-text-of-a-post", "https://images.unsplash.com/photo-" + "a" * 600,
    "https://images.unsplash.com/photo-0000000000000-the-text-of-a-post", PHOTO + "?ixid=abc",
])
def test_an_address_of_another_form_gives_no_half_and_no_page(raw) -> None:
    with pytest.raises(NoHalf) as caught:
        crop_address(raw)
    assert caught.value.reason == "no_address" and not _page_reads(src=raw)


@pytest.mark.parametrize("padding", ["", "%3D", "="])
def test_the_mark_of_the_photograph_may_carry_the_padding_that_its_coding_needs(padding) -> None:
    assert len(IXID) % 4 == 3 and crop_address(PHOTO_SRC.replace(IXID, IXID + padding))


def test_the_mark_of_the_photograph_has_exactly_one_coding_and_no_room_for_a_text_in_its_spare_bits() -> None:
    """The last character of the mark carries two bits that mean nothing; another value there decodes to the same bytes."""
    alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"
    other = IXID[:-1] + alphabet[alphabet.index(IXID[-1]) + 1]
    assert len(IXID) % 4 == 3 and alphabet.index(IXID[-1]) % 4 == 0
    assert base64.urlsafe_b64decode(other + "=") == base64.urlsafe_b64decode(IXID + "=") != b""
    assert _page_reads(src=PHOTO + "?ixid=" + IXID) and not _page_reads(src=PHOTO + "?ixid=" + other)
    with pytest.raises(NoHalf):
        crop_address(PHOTO_SRC.replace(IXID, other))


@pytest.mark.parametrize("text, allowed", [
    ("3|0000|0|1|all||||||||||1700000000", True), ("3|0000|0|1|random|||", True), ("3|0000|0|0|photo-page||||en|0||", True),
    ("3|0000|0|1|search|1|lantern||0", False), ("3|0000|0|1|lantern", False), ("the-text-of-a-post", False), ("3|12a", False),
    ("3|" + "1" * 21, False), ("3| 1", False), ("3|All", False),
])
def test_the_mark_holds_empty_fields_numbers_and_a_few_known_words(text, allowed) -> None:
    assert _page_reads(src=PHOTO + "?ixid=" + _mark(text)) is allowed


@pytest.mark.parametrize("address", [
    "http://unsplash.com/@averyexample", "https://example.com/@averyexample", "https://unsplash.com:443/@averyexample",
    "https://user@unsplash.com/@averyexample", "https://www.unsplash.com/@averyexample", "https://unsplash.com/averyexample",
    "https://unsplash.com/@averyexample#top", "https://unsplash.com/@averyexample?ref=x", "https://unsplash.com/@avery example",
    "https://unsplash.com/@avery" + ACCENT, "https://unsplash.com/@" + "a" * 61, "https://unsplash.com/",
])
def test_a_profile_or_page_of_another_form_is_refused(address) -> None:
    assert not _page_reads(profile=address) and not _page_reads(page=address)


# "I want", and the letters ksha kept apart: without the joiner both are spelt wrong.
PERSIAN = "می" + chr(0x200C) + "خواهم"
HINDI = "क्" + chr(0x200D) + "ष"


@pytest.mark.parametrize("name", [PERSIAN, HINDI])
def test_a_persian_or_hindi_name_keeps_its_spelling(name) -> None:
    assert clean_text(name) == name and _page_reads(name=name)


@pytest.mark.parametrize("hidden", [chr(0x200C), chr(0x200D), chr(0xFE0F), chr(0xE0100), chr(0xE0041), chr(0xAD), chr(0x3164), chr(0xE000)])
def test_an_invisible_character_is_cleaned_away_and_refused_by_the_reader(hidden) -> None:
    assert clean_text("Ave" + hidden + "ry") == "Avery" and not _page_reads(name="Ave" + hidden + "ry")
    for text in (PERSIAN + hidden, hidden + PERSIAN, PERSIAN.replace(chr(0x200C), chr(0x200C) + hidden)):
        assert not _page_reads(name=text) and _page_reads(name=clean_text(text))


SPACES = [chr(code) for code in (0xA0, 0x1680, 0x2000, 0x2003, 0x2009, 0x202F, 0x205F, 0x3000)]


@pytest.mark.parametrize("space", [*SPACES, "  ", "\n", "\t", chr(0x2028)])
def test_every_space_becomes_one_plain_space_and_the_reader_takes_no_other(space) -> None:
    dirty = space + "Avery" + space + "Example" + space
    assert clean_text(dirty) == "Avery Example" and _page_reads(name="Avery Example")
    assert not _page_reads(name=dirty) and not _page_reads(name="Avery" + space + "Example")


def test_a_name_has_at_most_120_characters() -> None:
    assert _page_reads(name="a" * 120) and not _page_reads(name="a" * 121) and not _page_reads(name="")


@pytest.mark.parametrize("value", [None, 42, "", "   ", chr(0x200B) * 2])
def test_nothing_to_read_is_an_empty_text(value) -> None:
    assert clean_text(value) == ""
