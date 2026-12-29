"""The replay of the choice by measure: its own records, lock and money, the night's own code, nothing published. Fakes only."""
from __future__ import annotations

import dataclasses
import datetime
import json
from decimal import Decimal

import pytest

from scripts import choose_music as cm
from scripts import replay_by_measure as rm
from scripts import replay_music_choice as old
from src.sound import candidates, limits, measured_night, parts, roles, withdrawn
from src.state_store import InMemoryStateStore
from src.zeitgeist import run_record
from src.zeitgeist.spend_guard import SpendBlocked
from tests.test_choose_music import LedgerGuard, seed
from tests.test_replay_music_choice import firestore
from tests.test_sound_choice import reply
from tests.test_sound_measured_run import Receipts, measured_fakes, stored_list, write_feed
from tests.test_sound_roles import Model

TODAY = datetime.date(2026, 12, 19)
NOON = datetime.datetime(2026, 12, 19, 12, tzinfo=cm.NEW_YORK)
D1, D2, D3 = "2026-12-05", "2026-12-06", "2026-12-07"
POSTS = {D1: "They counted the last coins at noon.", D2: "The river came up to the second step.", D3: "Nobody here slept before the rain."}


REAL_READING = old.month_reading


@pytest.fixture(autouse=True)
def three_nights(monkeypatch, tmp_path):
    """Three stored editions that share no post, and the month's ceiling out of the way: it has tests of its own."""
    feed = tmp_path / "pulse_feed.json"
    write_feed(feed, *((day, f"Word{n}", "x") for n, day in enumerate(POSTS)))
    monkeypatch.setattr(cm, "FEED", feed)
    read = cm.read_edition
    monkeypatch.setattr(cm, "read_edition", lambda store, day: dataclasses.replace(read(store, day), post_ids=(day,)))
    monkeypatch.setattr(old, "month_reading", lambda guard, today: (Decimal("1"), Decimal("30.00")))


def filled(store=None):
    store = store or InMemoryStateStore()
    for day, post in POSTS.items():
        seed(store, day, posts=[post])
    return store


def fakes(model=None, price="0.02", clean=True, **more):
    raw = model or Model(readers=[lambda prompt: {str(n): {"night": "none"} for n in range(1, 30)}] * 60)
    raw.count_tokens = None
    return measured_fakes(raw=raw, guard=LedgerGuard(*[price] * 80, clean=clean), store=stored_list(str(TODAY)), **more)[0]


def replay(store, deps, days=(D1,), cap="5.00", **more):
    return rm.run_replay(store, deps, days, max_usd=Decimal(cap), now=lambda: NOON, **more)


def test_a_night_keeps_everything_that_its_choice_was_made_from():
    store = filled()
    assert replay(store, fakes(), [D2]) == {"nights": 1, "calls": 12, "stopped": 0}
    kept = store.load_run_record(rm.replay_id(D2))
    assert kept["reason"] == "chosen" and kept["title"] and kept["chosen_by"] == "arithmetic" and kept["clean"] is True
    assert kept["search_lines"] and kept["titles_named"] and kept["nights_beside"] == [D1] and set(kept["reader_answers"]) == set(roles.READERS)
    assert kept["held_usd"] == ["0.02"] * 12 and kept["sent"] == 12 and set(kept["output_tokens"]) == {str(n) for n in range(1, 8)}
    assert kept["looks"] == 1 and set(kept["unsaid"]) == {"searcher_1", "searcher_4"} and kept["roles"]["searcher_4"] == "answered"
    assert {"passed_over", "refusals", "ranking", "roles", "track_id", "seconds", "finish_reasons"} <= set(kept)
    assert "again" not in kept and rm.export_rows(store) == [kept]


def test_a_stored_night_is_not_asked_again_and_the_next_night_gets_another_track():
    store = filled()
    replay(store, fakes(), [D1])
    before = store.load_run_record(rm.replay_id(D1))
    assert replay(store, fakes(), [D2, D1])["nights"] == 1 and store.load_run_record(rm.replay_id(D1)) == before
    second = store.load_run_record(rm.replay_id(D2))
    assert second["track_id"] != before["track_id"] and second["tracks_used_lately"] == 1


def test_again_asks_the_same_night_three_times_at_most_under_keys_of_its_own_and_with_the_same_history():
    store = filled()
    replay(store, fakes(), [D1, D2])
    first = store.load_run_record(rm.replay_id(D2))
    assert [replay(store, fakes(), [D2], again=True)["nights"] for _ in range(4)] == [1, 1, 1, 0]
    agains = [store.load_run_record(rm.replay_id(D2, n)) for n in (1, 2, 3)]
    assert [one["again"] for one in agains] == [1, 2, 3] and store.load_run_record(rm.replay_id(D2)) == first
    assert {one["tracks_used_lately"] for one in agains} == {1} and {one["track_id"] for one in agains} == {first["track_id"]}
    assert "[replay_by_measure] again=3 same_piece=3" in rm.report_lines(store, [D1, D2])


def test_the_total_is_hard_over_all_starts_and_a_night_that_cannot_finish_is_not_started():
    store = filled()
    assert replay(store, fakes(), POSTS, cap="0.35") == {"nights": 1, "calls": 8, "stopped": old.STOP_CAP}
    assert replay(store, fakes(), POSTS, cap="0.35")["stopped"] == old.STOP_CAP
    rm.forget(store)
    assert replay(store, fakes(), POSTS, cap="0.35") == {"nights": 0, "calls": 0, "stopped": old.STOP_CAP}


def test_the_two_replays_do_not_see_each_other():
    store = filled()
    run_record.write_run_record(store, old.replay_id(D1), {"kind": old.KIND, "date": D1, "reason": "chosen", "track_id": "1", "held_usd": ["2.9"]})
    run_record.write_run_record(store, old.LOCK_ID, {"kind": old.LOCK_ID, "token": "x"})
    assert replay(store, fakes(), [D2])["nights"] == 1
    assert store.load_run_record(rm.replay_id(D2))["tracks_used_lately"] == 0
    assert [row["track_id"] for row in old.export_rows(store)] == ["1"] and len(rm.export_rows(store)) == 1
    rm.forget(store)
    assert store.load_run_record(old.replay_id(D1)) and store.load_run_record(old.LOCK_ID)


def test_nothing_is_stored_as_a_night_and_nothing_is_written_in_the_repository(tmp_path, monkeypatch):
    (tmp_path / "empty").mkdir()
    monkeypatch.chdir(tmp_path / "empty")
    store = filled()
    for name in ("make_right", "build_files", "run_night"):
        monkeypatch.setattr(cm, name, lambda *a, **k: pytest.fail("a public way"))
    replay(store, fakes())
    assert store.load_run_records(kind="soundtrack", limit=50) == [] and list((tmp_path / "empty").iterdir()) == []


def test_a_lock_stops_a_second_start_and_goes_with_its_own_run():
    store = filled()
    run_record.write_run_record(store, rm.LOCK_ID, {"kind": rm.LOCK_ID, "token": "another"})
    assert replay(store, fakes()) == {"nights": 0, "calls": 0, "stopped": old.STOP_LOCKED}
    store.delete_run_record(rm.LOCK_ID)
    replay(store, fakes())
    assert store.load_run_record(rm.LOCK_ID) is None


@pytest.mark.parametrize("figure, cap, stopped", [(None, "30", old.STOP_MONTH), ("99", "30", old.STOP_MONTH), ("1", "30", 0),
                                                  ("1", None, old.STOP_MONTH), ("28", "30", old.STOP_MONTH), ("28", "40", 0)])
def test_the_month_s_ceiling_holds_here_too(monkeypatch, figure, cap, stopped):
    monkeypatch.setattr(old, "month_reading", lambda guard, today: (None if figure is None else Decimal(figure),
                                                                      None if cap is None else Decimal(cap)))
    assert replay(filled(), fakes())["stopped"] == stopped


