"""The catalogue: filter, vectors, store and nearest titles. Fakes only."""
import pytest

from src.sound import catalogue

BY4 = "https://creativecommons.org/licenses/by/4.0/"


def track(title="Slow Tide", id="1", maker_id="10", seconds=200, licence_url=BY4):
    return {"id": id, "title": title, "maker_id": maker_id, "seconds": seconds, "licence_url": licence_url}


def test_a_plain_track_is_kept_with_its_title_as_shown():
    assert catalogue.shown_title(track("Slow Tide")) == "Slow Tide"


@pytest.mark.parametrize("seconds,kept", [(89, False), (90, True), (900, True), (901, False)])
def test_length_must_be_90_to_900_seconds(seconds, kept):
    assert (catalogue.shown_title(track(seconds=seconds)) is not None) is kept


@pytest.mark.parametrize("licence,kept", [
    ("https://creativecommons.org/licenses/by/3.0/", True),
    (BY4, True),
    ("https://creativecommons.org/licenses/by/2.0/", False),
    ("https://creativecommons.org/licenses/by-sa/4.0/", False),
    ("https://creativecommons.org/licenses/by/4.0/legalcode", False),
    ("", False),
])
def test_licence_must_be_exactly_attribution_3_or_4(licence, kept):
    assert (catalogue.shown_title(track(licence_url=licence)) is not None) is kept


@pytest.mark.parametrize("title", [
    "Intro", "Main Title", "Untitled 3", "Theme", "Track", "Night Remix", "Dawn Loop", "Take 12345",
    "Snake_Charmer", "Abc", "x" * 81, chr(0x5922) * 4,
])
def test_dull_and_working_titles_are_left_out(title):
    assert catalogue.shown_title(track(title)) is None


def test_numbers_and_notes_before_and_after_a_title_are_dropped():
    assert catalogue.shown_title(track("03 - Harbour Lights")) == "Harbour Lights"
    assert catalogue.shown_title(track("Harbour Lights (From The Quiet Film)")) == "Harbour Lights"
    assert catalogue.shown_title(track("Harbour Lights [2019 Remaster]")) == "Harbour Lights"


def test_tracks_with_the_same_title_share_one_row_and_a_track_is_listed_once():
    rows = catalogue.group_by_title([
        track("Caf\xe9 Rain", id="1", maker_id="1"),
        track("cafe rain", id="2", maker_id="2"),
        track("Cafe Rain", id="2", maker_id="2"),
        track("Slow Tide", id="3"),
        track("Intro", id="4"),
    ])
    assert [r["title"] for r in rows] == ["Caf\xe9 Rain", "Slow Tide"]
    assert rows[0]["tracks"] == [
        {"id": "1", "maker_id": "1", "seconds": 200}, {"id": "2", "maker_id": "2", "seconds": 200},
    ]
