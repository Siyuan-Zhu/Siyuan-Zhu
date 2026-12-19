"""The weekly catalogue build, with fake Jamendo, embedding and store."""
import datetime
import json
import sys

import numpy as np
import pytest

from scripts import build_music_catalogue as build
from src.sound import catalogue, jamendo
from src.sound import withdrawn as marks
from tests.test_sound_catalogue import MemoryStore, fake_embed, kept, track

DAY = datetime.date(2026, 12, 18)


class FakeJamendo:
    def __init__(self, pages):
        self.pages = pages
        self.asked = []

    def list_page(self, year, offset):
        self.asked.append((year, offset))
        page = self.pages.get((year, offset), [])
        return page, len(page) >= 2


def pages():
    return {
        (2020, 0): [track("Harbour Lights", id="1"), track("Forest Walk", id="2")],
        (2020, 200): [track("Winter Engine", id="3")],
        (2021, 0): [track("Harbour Lights", id="2"), track("Lantern Forest", id="4")],
        (2021, 200): [],
    }


def test_collect_reads_each_year_until_a_page_says_no_more():
    fake = FakeJamendo(pages())
    tracks = build.collect(fake, [2020, 2021])
    assert [t["id"] for t in tracks] == ["1", "2", "3", "2", "4"]
    assert fake.asked == [(2020, 0), (2020, 200), (2021, 0), (2021, 200)]


def test_collect_stops_a_year_that_never_ends():
    endless = type("E", (), {"list_page": lambda self, year, offset: ([track(id=str(offset))], True)})()
    assert len(build.collect(endless, [2020])) == build.MAX_PAGES


def test_run_stores_a_catalogue_that_loads_back():
    store = MemoryStore()
    summary = build.run(FakeJamendo(pages()), fake_embed, store, [2020, 2021], DAY, model="small-model", revision="r1")
    loaded = catalogue.load(store, today=DAY, model="small-model", revision="r1")
    assert summary == {"tracks": 5, "titles": len(loaded.rows), "refused": {}} and len(loaded.rows) == 4
    assert all(found == kept(id=found["id"], title=row["title"]) for row in loaded.rows for found in row["tracks"])


@pytest.mark.parametrize("why,changes", [
    ("title_length_or_licence", {"title": "Intro"}), ("title_length_or_licence", {"seconds": 30}),
    ("title_length_or_licence", {"licence_url": "https://creativecommons.org/licenses/by-sa/4.0/"}),
    ("may_be_sung", {"tags": {"ambient", "choir"}}), ("may_be_sung", {"lang": "en"}), ("may_be_sung", {"gender": "female"}),
    ("may_be_sung", {"tags": {"Vocal"}}), ("may_be_sung", {"tags": {"malevocals"}}), ("may_be_sung", {"tags": {"femalesinger"}}),
    ("may_be_sung", {"tags": {"voixfemme"}}), ("may_be_sung", {"tags": {"throatsinging"}}), ("may_be_sung", {"tags": {"cloudrap"}}),
    ("may_be_sung", {"gender": "Female"}), ("may_be_sung", {"gender": "both"}), ("may_be_sung", {"title": "Lead Vocals (master)"}),
    ("may_be_sung", {"lyrics": True}), ("may_be_sung", {"vocalinstrumental": ""}), ("may_be_sung", {"vocalinstrumental": "vocal"}),
    ("no_stream", {"stream_url": None}), ("no_loudness", {"loudness": None}),
    ("not_public", {"maker": ""}), ("not_public", {"maker": "A" + catalogue.DOLLAR + "Maker"}), ("not_public", {"maker": "A" + chr(0x200b) + "Maker"}),
    ("not_public", {"title": "Slow" + chr(0x202e) + "Tide"}), ("not_public", {"stream_url": "https://example.org/?trackid=7&format=mp32"}),
])
def test_a_track_that_a_page_could_not_show_or_play_or_that_may_be_sung_is_not_in_the_list(why, changes):
    fine = track("Harbour Lights", id="1")
    assert build.refusal(fine) is None and build.refusal({**track(id="7"), **changes}) == why
    store = MemoryStore()
    pages = {(2020, 0): [fine, {**track(id="7"), **changes}]}
    assert build.run(FakeJamendo(pages), fake_embed, store, [2020], DAY, model="m", revision="r") == {
        "tracks": 2, "titles": 1, "refused": {why: 1}}
    assert [row["title"] for row in catalogue.load(store, today=DAY, model="m", revision="r").rows] == ["Harbour Lights"]


