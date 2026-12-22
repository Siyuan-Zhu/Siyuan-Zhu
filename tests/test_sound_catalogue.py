"""The catalogue: filter, vectors, store and nearest titles. Fakes only."""
import datetime
import hashlib
import json

import numpy as np
import pytest

from src.sound import catalogue

BY4 = "https://creativecommons.org/licenses/by/4.0/"


def track(title="Slow Tide", id="1", maker_id="10", seconds=200, licence_url=BY4, **changes):
    """A track as jamendo.list_page gives it."""
    return {"id": id, "title": title, "maker_id": maker_id, "seconds": seconds, "licence_url": licence_url, "maker": "A Maker",
            "url": f"https://www.jamendo.com/track/{id}", "loudness": [10] * 120, "tags": {"ambient"}, "lang": "", "gender": "",
            "stream_url": f"https://prod-1.storage.jamendo.com/?trackid={id}&format=mp32&from=Ab%2Bc-d", "lyrics": False,
            "vocalinstrumental": "instrumental", "facts": {}, **changes}


def kept(**changes):
    """What the list keeps of that track."""
    return {**{key: track(**changes)[key] for key in catalogue.KEPT}, "tags": {"genres": [], "moods": [], "instruments": []}}


def test_a_plain_track_is_kept_with_its_title_as_shown():
    assert catalogue.shown_title(track("Slow Tide")) == "Slow Tide"


@pytest.mark.parametrize("seconds,kept", [(89, False), (90, True), (900, True), (901, False)])
def test_length_must_be_90_to_900_seconds(seconds, kept):
    assert (catalogue.shown_title(track(seconds=seconds)) is not None) is kept


@pytest.mark.parametrize("licence,kept", [
    ("https://creativecommons.org/licenses/by/3.0/", True),
    (BY4, True),
    ("https://creativecommons.org/licenses/by/2.0/", True),
    ("https://creativecommons.org/licenses/by/2.0/fr/", True),
    ("https://creativecommons.org/licenses/by/2.1/jp/", True),
    ("https://creativecommons.org/licenses/by/2.5/br/", True),
    ("https://creativecommons.org/licenses/by/2.5/xx/", False),
    ("https://creativecommons.org/licenses/by/2.1/", False),
    ("https://creativecommons.org/licenses/by/1.0/fi/", False),
    ("https://creativecommons.org/publicdomain/zero/1.0/", False),
    ("https://creativecommons.org/licenses/by-sa/4.0/", False),
    ("https://creativecommons.org/licenses/by-sa/2.0/fr/", False),
    ("https://creativecommons.org/licenses/by-nc/2.0/fr/", False),
    ("https://creativecommons.org/licenses/by-nd/2.5/es/", False),
    ("https://creativecommons.org/licenses/by/4.0/legalcode", False),
    ("", False),
])
def test_licence_must_be_a_known_attribution_licence_and_nothing_stricter(licence, kept):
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
    none = {"genres": [], "moods": [], "instruments": []}
    assert rows[0]["tracks"] == [{**kept(title="Caf\xe9 Rain", id="1", maker_id="1"), "tags": none},
                                 {**kept(title="cafe rain", id="2", maker_id="2"), "tags": none}]
    assert set(rows[0]["tracks"][0]) == {"id", "title", "maker_id", "seconds", "maker", "licence_url", "url", "stream_url", "loudness", "tags"}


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
    assert found[0]["tracks"] == [kept(title="Forest Walk", id="2", maker_id="10")]
    assert len(asked) == 1 and all(text.startswith(catalogue.QUERY_PREFIX) for text in asked[0])


def test_nearest_titles_never_name_a_title_twice_and_never_more_than_exist():
    made = small_catalogue()
    found = catalogue.nearest_titles(made, fake_embed, "forest harbour", "forest harbour", near_unsaid=250, near_phrase=50)
    titles = [item["title"] for item in found]
    assert len(titles) == len(set(titles)) == 6


