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
from src.sound import candidates, measured_night, parts, roles, withdrawn
from src.state_store import InMemoryStateStore
from tests.test_choose_music import LedgerGuard, seed
from tests.test_replay_music_choice import firestore
from tests.test_sound_choice import reply
from tests.test_sound_measured_run import measured_fakes, stored_list, write_feed
from tests.test_sound_roles import Model

TODAY = datetime.date(2026, 12, 19)
NOON = datetime.datetime(2026, 12, 19, 12, tzinfo=cm.NEW_YORK)
D1, D2, D3 = "2026-12-05", "2026-12-06", "2026-12-07"
POSTS = {D1: "They counted the last coins at noon.", D2: "The river came up to the second step.", D3: "Nobody here slept before the rain."}


@pytest.fixture(autouse=True)
def three_nights(monkeypatch, tmp_path):
    """Three stored editions that share no post, and the month's ceiling out of the way: it has tests of its own."""
    feed = tmp_path / "pulse_feed.json"
    write_feed(feed, *((day, f"Word{n}", "x") for n, day in enumerate(POSTS)))
    monkeypatch.setattr(cm, "FEED", feed)
    read = cm.read_edition
    monkeypatch.setattr(cm, "read_edition", lambda store, day: dataclasses.replace(read(store, day), post_ids=(day,)))
    monkeypatch.setattr(old, "month_figure", lambda guard, today: Decimal("1"))


def filled(store=None):
    store = store or InMemoryStateStore()
    for day, post in POSTS.items():
        seed(store, day, posts=[post])
    return store


def fakes(model=None, price="0.04", clean=True, **more):
    raw = model or Model(readers=[lambda prompt: {str(n): {"night": "none"} for n in range(1, 30)}] * 60)
    raw.count_tokens = None
    return measured_fakes(raw=raw, guard=LedgerGuard(*[price] * 80, clean=clean), store=stored_list(str(TODAY)), **more)[0]


def replay(store, deps, days=(D1,), cap="5.00", **more):
    return rm.run_replay(store, deps, days, max_usd=Decimal(cap), now=lambda: NOON, **more)


def test_a_night_keeps_everything_that_its_choice_was_made_from():
    store = filled()
    assert replay(store, fakes(), [D2]) == {"nights": 1, "calls": 4, "stopped": 0}
    kept = store.load_run_record(rm.replay_id(D2))
    assert kept["reason"] == "chosen" and kept["title"] and kept["chosen_by"] == "arithmetic" and kept["clean"] is True
    assert kept["search_lines"] and kept["titles_named"] and kept["nights_beside"] == [D1] and set(kept["reader_answers"]) == set(roles.READERS)
    assert kept["held_usd"] == ["0.04"] * 4 and kept["sent"] == 4 and set(kept["output_tokens"]) == {"1", "2", "3", "4"}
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
    assert replay(store, fakes(), POSTS, cap="0.35") == {"nights": 2, "calls": 5, "stopped": old.STOP_CAP}
    assert replay(store, fakes(), POSTS, cap="0.35")["stopped"] == old.STOP_CAP
    rm.forget(store)
    assert replay(store, fakes(), POSTS, cap="0.35") == {"nights": 0, "calls": 0, "stopped": old.STOP_CAP}


def test_the_two_replays_do_not_see_each_other():
    store = filled()
    store.save_run_record(old.replay_id(D1), {"kind": old.KIND, "date": D1, "reason": "chosen", "track_id": "1", "held_usd": ["2.9"]})
    store.save_run_record(old.LOCK_ID, {"kind": old.LOCK_ID, "token": "x"})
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
    store.save_run_record(rm.LOCK_ID, {"kind": rm.LOCK_ID, "token": "another"})
    assert replay(store, fakes()) == {"nights": 0, "calls": 0, "stopped": old.STOP_LOCKED}
    store.delete_run_record(rm.LOCK_ID)
    replay(store, fakes())
    assert store.load_run_record(rm.LOCK_ID) is None


