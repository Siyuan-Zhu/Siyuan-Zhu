"""The list of take-downs as the public state reads it: what each record reaches, and when the list is not trusted."""
from pathlib import Path
import re
import traceback

import pytest

from src.sound import withdrawn
from src.state_store import FirestoreStateStore, InMemoryStateStore
from src.zeitgeist import run_record
from tests.test_firestore_store import _RecordingFirestoreClient

NIGHT, OTHER_NIGHT = "2030-02-01", "2030-02-02"
TRACK, MAKER = "https://www.jamendo.com/track/1000001", "Sample Ensemble"
COMMONS = "https://commons.wikimedia.org/wiki/File:Slow_Tide.ogg"


def piece(track=TRACK, maker=MAKER, source="Jamendo"):
    return {"url": track, "maker": maker, "source": source}


def store_with(*records, counted=None):
    store = InMemoryStateStore()
    for number, record in enumerate(records):
        store.save_run_record(f"withdrawn:{number}", record)
    withdrawn.first_count(store)
    if counted is not None:
        store.save_run_record(withdrawn.COUNT_ID, {"kind": withdrawn.COUNT_KIND, "count": counted})
    return store


def music(**fields):
    return {"kind": "music_withdrawn", "date": NIGHT, "track": TRACK, "maker": MAKER, "recording": None, "at": "2030-02-02T09:00:00+00:00", **fields}


# T1: each take-down names one thing, reaches all of it, and nothing else.
SAME_NIGHT = (NIGHT, piece("https://www.jamendo.com/track/5", "Someone"))
SAME_TRACK = (OTHER_NIGHT, piece(maker="Someone"))
SAME_MAKER = (OTHER_NIGHT, piece("https://www.jamendo.com/track/5"))
SAME_SOURCE = (OTHER_NIGHT, piece("https://www.jamendo.com/track/5", "Someone"))
OTHER_SOURCE = (OTHER_NIGHT, piece(COMMONS, "Someone", "Wikimedia Commons"))
ALL = [SAME_NIGHT, SAME_TRACK, SAME_MAKER, SAME_SOURCE, OTHER_SOURCE]


@pytest.mark.parametrize("record,reached", [
    (music(names="night"), [SAME_NIGHT]),
    (music(names="track"), [SAME_TRACK]),
    (music(names="track", track=TRACK + "/the-name"), [SAME_TRACK]),
    (music(names="track", track=COMMONS), [OTHER_SOURCE]),
    (music(names="maker"), [SAME_MAKER]),
    (music(names="maker", maker=" sample ENSEMBLE "), [SAME_MAKER]),
    (music(names="source", source="Jamendo"), [SAME_NIGHT, SAME_TRACK, SAME_MAKER, SAME_SOURCE]),
    (music(names="source", source="Wikimedia Commons"), [OTHER_SOURCE]),
    ({"kind": "all_jamendo_withdrawn"}, [SAME_NIGHT, SAME_TRACK, SAME_MAKER, SAME_SOURCE]),
    ({"kind": "page_withdrawn", "date": NIGHT, "track": TRACK, "maker": MAKER}, []),
    (music(), [SAME_NIGHT, SAME_TRACK]),
    (music(track=None), [SAME_NIGHT]),
    ({"kind": "music_withdrawn", "track": TRACK, "maker": MAKER}, [SAME_TRACK]),
    ({"kind": "music_withdrawn", "track": None, "maker": MAKER}, [SAME_MAKER]),
], ids=str)
def test_a_take_down_reaches_all_of_the_one_thing_that_it_names_and_nothing_else(record, reached):
    taken = withdrawn.checked(store_with(record))
    assert [item for item in ALL if taken.name(*item)] == reached and taken.nameless == 0


def test_a_take_down_of_a_page_names_the_page_and_no_music():
    taken = withdrawn.checked(store_with({"kind": "page_withdrawn", "date": NIGHT, "track": TRACK, "maker": MAKER}))
    assert taken.pages == {NIGHT} and not taken.name(NIGHT, piece())


