"""The catalogue keeps Jamendo's tags (genres, moods, instruments) on each row. Fakes only."""
import datetime
import json

import numpy as np

from src.sound import catalogue
from tests.test_sound_catalogue import DAY, MemoryStore, fake_embed, track

EMPTY = {"genres": [], "moods": [], "instruments": []}


def tagged(title="Slow Tide", id="1", genres=(), moods=(), instruments=(), **changes):
    return track(title, id=id, facts={"speed": "", "acoustic": "", "genres": list(genres), "moods": list(moods),
                                      "instruments": list(instruments)}, **changes)


def build(tracks):
    return catalogue.build(tracks, fake_embed, model="small-model", revision="r1")


def test_a_row_keeps_sorted_lowercase_tags_in_three_lists():
    (row,) = catalogue.group_by_title([tagged(genres=["Ambient", "drone"], moods=["Calm", "dark"], instruments=["Piano", "cello"])])
    assert row["tags"] == {"genres": ["ambient", "drone"], "moods": ["calm", "dark"], "instruments": ["cello", "piano"]}


def test_tags_are_trimmed_deduplicated_and_empty_words_dropped():
    (row,) = catalogue.group_by_title([tagged(genres=[" Ambient", "ambient ", "AMBIENT", "", "  "])])
    assert row["tags"]["genres"] == ["ambient"]


def test_a_word_of_more_than_40_characters_is_left_out_and_one_of_40_stays():
    (row,) = catalogue.group_by_title([tagged(moods=["a" * 40, "b" * 41, "calm"])])
    assert row["tags"]["moods"] == ["a" * 40, "calm"]


def test_a_list_holds_at_most_12_words_the_first_12_in_sorted_order():
    words = [f"w{n:02d}" for n in range(20)]
    (row,) = catalogue.group_by_title([tagged(genres=reversed(words))])
    assert row["tags"]["genres"] == words[:12]


def test_a_track_without_musicinfo_gets_empty_lists():
    bare = track("Slow Tide", id="1")
    del bare["facts"]
    (row,) = catalogue.group_by_title([bare])
    assert row["tags"] == EMPTY
    assert catalogue.group_by_title([track("Other Place", id="2", facts={})])[0]["tags"] == EMPTY


def test_odd_facts_are_read_as_empty():
    (row,) = catalogue.group_by_title([tagged(genres=["ambient"]) | {"facts": {"genres": "ambient", "moods": [3, None, "calm"]}}])
    assert row["tags"] == {"genres": [], "moods": ["calm"], "instruments": []}


def test_tracks_with_one_title_combine_their_tags_as_a_union_capped_at_12_after_sorting():
    first = tagged("Cafe Rain", id="1", genres=["jazz", "ambient"], moods=["calm"])
    second = tagged("cafe rain", id="2", genres=["Ambient", "blues"], moods=["warm"], instruments=["piano"])
    (row,) = catalogue.group_by_title([first, second])
    assert row["tags"] == {"genres": ["ambient", "blues", "jazz"], "moods": ["calm", "warm"], "instruments": ["piano"]}
    many_a = tagged("Cafe Rain", id="1", genres=[f"a{n:02d}" for n in range(8)])
    many_b = tagged("cafe rain", id="2", genres=[f"b{n:02d}" for n in range(8)])
    (capped,) = catalogue.group_by_title([many_a, many_b])
    assert capped["tags"]["genres"] == [f"a{n:02d}" for n in range(8)] + [f"b{n:02d}" for n in range(4)]


def test_a_track_listed_twice_adds_its_tags_once_and_a_track_left_out_adds_none():
    kept = tagged("Cafe Rain", id="1", genres=["jazz"])
    again = tagged("Cafe Rain", id="1", genres=["blues"])
    left_out = tagged("Cafe Rain", id="2", genres=["noise"], seconds=10)
    (row,) = catalogue.group_by_title([kept, again, left_out])
    assert row["tags"]["genres"] == ["jazz"]


def test_a_track_keeps_its_own_tags_beside_the_row_union():
    (row,) = catalogue.group_by_title([tagged("Cafe Rain", id="1", moods=["calm"]), tagged("cafe rain", id="2", moods=["warm"])])
    assert set(row["tracks"][0]) == {"id", "title", "maker_id", "seconds", "maker", "licence_url", "url", "stream_url", "loudness", "tags"}
    assert [t["tags"]["moods"] for t in row["tracks"]] == [["calm"], ["warm"]]
    assert row["tags"]["moods"] == ["calm", "warm"]