def test_a_run_whose_installed_cap_cannot_be_read_stops_for_the_month_through_the_command(command, monkeypatch):
    monkeypatch.setattr(old, "month_reading", REAL_READING)
    command.deps.base_guard.snapshot = lambda: {"cash_exposure_usd": "1", "month": "2026-12"}
    code, out = command("run", "--max-usd", "1", D1)
    assert code == 1 and out.splitlines()[0] == f"[replay_by_measure] nights=0 calls=0 stopped={old.STOP_MONTH}"
    command.deps.base_guard.snapshot = lambda: {"cash_exposure_usd": "1", "month": "2026-12", "cash_ceiling_usd": "30.00"}
    assert command("run", "--max-usd", "1", D1)[1].startswith("[replay_by_measure] nights=1")


def test_a_ledger_that_did_not_settle_replies_that_are_cut_and_calls_that_fail_twice_stop_the_run():
    cut = reply("{", finish="MAX_TOKENS")
    assert replay(filled(), fakes(clean=False), [D2, D3]) == {"nights": 1, "calls": 12, "stopped": old.STOP_HOLD}
    assert replay(filled(), fakes(Model(readers=[cut] * 9)), [D2, D3])["stopped"] == old.STOP_CUT
    down = RuntimeError("down")
    assert replay(filled(), fakes(Model(down, [down] * 9)), POSTS)["nights"] == 2


def test_one_call_that_the_guard_refused_beside_answered_ones_does_not_stop_the_run_and_more_do():
    def silent(prompt):
        return {str(n): {"night": "none"} for n in range(1, 30)}

    refused = SpendBlocked("Shared spend ledger write outcome unknown; reconciliation required", provider_status=503)
    store = filled()
    assert replay(store, fakes(Model(readers=[silent] * 20 + [refused])), [D2, D3])["stopped"] == 0
    said = store.load_run_record(rm.replay_id(D2))["refused_calls"].values()
    assert [one["status"] for one in said] == [503] and "refused_calls" not in store.load_run_record(rm.replay_id(D3))
    for trouble in (Model(readers=[silent] * 20 + [refused] * 2), Model(refused, [refused] * 20)):
        ended = replay(filled(), fakes(trouble), [D2, D3])
        assert (ended["nights"], ended["stopped"]) == (1, old.STOP_REFUSED)


def test_the_run_stops_by_itself_before_a_new_night_when_its_minutes_are_over():
    ticks = iter([0.0, 1.0, 76 * 60.0])
    assert replay(filled(), fakes(), [D2, D3], clock=lambda: next(ticks)) == {"nights": 1, "calls": 12, "stopped": old.STOP_TIME}


def test_a_night_whose_calls_our_own_limits_refused_is_stored_and_not_run_again():
    store = filled()
    assert replay(store, fakes(price="9"), [D2])["calls"] == 0
    kept = store.load_run_record(rm.replay_id(D2))
    assert set(kept["roles"].values()) == {"call_limit", "no_titles"} and "sent" not in kept and kept["reason"] == "chosen"
    assert replay(store, fakes(), [D2])["nights"] == 0 and store.load_run_record(rm.replay_id(D2)) == kept


SPEND = {"searcher": "answered", "reader_1": "spend_refused"}


@pytest.mark.parametrize("left, runs", [
    ({"reason": "chosen", "roles": SPEND, "clean": True}, 1), ({"reason": "chosen", "roles": SPEND, "clean": True, "held_usd": ["0.04"]}, 1),
    ({"reason": "chosen", "roles": SPEND, "clean": True, "sent": 1}, 0), ({"reason": "chosen", "roles": SPEND, "clean": False}, 0),
    ({"reason": "chosen", "roles": {"searcher": "no_lines"}, "clean": True}, 0),
    ({"reason": "no_edition"}, 1), ({"reason": "source_withdrawn"}, 1), ({"reason": "started"}, 1),
    ({"reason": "started", "held_usd": ["0.04"]}, 0), ({"reason": "started", "sent": 1}, 0)])
def test_only_a_night_refused_for_spend_or_one_that_never_came_to_its_choice_may_run_again(left, runs):
    store = filled()
    run_record.write_run_record(store, rm.replay_id(D2), {"kind": rm.KIND, "date": D2, "held_usd": [], **left})
    assert replay(store, fakes(), [D2])["nights"] == runs


class ReadOnly(InMemoryStateStore):
    sealed = False

    def save_run_record(self, *a, **k):
        assert not self.sealed
        return super().save_run_record(*a, **k)

    def create_run_record(self, *a, **k):
        assert not self.sealed
        return super().create_run_record(*a, **k)


def test_offline_asks_no_model_and_writes_nothing_to_the_store():
    store = filled(ReadOnly())
    store.sealed = True
    deps = fakes()
    rows = rm.offline_rows(store, deps, [D2, D1], TODAY)
    assert [row["date"] for row in rows] == [D1, D2] and {row["reason"] for row in rows} == {"chosen"}
    assert rows[0]["track_id"] != rows[1]["track_id"] and set(rows[0]["roles"].values()) == {"no_client"}
    assert deps.raw_client.prompts == [] and deps.candidate_store.data == {}


def test_a_take_down_reaches_these_records_and_their_parts():
    store = filled()
    deps = fakes()
    replay(store, deps)
    replay(store, deps, again=True)
    track = store.load_run_record(rm.replay_id(D1))["track_id"]
    parts.clean(deps.candidate_store, store, withdrawn.TakeDowns(makers={withdrawn.folded(f"Maker {track}")}), TODAY)
    for key in (rm.replay_id(D1), rm.replay_id(D1, 1)):
        left = store.load_run_record(key)
        assert "track_id" not in left and "title" not in left and len(left["titles_named"]) == 4
        assert track not in [row["track"] for row in candidates.load(deps.candidate_store, key)["rows"]]


# a rerun of a night whose run was killed


def killed(store, day=D2, key=None):
    """A night as a killed run leaves it: started, three calls held, no seconds."""
    record = {"kind": rm.KIND, "date": day, "reason": "started", "held_usd": ["0.02"] * 3}
    run_record.write_run_record(store, key or rm.replay_id(day), record)
    return store.load_run_record(key or rm.replay_id(day))


def unfinished(store, key):
    """The same record as if its run had been killed before its end."""
    left = store.load_run_record(key)
    store.save_run_record(key, {name: value for name, value in left.items() if name != "seconds"})


@pytest.mark.parametrize("left", [
    {"reason": "chosen", "track_id": "1", "seconds": 40.0}, {"reason": "no_titles", "seconds": 12.0}, {"reason": "source_withdrawn"}])
def test_rerun_refuses_a_final_night(left):
    store = filled()
    run_record.write_run_record(store, rm.replay_id(D2), {"kind": rm.KIND, "date": D2, "held_usd": [], **left})
    before, said = store.load_run_record(rm.replay_id(D2)), []
    assert replay(store, fakes(), [D2], rerun=True, log=said.append)["nights"] == 0
    assert store.load_run_record(rm.replay_id(D2, rerun=1)) is None and store.load_run_record(rm.replay_id(D2)) == before
    assert said == [f"[replay_by_measure] rerun_refused={D2}"]


def test_rerun_refuses_a_night_that_never_ran():
    store, said = filled(), []
    assert replay(store, fakes(), [D2], rerun=True, log=said.append)["nights"] == 0 and rm.export_rows(store) == []


