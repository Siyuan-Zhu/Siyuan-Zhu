"""The catalogue: filter, vectors, store and nearest titles. Fakes only."""
import numpy as np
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


WORDS = ["harbour", "forest", "winter", "engine", "lantern"]


def fake_embed(texts):
    """One axis for each known word; a text counts the words it holds."""
    return np.array([[text.casefold().count(word) for word in WORDS] for text in texts], dtype="float32")


def small_catalogue():
    tracks = [
        track("Harbour Lights", id="1"), track("Forest Walk", id="2"), track("Winter Engine", id="3"),
        track("Lantern Forest", id="4"), track("Engine Room Quiet", id="5"), track("Harbour Winter", id="6"),
    ]
    return catalogue.build(tracks, fake_embed, model="small-model", revision="r1")


def test_build_keeps_unit_vectors_as_half_floats_one_for_each_title():
    made = small_catalogue()
    assert made.model == "small-model" and made.revision == "r1"
    assert len(made.rows) == 6 and made.vectors.shape == (6, 5) and made.vectors.dtype == np.float16
    assert np.allclose(np.linalg.norm(made.vectors.astype("float32"), axis=1), 1.0, atol=1e-2)


def test_build_refuses_a_model_that_returns_the_wrong_count():
    with pytest.raises(ValueError):
        catalogue.build([track("Harbour Lights")], lambda texts: np.zeros((2, 5)), model="m", revision="r")


def test_nearest_titles_are_the_unsaid_ones_first_then_the_phrase_ones_without_repeats():
    made = small_catalogue()
    asked = []

    def spy(texts):
        asked.append(texts)
        return fake_embed(texts)

    found = catalogue.nearest_titles(made, spy, "a quiet forest", "the harbour in winter", near_unsaid=2, near_phrase=2)
    titles = [item["title"] for item in found]
    assert titles[:2] == ["Forest Walk", "Lantern Forest"]
    assert titles[2:] == ["Harbour Winter", "Harbour Lights"]
    assert [item["n"] for item in found] == [1, 2, 3, 4]
    assert found[0]["tracks"] == [{"id": "2", "maker_id": "10", "seconds": 200}]
    assert len(asked) == 1 and all(text.startswith(catalogue.QUERY_PREFIX) for text in asked[0])


def test_nearest_titles_never_name_a_title_twice_and_never_more_than_exist():
    made = small_catalogue()
    found = catalogue.nearest_titles(made, fake_embed, "forest harbour", "forest harbour", near_unsaid=250, near_phrase=50)
    titles = [item["title"] for item in found]
    assert len(titles) == len(set(titles)) == 6