def test_the_address_of_the_sound_names_the_track_and_the_source_when_the_piece_is_gone():
    sound = {"address": "https://prod-1.storage.jamendo.com/?trackid=1000001&format=mp32"}
    for record in (music(names="track"), {"kind": "all_jamendo_withdrawn"}):
        taken = withdrawn.checked(store_with(record))
        assert taken.name(OTHER_NIGHT, None, sound) and not taken.name(OTHER_NIGHT, None, None)


def test_an_old_record_whose_reach_is_a_reading_is_counted_and_one_that_names_nothing_is_trouble():
    taken = withdrawn.checked(store_with(music(), music(names="maker"), music(track="x", date=None, maker=""), music(names="photograph")))
    assert (taken.unclear, taken.nameless) == (1, 2)


# T2: the list is trusted only when it is whole: it ends with the count, and holds as many entries as were counted and each that has a name there.


def keep(store, key="withdrawn:a", **fields):
    withdrawn.take_down(store, key, music(**fields))


def count_of(store):
    return store.load_run_record(withdrawn.COUNT_ID)["count"]


def reason_of(store):
    with pytest.raises(withdrawn.Unsure) as stop:
        withdrawn.checked(store)
    return stop.value.reason


def cut(store, seen):
    """The store's list as Firestore gives it when a later page answers 404: the first names in order, and no error."""
    store.load_run_records = lambda **how: [store.load_run_record(key) for key in sorted(store._run_records)[:seen]]
    return store


@pytest.mark.parametrize("before", [0, 1])
def test_a_list_that_ends_too_early_right_after_a_new_take_down_is_never_trusted(before):
    store = store_with()
    for number in range(before):
        keep(store, f"withdrawn:2030-01-0{number + 1}")
        withdrawn.checked(store)
    keep(store)
    for seen in range(before + 1):
        assert reason_of(cut(store, seen)) == "take_downs_missing"


def test_the_count_closes_the_list_so_a_take_down_that_nobody_counted_is_guarded_too():
    store = store_with()
    store.save_run_record("withdrawn:a", music())  # by another hand than the writer, or the writer died after it
    assert reason_of(cut(store, 0)) == reason_of(cut(store, 1)) == "take_downs_missing"
    assert withdrawn.checked(cut(store, 2)).name(*SAME_NIGHT)


def test_the_writer_counts_an_entry_once_however_often_it_is_written_and_dies():
    store, save = store_with(), InMemoryStateStore.save_run_record

    def dies(key, record):
        if key == withdrawn.COUNT_ID:
            raise OSError("private text")
        save(store, key, record)

    store.save_run_record = dies
    with pytest.raises(withdrawn.Unsure) as stop:
        keep(store)
    assert str(stop.value) == "take_down_not_kept" and "private text" not in "".join(traceback.format_exception(stop.value))
    assert withdrawn.checked(store).name(*SAME_NIGHT)  # it is answered all the same
    del store.save_run_record
    for _ in range(3):
        keep(store)
        assert withdrawn.checked(store).name(*SAME_NIGHT) and count_of(store) == 1
    keep(store, "withdrawn:b")
    assert count_of(store) == 2


@pytest.mark.parametrize("counted_by", ["writer", "reader"])
@pytest.mark.parametrize("by_hand", [False, True])
def test_an_entry_that_was_deleted_stays_trouble_when_others_come_until_it_is_written_again(by_hand, counted_by):
    store = store_with()
    keep(store)
    if counted_by == "reader":
        store.save_run_record(withdrawn.COUNT_ID, {"kind": withdrawn.COUNT_KIND, "count": 0})
        withdrawn.checked(store)
    store.delete_run_record("withdrawn:a")
    for key in ("withdrawn:b", "withdrawn:c"):
        store.save_run_record(key, music(date=OTHER_NIGHT)) if by_hand else keep(store, key, date=OTHER_NIGHT)
        assert reason_of(store) == "take_downs_missing"
    keep(store)
    assert withdrawn.checked(store).name(*SAME_NIGHT)