def test_rerun_writes_its_own_key_and_keeps_the_first_and_its_holds_in_the_total():
    store = filled()
    first, said = killed(store), []
    assert replay(store, fakes(), [D2], rerun=True, log=said.append) == {"nights": 1, "calls": 12, "stopped": 0}
    kept = store.load_run_record(rm.replay_id(D2, rerun=1))
    assert rm.replay_id(D2, rerun=1) == f"soundtrack_measured_replay:rerun1:{D2}"
    assert kept["rerun"] == 1 and kept["supersedes"] == rm.replay_id(D2) and kept["reason"] == "chosen" and "seconds" in kept
    assert store.load_run_record(rm.replay_id(D2)) == first
    assert rm._counted_by_all(store) == Decimal("0.06") + Decimal("0.14") + Decimal("0.10")  # M11's seven calls, then the panel's five
    assert said == [f"[replay_by_measure] rerun=1 supersedes={rm.replay_id(D2)}"]


def test_rerun_at_most_twice_and_only_while_the_last_is_waiting():
    store = filled()
    killed(store)
    replay(store, fakes(), [D2], rerun=True)
    assert replay(store, fakes(), [D2], rerun=True)["nights"] == 0 and store.load_run_record(rm.replay_id(D2, rerun=2)) is None
    unfinished(store, rm.replay_id(D2, rerun=1))
    assert replay(store, fakes(), [D2], rerun=True)["nights"] == 1
    assert store.load_run_record(rm.replay_id(D2, rerun=2))["supersedes"] == rm.replay_id(D2, rerun=1)
    unfinished(store, rm.replay_id(D2, rerun=2))
    assert replay(store, fakes(), [D2], rerun=True)["nights"] == 0 and store.load_run_record(rm.replay_id(D2, rerun=3)) is None


def test_rerun_chosen_counts_in_used_lately():
    store = filled()
    killed(store, D1)
    replay(store, fakes(), [D1], rerun=True)
    rerun = store.load_run_record(rm.replay_id(D1, rerun=1))
    replay(store, fakes(), [D2])
    second = store.load_run_record(rm.replay_id(D2))
    assert second["tracks_used_lately"] == 1 and second["track_id"] != rerun["track_id"]


@pytest.mark.parametrize("minutes, runs", [(96, 1), (94, 0)])
def test_rerun_takes_only_a_lock_older_than_the_job(minutes, runs):
    store = filled()
    killed(store)
    written = (NOON - datetime.timedelta(minutes=minutes)).astimezone(datetime.timezone.utc).isoformat()
    run_record.write_run_record(store, rm.LOCK_ID, {"kind": rm.LOCK_ID, "token": "dead", "written_at": written})
    assert replay(store, fakes(), [D2])["stopped"] == old.STOP_LOCKED
    said = []
    ended = replay(store, fakes(), [D2], rerun=True, log=said.append)
    assert ended["nights"] == runs and ended["stopped"] == (0 if runs else old.STOP_LOCKED)
    assert said[:1] == (["[replay_by_measure] took_a_lock_older_than_the_job=1"] if runs else [])
    assert (store.load_run_record(rm.LOCK_ID) is None) == bool(runs)


def test_again_after_a_rerun_compares_with_the_rerun():
    store = filled()
    killed(store)
    replay(store, fakes(), [D2], rerun=True)
    replay(store, fakes(), [D2], again=True)
    assert "[replay_by_measure] again=1 same_piece=1" in rm.report_lines(store, [D2])


def test_a_plain_run_does_not_pick_again_a_night_that_a_rerun_picked():
    store = filled()
    killed(store)
    store.save_run_record(rm.replay_id(D2), {**store.load_run_record(rm.replay_id(D2)), "held_usd": []})
    first = store.load_run_record(rm.replay_id(D2))
    assert replay(store, fakes(), [D2], rerun=True)["nights"] == 1
    rerun = store.load_run_record(rm.replay_id(D2, rerun=1))
    assert replay(store, fakes(), [D2]) == {"nights": 0, "calls": 0, "stopped": 0}
    assert store.load_run_record(rm.replay_id(D2)) == first and store.load_run_record(rm.replay_id(D2, rerun=1)) == rerun
    assert rm.night_record(store, D2) == rerun


@pytest.mark.parametrize("places", [None, 1])
def test_a_waiting_night_and_its_rerun_take_one_place_in_history_and_again_records_none(monkeypatch, places):
    store = filled()
    killed(store, D1)
    replay(store, fakes(), [D1], rerun=True)
    picked = store.load_run_record(rm.replay_id(D1, rerun=1))["track_id"]
    run_record.write_run_record(store, rm.replay_id(D1, 1), {"kind": rm.KIND, "date": D1, "again": 1, "reason": "chosen",
                                                             "track_id": "another", "seconds": 30.0, "held_usd": []})
    if places:
        monkeypatch.setattr(measured_night, "EDITIONS", places)
    replay(store, fakes(), [D2])
    second = store.load_run_record(rm.replay_id(D2))
    assert second["tracks_used_lately"] == 1 and second["track_id"] != picked


def test_rerun_is_refused_when_the_plain_night_became_final_while_a_rerun_waits():
    store = filled()
    killed(store)
    killed(store, key=rm.replay_id(D2, rerun=1))
    run_record.write_run_record(store, rm.replay_id(D2), {"kind": rm.KIND, "date": D2, "reason": "source_withdrawn", "held_usd": []})
    assert replay(store, fakes(), [D2], rerun=True)["nights"] == 0 and store.load_run_record(rm.replay_id(D2, rerun=2)) is None


def test_the_command_warns_when_every_night_of_a_rerun_was_refused(command):
    code, out = command("run", "--max-usd", "1", "--rerun", D1)
    assert code == 0 and f"[replay_by_measure] rerun_refused={D1}" in out
    assert "::warning::" in out.splitlines()[-1]


def test_night_record_gives_a_final_night_else_its_newest_final_rerun_else_the_waiting_night():
    store = InMemoryStateStore()
    assert rm.night_record(store, D2) is None
    waiting = {"kind": rm.KIND, "date": D2, "reason": "started", "held_usd": []}
    final = {**waiting, "reason": "chosen", "track_id": "1", "seconds": 30.0}

    def put(n, record):
        run_record.write_run_record(store, rm.replay_id(D2, rerun=n), {**record, **({"rerun": n} if n else {})})
        return store.load_run_record(rm.replay_id(D2, rerun=n))

    plain = put(0, waiting)
    assert rm.night_record(store, D2) == plain
    first = put(1, final)
    put(2, waiting)
    assert rm.night_record(store, D2) == first
    second = put(2, final)
    assert rm.night_record(store, D2) == second
    plain = put(0, {**waiting, "reason": "source_withdrawn"})
    assert rm.night_record(store, D2) == plain


# the command


@pytest.fixture
def command(monkeypatch, capsys):
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    monkeypatch.delenv(old.DATES_ENV, raising=False)
    store, deps = filled(firestore()), fakes()
    monkeypatch.setattr(old, "_store", lambda: store)
    monkeypatch.setattr(cm, "measured_deps", lambda store: deps)
    monkeypatch.setattr(cm, "candidate_store", lambda store: deps.candidate_store)

    class Clock(datetime.datetime):
        @classmethod
        def now(cls, tz=None):
            return NOON.astimezone(tz) if tz else NOON.replace(tzinfo=None)

    monkeypatch.setattr(rm, "datetime", Clock)

    def run(*argv):
        code = rm.main(list(argv))
        return code, capsys.readouterr().out
    run.deps = deps
    return run


def test_the_command_prints_numbers_and_codes_and_no_text(command):
    code, out = command("run", "--max-usd", "5.00", D1, D2)
    # The first night has no night before it, so only the three rounds are asked; the second has all seven.
    assert code == 0 and out.splitlines()[0] == "[replay_by_measure] nights=2 calls=20 stopped=0"
    assert "ended chosen=2" in out and "chosen_by arithmetic=2" in out
    for private in ("Word", "Maker", "Harbour", "coins", "Kiln"):
        assert private not in out


