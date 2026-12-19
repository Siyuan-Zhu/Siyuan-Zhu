"""The list of take-downs as the public state reads it: what each record reaches, and when the list is not trusted."""
import ast
import copy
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
        put(store, f"withdrawn:{number}", record)
    withdrawn.first_count(store)
    if counted is not None:
        store.save_run_record(withdrawn.COUNT_ID, {"kind": withdrawn.COUNT_KIND, "ids": counted})
    return store


def put(store, key, record):
    """An entry past the writer, under its own name when it says no other."""
    store.save_run_record(key, {"run_id": key, **record})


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
    assert [item for item in ALL if taken.name(*item)] == reached and not taken.nameless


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
    assert (taken.unclear, taken.nameless) == (1, {"withdrawn:2", "withdrawn:3"})


# T2: the list is trusted only when it is whole: it ends with the count, and holds each entry that the count names.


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
    put(store, "withdrawn:a", music())  # by another hand than the writer, or the writer died after it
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
        store.save_run_record(withdrawn.COUNT_ID, {"kind": withdrawn.COUNT_KIND, "ids": []})
        withdrawn.checked(store)
    store.delete_run_record("withdrawn:a")
    for key in ("withdrawn:b", "withdrawn:c"):
        put(store, key, music(date=OTHER_NIGHT)) if by_hand else keep(store, key, date=OTHER_NIGHT)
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
    for records, counted in (((), ["withdrawn:0"]), ((music(),), ["withdrawn:0", "withdrawn:1"])):
        with pytest.raises(withdrawn.Unsure) as stop:
            withdrawn.checked(store_with(*records, counted=counted))
        assert stop.value.reason == "take_downs_missing"


@pytest.mark.parametrize("ids", [None, "withdrawn:a", 1, {"withdrawn:a": 1}])
def test_a_count_that_is_missing_or_spoilt_is_trouble_and_never_zero(ids):
    store = InMemoryStateStore()
    if ids is not None:
        store.save_run_record(withdrawn.COUNT_ID, {"kind": withdrawn.COUNT_KIND, "ids": ids})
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
    for ids, reason in ((["withdrawn:b"], "take_downs_missing"), ("withdrawn:b", "take_downs_not_counted")):
        store.save_run_record(withdrawn.COUNT_ID, {"kind": withdrawn.COUNT_KIND, "ids": ids})
        with pytest.raises(withdrawn.Unsure) as stop:
            withdrawn.checked(store, count_needed=False)
        assert stop.value.reason == reason


@pytest.mark.parametrize("told,name", [
    ({"kind": "page_withdraw", "date": NIGHT}, "unnamed"), ({"kind": "new", "written_at": "2030-02-02"}, "unnamed"), ({"date": NIGHT, "at": NIGHT}, "unnamed"), ({"junk": 1}, None),
    ({"kind": ["music_withdrawn"]}, "unnamed"), ({"run_id": "withdrawn:b", "kind": "new"}, "withdrawn:b"), ({"run_id": "soundtrack:b", "kind": "soundtrack"}, None),
    ({"kind": "daily_run", "written_at": "2026-11-22"}, None), ({"kind": "private_run", "written_at": "2026-11-22"}, None)], ids=str)
def test_an_entry_of_a_kind_that_nobody_reads_is_seen_whatever_is_in_it(told, name):
    store = store_with(music())
    store.save_run_record("withdrawn:b", told)
    taken = withdrawn.checked(store)
    assert taken.unread == ({name} if name else set()) and taken.tracks == {"1000001"}