def test_of_two_writers_at_once_neither_loses_its_entry_and_the_next_reading_counts_both():
    store, load = store_with(), InMemoryStateStore.load_run_record
    others = iter(["withdrawn:b"])

    def met(key):
        found = load(store, key)
        if key == withdrawn.COUNT_ID and (other := next(others, None)):
            keep(store, other)  # between this writer's reading of the count and its writing
        return found

    store.load_run_record = met
    keep(store)
    del store.load_run_record
    assert reason_of(cut(store, 1)) == reason_of(cut(store, 2)) == "take_downs_missing"  # the count itself closes the list
    del store.load_run_records
    assert withdrawn.checked(store).nights == {NIGHT}
    assert count_of(store) == 2 and sorted(store.load_run_record(withdrawn.COUNT_ID)["ids"]) == ["withdrawn:a", "withdrawn:b"]


def test_a_take_down_before_the_first_count_is_kept_and_the_writer_says_that_nothing_guards_it():
    store = InMemoryStateStore()
    with pytest.raises(withdrawn.Unsure) as stop:
        keep(store)
    assert stop.value.reason == "take_downs_not_counted" and withdrawn.first_count(store) == 1
    assert withdrawn.checked(store).name(*SAME_NIGHT)


def test_a_list_that_is_empty_or_shorter_than_the_count_is_never_nothing_taken_down():
    for records, counted in (((), 1), ((music(),), 2)):
        with pytest.raises(withdrawn.Unsure) as stop:
            withdrawn.checked(store_with(*records, counted=counted))
        assert stop.value.reason == "take_downs_missing"


@pytest.mark.parametrize("count", [None, "3", -1, True])
def test_a_count_that_is_missing_or_spoilt_is_trouble_and_never_zero(count):
    store = InMemoryStateStore()
    if count is not None:
        store.save_run_record(withdrawn.COUNT_ID, {"kind": withdrawn.COUNT_KIND, "count": count})
    with pytest.raises(withdrawn.Unsure) as stop:
        withdrawn.checked(store)
    assert stop.value.reason == "take_downs_not_counted"


def test_a_reader_that_puts_nothing_out_may_come_before_the_first_count_but_a_count_that_is_there_guards_it_too():
    store = InMemoryStateStore()
    store.save_run_record("withdrawn:a:2", {"kind": "all_jamendo_withdrawn"})
    assert withdrawn.checked(store, count_needed=False).sources == {"jamendo"} and store.load_run_record(withdrawn.COUNT_ID) is None
    store.save_run_record("withdrawn:all-jamendo", {"kind": "all_jamendo_withdrawn"})
    read, store.load_run_records = store.load_run_records, lambda **how: []  # cut short, and no count to tell
    assert withdrawn.checked(store, count_needed=False).sources == {"jamendo"}
    store.load_run_records = read
    for count, reason in ((3, "take_downs_missing"), ("3", "take_downs_not_counted")):
        store.save_run_record(withdrawn.COUNT_ID, {"kind": withdrawn.COUNT_KIND, "count": count})
        with pytest.raises(withdrawn.Unsure) as stop:
            withdrawn.checked(store, count_needed=False)
        assert stop.value.reason == reason


@pytest.mark.parametrize("told,seen", [
    ({"run_id": "withdrawn:a", "kind": "new"}, 1), ({"kind": "new", "at": "2030-02-02"}, 1), ({"at": "2030-02-02"}, 1),
    ({"kind": "soundtrack", "run_id": "soundtrack:a", "at": "2030-02-02"}, 0), ({"kind": "soundtrack", "written_at": "2030-02-02"}, 0)])
def test_an_entry_of_a_kind_that_nobody_reads_is_seen_by_its_name_or_by_its_time(told, seen):
    store = store_with(music())
    store.save_run_record("withdrawn:b", told)
    taken = withdrawn.checked(store)
    assert taken.unread == seen and taken.tracks == {"1000001"}


def test_no_file_but_the_list_s_own_and_the_take_down_tool_looks_for_a_take_down_by_its_name():
    root = Path(withdrawn.__file__).parents[2]
    looked = [str(path.relative_to(root)) for folder in ("src", "scripts") for path in (root / folder).rglob("*.py")
              if path.name not in ("withdrawn.py", "withdraw_music.py") and re.search(r"withdrawn\.standing\(|load_run_record\(f?[\"']withdrawn:", path.read_text(encoding="utf-8"))]
    assert looked == []