@pytest.mark.parametrize("tag", ["trap", "singingbowl", "chords", "single", "vibraphone", "rapide", "poetic", "spaceopera", "amusing",
                                 "terapeutica"])
def test_a_tag_that_only_looks_like_a_voice_keeps_its_track(tag):
    assert build.refusal(track("Harbour Lights", tags={tag})) is None


@pytest.mark.parametrize("title", [
    "Slow Tide(live)", "Slow Tide (Live at the Pier)", "Slow Tide - live", "Slow Tide (Take 2)", "Slow Tide [instrumental]",
    "Slow Tide (Instrumental Version)", "Slow Tide (Full Track)", "02. Slow Tide", "7 - Slow Tide", "Slow Tide (Sketch)", "Slow Tide (feat. Kim Okoro)",
    "Slow Tide / Harpsichord, extended", "Slow Tide -- Instrumental", "Slow Tide - my first release", "Slow Tide //darkstep",
    "Calm Royalty Free Piano - Slow Tide", "Slow Tide www.example.org", "Slow Tide by Kim Okoro", "Slow Tide (by kim okoro)",
    "Kim Okoro - Slow Tide", "Slow Tide - Kim Okoro",
])
def test_a_title_with_a_note_of_its_maker_is_not_in_the_list(title):
    assert build.refusal(track(title, maker="Kim Okoro")) == "makers_note"


@pytest.mark.parametrize("title", [
    "Live Your Life", "Let Them Live", "A Work in Progress", "Take Your Time", "The Original Sin", "Saved by Grace Alone", "Edith Waits",
    "Covered in Snow", "Short of Breath", "Slow Tide (for my mother)", "Sand - Stone - Water", "Night // No Reason to Try Again",
    "Bonus Days Ahead", "My First Winter", "The Last Release", "A Long Way - Home", "Follow Kim Okoro Home", "Have I Been in the Wrong?",
    "Slow Tide (Live Another Day)", "Piano in the Rain", "24-7 Slow Tide", "3 Winters",
])
def test_a_title_that_only_looks_like_a_note_stays_in_the_list(title):
    assert build.refusal(track(title, maker="Kim Okoro")) is None


def test_a_piece_with_the_name_of_its_maker_stays_in_the_list():
    assert build.refusal(track("Kim Okoro", maker="Kim Okoro")) is None


def test_a_track_keeps_its_own_title_beside_another_makers_spelling_of_it():
    store = MemoryStore()
    pages = {(2020, 0): [track("ALONE AGAIN", id="1", maker="First"), track("Alone, Again!", id="2", maker="Second")]}
    build.run(FakeJamendo(pages), fake_embed, store, [2020], DAY, model="m", revision="r")
    (row,) = catalogue.load(store, today=DAY, model="m", revision="r").rows
    assert [(t["maker"], t["title"], catalogue.shown_title(t)) for t in row["tracks"]] == [
        ("First", "ALONE AGAIN", "ALONE AGAIN"), ("Second", "Alone, Again!", "Alone, Again!")]


def test_a_listing_of_which_every_track_is_left_out_is_no_list_even_the_first_time():
    store = MemoryStore()
    with pytest.raises(jamendo.JamendoError):
        build.run(FakeJamendo({(2020, 0): [track(lang="en")]}), fake_embed, store, [2020], DAY, model="m", revision="r")
    assert store.puts == []


