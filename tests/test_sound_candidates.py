"""The private part of a night that holds every candidate: what is in it, who may see it, how it is removed. Fakes only."""
from __future__ import annotations

import json
import logging
import sys
import time

import pytest

from scripts import choose_music as cm
from scripts import replay_music_choice as rp
from scripts.build_music_catalogue import FirestoreStore
from src.sound import candidates, catalogue, choice
from src.state_store import FirestoreStateStore, InMemoryStateStore
from src.zeitgeist import run_record
from tests.test_choose_music import DAY, Bytes, FakeJamendo, Pushed, deps_for, good, night, reason, record, seed
from tests.test_firestore_store import _RecordingFirestoreClient
from tests.test_replay_music_choice import D1, D2, deps, firestore, fresh, many, replay
from tests.test_sound_choice import reading, reply
from tests.test_sound_join_wiring import files_of, listening_root

ONE_DOCUMENT = 1024 * 1024


@pytest.fixture(autouse=True)
def the_output_is_on_again_after_each_test():
    # A night that ends as timeout leaves the output and the logging off until its program ends.
    shown = sys.stdout, sys.stderr
    yield
    sys.stdout, sys.stderr = shown
    logging.disable(logging.NOTSET)


def part_of(made, record_id=None):
    return candidates.load(made.candidate_store, record_id or cm.run_id(DAY))


def offered(made):
    """The titles of call 2's prompt, in the order they were offered."""
    day = json.loads(made.raw_client.prompts[1].split("as JSON:\n")[-1])
    return [(item["n"], item["title"]) for item in day["titles"]]


def entry(title, *numbers):
    return {"title": title, "tracks": [{"id": number, "maker_id": "9", "seconds": 200} for number in numbers]}


# 1. what the part holds

def test_a_row_tells_the_number_the_title_the_order_how_far_it_came_and_the_check_that_refused_it():
    titles = [entry("Low Tide", "1"), entry("Last Bus", "2", "3", "4"), entry("First Snow", "5"), entry("Open Door", "6", "7"),
              entry("Still Here", "8")]
    told = {"titles_named": ["Last Bus", "Open Door", "First Snow"], "track_id": "6",
            "candidates": [{"title": "Last Bus", "track_id": "3"}, {"title": "Open Door", "track_id": "6"}]}
    rows = candidates.rows(titles, {"2": "gone", "3": None, "6": None, "5": "track_recent"}, told)
    assert [(row["n"], row["title"], row["track"], row["got"], row["why"]) for row in rows] == [
        (1, "Low Tide", "1", "found", None),
        (2, "Last Bus", "2", "named", "gone"), (2, "Last Bus", "3", "last_three", None), (2, "Last Bus", "4", "named", None),
        (3, "First Snow", "5", "named", "track_recent"),
        (4, "Open Door", "6", "chosen", None), (4, "Open Door", "7", "named", None),
        (5, "Still Here", "8", "found", None)]


def test_a_night_keeps_every_title_it_was_offered_in_order_and_the_one_that_was_chosen(tmp_path):
    line, store, made, push = night(tmp_path, deps={"script": good(named=(2, 4))})
    part = part_of(made)
    assert [(row["n"], row["title"]) for row in part["rows"]] == offered(made) and len(part["rows"]) == 6
    assert [row["got"] for row in part["rows"]] == ["found", "chosen", "found", "last_three", "found", "found"]
    assert part["rows"][1]["track"] == record(store)["track_id"]
    assert (part["date"], part["reason"], part["titles_shown"]) == (DAY, "chosen", 6)


@pytest.mark.parametrize("script, jam, ended, got, why", [
    ([reply(reading()), reply({"titles": []})], None, "no_title_fits", "found", None),
    ([reply(reading()), reply({"titles": [1]}), reply({"pick": None, "why": "no"})], None, "none_fits", "last_three", None),
    ([reply(reading()), reply({"titles": [1]})], FakeJamendo(stream=False), "none_passed_checks", "named", "no_stream"),
    ([reply(reading()), RuntimeError("down")], None, "call_failed", "found", None),
])
def test_a_night_without_a_piece_keeps_how_far_its_titles_came_with_the_codes_there_are(tmp_path, script, jam, ended, got, why):
    line, store, made, push = night(tmp_path, deps={"script": list(script), "jam": jam})
    part = part_of(made)
    assert reason(line) == part["reason"] == ended
    assert (part["rows"][0]["got"], part["rows"][0]["why"]) == (got, why)
    assert {row["got"] for row in part["rows"][1:]} == {"found"}