def test_a_take_down_list_that_cannot_be_trusted_is_a_refusal_with_its_fixed_word(command):
    # An entry without its own name, of a kind nobody reads, as a practice evening stored by hand without run_id was (19 Dec 2026).
    old._store().save_run_record("music_practice:2026-11-24-g12", {"kind": "music_practice", "date": "2026-11-24-g12"})
    assert command("run", "--max-usd", "5.00", D1) == (2, "[replay_by_measure] refused=take_down_without_a_name\n")


def test_any_other_failure_says_its_class_and_never_its_text(command, monkeypatch):
    def broken(*args, **kwargs):
        raise KeyError("Kiln of the private posts")
    monkeypatch.setattr(rm, "run_replay", broken)
    assert command("run", "--max-usd", "5.00", D1) == (3, "[replay_by_measure] failed=1 error=KeyError\n")


def test_the_nights_come_from_the_environment_as_the_workflow_gives_them(command, monkeypatch):
    monkeypatch.setenv(old.DATES_ENV, f"{D1}, {D3}")
    assert "nights=2" in command("run", "--max-usd", "1")[1]


def test_the_command_reruns_a_killed_night_in_actions_and_takes_its_dead_lock(command, monkeypatch):
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    store = old._store()
    first = killed(store)
    written = (NOON - datetime.timedelta(minutes=96)).astimezone(datetime.timezone.utc).isoformat()
    run_record.write_run_record(store, rm.LOCK_ID, {"kind": rm.LOCK_ID, "token": "dead", "written_at": written})
    code, out = command("run", "--max-usd", "1", "--rerun", D2)
    assert code == 0 and out.splitlines()[:3] == ["[replay_by_measure] nights=1 calls=12 stopped=0",
                                                    "[replay_by_measure] took_a_lock_older_than_the_job=1",
                                                    f"[replay_by_measure] rerun=1 supersedes={rm.replay_id(D2)}"]
    assert store.load_run_record(rm.LOCK_ID) is None and store.load_run_record(rm.replay_id(D2)) == first
    assert store.load_run_record(rm.replay_id(D2, rerun=1))["reason"] == "chosen"


@pytest.mark.parametrize("argv, refused", [
    (("run", "--max-usd", "10.01", D1), old.REFUSE_CAP), (("run", "--max-usd", "0", D1), old.REFUSE_CAP),
    (("run", "--max-usd", "x", D1), old.REFUSE_CAP), (("run", "--max-usd", "nan", D1), old.REFUSE_CAP),
    (("run", "--max-usd", "1"), old.REFUSE_DATES), (("run", "--max-usd", "1", "yesterday"), old.REFUSE_DATES),
    (("run", "--max-usd", "1", *(f"2026-11-{n:02d}" for n in range(1, 16))), old.REFUSE_DATES),
    (("run", "--max-usd", "1", "--rerun", "--again", D1), old.REFUSE_DATES), (("run", "--max-usd", "1", "--rerun", "--practice", "2026-11-24-g1"), old.REFUSE_DATES),
    (("run", "--max-usd", "1", "--jury-only", "--rerun", D1), rm.REFUSE_JURY_AGAIN), (("run", "--month-usd", "7.76", D1), old.REFUSE_CAP),
    (("run", "--month-usd", "1", D1, D2), old.REFUSE_DATES), (("run", "--month-usd", "1", "--rerun", D1), old.REFUSE_DATES)])
def test_a_wrong_limit_and_wrong_nights_are_refused(command, argv, refused):
    assert command(*argv) == (2, f"[replay_by_measure] refused={refused}\n")


def test_without_a_client_the_paid_run_is_refused(command):
    command.deps.raw_client = None
    assert command("run", "--max-usd", "1", D1) == (2, f"[replay_by_measure] refused={old.REFUSE_CLIENT}\n")


def test_offline_and_export_write_a_private_file_outside_a_checkout_and_never_in_actions(command, tmp_path, monkeypatch):
    out = tmp_path / "rows.json"
    assert command("offline", str(out), D1) == (0, "[replay_by_measure] nights=1\n")
    assert json.loads(out.read_text())[0]["date"] == D1 and out.stat().st_mode & 0o077 == 0
    assert command("offline", str(out), D1)[1] == f"[replay_by_measure] refused={old.REFUSE_EXISTS}\n"
    assert command("export", str(rm.ROOT / "rows.json"))[1] == f"[replay_by_measure] refused={old.REFUSE_CHECKOUT}\n"
    command("run", "--max-usd", "1", D1)
    assert command("export", str(tmp_path / "stored.json")) == (0, "[replay_by_measure] nights=1\n")
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    for argv in (("offline", str(tmp_path / "b.json"), D1), ("export", str(tmp_path / "c.json")), ("forget",), ("unlock",)):
        assert command(*argv) == (2, f"[replay_by_measure] refused={old.REFUSE_ACTIONS}\n")


def test_forget_refuses_while_a_lock_exists_and_unlock_takes_the_lock_alone(command):
    command("run", "--max-usd", "1", D1)
    run_record.write_run_record(old._store(), rm.LOCK_ID, {"kind": rm.LOCK_ID, "token": "x"})
    assert command("forget") == (2, f"[replay_by_measure] refused={old.REFUSE_LOCKED}\n")
    assert command("unlock") == (0, "[replay_by_measure] unlocked=1\n")
    assert command("forget") == (0, "[replay_by_measure] forgotten=1\n")
    assert old._store().load_run_record(rm.KEPT_ID)["held_usd"] != ["0"]


def test_the_month_and_the_tests_have_purses_of_their_own():
    store = filled()
    assert replay(store, fakes(), [D1], by_month=True)["nights"] == 1
    paid = store.load_run_record(rm.replay_id(D1))
    assert paid["paid_from"] == "month" and sum(rm.month_costs(store, D1)) > 0 and rm._counted_by_all(store) == 0
    assert replay(store, fakes(), [D2])["nights"] == 1   # a test
    assert "paid_from" not in store.load_run_record(rm.replay_id(D2)) and rm._counted_by_all(store) > 0
    assert len(rm.month_costs(store, D1)) == 1 and rm.month_costs(store, "2027-01-01") == []


def test_a_month_without_enough_money_starts_no_night_and_another_month_does():
    store = filled()
    run_record.write_run_record(store, rm.replay_id("2026-12-01"), {"kind": rm.KIND, "date": "2026-12-01", "paid_from": "month", "held_usd": ["0.80"]})
    assert replay(store, fakes(), [D1], cap="1.00", by_month=True) == {"nights": 0, "calls": 0, "stopped": old.STOP_CAP}
    store.delete_run_record(rm.replay_id("2026-12-01"))
    run_record.write_run_record(store, rm.replay_id("2026-11-01"), {"kind": rm.KIND, "date": "2026-11-01", "paid_from": "month", "held_usd": ["0.80"]})
    assert replay(store, fakes(), [D1], cap="1.00", by_month=True)["nights"] == 1


def test_the_rest_of_the_month_is_not_held_against_the_ceiling(monkeypatch):
    """The ceiling asks what this start may still spend: one night of the month, not all that the month has left."""
    monkeypatch.setattr(old, "month_reading", lambda guard, today: (Decimal("0"), Decimal("30.00")))
    monkeypatch.setattr(old, "month_ceiling", lambda now, cap, edition_out: Decimal("0.75"))
    assert replay(filled(), fakes(), [D1], cap="6.00", by_month=True)["nights"] == 1
    assert replay(filled(), fakes(), [D1], cap="6.00")["stopped"] == old.STOP_MONTH


REAL_CEILING = old.month_ceiling