def test_a_list_of_the_first_kind_is_refused_and_built_again(monkeypatch):
    with monkeypatch.context() as before:
        before.setattr(catalogue, "SCHEMA_VERSION", 1)
        state = _state_with_header(1)
    with pytest.raises(catalogue.CatalogueError) as caught:
        catalogue.load(build.FirestoreStore(state, build.COLLECTION), today=datetime.date(2026, 11, 20), model=build.MODEL, revision="r1")
    spy = _Calls()
    assert caught.value.reason == "catalogue_missing"
    assert build.rebuild_if_old(state, datetime.date(2026, 11, 20), build=spy, revision="r1") == "rebuilt" and spy.n == 1


def test_run_keeps_the_old_set_when_nothing_was_listed():
    store = MemoryStore()
    with pytest.raises(jamendo.JamendoError):
        build.run(FakeJamendo({}), fake_embed, store, [2020], DAY, model="m", revision="r")
    assert store.puts == []


def stored_titles(store, count):
    tracks = [track(f"Harbour Lights {chr(97 + n) * 3}", id=str(n + 1)) for n in range(count)]
    catalogue.save(store, catalogue.build(tracks, fake_embed, model="m", revision="r"), DAY)


def new_pages(count):
    return {(2020, 0): [track(f"Winter Engine {chr(97 + n) * 3}", id=str(100 + n)) for n in range(count)]}


def test_a_listing_that_lost_more_than_a_quarter_of_the_old_list_is_refused_and_the_old_list_stays():
    store = MemoryStore()
    stored_titles(store, 8)
    before, puts = dict(store.data), list(store.puts)
    with pytest.raises(jamendo.JamendoError):
        build.run(FakeJamendo(new_pages(5)), fake_embed, store, [2020], DAY, model="m", revision="r2")
    assert store.data == before and store.puts == puts


def test_a_listing_of_three_quarters_of_the_old_list_replaces_it():
    store = MemoryStore()
    stored_titles(store, 8)
    summary = build.run(FakeJamendo(new_pages(6)), fake_embed, store, [2020], DAY, model="m", revision="r2")
    assert summary["titles"] == 6
    assert len(catalogue.load(store, today=DAY, model="m", revision="r2").rows) == 6


def test_a_list_of_another_kind_does_not_hold_up_the_first_list_of_this_kind(monkeypatch):
    store = MemoryStore()
    with monkeypatch.context() as before:
        before.setattr(catalogue, "SCHEMA_VERSION", 1)
        stored_titles(store, 8)
    assert build.run(FakeJamendo(new_pages(2)), fake_embed, store, [2020], DAY, model="m", revision="r2")["titles"] == 2


def test_a_first_build_and_a_build_over_a_damaged_list_are_not_held_to_a_count():
    store = MemoryStore()
    assert build.run(FakeJamendo(new_pages(1)), fake_embed, store, [2020], DAY, model="m", revision="r")["titles"] == 1
    store.data["header"] = b"not json"
    assert build.run(FakeJamendo(new_pages(1)), fake_embed, store, [2020], DAY, model="m", revision="r")["titles"] == 1


def test_the_script_imports_without_the_embedding_package():
    assert "fastembed" not in sys.modules


def test_without_a_client_id_the_script_stops_and_says_which_variable(monkeypatch, capsys):
    monkeypatch.delenv("JAMENDO_CLIENT_ID", raising=False)
    assert build.main([]) == 2
    assert "JAMENDO_CLIENT_ID" in capsys.readouterr().err


class _Calls:
    def __init__(self, error=None):
        self.n, self.error = 0, error

    def __call__(self, state, today):
        self.n += 1
        if self.error:
            raise self.error


