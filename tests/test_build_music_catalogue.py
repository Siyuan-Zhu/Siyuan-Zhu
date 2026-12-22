"""The weekly catalogue build, with fake Jamendo, embedding and store."""
import datetime
from http.client import IncompleteRead
import json
import sys
import urllib.error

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
    ("may_be_sung", {"tags": {"raphiphop"}}), ("may_be_sung", {"tags": {"eastcoastrap"}}),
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
                                 "terapeutica", "therapy", "musictherapy", "raphael", "bootstrap"])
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


# A busy second of Jamendo or of our own store ends no build.


def http_error(code):
    return urllib.error.HTTPError("https://example.org", code, "busy", {}, None)


class Busy:
    """The same object, but the named call fails with these errors first, one at each try."""

    def __init__(self, inner, name, *errors):
        self.inner, self.name, self.errors, self.tries = inner, name, list(errors), 0

    def __getattr__(self, name):
        call = getattr(self.inner, name)
        return call if name != self.name else lambda *given: self._fail_or(call, given)

    def _fail_or(self, call, given):
        self.tries += 1
        if self.errors:
            raise self.errors.pop(0)
        return call(*given)


def built(client, store, waits):
    return build.run(client, fake_embed, store, [2020, 2021], DAY, model="m", revision="r", sleep=waits.append)["titles"]


BUSY_STORE = [http_error(503), http_error(429), http_error(500), TimeoutError(), urllib.error.URLError("x"), ConnectionResetError(), IncompleteRead(b"")]


@pytest.mark.parametrize("error", BUSY_STORE, ids=repr)
@pytest.mark.parametrize("name", ["put", "get", "delete"])
def test_a_busy_store_is_asked_again_after_a_pause_and_the_list_is_whole(name, error):
    inner, waits = MemoryStore(), []
    built(FakeJamendo({(2020, 0): [track("Old Harbour Road", id="9")]}), inner, waits)
    assert built(FakeJamendo(pages()), Busy(inner, name, error, error), waits) == 4
    assert waits == list(build.PAUSES[:2]) and len(catalogue.load(inner, today=DAY, model="m", revision="r").rows) == 4


def test_a_busy_jamendo_is_asked_for_the_same_page_again():
    answers, waits = [503, TimeoutError(), 429, 200], []

    def transport(url, headers, timeout, limit):
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer, {}, b'{"headers": {"status": "success"}, "results": []}'

    client = jamendo.Jamendo("an-id", transport=transport, sleep=lambda seconds: None)
    assert build.Patient(client, waits.append).list_page(2020, 0) == ([], False)
    assert answers == [] and waits == list(build.PAUSES[:3])


@pytest.mark.parametrize("error", [http_error(403), http_error(400), ValueError("x"), jamendo.JamendoError("status 401")], ids=repr)
def test_an_error_that_waiting_does_not_mend_is_not_tried_again(error):
    waits, store = [], Busy(MemoryStore(), "put", error)
    with pytest.raises(type(error)):
        built(FakeJamendo(pages()), store, waits)
    assert waits == [] and store.tries == 1


def test_a_store_that_stays_busy_ends_the_build_and_the_old_list_stays():
    inner, waits = MemoryStore(), []
    built(FakeJamendo(pages()), inner, waits)
    before = dict(inner.data)
    changed = {(2020, 0): [track("Slow Tide", id="8"), track("Lantern Forest", id="4")], (2020, 200): [track("Grey Morning Light", id="5")]}
    with pytest.raises(urllib.error.HTTPError):
        built(FakeJamendo(changed), Busy(inner, "put", *[http_error(503)] * 9), waits)
    assert waits == list(build.PAUSES) and inner.data == before


def test_an_answer_that_breaks_off_in_the_middle_is_asked_for_again():
    answers, waits = [b'{"headers": {"status": "succ', b'{"headers": {"status": "success"}, "results": []}'], []
    client = jamendo.Jamendo("an-id", transport=lambda *a: (200, {}, answers.pop(0)), sleep=lambda seconds: None)
    assert build.Patient(client, waits.append).list_page(2020, 0) == ([], False) and waits == [build.PAUSES[0]]


@pytest.mark.parametrize("body", [b"{}", b'{"headers": {"status": "failed", "code": 5}, "results": []}'])
def test_an_answer_that_is_whole_but_says_no_is_not_asked_for_again(body):
    waits = []
    client = jamendo.Jamendo("an-id", transport=lambda *a: (200, {}, body), sleep=lambda seconds: None)
    with pytest.raises(jamendo.JamendoError):
        build.Patient(client, waits.append).list_page(2020, 0)
    assert waits == []