@pytest.mark.parametrize("error", [RuntimeError, SystemExit, OSError])
@pytest.mark.parametrize("read", ["load_run_records", "load_run_record"])
def test_a_store_that_fails_gives_a_fixed_word_and_never_its_own_text(error, read):
    store = store_with(music())
    setattr(store, read, lambda *a, **k: (_ for _ in ()).throw(error("private text")))
    with pytest.raises(withdrawn.Unsure) as stop:
        withdrawn.checked(store)
    assert str(stop.value) == "take_downs_unread" and stop.value.__suppress_context__


def test_the_count_is_made_once_on_purpose_and_then_only_grows():
    store = store_with()
    assert withdrawn.first_count(store) is None
    store.save_run_record("withdrawn:a", music())
    store.save_run_record("withdrawn:b", music())
    assert withdrawn.checked(store) and store.load_run_record(withdrawn.COUNT_ID)["count"] == 2
    store.delete_run_record("withdrawn:a")
    with pytest.raises(withdrawn.Unsure):
        withdrawn.checked(store)
    assert store.load_run_record(withdrawn.COUNT_ID)["count"] == 2


# A take-down only ever adds: under a name that another one has already it gets a name of its own.

TOLD = {"maker": music(names="maker"), "track": music(names="track"), "night": music(names="night"), "old": music(),
        "page": {"kind": "page_withdrawn", "date": NIGHT, "track": TRACK, "maker": MAKER}, "all": {"kind": "all_jamendo_withdrawn"},
        "other maker": music(names="maker", maker="Someone")}


@pytest.mark.parametrize("second", TOLD)
@pytest.mark.parametrize("first", TOLD)
def test_whatever_is_taken_down_under_the_same_name_later_the_earlier_one_still_reaches_all_that_it_did(first, second):
    store, alone = store_with(), withdrawn.TakeDowns()
    for what in (first, second):
        withdrawn.take_down(store, "withdrawn:a", TOLD[what])
        alone.add(TOLD[what])
    for _ in range(2):  # and the same two again add nothing
        taken = withdrawn.checked(store)
        assert [getattr(taken, what) for what in ("tracks", "makers", "nights", "sources", "pages")] == [
            getattr(alone, what) for what in ("tracks", "makers", "nights", "sources", "pages")]
        assert count_of(store) == (1 if first == second else 2)
        assert withdrawn.take_down(store, "withdrawn:a", TOLD[first]) == "withdrawn:a"
        assert withdrawn.take_down(store, "withdrawn:a", TOLD[second]) == ("withdrawn:a" if first == second else "withdrawn:a:2")


def test_of_two_writers_at_once_under_one_name_neither_replaces_the_other():
    store, load = store_with(), InMemoryStateStore.load_run_record
    others = iter(["page"])

    def met(key):
        found = load(store, key)
        if key == "withdrawn:a" and (other := next(others, None)):
            withdrawn.take_down(store, key, TOLD[other])  # after this writer saw that the name is free
        return found

    store.load_run_record = met
    assert withdrawn.take_down(store, "withdrawn:a", TOLD["maker"]) == "withdrawn:a:2"
    del store.load_run_record
    taken = withdrawn.checked(store)
    assert taken.pages == {NIGHT} and taken.name(*SAME_MAKER) and count_of(store) == 2


def test_the_undo_ends_the_one_entry_that_it_names():
    store = store_with()
    names = [withdrawn.take_down(store, "withdrawn:a", TOLD[what]) for what in ("maker", "page")]
    assert withdrawn.undo(store, names[1]) and withdrawn.checked(store).name(*SAME_MAKER) and not withdrawn.checked(store).pages
    assert withdrawn.undo(store, names[0]) and not withdrawn.checked(store).makers


@pytest.mark.parametrize("kind", ["music_withdrawm", None, "take_down_count", "take_down_undone"])
def test_an_entry_of_a_kind_that_nobody_reads_is_refused_before_anything_is_stored(kind):
    store = store_with()
    before = dict(store._run_records)
    with pytest.raises(withdrawn.Unsure) as stop:
        keep(store, kind=kind)
    assert stop.value.reason == "take_down_not_kept" and store._run_records == before


