"""What a take-down by name takes out of the private records of the nights: the candidates kept apart, and the night's own record."""
from __future__ import annotations

import datetime
import json

import pytest

from scripts import make_music_right as entry
from src.sound import candidates, parts, withdrawn
from src.sound.public_state import make_right
from src.state_store import InMemoryStateStore
from tests.test_choose_music import DAY, Bytes, good, reason
from tests.test_choose_music import night as chooser_night
from tests.test_sound_candidates import entry as title
from tests.test_replay_music_choice import firestore

TODAY = datetime.date(2026, 12, 19)
NIGHT, BEFORE = "soundtrack:2026-12-18", "soundtrack:2026-12-17"


def track(number, maker):
    return {"id": number, "maker_id": maker, "seconds": 200}


def night(store, held, key, reason="chosen", **more):
    """A night that was offered four titles, asked about three tracks and chose track 1 of the maker 70, whose name is Gone."""
    titles = [{"title": "Low Tide", "tracks": [track("1", "70")]}, {"title": "Last Bus", "tracks": [track("2", "71"), track("3", "70")]},
              {"title": "First Snow", "tracks": [track("4", "70")]}, {"title": "Open Door", "tracks": [track("5", "72")]}]
    record = {"kind": "soundtrack", "run_id": key, "date": key[-10:], "reason": reason, "held_usd": ["0.03"], "written_at": f"{key[-10:]}T09:00:00+00:00",
              "titles_named": ["Low Tide", "Last Bus"], "track_id": "1", "maker_id": "70", "pick_why": "Low Tide says it",
              "candidates": [{"title": "Low Tide", "track_id": "1", "facts": None}, {"title": "Last Bus", "track_id": "2", "facts": None}],
              "refusals": [{"title": "Open Door", "why": "gone"}], "unsaid": "rest",
              "piece": {"maker": "Gone", "title": "Low Tide", "url": "https://www.jamendo.com/track/1"}, "recording": {"seconds": 200}, **more}
    store.save_run_record(key, record)
    rows = candidates.rows(titles, {"1": None, "2": None, "5": "gone"}, record, {"1": "Gone", "2": "Stays", "5": "Third"})
    candidates.save(held, key, record, rows)
    return record


@pytest.fixture
def two_nights():
    store, held = InMemoryStateStore(), Bytes()
    withdrawn.first_count(store)
    return store, held, night(store, held, NIGHT), night(store, held, BEFORE)


def take(**record):
    taken = withdrawn.TakeDowns()
    taken.add({"kind": "music_withdrawn", **record})
    return taken


def tracks(held, key=NIGHT):
    return [row["track"] for row in candidates.load(held, key)["rows"]]


def test_a_maker_leaves_every_part_and_every_record_with_the_tracks_that_were_never_asked_about_and_nothing_else_goes(two_nights):
    store, held, before, _ = two_nights
    assert parts.clean(held, store, take(names="maker", maker=" gone "), TODAY) == 4
    for key in (NIGHT, BEFORE):
        record = store.load_run_record(key)
        assert tracks(held, key) == ["2", "5"]
        assert record["titles_named"] == ["Last Bus"] and [found["track_id"] for found in record["candidates"]] == ["2"]
        assert not {"track_id", "maker_id", "pick_why", "piece", "recording"} & set(record)
        assert record["refusals"] and record["unsaid"] == "rest" and record["held_usd"] == ["0.03"] and record["reason"] == "chosen"
        kept = json.dumps([record, candidates.load(held, key)])
        assert not [gone for gone in ("Low Tide", "First Snow", "Gone", '"70"') if gone in kept]
    assert parts.clean(held, store, take(names="maker", maker="gone"), TODAY) == 0


def test_a_track_leaves_and_the_other_tracks_of_its_maker_and_of_its_title_stay(two_nights):
    store, held, before, _ = two_nights
    parts.clean(held, store, take(names="track", track="https://www.jamendo.com/track/2"), TODAY)
    record = store.load_run_record(NIGHT)
    assert tracks(held) == ["1", "3", "4", "5"] and record["titles_named"] == ["Low Tide", "Last Bus"]
    assert [found["track_id"] for found in record["candidates"]] == ["1"] and record["piece"] == before["piece"] and record["track_id"] == "1"


def test_a_night_loses_its_own_music_and_another_night_keeps_the_same_track(two_nights):
    store, held, _, other = two_nights
    parts.clean(held, store, take(names="night", date=NIGHT[-10:]), TODAY)
    assert tracks(held) == ["2", "3", "4", "5"] and "piece" not in store.load_run_record(NIGHT)
    assert tracks(held, BEFORE) == ["1", "2", "3", "4", "5"] and store.load_run_record(BEFORE) == other