def test_when_the_source_does_not_answer_the_track_that_was_asked_for_says_so(tmp_path):
    class Down(FakeJamendo):
        def live_track(self, track_id):
            raise cm.jamendo_api.JamendoError("down")
    line, store, made, push = night(tmp_path, deps={"jam": Down()})
    assert reason(line) == "jamendo_unreachable" and part_of(made)["rows"][0]["why"] == "jamendo_unreachable"


def test_a_night_that_ends_before_the_titles_are_found_has_no_part(tmp_path):
    line, store, made, push = night(tmp_path, deps={"script": [reply(reading(kind="none", posts=[], quotes=[]))]})
    assert reason(line) == "nothing_unsaid" and made.candidate_store.data == {}


def test_no_recording_and_no_maker_is_in_the_part(tmp_path):
    line, store, made, push = night(tmp_path)
    blob = made.candidate_store.get(cm.run_id(DAY)).decode()
    assert "http" not in blob and "stream" not in blob and "Maker" not in blob and "loudness" not in blob
    assert set(json.loads(blob)["rows"][0]) == {"n", "title", "track", "got", "why"}


# 2. who may see it

def test_no_public_file_line_log_push_or_page_holds_a_title_that_was_not_chosen(tmp_path, monkeypatch, capsys, caplog):
    monkeypatch.setenv("ZEITGEIST_LISTEN_PAGE", "1")
    caplog.set_level(logging.DEBUG)
    store = InMemoryStateStore()
    seed(store, word="Lantern")
    root = listening_root(tmp_path, store)
    made, factory = deps_for(good(named=(1, 2, 3)))
    push = Pushed()
    line = cm.run_night(DAY, store, factory, root=root, push=push, join=cm.join_for(store, root))
    rows = part_of(made)["rows"]
    chosen = [row["title"] for row in rows if row["got"] == "chosen"]
    others = [row["title"] for row in rows if row["got"] != "chosen"]
    assert reason(line) == "chosen" and len(chosen) == 1 and len(others) == 5 and len(push.calls) == 2
    printed = capsys.readouterr()
    public = b" ".join(files_of(root).values()).decode("utf-8", "replace") + line + str(push.calls) + printed.out + printed.err + caplog.text
    assert chosen[0] in public and (root / f"data/listen/{DAY}.json").is_file()
    assert not [title for title in others if title in public]


def test_the_step_itself_prints_and_logs_nothing_also_where_nobody_has_turned_the_output_off(tmp_path, capsys, caplog):
    caplog.set_level(logging.DEBUG)
    line, store, made, push = night(tmp_path)
    seen = cm.Remembering(FakeJamendo())
    seen.found([entry("Low Tide", "1")])
    state = firestore()
    cm.keep_candidates(state, cm.Deps(*[None] * 7, candidate_store=cm.candidate_store(state)), "soundtrack:x", record(store), seen)
    assert candidates.load(cm.candidate_store(state), "soundtrack:x")["rows"][0]["title"] == "Low Tide"
    printed = capsys.readouterr()
    assert printed.out + printed.err + caplog.text == ""


def test_the_replay_command_prints_no_title(monkeypatch, capsys):
    store = firestore()
    seed(store, D1)
    made = deps(good())
    monkeypatch.setattr(rp, "_store", lambda: store)
    monkeypatch.setattr(rp.night, "real_deps", lambda store: made)
    rp.main(["run", "--max-usd", "1", D1])
    printed = capsys.readouterr()
    assert len(part_of(made, rp.replay_id(D1))["rows"]) == 6 and "Quiet Harbour" not in printed.out + printed.err


def test_the_part_is_no_run_record_so_no_reader_of_the_run_records_meets_it():
    client = _RecordingFirestoreClient()
    state = FirestoreStateStore(client=client, project_id="test-proj", canonical_only=True)
    parts = cm.candidate_store(state)
    candidates.save(parts, cm.run_id(DAY), {"date": DAY, "reason": "chosen"}, [])
    assert isinstance(parts, FirestoreStore) and state.load_run_records() == []
    assert list(client.docs) == [f"soundtrack_candidates/{cm.run_id(DAY)}"]


# 3. it fits one document of the store

@pytest.mark.parametrize("letter, most", [("a", 250_000), (chr(0x0E01), 500_000), (chr(0x1F3B5), 650_000)])
def test_three_hundred_of_the_longest_titles_with_every_track_that_is_looked_at_fit_one_document(letter, most):
    title = "abc" + letter * (catalogue.MAX_TITLE - 3)
    titles = [entry(title, *(str(10_000_000 + 10 * n + k) for k in range(choice.MAX_TRACKS_PER_TITLE + 3))) for n in range(300)]
    judged = {str(10_000_000 + 10 * n): "jamendo_unreachable" for n in range(300)}
    parts = Bytes()
    candidates.save(parts, "soundtrack:x", {"date": DAY, "reason": "chosen"}, candidates.rows(titles, judged, {}))
    size = len(parts.get("soundtrack:x"))
    print("PART_BYTES", ascii(letter), size)
    assert len(candidates.load(parts, "soundtrack:x")["rows"]) == 300 * choice.MAX_TRACKS_PER_TITLE
    assert size < most < ONE_DOCUMENT