def test_every_program_writes_the_name_into_its_record_so_that_none_is_taken_for_a_take_down():
    root, direct = Path(withdrawn.__file__).parents[2], set()
    for path in (path for folder in ("src", "scripts") for path in (root / folder).rglob("*.py")):
        for call in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute) and call.func.attr in ("save_run_record", "create_run_record"):
                told = call.args[1]
                named = isinstance(told, ast.Dict) and any(isinstance(key, ast.Constant) and key.value == "run_id" for key in told.keys)
                if ast.unparse(call.func.value) != "run_record" and not named:
                    direct.add((path.name, ast.unparse(told).split("(")[0]))
    # A new writer uses run_record.write_run_record or create_run_record, which set the name. These pass on a record that has it, or set it.
    assert direct == {("state_store.py", "document"), ("own_group.py", "document"), ("private_run.py", "document"), ("parts.py", "new"),
                      ("run_record.py", "_stored_document"), ("withdrawn.py", "_entry"), ("withdrawn.py", "_count")}
    store = store_with(music())
    for write in (run_record.write_run_record, run_record.create_run_record):
        assert write(store, f"of_a_new_kind:{write.__name__}", {"kind": "of_a_new_kind", "at": NIGHT})
    assert not withdrawn.checked(store).unread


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
    for key in ("withdrawn:a", "withdrawn:b"):
        put(store, key, music())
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
    assert withdrawn.undo(store, names[1], by="the owner") and withdrawn.checked(store).name(*SAME_MAKER) and not withdrawn.checked(store).pages
    assert withdrawn.undo(store, names[0], by="the owner") and not withdrawn.checked(store).makers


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
    assert withdrawn.undo(store, "withdrawn:a", by="the owner")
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
        assert withdrawn.undo(store, "withdrawn:a", by="the owner") and not withdrawn.undo(store, "withdrawn:a", by="the owner")
        assert not withdrawn.checked(store).name(*SAME_NIGHT)
    kept = store.load_run_record("withdrawn:a")
    store.save_run_record("withdrawn:a", {**kept, "track": COMMONS})  # changed by another hand than the writer: it wins too
    assert withdrawn.checked(store).name(*SAME_NIGHT)


def test_an_undo_that_is_lost_is_trouble_and_never_a_quiet_return():
    store = store_with()
    keep(store)
    withdrawn.undo(store, "withdrawn:a", by="the owner")
    store.delete_run_record("withdrawn:a" + withdrawn.UNDONE_END)
    assert reason_of(store) == "take_downs_missing"


@pytest.mark.parametrize("key", ["withdrawn:none", withdrawn.COUNT_ID, "withdrawn:a:undone"])
def test_only_a_take_down_can_be_undone(key):
    store = store_with()
    keep(store)
    withdrawn.undo(store, "withdrawn:a", by="the owner")
    before = dict(store._run_records)
    assert not withdrawn.undo(store, key, by="the owner") and store._run_records == before


def test_a_take_down_that_the_writer_did_not_write_can_be_undone_and_its_twin_stays():
    store = store_with(music(), music())
    assert withdrawn.undo(store, "withdrawn:0", by="the owner")
    assert withdrawn.checked(store).name(*SAME_NIGHT)
    assert withdrawn.undo(store, "withdrawn:1", by="the owner") and not withdrawn.checked(store).name(*SAME_NIGHT)


def test_an_entry_of_an_unknown_kind_is_undone_by_its_name_with_who_and_when_and_every_other_entry_stays_as_it_is():
    told = {"kind": "music_withdrawm", "date": NIGHT}
    store = store_with(music(track=COMMONS, names="track"), told, told)  # twins: the same words under two names
    assert withdrawn.checked(store).unread == {"withdrawn:1", "withdrawn:2"}
    before = {key: copy.deepcopy(value) for key, value in store._run_records.items() if key != withdrawn.COUNT_ID}
    assert withdrawn.undo(store, "withdrawn:1", by="the owner") and not withdrawn.undo(store, "withdrawn:1", by="the owner")
    entry = store.load_run_record("withdrawn:1:undone")
    assert entry["entry"] == "withdrawn:1" and entry["by"] == "the owner" and entry["at"] and entry["kind"] == withdrawn.UNDONE_KIND
    assert {key: store.load_run_record(key) for key in before} == before
    taken = withdrawn.checked(store)
    assert taken.unread == {"withdrawn:2"} and taken.tracks == {withdrawn._track_key(COMMONS)}
    put(store, "withdrawn:1", {**told, "date": OTHER_NIGHT})  # changed since: nobody has looked at this one
    assert withdrawn.checked(store).unread == {"withdrawn:1", "withdrawn:2"}


# An entry counts, and can be undone, only under its own name. Any other was made by hand, and is mended by hand.


@pytest.mark.parametrize("held", [{}, {"run_id": "withdrawn:typo"}, {"run_id": "withdrawn:0"}], ids=["no name", "a name that is not there", "another entry's name"])
@pytest.mark.parametrize("told", [{"kind": "page_withdraw", "date": NIGHT}, {"kind": "music_withdrawn", "names": "photograph"}, music(names="night", date=OTHER_NIGHT)],
                         ids=["an unknown kind", "names nothing", "a whole one"])