@pytest.mark.parametrize("hour, by_month, night, free, chosen", [
    ("2026-12-29T03:58", True, "2026-12-29", "1.75", 1),    # two editions are still to come: tonight's is out, or its song would not start
    ("2026-12-29T03:58", True, "2026-12-29", "1.74", 0),
    ("2026-12-30T04:10", True, "2026-12-30", "1.25", 1),
    ("2026-12-30T04:10", True, "2026-12-30", "1.24", 0),
    ("2026-12-29T01:00", True, "2026-12-28", "2.25", 1),    # started by hand for the evening before: three are still to come
    ("2026-12-29T01:00", True, "2026-12-28", "2.24", 0),
    ("2026-12-29T03:58", False, "2026-12-29", "2.24", 0),   # a paid test never takes the edition for out before five
])
def test_a_song_keeps_money_for_the_editions_still_to_come_and_not_for_its_own(monkeypatch, hour, by_month, night, free, chosen):
    monkeypatch.setattr(old, "month_reading", lambda guard, today: (Decimal("30.00") - Decimal(free), Decimal("30.00")))
    monkeypatch.setattr(old, "month_ceiling", REAL_CEILING)
    store = filled()
    seed(store, night, posts=["A door was left open all night."])
    moment = datetime.datetime.fromisoformat(hour).replace(tzinfo=cm.NEW_YORK)
    counts = rm.run_replay(store, fakes(), [night], max_usd=Decimal("5.00" if by_month else "0.75"), now=lambda: moment, by_month=by_month)
    assert (counts["nights"], counts["stopped"]) == ((1, 0) if chosen else (0, old.STOP_MONTH))


def test_forget_and_the_panel_of_the_tests_leave_the_nights_of_the_month_alone():
    store = filled()
    replay(store, fakes(), [D1], by_month=True)
    before = store.load_run_record(rm.replay_id(D1))
    assert replay(store, fakes(), [D1], jury_only=True)["nights"] == 0
    assert rm.forget(store) == 0 and store.load_run_record(rm.replay_id(D1)) == before


def test_the_cap_over_all_starts_is_10_00():
    # What all paid music tests together may cost.
    assert rm.MAX_USD == Decimal("10.00") >= 26 * Decimal("0.18") + roles.NIGHT_USD and rm.KIND in parts.KINDS and measured_night.MEASURED == "measured"


# practice evenings

P1, P2, P3 = "2026-11-24-g1", "2026-11-24-g3", "2026-11-25"
EVENINGS = {
    P1: ("Kiln", "A small light kept going", ["The kiln stayed lit all night.", "Nobody went to bed."]),
    P2: ("Ember", "Warmth in a cold week", ["They fed the stove again at dawn."]),
    P3: ("Coin", "A market closed", ["They counted the last coins at noon."]),
}


def practised(store=None, ids=EVENINGS):
    """A store with the stored practice evenings: each with its word, sentence and posts, and the ids beside it."""
    store = store or filled()
    for day in ids:
        word, sentence, posts = EVENINGS[day]
        store.save_run_record(f"music_practice:{day}", {"kind": "music_practice", "run_id": f"music_practice:{day}", "date": day, "word": word, "sentence": sentence,
                                                         "posts": posts, "beside": [other for other in EVENINGS if other != day]})
    return store


def practice(store, deps, days=(P1,), cap="5.00", **more):
    return replay(store, deps, days, cap=cap, practice=True, **more)


def test_an_evening_with_a_g_id_gets_a_piece_and_a_record_of_its_own():
    store = practised()
    assert practice(store, fakes(), [P2]) == {"nights": 1, "calls": 12, "stopped": 0}
    kept = store.load_run_record(rm.replay_id(P2, practice=True))
    assert rm.replay_id(P2, practice=True) == f"soundtrack_measured_practice:{P2}"
    assert kept["kind"] == rm.PRACTICE_KIND == "soundtrack_measured_practice" and kept["date"] == P2 and kept["reason"] == "chosen"
    assert kept["title"] and kept["track_id"] and kept["chosen_by"] == "arithmetic" and kept["clean"] is True and kept["looks"] == 1
    assert sorted(kept["nights_beside"]) == sorted([P1, P3]) and kept["held_usd"] == ["0.02"] * 12
    assert store.load_run_record(rm.replay_id(P2)) is None and rm.export_rows(store) == [kept]


def test_the_choice_is_given_the_plain_date_and_a_night_with_an_id_that_has_a_g_ends_chosen(monkeypatch):
    seen = []
    real = measured_night.choose
    monkeypatch.setattr(measured_night, "choose", lambda *a, **k: seen.append((a[0].day, k["day"])) or real(*a, **k))
    store = practised()
    practice(store, fakes(), [P1, P2])
    assert seen == [(P1, "2026-11-24"), (P2, "2026-11-24")]
    assert {store.load_run_record(rm.replay_id(day, practice=True))["reason"] for day in (P1, P2)} == {"chosen"}


def test_practice_records_never_count_as_a_night_as_tracks_used_lately_or_in_the_months_room():
    store = practised()
    practice(store, fakes(), [P1, P2, P3])
    assert store.load_run_records(kind="soundtrack", limit=50) == [] and store.load_run_records(kind=rm.KIND, limit=50) == []
    assert limits.month_room(store.load_run_records(kind="soundtrack", limit=50), "2026-11-30") == limits.MONTH_USD
    assert {store.load_run_record(rm.replay_id(day, practice=True))["tracks_used_lately"] for day in (P1, P2, P3)} == {0}
    replay(store, fakes(), [D2])
    assert store.load_run_record(rm.replay_id(D2))["tracks_used_lately"] == 0


def test_a_replayed_night_does_not_touch_the_practice_records_and_the_other_way_round():
    store = practised()
    replay(store, fakes(), [D1])
    before = store.load_run_record(rm.replay_id(D1))
    practice(store, fakes(), [P1])
    assert store.load_run_record(rm.replay_id(D1)) == before and len(rm.export_rows(store)) == 2
    assert [record["date"] for record in rm._stored(store)] == [D1] and [record["date"] for record in rm._stored(store, True)] == [P1]


def test_the_holds_of_practice_evenings_count_in_the_total_beside_those_of_replayed_nights():
    store = practised()
    assert practice(store, fakes(), [P1, P2, P3], cap="0.40") == {"nights": 1, "calls": 12, "stopped": old.STOP_CAP}
    assert replay(store, fakes(), [D1], cap="0.40") == {"nights": 0, "calls": 0, "stopped": old.STOP_CAP}
    assert rm._counted_by_all(store) == Decimal("0.24")
    assert replay(store, fakes(), [D1], cap="0.55")["nights"] == 1


def with_receipts():
    made = fakes()
    made.base_guard = Receipts(*["0.02"] * 80)
    return made


def test_an_evening_keeps_holds_and_true_costs_and_the_total_counts_the_costs():
    store = practised()
    assert practice(store, with_receipts(), [P1, P2, P3], cap="0.40") == {"nights": 3, "calls": 36, "stopped": 0}
    kept = store.load_run_record(rm.replay_id(P1, practice=True))
    assert kept["held_usd"] == ["0.02"] * 12 and [Decimal(cost) for cost in kept["cost_usd"]] == [Decimal("0.002")] * 12
    assert rm._counted_by_all(store) == Decimal("0.072")
    rm.forget(store)
    assert rm._counted_by_all(store) == Decimal("0.072")


def test_an_evening_whose_run_died_before_its_end_counts_its_holds_in_full():
    store = practised()
    practice(store, with_receipts(), [P1])
    key = rm.replay_id(P1, practice=True)
    died = {name: value for name, value in store.load_run_record(key).items() if name != "cost_usd"}
    store.save_run_record(key, died)
    assert rm._counted_by_all(store) == Decimal("0.24")