def _state_with_header(age, withdrawn=False, revision="r1", lose_part=False):
    """A state store that holds a whole title list made age days before 20 November, with the revision given."""
    from src.state_store import FirestoreStateStore
    from tests.test_firestore_store import _RecordingFirestoreClient
    import datetime as dt

    state = FirestoreStateStore(client=_RecordingFirestoreClient(), project_id="test-proj", canonical_only=True)
    if age is not None:
        store = build.FirestoreStore(state, build.COLLECTION)
        made = catalogue.build([track("Harbour Lights", id="1"), track("Forest Walk", id="2")], fake_embed,
                               model=build.MODEL, revision=revision)
        catalogue.save(store, made, dt.date(2026, 11, 20) - dt.timedelta(days=age))
        if lose_part:
            store.delete(json.loads(store.get("header"))["parts"][0])
    if withdrawn:
        state.save_run_record("withdrawn:all-jamendo", {"kind": "all_jamendo_withdrawn"})
    return state


@pytest.mark.parametrize("age,expected,calls", [(7, "fresh", 0), (8, "rebuilt", 1), (None, "rebuilt", 1)])
def test_the_list_is_rebuilt_only_when_its_header_is_older_than_7_days_or_missing(age, expected, calls):
    import datetime as dt

    spy = _Calls()
    assert build.rebuild_if_old(_state_with_header(age), dt.date(2026, 11, 20), build=spy, revision="r1") == expected
    assert spy.n == calls


@pytest.mark.parametrize("state", [_state_with_header(1, revision="another"), _state_with_header(1, lose_part=True)],
                         ids=["another revision", "a part is missing"])
def test_a_new_list_that_the_chooser_would_refuse_is_rebuilt_whatever_its_age(state):
    import datetime as dt

    spy = _Calls()
    assert build.rebuild_if_old(state, dt.date(2026, 11, 20), build=spy, revision="r1") == "rebuilt" and spy.n == 1


def test_the_list_is_rebuilt_again_after_the_take_down_of_all_jamendo_was_undone():
    import datetime as dt

    spy, state = _Calls(), _state_with_header(8)
    marks.first_count(state)
    marks.take_down(state, "withdrawn:all-jamendo", {"kind": "all_jamendo_withdrawn"})
    assert build.rebuild_if_old(state, dt.date(2026, 11, 20), build=spy, revision="r1") == "source_withdrawn"
    marks.undo(state, "withdrawn:all-jamendo", by="the owner")
    assert build.rebuild_if_old(state, dt.date(2026, 11, 20), build=spy, revision="r1") == "rebuilt" and spy.n == 1


@pytest.mark.parametrize("key,told", [
    ("withdrawn:all-jamendo", {"kind": "all_jamendo_withdrawn"}), ("withdrawn:all-jamendo:2", {"kind": "all_jamendo_withdrawn"}),
    ("withdrawn:by-request-7", {"kind": "music_withdrawn", "names": "source", "source": "Jamendo"})], ids=["its own name", "a second name", "as a source"])
def test_no_rebuild_while_all_jamendo_is_withdrawn(key, told):
    import datetime as dt

    spy, state = _Calls(), _state_with_header(30)
    state.save_run_record(key, told)
    assert build.rebuild_if_old(state, dt.date(2026, 11, 20), build=spy, revision="r1") == "source_withdrawn"
    assert spy.n == 0


def test_all_of_jamendo_taken_down_again_with_other_words_after_an_undo_stops_the_rebuild_too():
    """The first entry is undone, so the second one, under a second name, is the only one that stands."""
    import datetime as dt

    spy, state = _Calls(), _state_with_header(30)
    marks.first_count(state)
    marks.take_down(state, "withdrawn:all-jamendo", {"kind": "all_jamendo_withdrawn"})
    marks.undo(state, "withdrawn:all-jamendo", by="the owner")
    assert marks.take_down(state, "withdrawn:all-jamendo", {"kind": "all_jamendo_withdrawn", "why": "asked again"}) == "withdrawn:all-jamendo:2"
    assert build.rebuild_if_old(state, dt.date(2026, 11, 20), build=spy, revision="r1") == "source_withdrawn" and spy.n == 0