@pytest.mark.parametrize("first", [True, False], ids=["before the first count", "after it"])
def test_an_entry_without_its_own_name_is_answered_but_never_counted_written_or_undone_until_a_person_mends_it(first, told, held):
    store = store_with(music())
    if first:
        store.delete_run_record(withdrawn.COUNT_ID)
    store.save_run_record("withdrawn:x", {**told, **held})
    assert withdrawn.first_count(store) == (1 if first else None)
    before = copy.deepcopy(store._run_records)
    taken = withdrawn.checked(store)
    assert "unnamed" in taken.unread | taken.nameless or OTHER_NIGHT in taken.nights
    assert not withdrawn.undo(store, "withdrawn:x", by="the owner") and store._run_records == before
    if told["kind"] == withdrawn.KIND:  # the same words through the writer are an entry of their own
        assert withdrawn.take_down(store, "withdrawn:x", told) == "withdrawn:x:2" and withdrawn.undo(store, "withdrawn:x:2", by="the owner")
        assert store.load_run_record("withdrawn:x") == before["withdrawn:x"]
    withdrawn.checked(store)
    for mend in (lambda: put(store, "withdrawn:x", {**told, "run_id": "withdrawn:x"}), lambda: withdrawn.undo(store, "withdrawn:x", by="the owner")):
        mend()
        taken = withdrawn.checked(store)
        assert "unnamed" not in taken.unread | taken.nameless
    assert not taken.unread and not taken.nameless and taken.nights == {NIGHT}


def test_the_end_of_the_stop_needs_no_more_than_that_the_entry_made_by_hand_is_deleted():
    store = store_with(music())
    store.save_run_record("by-request-7", {"run_id": "withdrawn:typo", "kind": "page_withdrawn"})
    assert withdrawn.checked(store).nameless == {"unnamed"}
    store.delete_run_record("by-request-7")
    assert not withdrawn.checked(store).nameless


def test_an_undo_never_takes_the_place_of_anything_but_an_earlier_undo():
    store = store_with(music())
    for there in ({**music(), "run_id": "withdrawn:0:undone"}, {"kind": withdrawn.UNDONE_KIND}):
        store.save_run_record("withdrawn:0:undone", there)
        assert not withdrawn.undo(store, "withdrawn:0", by="the owner") and store.load_run_record("withdrawn:0:undone") == there


@pytest.mark.parametrize("held", [{"run_id": "withdrawn:a"}, {}], ids=["its own name", "no name"])
@pytest.mark.parametrize("named", [True, False])
def test_the_writer_and_the_reader_agree_whether_an_undo_names_its_entry(named, held):
    store, told = store_with(), {**music(), **held}
    store.save_run_record("withdrawn:a", told)
    put(store, "withdrawn:a:undone", {"kind": withdrawn.UNDONE_KIND, "undoes": withdrawn._mark(told), **({"entry": "withdrawn:a"} if named else {})})
    stands = not (named and held)
    assert withdrawn.checked(store).name(*SAME_NIGHT) is stands is (withdrawn.standing(store, "withdrawn:a") is not None)


def test_an_undo_that_dies_at_a_write_is_trouble_and_can_be_made_again():
    for dies_at in (withdrawn.COUNT_ID, "withdrawn:0:undone"):
        store = store_with(music())

        def save(key, record):
            if key == dies_at:
                raise OSError("private text")
            InMemoryStateStore.save_run_record(store, key, record)

        store.save_run_record = save
        with pytest.raises(withdrawn.Unsure):
            withdrawn.undo(store, "withdrawn:0", by="the owner")
        del store.save_run_record
        withdrawn.undo(store, "withdrawn:0", by="the owner")
        assert not withdrawn.checked(store).nights and count_of(store) == 2


def test_a_reading_asks_by_name_only_for_the_entries_that_are_not_counted_yet():
    store, asked = store_with(music(), music()), []
    load = store.load_run_record
    store.load_run_record = lambda key: asked.append(key) or load(key)
    put(store, "withdrawn:a", music())
    for expected in ([withdrawn.COUNT_ID, "withdrawn:a"], [withdrawn.COUNT_ID]):
        withdrawn.checked(store)
        assert asked == expected
        asked.clear()