# 4. its removal

@pytest.fixture
def three_parts():
    """The real store of the parts on a recording client: two nights and a replayed one, beside a night's own record."""
    state = firestore()
    run_record.write_run_record(state, cm.run_id(DAY), {"kind": "soundtrack", "date": DAY, "held_usd": ["0.1"]})
    parts = cm.candidate_store(state)
    for key, numbers in ((cm.run_id(DAY), "12"), (cm.run_id("2026-12-18"), "23"), (rp.replay_id(D1), "24")):
        rows = candidates.rows([entry(f"Title {number}", number) for number in numbers], {}, {})
        candidates.save(parts, key, {"date": DAY, "reason": "chosen"}, rows)
    return state, parts


def test_all_parts_are_removed_at_once_the_night_s_own_record_stays_and_a_second_time_does_nothing(three_parts):
    state, parts = three_parts
    assert candidates.remove(parts) == 3 and parts.keys() == []
    assert candidates.remove(parts) == 0
    assert state.load_run_record(cm.run_id(DAY))["held_usd"] == ["0.1"]


def test_one_track_number_is_removed_from_every_part_with_its_title_and_a_second_time_does_nothing(three_parts):
    state, parts = three_parts
    assert candidates.remove(parts, "2") == 3
    left = {key: [(row["track"], row["title"]) for row in candidates.load(parts, key)["rows"]] for key in parts.keys()}
    assert left == {cm.run_id(DAY): [("1", "Title 1")], cm.run_id("2026-12-18"): [("3", "Title 3")], rp.replay_id(D1): [("4", "Title 4")]}
    assert candidates.remove(parts, "2") == 0 and candidates.remove(parts, 3) == 1


def test_one_part_can_be_deleted_alone(three_parts):
    state, parts = three_parts
    parts.delete(cm.run_id(DAY))
    assert sorted(parts.keys()) == [cm.run_id("2026-12-18"), rp.replay_id(D1)] and candidates.load(parts, cm.run_id(DAY)) is None


def test_a_removal_that_the_store_refuses_is_not_silent():
    class Refuses(Bytes):
        def delete(self, key):
            raise OSError("down")
    parts = Refuses()
    candidates.save(parts, "soundtrack:x", {"date": DAY}, [])
    with pytest.raises(OSError):
        candidates.remove(parts)


def test_a_night_during_which_all_of_the_source_is_taken_down_keeps_no_candidates(tmp_path):
    store = InMemoryStateStore()
    seed(store)
    made, factory = deps_for()
    answer = made.raw_client.generate_content

    def taken_down_at_call_3(**kwargs):
        if len(made.raw_client.prompts) == 2:
            store.save_run_record(cm.JAMENDO_WITHDRAWN, {"kind": "all_jamendo_withdrawn"})
        return answer(**kwargs)

    made.raw_client.generate_content = taken_down_at_call_3
    line = cm.run_night(DAY, store, factory, root=tmp_path, push=Pushed())
    assert reason(line) == "source_withdrawn" and made.candidate_store.data == {}


# 5. a fault in it costs the part only

class Raises(Bytes):
    def put(self, key, blob):
        raise RuntimeError(f"a title is in here: {blob[:200]}")


class Hangs(Bytes):
    def put(self, key, blob):
        time.sleep(3)


class Exits(Bytes):
    def put(self, key, blob):
        raise SystemExit(7)


def settled(stored):
    return {name: value for name, value in stored.items() if name != "written_at"}