def test_forget_keeps_the_sum_of_both_and_deletes_the_practice_evenings_too():
    store = practised()
    replay(store, fakes(), [D1])
    practice(store, fakes(), [P1])
    assert rm.forget(store) == 2
    assert store.load_run_records(kind=rm.PRACTICE_KIND, limit=50) == [] and store.load_run_record(rm.replay_id(D1)) is None
    assert store.load_run_record(rm.KEPT_ID)["held_usd"] == [str(Decimal("0.16") + Decimal("0.24"))]
    assert practice(store, fakes(), [P2], cap="0.30")["stopped"] == old.STOP_CAP


def test_an_evening_that_is_not_stored_or_not_whole_is_not_asked_and_costs_nothing():
    store = practised(ids=[P1, P2])
    store.save_run_record(f"music_practice:{P3}", {"kind": "music_practice", "run_id": f"music_practice:{P3}", "date": P3, "word": "Coin", "sentence": "x", "posts": []})
    assert practice(store, fakes(), [P3, "2026-11-30"]) == {"nights": 2, "calls": 0, "stopped": 0}
    assert store.load_run_record(rm.replay_id(P3, practice=True))["reason"] == "no_evening"
    assert set(rm.practice_evenings(store)) == {P1, P2}


def test_a_stored_practice_evening_is_not_asked_again_and_again_asks_it_three_times_at_most():
    store = practised()
    practice(store, fakes(), [P1, P2])
    before = store.load_run_record(rm.replay_id(P1, practice=True))
    assert practice(store, fakes(), [P1, P3])["nights"] == 1 and store.load_run_record(rm.replay_id(P1, practice=True)) == before
    assert [practice(store, fakes(), [P2], again=True)["nights"] for _ in range(4)] == [1, 1, 1, 0]
    assert [store.load_run_record(rm.replay_id(P2, n, True))["again"] for n in (1, 2, 3)] == [1, 2, 3]
    assert "[replay_by_measure] again=3 same_piece=3" in rm.report_lines(store, [P2], True)


def test_the_night_has_the_seconds_of_the_real_one_and_the_searcher_is_asked_only_while_they_last():
    class Clocked(Model):
        def generate_content(self, **kwargs):
            time[0] += 100.0
            return super().generate_content(**kwargs)

    time = [0.0]
    deps = fakes(Clocked())
    deps.clock = lambda: time[0]
    store = practised()
    practice(store, deps, [P1])
    kept = store.load_run_record(rm.replay_id(P1, practice=True))
    assert {role: kept["roles"][role] for role in ("searcher_1", "searcher_2", "searcher_3", "reader_1")} == {
        "searcher_1": "answered", "searcher_2": "answered", "searcher_3": "answered", "reader_1": "no_time"}


@pytest.mark.parametrize("ids", [["2026-11-24-g3"], ["2026-11-24-g10", "2026-11-24-g35"], ["2026-11-24"], [f"2026-11-{n:02d}" for n in range(1, 23)], [f"2026-11-{n:02d}-g1" for n in range(1, 31)]])
def test_ids_of_practice_evenings_are_taken_up_to_thirty(ids):
    assert rm._evenings(ids) == sorted(ids)


@pytest.mark.parametrize("ids", [[], ["2026-11-24-g100"], ["2026-11-24-g0"], ["2026-11-24-g05"], ["2026-11-24-x"], ["2025-11-24"], ["2026-11-24-g"], ["2026-1-24"],
                                 ["2026-11-24 g3"], [f"2026-11-{n:02d}" for n in range(1, 31)] + ["2026-12-01"], ["2026-11-2" + chr(0x664)]])
def test_other_ids_are_refused(ids):
    with pytest.raises(old.Refused) as refused:
        rm._evenings(ids)
    assert refused.value.code == old.REFUSE_DATES


def test_a_replay_of_real_nights_still_takes_dates_only_and_14_at_most():
    with pytest.raises(old.Refused):
        rm._days(["2026-11-24-g3"])
    assert len(rm._days([f"2026-11-{n:02d}" for n in range(1, 15)])) == 14


def test_the_command_runs_practice_evenings_and_prints_numbers_and_codes_only(command, monkeypatch):
    practised(old._store())
    code, out = command("run", "--max-usd", "5.00", "--practice", P1, P2)
    assert code == 0 and out.splitlines()[0] == "[replay_by_measure] nights=2 calls=24 stopped=0" and "ended chosen=2" in out
    assert "largest_reply_tokens searcher=" in out and "readers=" in out
    for private in ("Kiln", "Ember", "Maker", "kiln", "stove"):
        assert private not in out
    assert command("run", "--max-usd", "5.00", "--practice", "2026-11-24-g100") == (2, f"[replay_by_measure] refused={old.REFUSE_DATES}\n")
    monkeypatch.setenv(old.DATES_ENV, f"{P1}, {P3}")
    assert "nights=1" in command("run", "--max-usd", "1", "--practice")[1]


def test_a_take_down_reaches_a_practice_record_and_its_part():
    store = practised()
    deps = fakes()
    practice(store, deps, [P1])
    key = rm.replay_id(P1, practice=True)
    track = store.load_run_record(key)["track_id"]
    assert rm.PRACTICE_KIND in parts.KINDS
    parts.clean(deps.candidate_store, store, withdrawn.TakeDowns(makers={withdrawn.folded(f"Maker {track}")}), TODAY)
    left = store.load_run_record(key)
    assert "track_id" not in left and "title" not in left and track not in [row["track"] for row in candidates.load(deps.candidate_store, key)["rows"]]



# the panel after the measured choice


class Panelled(Model):
    """Model, and the panel's readers too: each ranks the pieces in the order it was shown them, or raises jury when it is an error."""

    def __init__(self, jury=None, fits=True):
        super().__init__(readers=[lambda prompt: {str(n): {"night": "none"} for n in range(1, 30)}] * 60)
        self.jury, self.fits, self.panel_prompts = jury, fits, []

    def generate_content(self, **kwargs):
        if "listening jury" not in kwargs["contents"]:
            return super().generate_content(**kwargs)
        self.panel_prompts.append(kwargs["contents"])
        if isinstance(self.jury, BaseException):
            raise self.jury
        letters = [line[0] for line in kwargs["contents"].split("\nPieces:\n", 1)[1].splitlines()]
        voted = {"fits": letters if self.fits else []} if '3. List as "fits"' in kwargs["contents"] else {}
        return reply({"ranking": letters, "harmful": [], "top_reason": "r", "harm_reasons": {}, **voted})


class Watched(InMemoryStateStore):
    """Keeps a copy of every record written."""

    def __init__(self):
        super().__init__()
        self.writes = []

    def save_run_record(self, run_id, record):
        self.writes.append((run_id, dict(record)))
        return super().save_run_record(run_id, record)


def test_a_night_s_record_gets_the_panel_and_the_fields_that_ingest_reads():
    store = filled(Watched())
    deps = fakes(Panelled())
    assert replay(store, deps, [D2]) == {"nights": 1, "calls": 12, "stopped": 0}
    kept = store.load_run_record(rm.replay_id(D2))
    assert kept["picked_by"] == "panel-gemini" and kept["picked_track_id"] in kept["checked_ok"] and len(deps.raw_client.panel_prompts) == 5
    assert isinstance(kept["picked_track_id"], str) and all(isinstance(one, str) for one in kept["checked_ok"])
    assert kept["checked_ok"][0] == kept["track_id"] and 2 <= len(kept["checked_ok"]) <= 5
    jury = kept["jury"]
    assert jury["panel"] == "gemini" and jury["model"] == "gemini-4-neon" and jury["picked_track_id"] == kept["picked_track_id"]
    assert {"ballots", "scores", "harmful", "barred", "reason", "checked_ok"} <= set(jury) and len(jury["ballots"]) == 5
    assert len(kept["held_usd"]) == len(kept["cost_usd"]) == 12 and kept["sent"] == 12 and kept["clean"] is True
    final = [record for key, record in store.writes if key == rm.replay_id(D2) and "seconds" in record]
    assert final and all("jury" in record and "picked_by" in record for record in final)