# An undo is an entry of its own. It names one take-down exactly as it stood, so a newer one of the same night is not undone.


def test_an_undone_take_down_reaches_nothing_and_stays_in_the_list_and_in_the_count():
    store = store_with()
    keep(store)
    keep(store, "withdrawn:b", names="maker", maker="Someone")
    assert withdrawn.undo(store, "withdrawn:a")
    taken = withdrawn.checked(store)
    assert [item for item in ALL if taken.name(*item)] == [item for item in ALL if item[1]["maker"] == "Someone"]
    assert taken.marks == ({"1000001"}, {"someone"}) == withdrawn.checked(store, count_needed=False).marks and not taken.nameless
    assert store.load_run_record("withdrawn:a") and count_of(store) == 3
    assert withdrawn.standing(store, "withdrawn:a") is None and withdrawn.standing(store, "withdrawn:b")


def test_a_take_down_of_the_same_night_after_the_undo_wins_and_can_be_undone_too():
    store = store_with()
    for _ in range(2):
        keep(store)
        assert withdrawn.checked(store).name(*SAME_NIGHT) and withdrawn.standing(store, "withdrawn:a")
        assert withdrawn.undo(store, "withdrawn:a") and not withdrawn.undo(store, "withdrawn:a")
        assert not withdrawn.checked(store).name(*SAME_NIGHT)
    kept = store.load_run_record("withdrawn:a")
    store.save_run_record("withdrawn:a", {**kept, "track": COMMONS})  # changed by another hand than the writer: it wins too
    assert withdrawn.checked(store).name(*SAME_NIGHT)


def test_an_undo_that_is_lost_is_trouble_and_never_a_quiet_return():
    store = store_with()
    keep(store)
    withdrawn.undo(store, "withdrawn:a")
    store.delete_run_record("withdrawn:a" + withdrawn.UNDONE_END)
    assert reason_of(store) == "take_downs_missing"


@pytest.mark.parametrize("key", ["withdrawn:none", withdrawn.COUNT_ID, "withdrawn:a:undone"])
def test_only_a_take_down_can_be_undone(key):
    store = store_with()
    keep(store)
    withdrawn.undo(store, "withdrawn:a")
    before = dict(store._run_records)
    assert not withdrawn.undo(store, key) and store._run_records == before


def test_a_take_down_that_the_writer_did_not_write_can_be_undone_and_its_twin_stays():
    store = store_with(music(), music())
    assert withdrawn.undo(store, "withdrawn:0")
    assert withdrawn.checked(store).name(*SAME_NIGHT)
    assert withdrawn.undo(store, "withdrawn:1") and not withdrawn.checked(store).name(*SAME_NIGHT)


def test_a_count_that_cannot_be_stored_holds_up_no_take_down():
    store = store_with()
    store.save_run_record("withdrawn:a", music())
    store.save_run_record = lambda *a: (_ for _ in ()).throw(OSError("private text"))
    assert withdrawn.checked(store).name(*SAME_NIGHT)


def test_the_count_and_the_take_downs_are_never_pruned_and_are_read_past_many_newer_records():
    store = store_with(music())
    keep(store, "withdrawn:b", names="night", date=OTHER_NIGHT)
    withdrawn.undo(store, "withdrawn:b")
    for number in range(700):
        run_record.write_run_record(store, f"daily_run:{number}", {"kind": "daily_run", "written_at": "2020-01-01T00:00:00+00:00"})
    assert withdrawn.checked(store).name(*SAME_NIGHT)
    assert run_record.prune_run_records(store) == 700
    assert withdrawn.checked(store).nights == {NIGHT}


def test_a_count_survives_the_real_store_s_own_coding():
    store = FirestoreStateStore(client=_RecordingFirestoreClient(), project_id="test-proj", canonical_only=True)
    store.save_run_record("withdrawn:a", music())
    assert withdrawn.first_count(store) == 1 and withdrawn.checked(store).name(*SAME_NIGHT)
    assert withdrawn.undo(store, "withdrawn:a") and not withdrawn.checked(store).nights
    keep(store)
    assert withdrawn.checked(store).nights == {NIGHT} and count_of(store) == 2