def test_a_track_s_own_tags_are_cleaned_and_limited_like_a_row_s():
    words = [f"w{n:02d}" for n in range(20)]
    (row,) = catalogue.group_by_title([tagged(genres=[*reversed(words), "Ambient", " ambient", "x" * 41, ""], moods=["a" * 40])])
    assert row["tracks"][0]["tags"]["genres"] == sorted([*words, "ambient"])[:12]
    assert row["tracks"][0]["tags"]["moods"] == ["a" * 40]


def test_tags_do_not_change_the_vectors_or_the_order():
    plain = [track("Harbour Lights", id="1"), track("Forest Walk", id="2"), track("Winter Engine", id="3")]
    marked = [tagged(t["title"], id=t["id"], genres=["zzz", "aaa"], moods=["calm"]) for t in plain]
    one, two = build(plain), build(marked)
    assert [r["title"] for r in one.rows] == [r["title"] for r in two.rows]
    assert np.array_equal(one.vectors, two.vectors)


def test_tags_of_gives_the_three_lists_of_that_track_alone():
    made = build([tagged("Cafe Rain", id="1", genres=["jazz"], moods=["calm"]), tagged("cafe rain", id="2", moods=["warm"]),
                  tagged("Forest Walk", id="3", instruments=["flute"])])
    assert catalogue.tags_of(made, "1") == {"genres": ["jazz"], "moods": ["calm"], "instruments": []}
    assert catalogue.tags_of(made, "2") == {"genres": [], "moods": ["warm"], "instruments": []}
    (row,) = [r for r in made.rows if r["title"] == "Cafe Rain"]
    assert row["tags"] == {"genres": ["jazz"], "moods": ["calm", "warm"], "instruments": []}
    assert catalogue.tags_of(made, "3") == {"genres": [], "moods": [], "instruments": ["flute"]}
    assert catalogue.tags_of(made, "nope") == EMPTY


def test_tags_of_returns_copies_so_a_caller_cannot_change_the_catalogue():
    made = build([tagged(genres=["jazz"])])
    catalogue.tags_of(made, "1")["genres"].append("x")
    assert catalogue.tags_of(made, "1")["genres"] == ["jazz"]


def test_a_stored_part_round_trips_the_tags():
    made = build([tagged("Harbour Lights", id="1", genres=["ambient"], moods=["calm"], instruments=["piano"]), tagged("Forest Walk", id="2")])
    store = MemoryStore()
    catalogue.save(store, made, DAY)
    loaded = catalogue.load(store, today=DAY, model="small-model", revision="r1")
    assert loaded.rows == made.rows
    assert catalogue.tags_of(loaded, "1") == {"genres": ["ambient"], "moods": ["calm"], "instruments": ["piano"]}
    assert catalogue.tags_of(loaded, "2") == EMPTY


def test_a_catalogue_stored_before_tags_still_loads_with_empty_tags():
    made = build([track("Harbour Lights", id="1"), track("Forest Walk", id="2")])
    def strip(row):
        return {**{k: v for k, v in row.items() if k != "tags"},
                "tracks": [{k: v for k, v in item.items() if k != "tags"} for item in row["tracks"]]}

    old = catalogue.Catalogue([strip(row) for row in made.rows],
                              made.vectors, made.model, made.revision)
    assert all("tags" not in row for row in old.rows)
    store = MemoryStore()
    catalogue.save(store, old, DAY)
    assert b"tags" not in b"".join(store.data[key] for key in json.loads(store.data["header"])["parts"])
    loaded = catalogue.load(store, today=DAY, model="small-model", revision="r1")
    assert [row["title"] for row in loaded.rows] == ["Forest Walk", "Harbour Lights"]
    assert all(row["tags"] == EMPTY and all(item["tags"] == EMPTY for item in row["tracks"]) for row in loaded.rows)
    assert catalogue.tags_of(loaded, "1") == EMPTY
    assert np.array_equal(loaded.vectors, old.vectors)


def test_the_freshness_rule_and_the_schema_are_unchanged():
    made = build([tagged(genres=["ambient"])])
    store = MemoryStore()
    catalogue.save(store, made, DAY)
    assert json.loads(store.data["header"])["schema_version"] == catalogue.SCHEMA_VERSION == 2
    assert catalogue.MAX_AGE_DAYS == 14
    catalogue.load(store, today=DAY + datetime.timedelta(days=14), model="small-model", revision="r1")
    try:
        catalogue.load(store, today=DAY + datetime.timedelta(days=15), model="small-model", revision="r1")
    except catalogue.CatalogueError as error:
        assert error.reason == "catalogue_stale"
    else:
        raise AssertionError("a 15-day-old catalogue must be stale")