def test_the_panel_never_changes_m11_s_own_fields():
    plain, panelled = filled(), filled()
    replay(plain, fakes(Panelled(RuntimeError("down"))), [D2])
    replay(panelled, fakes(Panelled()), [D2])
    one, two = (store.load_run_record(rm.replay_id(D2)) for store in (plain, panelled))
    assert one["picked_by"] == "m11:too_few_readers" and "picked_track_id" not in one
    for name in ("track_id", "title", "ranking", "place", "chosen_by", "reason"):
        assert one[name] == two[name], name


def test_a_practice_evening_runs_the_same_panel():
    store = practised()
    deps = fakes(Panelled())
    practice(store, deps, [P1])
    kept = store.load_run_record(rm.replay_id(P1, practice=True))
    assert kept["picked_by"] == "panel-gemini" and kept["jury"]["panel"] == "gemini" and len(deps.raw_client.panel_prompts) == 5
    assert "Word: Kiln\n" in deps.raw_client.panel_prompts[0]


def test_a_practice_evening_takes_its_decoy_last_and_a_night_refuses_one():
    store = practised()
    deps = fakes(Panelled(), plays=lambda address: "trackid=5&" not in address)
    practice(store, deps, [P1], decoys={P1: "5"})
    kept = store.load_run_record(rm.replay_id(P1, practice=True))
    assert kept["jury"]["decoy"] == "5" and "5" not in kept["checked_ok"]
    assert all(prompt.split("\nPieces:\n")[1].count("\n") == len(kept["checked_ok"]) + 1 for prompt in deps.raw_client.panel_prompts)
    with pytest.raises(ValueError):
        rm.replay_night(filled(), fakes(Panelled()), None, D2, [], decoy="5")


def test_the_command_refuses_decoys_without_practice(command):
    assert command("run", "--max-usd", "1", "--decoys", f"{D1}=5", D1) == (2, f"[replay_by_measure] refused={rm.REFUSE_DECOYS}\n")
    for given in ("x", f"{P1}=abc", f"{P1}=5,{P1}=6"):
        assert command("run", "--max-usd", "1", "--practice", "--decoys", given, P1)[1] == f"[replay_by_measure] refused={rm.REFUSE_DECOYS}\n"


@pytest.fixture
def night_of_075(monkeypatch):
    """The night's limit as the cap's own change sets it (limits.NIGHT_USD): M11 keeps roles' 0.25, the panel gets the rest."""
    monkeypatch.setattr(limits, "NIGHT_USD", Decimal("0.75"))


def again_with(first, model, **more):
    """New fakes that share the candidate store of the first run, as the night's Firestore store is shared."""
    deps = fakes(model, **more)
    deps.candidate_store = first.candidate_store
    return deps


def test_jury_only_keeps_to_the_night_s_limit_over_the_record_s_own_holds(monkeypatch):
    monkeypatch.setattr(limits, "NIGHT_USD", Decimal("0.25"))  # main's limit before the cap
    store, first = filled(), fakes(Panelled(RuntimeError("down")))
    replay(store, first, [D2])
    assert replay(store, again_with(first, Panelled()), [D2], jury_only=True)["calls"] == 0
    assert store.load_run_record(rm.replay_id(D2))["picked_by"] == "m11:guard_refused"


def test_jury_only_judges_a_final_night_again_without_new_search_or_m11_calls(night_of_075):
    store, first = filled(), fakes(Panelled(RuntimeError("down")))
    replay(store, first, [D2])
    before = store.load_run_record(rm.replay_id(D2))
    deps = again_with(first, Panelled())
    assert replay(store, deps, [D2], jury_only=True) == {"nights": 1, "calls": 5, "stopped": 0}
    after = store.load_run_record(rm.replay_id(D2))
    assert deps.raw_client.prompts == [] and len(deps.raw_client.panel_prompts) == 5
    assert after["picked_by"] == "panel-gemini" and after["jury_only"] is True and after["seconds"] == before["seconds"]
    assert after["held_usd"][:12] == before["held_usd"] and len(after["held_usd"]) == len(after["cost_usd"]) == 17
    for name in ("track_id", "title", "ranking", "search_lines", "roles"):
        assert after[name] == before[name], name
    assert replay(store, fakes(Panelled()), [D2], jury_only=True)["nights"] == 0


def test_jury_only_skips_a_night_without_a_final_record_and_practice_works_with_its_decoy(night_of_075):
    store = practised()
    assert replay(store, fakes(Panelled()), [D2], jury_only=True)["nights"] == 0
    first = fakes(Panelled(RuntimeError("down")), plays=lambda address: "trackid=5&" not in address)
    practice(store, first, [P1])
    deps = again_with(first, Panelled(), plays=lambda address: "trackid=5&" not in address)
    assert practice(store, deps, [P1], jury_only=True, decoys={P1: "5"})["nights"] == 1
    kept = store.load_run_record(rm.replay_id(P1, practice=True))
    assert kept["picked_by"] == "panel-gemini" and kept["jury"]["decoy"] == "5"


def test_the_command_runs_jury_only_and_logs_the_panel(command, night_of_075):
    command.deps.raw_client = Panelled(RuntimeError("down"))
    command.deps.raw_client.count_tokens = None
    command("run", "--max-usd", "5.00", D1, D2)
    command.deps.raw_client = Panelled()
    command.deps.raw_client.count_tokens = None
    code, out = command("run", "--max-usd", "5.00", "--jury-only", D2)
    assert code == 0 and "nights=1 calls=5" in out and "[replay_by_measure] picked_by panel-gemini=1" in out


@pytest.mark.parametrize("words, fits, said", [
    ([], False, "panel-gemini=1"), (["--vote"], True, "panel-gemini=1"), (["--vote"], False, "none:none_fits=1")])
def test_the_command_puts_a_night_to_the_vote_only_when_told(command, words, fits, said):
    command.deps.raw_client = Panelled(fits=fits)
    command.deps.raw_client.count_tokens = None
    code, out = command("run", "--max-usd", "5.00", *words, D2)
    assert code == 0 and f"[replay_by_measure] picked_by {said}\n" in out and "calls=12" in out
    assert all(('3. List as "fits"' in prompt) == bool(words) for prompt in command.deps.raw_client.panel_prompts)


def test_a_night_without_a_piece_by_the_vote_is_not_judged_again():
    store = filled()
    replay(store, fakes(Panelled(fits=False)), [D2], vote=True)
    kept = store.load_run_record(rm.replay_id(D2))
    assert kept["picked_by"] == "none:none_fits" and not rm._rejudgeable(kept)


def test_a_night_judged_again_is_put_to_the_vote_when_told():
    store, first = filled(), fakes(Panelled(RuntimeError("down")))
    replay(store, first, [D2])
    replay(store, again_with(first, Panelled(fits=False)), [D2], jury_only=True, vote=True)
    kept = store.load_run_record(rm.replay_id(D2))
    assert kept["picked_by"] == "none:none_fits" and set(kept["jury"]["fits"].values()) == {0}


def voted_night(day, picked_by, **jury):
    return {"kind": rm.KIND, "date": day, "reason": "chosen", "seconds": 1.0, "held_usd": [], "picked_by": picked_by, "jury": jury}