class MemoryStore:
    """A dict that remembers the order of writes and can fail on the n-th."""

    def __init__(self, fail_on_put=None):
        self.data = {}
        self.puts = []
        self.fail_on_put = fail_on_put

    def put(self, key, data):
        if self.fail_on_put is not None and len(self.puts) + 1 == self.fail_on_put:
            raise OSError("store went away")
        self.puts.append(key)
        self.data[key] = data

    def get(self, key):
        return self.data.get(key)

    def delete(self, key):
        self.data.pop(key, None)

    def keys(self):
        return list(self.data)


DAY = datetime.date(2026, 12, 18)


def big_catalogue(count=2500):
    rng = np.random.default_rng(1)
    tracks = [track(f"Quiet Harbour {chr(97 + i % 26)}{chr(97 + i // 26 % 26)}{chr(97 + i // 676)}", id=str(i + 1)) for i in range(count)]
    return catalogue.build(tracks, lambda texts: rng.normal(size=(len(texts), 8)), model="small-model", revision="r1")


def test_save_then_load_returns_the_same_titles_and_vectors_across_several_parts():
    made, store = big_catalogue(), MemoryStore()
    catalogue.save(store, made, DAY)
    assert len(store.data) > 3
    loaded = catalogue.load(store, today=DAY, model="small-model", revision="r1")
    assert loaded.rows == made.rows and np.array_equal(loaded.vectors, made.vectors)
    assert loaded.model == "small-model" and loaded.revision == "r1"


def test_the_header_is_written_last_and_says_what_it_covers():
    made, store = big_catalogue(), MemoryStore()
    catalogue.save(store, made, DAY)
    assert store.puts[-1] == "header" and store.puts.count("header") == 1
    header = json.loads(store.data["header"])
    assert header["date"] == "2026-12-18" and header["model"] == "small-model" and header["revision"] == "r1"
    assert header["dimension"] == 8 and header["count"] == 2500 and sorted(header["parts"]) == sorted(store.puts[:-1])
    assert header["sha256"] == hashlib.sha256(b"".join(store.data[k] for k in header["parts"])).hexdigest()


def test_a_save_that_stops_halfway_leaves_nothing_to_read():
    store = MemoryStore(fail_on_put=3)
    with pytest.raises(OSError):
        catalogue.save(store, big_catalogue(), DAY)
    with pytest.raises(catalogue.CatalogueError) as caught:
        catalogue.load(store, today=DAY, model="small-model", revision="r1")
    assert caught.value.reason == "catalogue_missing"


def test_a_save_that_stops_halfway_leaves_the_earlier_set_whole():
    store = MemoryStore()
    old = big_catalogue(1000)
    catalogue.save(store, old, DAY - datetime.timedelta(days=7))
    store.fail_on_put = len(store.puts) + 2
    with pytest.raises(OSError):
        catalogue.save(store, big_catalogue(2000), DAY)
    loaded = catalogue.load(store, today=DAY, model="small-model", revision="r1")
    assert loaded.rows == old.rows


def test_a_new_set_replaces_the_old_one_and_its_parts_are_removed():
    store = MemoryStore()
    catalogue.save(store, big_catalogue(2500), DAY - datetime.timedelta(days=7))
    old_keys = set(store.data)
    catalogue.save(store, big_catalogue(1000), DAY)
    assert len(catalogue.load(store, today=DAY, model="small-model", revision="r1").rows) == 1000
    assert not (old_keys - {"header"}) & set(store.data)


@pytest.mark.parametrize("damage", ["missing_part", "changed_part", "bad_header", "short_count"])
def test_load_refuses_a_set_that_is_not_whole(damage):
    store = MemoryStore()
    catalogue.save(store, big_catalogue(), DAY)
    header = json.loads(store.data["header"])
    first = header["parts"][0]
    if damage == "missing_part":
        del store.data[first]
    elif damage == "changed_part":
        store.data[first] = store.data[first][:-1] + bytes([store.data[first][-1] ^ 1])
    elif damage == "bad_header":
        store.data["header"] = b"{not json"
    else:
        header["count"] += 1
        store.data["header"] = json.dumps(header).encode()
    with pytest.raises(catalogue.CatalogueError) as caught:
        catalogue.load(store, today=DAY, model="small-model", revision="r1")
    assert caught.value.reason == "catalogue_missing"