@pytest.mark.parametrize("broken", [Raises, Hangs, Exits, None, "no such attribute", "rows"])
def test_a_fault_while_the_part_is_written_changes_nothing_of_the_night_and_pays_nothing_twice(broken, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(cm, "WRITE_SECONDS", 0.3)
    (tmp_path / "good").mkdir()
    (tmp_path / "bad").mkdir()
    wanted, good_store, _, good_push = night(tmp_path / "good")
    store = InMemoryStateStore()
    seed(store)
    made, factory = deps_for()
    if broken == "rows":
        monkeypatch.setattr(candidates, "rows", lambda *a: 1 / 0)
    elif broken == "no such attribute":
        del made.candidate_store
    else:
        made.candidate_store = broken and broken()
    push = Pushed()
    line = cm.run_night(DAY, store, factory, root=tmp_path / "bad", push=push)
    assert line == wanted and push.calls == good_push.calls and settled(record(store)) == settled(record(good_store))
    assert files_of(tmp_path / "bad") == files_of(tmp_path / "good")
    printed = capsys.readouterr()
    assert printed.out + printed.err == ""
    again, factory = deps_for()
    assert reason(cm.run_night(DAY, store, factory, root=tmp_path / "bad", push=push)) == "already_tried"
    assert again.raw_client.prompts == []


@pytest.mark.parametrize("broken", [Raises, Hangs, Exits])
def test_a_fault_while_the_replay_writes_the_part_changes_no_count_and_the_night_is_not_paid_again(broken, monkeypatch):
    monkeypatch.setattr(cm, "WRITE_SECONDS", 0.3)
    store, made = fresh(D1), deps(good())
    made.candidate_store = broken()
    assert replay(store, made, [D1]) == {"nights": 1, "calls": 3, "stopped": 0}
    assert store.load_run_record(rp.replay_id(D1))["reason"] == "chosen"
    again = deps(good())
    assert replay(store, again, [D1])["nights"] == 0 and again.raw_client.prompts == []


def test_the_part_is_written_after_the_night_s_reason_is_stored(tmp_path):
    store = InMemoryStateStore()
    seen = []

    class Looks(Bytes):
        def put(self, key, blob):
            seen.append(record(store)["reason"])
    seed(store)
    made, factory = deps_for()
    made.candidate_store = Looks()
    cm.run_night(DAY, store, factory, root=tmp_path, push=Pushed())
    assert seen == ["chosen"]


def test_a_night_whose_time_runs_out_in_a_call_keeps_the_titles_it_had_found(tmp_path):
    store = InMemoryStateStore()
    seed(store)
    made, factory = deps_for()
    answer = made.raw_client.generate_content

    def slow_at_call_2(**kwargs):
        if len(made.raw_client.prompts) == 1:
            time.sleep(3)
        return answer(**kwargs)

    made.raw_client.generate_content = slow_at_call_2
    line = cm.run_night(DAY, store, factory, root=tmp_path, push=Pushed(), total_seconds=1)
    part = part_of(made)
    assert reason(line) == part["reason"] == "timeout" and {row["got"] for row in part["rows"]} == {"found"}


# 6. the replay

def test_the_replay_writes_the_same_part_as_the_night(tmp_path):
    line, store, made, push = night(tmp_path, deps={"script": good(named=(2, 4))})
    replayed = deps(good(named=(2, 4)))
    replay(fresh(D1), replayed, [D1])
    one, other = part_of(made), part_of(replayed, rp.replay_id(D1))
    assert one["rows"] == other["rows"] and {*one} == {*other} and other["date"] == D1


def test_forgetting_a_replayed_night_takes_its_part_along_and_leaves_the_others():
    store, made = fresh(D1, D2), many(good() + good(named=(2,)))
    replay(store, made, [D1, D2])
    assert len(made.candidate_store.keys()) == 2
    assert rp.forget(store, [D1], made.candidate_store) == 1
    assert made.candidate_store.keys() == [rp.replay_id(D2)]


def test_the_forget_command_takes_the_part_from_the_real_collection(monkeypatch, capsys):
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    store = firestore()
    seed(store, D1)
    made = deps(good())
    made.candidate_store = cm.candidate_store(store)
    replay(store, made, [D1])
    assert len(part_of(made, rp.replay_id(D1))["rows"]) == 6
    monkeypatch.setattr(rp, "_store", lambda: store)
    assert rp.main(["forget"]) == 0 and made.candidate_store.keys() == []


# 7. the nights before this part existed

def test_a_night_without_the_part_stays_readable():
    store, made = fresh(D1), deps(good())
    replay(store, made, [D1])
    made.candidate_store.delete(rp.replay_id(D1))
    assert part_of(made, rp.replay_id(D1)) is None and candidates.remove(made.candidate_store) == 0
    assert rp.export_rows(store)[0]["reason"] == "chosen" and rp.report(store, [D1]) == (1, 1, {})
    assert rp.forget(store, None, made.candidate_store) == 1


# 8. switched off

@pytest.mark.parametrize("value", [None, "0", ""])
def test_with_the_job_switched_off_no_store_is_asked_for_and_nothing_is_written(value, monkeypatch, capsys):
    monkeypatch.delenv(cm.SWITCH, raising=False)
    if value is not None:
        monkeypatch.setenv(cm.SWITCH, value)
    monkeypatch.setattr("src.state_store.get_state_store", lambda **kwargs: pytest.fail("a store was asked for"))
    monkeypatch.setattr(candidates, "save", lambda *a: pytest.fail("a part was written"))
    assert cm.main([]) == 0 and capsys.readouterr().out == ""