def test_the_quiet_share_counts_only_the_newest_nights_that_the_panel_decided_with_the_vote():
    store = InMemoryStateStore()

    def keep(day, picked_by, **jury):
        run_record.write_run_record(store, rm.replay_id(day), voted_night(day, picked_by, **jury))

    for day, picked_by in (("2026-12-01", "none:none_fits"), ("2026-12-02", "none:all_barred"), ("2026-12-04", "panel-gemini")):
        keep(day, picked_by, fits={})
    keep("2026-12-03", "panel-gemini")
    keep("2026-12-05", "m11:too_few_readers", fits={})
    keep("2026-12-06", "none:taken_down", fits={})
    assert rm.quiet_share(store) == (2, 3)
    for n in range(1, 31):
        keep(f"2026-11-{n:02}", "none:none_fits", fits={})
    assert rm.quiet_share(store) == (29, 30)


def test_a_take_down_takes_its_track_out_of_the_panel_s_fields_too():
    store, deps = filled(), fakes(Panelled())
    replay(store, deps, [D2], vote=True)
    key = rm.replay_id(D2)
    track = store.load_run_record(key)["picked_track_id"]
    parts.clean(deps.candidate_store, store, withdrawn.TakeDowns(makers={withdrawn.folded(f"Maker {track}")}), TODAY)
    left = store.load_run_record(key)
    jury = left["jury"]
    assert left.get("picked_track_id") is None and left["picked_by"] == "none:taken_down" and jury["picked_track_id"] is None
    assert track not in left["checked_ok"]
    assert track not in jury["checked_ok"] and track not in jury["scores"] and track not in jury["harmful"]
    assert jury["fits"] and track not in jury["fits"]
    assert all(one["track_id"] != track for one in jury["candidates"])
    for ballot in jury["ballots"]:
        assert track not in ballot["ranking"] and track not in ballot["harmful"] and track not in ballot["harm_reasons"]
        assert ballot["fits"] and track not in ballot["fits"]


def test_jury_only_needs_the_panel_s_whole_limit_left_beside_what_the_night_counted(night_of_075):
    store, first = filled(), fakes(Panelled(RuntimeError("down")))
    replay(store, first, [D2])
    counted = rm._counted_by_all(store)
    cap = str(counted + rm.PANEL_USD - Decimal("0.01"))
    assert replay(store, again_with(first, Panelled()), [D2], cap=cap, jury_only=True) == {"nights": 0, "calls": 0, "stopped": old.STOP_CAP}
    assert replay(store, again_with(first, Panelled()), [D2], cap=str(counted + rm.PANEL_USD), jury_only=True)["calls"] == 5



@pytest.mark.parametrize("broken", ["rows", "admission"])
def test_a_fault_while_the_panel_is_set_up_still_ends_with_a_final_record_and_m11_s_pick(monkeypatch, broken):
    def fault(*a, **k):
        raise RuntimeError("down")
    monkeypatch.setattr(candidates, "rows", fault) if broken == "rows" else monkeypatch.setattr(rm.panel, "admission", fault)
    store = filled()
    assert replay(store, fakes(Panelled()), [D2])["nights"] == 1
    kept = store.load_run_record(rm.replay_id(D2))
    assert "seconds" in kept and kept["reason"] == "chosen" and kept["track_id"] and kept["picked_by"] == "m11:panel_error"
    assert "picked_track_id" not in kept and kept["jury"]["error_class"] == "RuntimeError"


def test_a_fault_in_a_jury_only_rejudge_leaves_the_night_final_and_unchanged(monkeypatch, night_of_075):
    store, first = filled(), fakes(Panelled(RuntimeError("down")))
    replay(store, first, [D2])
    before = store.load_run_record(rm.replay_id(D2))

    def fault(*a, **k):
        raise RuntimeError("down")
    monkeypatch.setattr(candidates, "load", fault)
    replay(store, again_with(first, Panelled()), [D2], jury_only=True)
    after = store.load_run_record(rm.replay_id(D2))
    assert {k: v for k, v in after.items() if k != "written_at"} == {k: v for k, v in before.items() if k != "written_at"}
    assert replay(store, fakes(), [D2], rerun=True)["nights"] == 0  # still final, so no rerun runs M11 on it again


def test_decoys_for_evenings_that_are_not_run_are_refused(command):
    assert command("run", "--max-usd", "1", "--practice", "--decoys", f"{P2}=5", P1)[1] == f"[replay_by_measure] refused={rm.REFUSE_DECOYS}\n"


def test_an_interrupted_jury_only_run_leaves_the_night_final_and_unchanged(monkeypatch, night_of_075):
    store, first = filled(), fakes(Panelled(RuntimeError("down")))
    replay(store, first, [D2])
    before = store.load_run_record(rm.replay_id(D2))

    def cancelled(*a, **k):
        raise KeyboardInterrupt
    monkeypatch.setattr(candidates, "load", cancelled)
    with pytest.raises(KeyboardInterrupt):
        replay(store, again_with(first, Panelled()), [D2], jury_only=True)
    after = store.load_run_record(rm.replay_id(D2))
    assert {k: v for k, v in after.items() if k != "written_at"} == {k: v for k, v in before.items() if k != "written_at"}


def test_an_interrupt_while_the_readers_are_asked_keeps_the_night_final_with_its_new_holds_counted_in_full(night_of_075):
    store, first = filled(), fakes(Panelled(RuntimeError("down")))
    replay(store, first, [D2])
    before = store.load_run_record(rm.replay_id(D2))
    with pytest.raises(KeyboardInterrupt):
        replay(store, again_with(first, Panelled(KeyboardInterrupt())), [D2], jury_only=True)
    after = store.load_run_record(rm.replay_id(D2))
    assert after["seconds"] == before["seconds"] and after["picked_by"] == before["picked_by"] and after["track_id"] == before["track_id"]
    assert after["held_usd"][:12] == before["held_usd"] and len(after["held_usd"]) > 12 and after["cost_usd"] == before["cost_usd"]
    assert limits.counted(after) == sum(Decimal(one) for one in after["held_usd"])


class FailsOnce(InMemoryStateStore):
    """A store whose first write of the panel's fields in a jury-only run fails."""

    failed = False

    def save_run_record(self, run_id, record):
        if record.get("jury_only") and not self.failed:
            self.failed = True
            raise OSError("down")
        return super().save_run_record(run_id, record)


def test_a_fault_after_the_panel_held_keeps_the_night_final_with_every_hold_counted_and_clean_and_sent_right(night_of_075):
    store, first = filled(FailsOnce()), fakes(Panelled(RuntimeError("down")))
    replay(store, first, [D2])
    before = store.load_run_record(rm.replay_id(D2))
    assert replay(store, again_with(first, Panelled()), [D2], jury_only=True)["stopped"] == old.STOP_UNSTORED
    after = store.load_run_record(rm.replay_id(D2))
    assert after["seconds"] == before["seconds"] and after["jury_error"] == "OSError" and after["clean"] is True
    assert len(after["held_usd"]) == len(after["cost_usd"]) == 17 and after["cost_usd"][12:] == after["held_usd"][12:]
    assert after["sent"] == before["sent"] + 5 and after["picked_by"] == before["picked_by"]


def test_a_night_whose_final_record_is_a_rerun_is_rejudged_on_that_record(night_of_075):
    store = filled()
    plain = killed(store)
    first, said = fakes(Panelled(RuntimeError("down"))), []
    replay(store, first, [D2], rerun=True)
    key = rm.replay_id(D2, rerun=1)
    assert store.load_run_record(key)["picked_by"] == "m11:too_few_readers"
    assert replay(store, again_with(first, Panelled()), [D2], jury_only=True, log=said.append)["nights"] == 1
    judged = store.load_run_record(key)
    assert judged["picked_by"] == "panel-gemini" and judged["jury_only"] is True and "seconds" in judged
    assert store.load_run_record(rm.replay_id(D2)) == plain and rm.night_record(store, D2) == judged
    assert said == [f"[replay_by_measure] rejudge={key}"]