def test_no_rebuild_while_an_entry_of_a_kind_that_nobody_reads_stands():
    import datetime as dt

    spy, state = _Calls(), _state_with_header(30)
    marks.first_count(state)
    state.save_run_record("withdrawn:by-request-7", {"run_id": "withdrawn:by-request-7", "kind": "of_a_new_kind"})
    assert build.rebuild_if_old(state, dt.date(2026, 11, 20), build=spy, revision="r1") == "failed" and spy.n == 0
    marks.undo(state, "withdrawn:by-request-7", by="the owner")
    assert build.rebuild_if_old(state, dt.date(2026, 11, 20), build=spy, revision="r1") == "rebuilt" and spy.n == 1


def test_no_rebuild_while_the_list_of_take_downs_is_not_to_be_trusted():
    import datetime as dt

    spy, state = _Calls(), _state_with_header(30)
    marks.first_count(state)
    marks.take_down(state, "withdrawn:all-jamendo", {"kind": "all_jamendo_withdrawn"})
    state.delete_run_record("withdrawn:all-jamendo")
    assert build.rebuild_if_old(state, dt.date(2026, 11, 20), build=spy, revision="r1") == "failed" and spy.n == 0


@pytest.mark.parametrize("error,word", [(RuntimeError("x"), "failed"), (build.ModelFilesError("model_files"), "model_files")])
def test_a_failed_rebuild_is_one_word(error, word):
    import datetime as dt

    assert build.rebuild_if_old(_state_with_header(30), dt.date(2026, 11, 20), build=_Calls(error), revision="r1") == word


def command_with_a_shorter_listing(monkeypatch):
    """The command on a store with six titles, for a listing that now gives two of one year."""
    from src import state_store
    from tests.test_firestore_store import _RecordingFirestoreClient

    state = state_store.FirestoreStateStore(client=_RecordingFirestoreClient(), project_id="test-proj", canonical_only=True)
    store = build.FirestoreStore(state, build.COLLECTION)
    old = [track(f"Winter Engine {chr(97 + n) * 3}", id=str(n + 1)) for n in range(6)]
    catalogue.save(store, catalogue.build(old, fake_embed, model=build.MODEL, revision="r"), datetime.date.today())
    monkeypatch.setattr(state_store, "get_state_store", lambda repo_root=None: state)
    monkeypatch.setattr(build.jamendo, "client_from_environment", lambda: FakeJamendo(new_pages(2)))
    monkeypatch.setattr(build, "fastembed_function", lambda: (fake_embed, "r"))
    return state, lambda: len(catalogue.load(store, today=datetime.date.today(), model=build.MODEL, revision="r").rows)


def test_the_owner_can_take_a_list_that_is_truly_under_half_the_size_of_the_old_one(monkeypatch, capsys):
    state, titles = command_with_a_shorter_listing(monkeypatch)
    assert build.main(["--first-year", "2020"]) == 1 and titles() == 6
    assert "--accept-smaller" in capsys.readouterr().err
    assert build.main(["--first-year", "2020", "--accept-smaller"]) == 0 and titles() == 2


def test_the_rebuild_of_the_night_never_takes_a_list_under_half_the_size(monkeypatch):
    state, titles = command_with_a_shorter_listing(monkeypatch)
    later = datetime.date.today() + datetime.timedelta(days=8)
    assert build.rebuild_if_old(state, later, revision="r") == "failed" and titles() == 6


def test_the_flag_does_not_take_an_empty_listing(monkeypatch):
    state, titles = command_with_a_shorter_listing(monkeypatch)
    monkeypatch.setattr(build.jamendo, "client_from_environment", lambda: FakeJamendo({}))
    assert build.main(["--first-year", "2020", "--accept-smaller"]) == 1 and titles() == 6