@pytest.mark.parametrize("figure, stopped", [(None, old.STOP_MONTH), ("99", old.STOP_MONTH), ("1", 0)])
def test_the_month_s_ceiling_holds_here_too(monkeypatch, figure, stopped):
    monkeypatch.setattr(old, "month_figure", lambda guard, today: None if figure is None else Decimal(figure))
    assert replay(filled(), fakes())["stopped"] == stopped


def test_a_ledger_that_did_not_settle_replies_that_are_cut_and_calls_that_fail_twice_stop_the_run():
    cut = reply("{", finish="MAX_TOKENS")
    assert replay(filled(), fakes(clean=False), [D2, D3]) == {"nights": 1, "calls": 4, "stopped": old.STOP_HOLD}
    assert replay(filled(), fakes(Model(readers=[cut] * 9)), [D2, D3])["stopped"] == old.STOP_CUT
    down = RuntimeError("down")
    assert replay(filled(), fakes(Model(down, [down] * 9)), POSTS)["nights"] == 2


def test_the_run_stops_by_itself_before_a_new_night_when_its_minutes_are_over():
    ticks = iter([0.0, 1.0, 76 * 60.0])
    assert replay(filled(), fakes(), [D2, D3], clock=lambda: next(ticks)) == {"nights": 1, "calls": 4, "stopped": old.STOP_TIME}


def test_a_night_whose_calls_our_own_limits_refused_is_stored_and_not_run_again():
    store = filled()
    assert replay(store, fakes(price="9"), [D2])["calls"] == 0
    kept = store.load_run_record(rm.replay_id(D2))
    assert set(kept["roles"].values()) == {"call_limit"} and "sent" not in kept and kept["reason"] == "chosen"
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
    store.save_run_record(rm.replay_id(D2), {"kind": rm.KIND, "date": D2, "held_usd": [], **left})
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


# the command


@pytest.fixture
def command(monkeypatch, capsys):
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    monkeypatch.delenv(old.DATES_ENV, raising=False)
    monkeypatch.setattr(old, "month_ceiling", lambda now: Decimal("27"))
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
    # The first night has no night before it, so only the searcher is asked.
    assert code == 0 and out.splitlines()[0] == "[replay_by_measure] nights=2 calls=5 stopped=0"
    assert "ended chosen=2" in out and "chosen_by arithmetic=2" in out
    for private in ("Word", "Maker", "Harbour", "coins", "Kiln"):
        assert private not in out


def test_the_nights_come_from_the_environment_as_the_workflow_gives_them(command, monkeypatch):
    monkeypatch.setenv(old.DATES_ENV, f"{D1}, {D3}")
    assert "nights=2" in command("run", "--max-usd", "1")[1]


@pytest.mark.parametrize("argv, refused", [
    (("run", "--max-usd", "5.01", D1), old.REFUSE_CAP), (("run", "--max-usd", "0", D1), old.REFUSE_CAP),
    (("run", "--max-usd", "x", D1), old.REFUSE_CAP), (("run", "--max-usd", "nan", D1), old.REFUSE_CAP),
    (("run", "--max-usd", "1"), old.REFUSE_DATES), (("run", "--max-usd", "1", "yesterday"), old.REFUSE_DATES),
    (("run", "--max-usd", "1", *(f"2026-11-{n:02d}" for n in range(1, 16))), old.REFUSE_DATES)])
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
    old._store().save_run_record(rm.LOCK_ID, {"kind": rm.LOCK_ID, "token": "x"})
    assert command("forget") == (2, f"[replay_by_measure] refused={old.REFUSE_LOCKED}\n")
    assert command("unlock") == (0, "[replay_by_measure] unlocked=1\n")
    assert command("forget") == (0, "[replay_by_measure] forgotten=1\n")
    assert old._store().load_run_record(rm.KEPT_ID)["held_usd"] != ["0"]


def test_the_most_that_the_command_takes_is_5_dollars_and_that_pays_for_the_27_nights_of_the_exam():
    assert rm.MAX_USD == Decimal("5.00") >= 26 * Decimal("0.18") + roles.NIGHT_USD and rm.KIND in parts.KINDS and measured_night.MEASURED == "measured"