def test_a_whole_source_leaves_no_track_number_and_no_title_and_the_money_stays(two_nights):
    store, held, _, _ = two_nights
    parts.clean(held, store, take(names="source", source="Jamendo"), TODAY)
    kept = json.dumps([store.load_run_records(limit=99), [candidates.load(held, key) for key in (NIGHT, BEFORE)]])
    assert not [name for name in ("Low Tide", "Last Bus", "First Snow", "Open Door", "Gone", "Stays") if name in kept] and '"0.03"' in kept


def test_the_page_of_a_night_takes_nothing_out(two_nights):
    store, held, _, _ = two_nights
    taken = withdrawn.TakeDowns()
    taken.add({"kind": "page_withdrawn", "date": NIGHT[-10:], "track": "https://www.jamendo.com/track/1", "maker": "Gone"})
    assert parts.clean(held, store, taken, TODAY) == 0


def test_a_night_without_a_part_still_loses_the_names_in_its_record(two_nights):
    store, held, _, _ = two_nights
    held.delete(NIGHT)
    parts.clean(held, store, take(names="maker", maker="Gone"), TODAY)
    record = store.load_run_record(NIGHT)
    assert record["titles_named"] == ["Last Bus"] and "piece" not in record and [found["track_id"] for found in record["candidates"]] == ["2"]


def test_a_night_that_is_still_running_is_left_alone_so_no_hold_is_lost_and_an_old_one_that_died_is_cleaned(two_nights):
    store, held, _, _ = two_nights
    running = night(store, held, "soundtrack:2026-12-19", reason="started")
    died = night(store, held, "soundtrack:2026-12-10", reason="started")
    parts.clean(held, store, take(names="maker", maker="Gone"), TODAY)
    assert store.load_run_record("soundtrack:2026-12-19") == running and "track_id" not in store.load_run_record("soundtrack:2026-12-10")
    assert died["track_id"]


def test_a_stop_between_the_record_and_its_part_is_finished_by_the_next_start(two_nights):
    store, held, _, _ = two_nights
    put = held.put
    held.put = lambda *a: (_ for _ in ()).throw(OSError("private text"))
    with pytest.raises(OSError):
        parts.clean(held, store, take(names="maker", maker="Gone"), TODAY)
    held.put = put
    parts.clean(held, store, take(names="maker", maker="Gone"), TODAY)
    assert tracks(held) == tracks(held, BEFORE) == ["2", "5"]
    assert store.load_run_record(NIGHT)["titles_named"] == store.load_run_record(BEFORE)["titles_named"] == ["Last Bus"]


# The fixed term, the same 180 days that the run records have.


def test_a_part_goes_after_its_term_with_no_take_down_at_all_and_not_a_day_before(two_nights):
    store, held, _, _ = two_nights
    for days in (180, 181):
        night(store, held, f"soundtrack:{TODAY - datetime.timedelta(days)}")
    night(store, held, "soundtrack_replay:2026-01-01")
    assert parts.clean(held, store, withdrawn.TakeDowns(), TODAY) == 2
    assert sorted(parts.whole(held)) == sorted([NIGHT, BEFORE, f"soundtrack:{TODAY - datetime.timedelta(180)}"])


def test_the_part_of_an_invented_day_ends_its_term_with_its_record(two_nights):
    store, held, _, _ = two_nights
    for days in (180, 181):
        night(store, held, f"soundtrack_replay:invented-{days}", date=f"invented-{days}", written_at=f"{TODAY - datetime.timedelta(days)}T09:00:00+00:00")
    night(store, held, "soundtrack_replay:invented-1-twin")
    store.delete_run_record("soundtrack_replay:invented-1-twin")  # the run records are pruned after the same term
    assert parts.clean(held, store, withdrawn.TakeDowns(), TODAY) == 2
    assert set(parts.whole(held)) == {NIGHT, BEFORE, "soundtrack_replay:invented-180"}