def test_the_command_asks_again_when_the_take_downs_cannot_be_read_for_a_moment(monkeypatch):
    state, titles = command_with_a_shorter_listing(monkeypatch)
    waits, errors, load = [], [http_error(503)], state.load_run_records
    monkeypatch.setattr(build.time, "sleep", waits.append)
    monkeypatch.setattr(state, "load_run_records", lambda **asked: (_ for _ in ()).throw(errors.pop()) if errors else load(**asked))
    assert build.main(["--first-year", "2020", "--accept-smaller"]) == 0 and titles() == 2
    assert waits == [build.PAUSES[0]]


# What a build that died has left behind goes after the next good one, and nothing else.


# Today is the 18th. A build that began before midnight may still be writing the parts of the 17th.
LOST, STILL_WRITTEN = "2026-12-16-0123456789ab-000", "2026-12-17-0123456789ab-000"


def store_with_lost_parts():
    store = MemoryStore()
    stored_titles(store, 2)
    store.data.update({LOST: b"x", STILL_WRITTEN: b"x", build.TOLD_KEY: b"2026-12-01", "another": b"x", LOST + "-more": b"x"})
    return store


def test_a_good_build_deletes_the_parts_that_no_header_names_and_the_mark_of_the_notice():
    store = store_with_lost_parts()
    build.run(FakeJamendo(pages()), fake_embed, store, [2020, 2021], DAY, model="m", revision="r")
    named = json.loads(store.data["header"])["parts"]
    assert set(store.data) == {"header", *named, STILL_WRITTEN, "another", LOST + "-more"}
    assert len(catalogue.load(store, today=DAY, model="m", revision="r").rows) == 4


def test_a_build_that_fails_deletes_nothing():
    store = store_with_lost_parts()
    before = dict(store.data)
    with pytest.raises(urllib.error.HTTPError):
        built(FakeJamendo(pages()), Busy(store, "put", http_error(403)), [])
    assert store.data == before


@pytest.mark.parametrize("name", ["keys", "delete"])
def test_trouble_while_cleaning_takes_nothing_from_the_new_list_and_is_said(name, capsys):
    store = MemoryStore()
    store.data[LOST] = b"x"
    assert built(FakeJamendo(pages()), Busy(store, name, http_error(403)), []) == 4
    assert LOST in store.data and len(catalogue.load(store, today=DAY, model="m", revision="r").rows) == 4
    assert capsys.readouterr().err == "the parts of broken builds were not deleted: HTTPError\n"


def test_the_pauses_grow_and_one_call_waits_less_than_two_minutes():
    assert list(build.PAUSES) == sorted(set(build.PAUSES)) and sum(build.PAUSES) < 120


def test_the_command_says_in_one_line_that_the_store_did_not_answer(monkeypatch, capsys):
    command_with_a_shorter_listing(monkeypatch)
    monkeypatch.setattr(build, "run", lambda *a, **k: (_ for _ in ()).throw(http_error(503)))
    assert build.main([]) == 1
    assert capsys.readouterr().err == "catalogue not built: the store did not answer (503)\n"


# The owner hears of it once, while there is still time.


# The rebuild begins at 8 days, so the third night that fails is the one at 10; the chooser takes the list until it is 14 days old.
@pytest.mark.parametrize("age,told", [(8, False), (9, False), (10, True), (14, True), (40, True), (None, True)])
def test_the_owner_is_told_once_when_an_old_list_could_not_be_renewed_for_three_nights(age, told):
    state, sent, today = _state_with_header(age), [], datetime.date(2026, 11, 20)
    notify = lambda **what: sent.append(what) or True
    assert build.tell_owner(state, today, notify, revision="r1") is told
    assert build.tell_owner(state, today + datetime.timedelta(days=0 if age is None else 1), notify, revision="r1") is (age == 9)
    assert sent == [{"stage": "music", "code": "title-list-old"}] * (told or age == 9)


@pytest.mark.parametrize("state", [_state_with_header(1, revision="another"), _state_with_header(1, lose_part=True)],
                         ids=["another revision", "a part is missing"])
def test_the_owner_is_told_at_once_of_a_list_that_the_chooser_refuses(state):
    assert build.tell_owner(state, datetime.date(2026, 11, 20), lambda **what: True, revision="r1")


def test_a_notice_that_did_not_go_out_is_sent_the_next_night_and_a_new_list_starts_afresh():
    state, day = _state_with_header(12), datetime.date(2026, 11, 20)
    assert not build.tell_owner(state, day, lambda **what: False, revision="r1")
    assert build.tell_owner(state, day, lambda **what: True, revision="r1")
    made = catalogue.build([track("Harbour Lights", id="1")], fake_embed, model=build.MODEL, revision="r1")
    catalogue.save(build.FirestoreStore(state, build.COLLECTION), made, day)
    assert not build.tell_owner(state, day, lambda **what: True, revision="r1")
    assert build.tell_owner(state, day + datetime.timedelta(days=11), lambda **what: True, revision="r1")