def test_load_refuses_a_set_older_than_14_days_and_one_from_another_model():
    store = MemoryStore()
    catalogue.save(store, big_catalogue(100), DAY)
    assert catalogue.load(store, today=DAY + datetime.timedelta(days=14), model="small-model", revision="r1")
    with pytest.raises(catalogue.CatalogueError) as old:
        catalogue.load(store, today=DAY + datetime.timedelta(days=15), model="small-model", revision="r1")
    assert old.value.reason == "catalogue_stale"
    for model, revision in (("other", "r1"), ("small-model", "r2")):
        with pytest.raises(catalogue.CatalogueError) as other:
            catalogue.load(store, today=DAY, model=model, revision=revision)
        assert other.value.reason == "catalogue_stale"


def test_a_part_fits_in_one_document():
    store = MemoryStore()
    catalogue.save(store, big_catalogue(2500), DAY)
    assert max(len(v) for v in store.data.values()) < 1_000_000


@pytest.mark.parametrize("title", ["No Rain", "Op the Hill", "Say No More", "Magnum Opus"])
def test_no_and_op_are_words_not_work_numbers_unless_a_number_follows(title):
    assert catalogue.shown_title(track(title)) == title


@pytest.mark.parametrize("title", ["Sonata No. 3", "Nocturne Op 12", "Etude no.4", "Prelude Opus 7", "Sonata NO 3"])
def test_a_work_number_still_marks_a_working_title(title):
    assert catalogue.shown_title(track(title)) is None


def test_a_title_with_a_dollar_sign_is_not_offered_because_the_public_files_may_not_hold_one():
    assert catalogue.shown_title(track("Rich" + chr(36) + " Tide")) is None


def heavy_catalogue(titles=80, tracks_each=400):
    rng = np.random.default_rng(2)
    tracks = [track(f"Quiet Harbour {chr(97 + t % 26)}{chr(97 + t // 26)}", id=str(t * 1000 + n + 1), maker_id=str(n + 1))
              for t in range(titles) for n in range(tracks_each)]
    return catalogue.build(tracks, lambda texts: rng.normal(size=(len(texts), 384)), model="small-model", revision="r1")


def test_a_part_is_cut_by_its_measured_bytes_and_never_passes_800000():
    made, store = heavy_catalogue(), MemoryStore()
    assert len(made.rows) < catalogue.ROWS_PER_PART
    catalogue.save(store, made, DAY)
    parts = [blob for key, blob in store.data.items() if key != "header"]
    assert len(parts) > 1 and max(len(blob) for blob in parts) <= 800_000
    loaded = catalogue.load(store, today=DAY, model="small-model", revision="r1")
    assert loaded.rows == made.rows and np.array_equal(loaded.vectors, made.vectors)


def test_a_single_title_too_big_for_a_part_is_refused_before_anything_is_written():
    made, store = heavy_catalogue(titles=1, tracks_each=20000), MemoryStore()
    with pytest.raises(ValueError):
        catalogue.save(store, made, DAY)
    assert store.puts == []


def test_header_age_is_the_days_since_the_stored_date_and_none_for_a_missing_or_damaged_header():
    store = MemoryStore()
    assert catalogue.header_age_days(store, DAY) is None
    catalogue.save(store, heavy_catalogue(titles=2, tracks_each=3), DAY)
    assert catalogue.header_age_days(store, DAY) == 0
    assert catalogue.header_age_days(store, DAY + datetime.timedelta(days=9)) == 9
    store.data["header"] = b"{not json"
    assert catalogue.header_age_days(store, DAY) is None