def test_a_caller_that_needs_no_count_stops_for_an_entry_that_names_nothing_too():
    for told in ({"kind": "of_a_new_kind"}, music(names="photograph")):
        with pytest.raises(withdrawn.Unsure, match="take_down_without_a_name"):
            withdrawn.checked(store_with(told), count_needed=False)


@pytest.mark.parametrize("count", [{"kind": withdrawn.COUNT_KIND, "count": 1}, {"kind": "spoilt"}, {"at": NIGHT}], ids=str)
def test_an_undo_refuses_an_unknown_name_and_the_count_s_own_record_even_a_spoilt_one(count):
    store = store_with(music())
    store.save_run_record(withdrawn.COUNT_ID, count)
    before = copy.deepcopy(store._run_records)
    assert not withdrawn.undo(store, withdrawn.COUNT_ID, by="the owner") and not withdrawn.undo(store, "by-request-7", by="the owner")
    assert store._run_records == before


@pytest.mark.parametrize("value", [["x"], {"x": 1}], ids=["a list", "a dict"])
@pytest.mark.parametrize("name", ["run_id", "kind", "names", "date", "track", "maker", "source", "entry", "undoes", "at"])
@pytest.mark.parametrize("kind", [*withdrawn.LISTED, "of_a_new_kind"])
def test_a_list_or_a_dict_in_the_place_of_a_text_holds_up_no_take_down(kind, name, value):
    store = store_with(music(), {"kind": kind, "run_id": "withdrawn:1", name: value})
    for count_needed in (True, False):
        try:
            assert withdrawn.checked(store, count_needed).name(*SAME_NIGHT)
        except withdrawn.Unsure as stop:
            assert not count_needed and stop.reason == "take_down_without_a_name"
    counted = name != "run_id" and (kind != withdrawn.UNDONE_KIND or name == "kind")
    assert withdrawn.undo(store, "withdrawn:1", by="the owner") is counted
    assert withdrawn.checked(store).name(*SAME_NIGHT)


def test_a_list_among_the_counted_names_is_a_name_that_is_not_there():
    store = store_with(music())
    store.save_run_record(withdrawn.COUNT_ID, {"kind": withdrawn.COUNT_KIND, "ids": [["x"]]})
    assert reason_of(store) == "take_downs_missing"


@pytest.mark.parametrize("key", ["soundtrack:a", "withdrawn:a"])
def test_an_undo_says_who_and_takes_nothing_but_an_entry_of_this_list(key):
    store = store_with()
    keep(store)
    store.save_run_record("soundtrack:a", {"kind": "soundtrack"})
    before = copy.deepcopy(store._run_records)
    if key == "withdrawn:a":
        with pytest.raises(ValueError):
            withdrawn.undo(store, key, by=" ")
    else:
        assert not withdrawn.undo(store, key, by="the owner")
    assert store._run_records == before


def test_a_count_that_cannot_be_stored_holds_up_no_take_down():
    store = store_with()
    put(store, "withdrawn:a", music())
    store.save_run_record = lambda *a: (_ for _ in ()).throw(OSError("private text"))
    assert withdrawn.checked(store).name(*SAME_NIGHT)


def test_the_count_and_the_take_downs_are_never_pruned_and_are_read_past_many_newer_records():
    store = store_with(music())
    keep(store, "withdrawn:b", names="night", date=OTHER_NIGHT)
    withdrawn.undo(store, "withdrawn:b", by="the owner")
    for number in range(700):
        run_record.write_run_record(store, f"daily_run:{number}", {"kind": "daily_run", "written_at": "2020-01-01T00:00:00+00:00"})
    assert withdrawn.checked(store).name(*SAME_NIGHT)
    assert run_record.prune_run_records(store) == 700
    assert withdrawn.checked(store).nights == {NIGHT}


def test_a_count_survives_the_real_store_s_own_coding():
    store = FirestoreStateStore(client=_RecordingFirestoreClient(), project_id="test-proj", canonical_only=True)
    put(store, "withdrawn:a", music())
    assert withdrawn.first_count(store) == 1 and withdrawn.checked(store).name(*SAME_NIGHT)
    assert withdrawn.undo(store, "withdrawn:a", by="the owner") and not withdrawn.checked(store).nights
    keep(store)
    assert withdrawn.checked(store).nights == {NIGHT} and count_of(store) == 2