def test_a_mark_that_cannot_be_kept_means_no_notice_and_not_one_every_night(monkeypatch):
    state, sent = _state_with_header(12), []
    monkeypatch.setattr(build.FirestoreStore, "put", lambda *a: (_ for _ in ()).throw(http_error(503)))
    for later in range(3):
        assert not build.tell_owner(state, datetime.date(2026, 11, 20 + later), lambda **what: sent.append(what) or True, revision="r1")
    assert sent == []


@pytest.mark.parametrize("puts_kept", [1, 0], ids=["cut after the mark", "cut at the mark"])
def test_a_night_that_is_cut_around_the_notice_does_not_lose_it_and_a_third_night_is_silent(monkeypatch, puts_kept):
    state, sent, real = _state_with_header(12), [], build.FirestoreStore.put
    day = lambda n: datetime.date(2026, 11, 20 + n)

    def cut(store, key, data):
        if cut.kept == 0:
            raise TimeoutError
        cut.kept -= 1
        real(store, key, data)

    cut.kept = puts_kept
    with monkeypatch.context() as first:
        first.setattr(build.FirestoreStore, "put", cut)
        assert not build.tell_owner(state, day(0), lambda **what: False, revision="r1")
    tell = lambda **what: sent.append(what) or True
    assert build.tell_owner(state, day(1), tell, revision="r1") and not build.tell_owner(state, day(2), tell, revision="r1")
    assert len(sent) == 1


def test_a_notice_whose_mark_is_lost_after_the_sending_comes_twice_at_most(monkeypatch):
    state, sent, real = _state_with_header(12), [], build.FirestoreStore.put

    def put(store, key, data):
        if len(sent) == 1 and not put.later:
            raise TimeoutError
        real(store, key, data)

    put.later = False
    monkeypatch.setattr(build.FirestoreStore, "put", put)
    for n in range(4):
        build.tell_owner(state, datetime.date(2026, 11, 20 + n), lambda **what: sent.append(what) or True, revision="r1")
        put.later = True
    assert len(sent) == 2


def test_the_rebuild_of_the_night_asks_a_busy_store_again(monkeypatch):
    state, waits, errors = _state_with_header(1), [], [http_error(503), http_error(503)]
    load, get = state.load_run_records, build.FirestoreStore.get
    fails = lambda: (_ for _ in ()).throw(errors.pop())
    monkeypatch.setattr(build.time, "sleep", waits.append)
    monkeypatch.setattr(state, "load_run_records", lambda **asked: fails() if len(errors) == 2 else load(**asked))
    monkeypatch.setattr(build.FirestoreStore, "get", lambda store, key: fails() if errors else get(store, key))
    assert build.rebuild_if_old(state, datetime.date(2026, 11, 20), build=_Calls(), revision="r1") == "fresh"
    assert waits == [build.PAUSES[0]] * 2


def test_no_notice_asks_for_a_new_list_while_the_source_is_taken_down_or_that_is_not_sure(monkeypatch):
    day, sent = datetime.date(2026, 11, 20), []
    notify = lambda **what: sent.append(what) or True
    assert not build.tell_owner(_state_with_header(12, withdrawn=True), day, notify, revision="r1")
    monkeypatch.setattr(marks, "checked", lambda *a, **k: (_ for _ in ()).throw(marks.Unsure("take_downs_missing")))
    assert not build.tell_owner(_state_with_header(12), day, notify, revision="r1")
    assert sent == []


def test_after_a_new_list_the_loss_of_a_whole_list_is_told_again():
    state, day = _state_with_header(None), datetime.date(2026, 11, 20)
    store = build.FirestoreStore(state, build.COLLECTION)
    assert build.tell_owner(state, day, lambda **what: True, revision="r1")
    build.run(FakeJamendo(pages()), fake_embed, store, [2020], day, model=build.MODEL, revision="r1")
    store.delete("header")
    assert build.tell_owner(state, day, lambda **what: True, revision="r1")


def test_trouble_with_the_notice_raises_nothing():
    assert build.tell_owner(object(), DAY, lambda **what: True, revision="r1") is False


def test_the_notice_has_fixed_words_of_its_own():
    from src.zeitgeist import owner_reasons

    code, reason = owner_reasons.resolve(stage="music", code="title-list-old")
    assert code == "title-list-old" and reason.cls == "owner-act" and str(catalogue.MAX_AGE_DAYS) in reason.tonight