def test_a_track_that_is_refused_as_withdrawn_is_not_written_into_the_night_again():
    _, _, made = chooser_night(deps={"script": good(named=(1, 2))})
    first, second = candidates.load(made.candidate_store, f"soundtrack:{DAY}")["rows"][:2]
    store = InMemoryStateStore()
    store.save_run_record("withdrawn:a", {"kind": "music_withdrawn", "names": "track", "track": f"https://www.jamendo.com/track/{first['track']}"})
    line, store, made = chooser_night(store, deps={"script": good(named=(1, 2))})
    record, rows = store.load_run_record(f"soundtrack:{DAY}"), candidates.load(made.candidate_store, f"soundtrack:{DAY}")["rows"]
    assert reason(line) == "chosen" and record["refusals"] == [{"title": "", "why": "withdrawn"}]
    assert len(rows) == 5 and first["title"] not in json.dumps([record, rows]) and record["titles_named"] == [second["title"]]


# A list that is not whole is never taken for a clean one. Firestore lists by name, and the last part closes the list.


@pytest.mark.parametrize("seen", [0, 1])
def test_a_list_that_ends_too_early_is_an_error_and_never_nothing_to_remove(seen, two_nights):
    store, held, _, _ = two_nights
    whole = held.items
    held.items = lambda: dict(sorted(whole().items())[:seen])
    with pytest.raises(OSError):
        parts.clean(held, store, take(names="maker", maker="Gone"), TODAY)


def test_a_short_list_of_the_nights_records_is_an_error_too_and_no_part_loses_what_its_record_still_names(two_nights):
    store, held, _, _ = two_nights
    whole, before = store.load_run_records, dict(held.data)
    # Firestore lists by name: the count of the take-downs comes after every night, so a list that ends early lacks it.
    store.load_run_records = lambda **how: [record for record in whole(**how) if record.get("run_id") == BEFORE]
    with pytest.raises(OSError):
        parts.clean(held, store, take(names="maker", maker="Gone"), TODAY)
    assert held.data == before
    store.load_run_records = whole
    assert parts.clean(held, store, take(names="maker", maker="Gone"), TODAY) == 4


def test_the_real_store_lists_the_closing_part_last_and_a_404_in_its_list_is_an_error():
    state = firestore()
    held = parts.FirestoreStore(state, parts.COLLECTION)
    night(state, held, NIGHT)
    night(state, held, "soundtrack_replay:2026-12-18")
    assert sorted(held.items())[-1] == parts.END and len(parts.whole(held)) == 2
    held.items = dict  # what the list gives when its first page answers 404
    with pytest.raises(OSError):
        parts.whole(held)


def test_a_store_without_any_part_is_whole_and_parts_from_before_the_closing_one_are_read_and_closed(two_nights):
    _, held, _, _ = two_nights
    assert parts.whole(Bytes()) == {}
    held.delete(parts.END)
    assert set(parts.whole(held)) == {NIGHT, BEFORE} and parts.END in held.items()


# Where the step does it.


def test_the_step_cleans_after_the_public_branch_and_a_fault_there_is_trouble_without_the_stores_text(tmp_path):
    store = InMemoryStateStore()
    withdrawn.first_count(store)
    seen = []
    report = make_right(tmp_path, store, clean=lambda taken: seen.append(taken) or 2)
    assert seen and report.cleaned == 2 and report.line().endswith(" cleaned=2")  # although the folder is no checkout
    report = make_right(tmp_path, store, clean=lambda taken: (_ for _ in ()).throw(RuntimeError("private text")))
    assert "private_record" in report.trouble and "private text" not in report.line()


def test_a_list_of_take_downs_that_cannot_be_trusted_cleans_nothing(tmp_path):
    report = make_right(tmp_path, InMemoryStateStore(), clean=lambda taken: pytest.fail("cleaned"))
    assert report.trouble == {"take_downs_not_counted"}


def test_the_way_in_of_its_own_cleans_the_real_collection(tmp_path, monkeypatch, capsys):
    state = firestore()
    withdrawn.first_count(state)
    held = parts.FirestoreStore(state, parts.COLLECTION)
    night(state, held, NIGHT)
    state.save_run_record("withdrawn:a", {"kind": "music_withdrawn", "names": "maker", "maker": "Gone"})
    monkeypatch.setattr(entry, "open_store", lambda: state)
    monkeypatch.setattr(entry, "ROOT", tmp_path)  # no checkout: the private records do not wait for the branch
    entry.main([])
    assert " cleaned=2" in capsys.readouterr().out and tracks(held) == ["2", "5"]


def test_what_a_recording_is_known_by_goes_with_its_track_also_when_the_panel_picked_it():
    record = {"track_id": "7", "title": "First", "recording_print": {"track_id": "9", "bytes": 8, "sha256": "a"}}
    assert "recording_print" not in parts.without(record, [], {"9"}.__contains__)[0]
    assert "recording_print" in parts.without(record, [], {"7"}.__contains__)[0]
