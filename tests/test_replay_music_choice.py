"""The replay of past nights: same choose(), no publishing, a hard dollar total, private records. Fakes only."""
from __future__ import annotations

import datetime
import json
from decimal import Decimal

import pytest

from scripts import replay_music_choice as rp
from src.state_store import InMemoryStateStore
from tests.test_choose_music import Raw, deps_for, good, seed
from tests.test_sound_choice import reading, reply

TODAY = datetime.date(2026, 12, 19)
D1, D2, D3 = "2026-12-05", "2026-12-06", "2026-12-07"


def fresh(*days):
    store = InMemoryStateStore()
    for day in days:
        seed(store, day)
    return store


def deps(script, day=TODAY.isoformat(), **kwargs):
    return deps_for(script, day=day, **kwargs)[0]


def replay(store, made, days, cap="1.25"):
    return rp.run_replay(store, made, days, max_usd=Decimal(cap), today=TODAY)


def test_each_night_is_stored_with_every_calls_tokens_and_finish_reason():
    store = fresh(D1)
    counts = replay(store, deps(good()), [D1])
    record = store.load_run_record(rp.replay_id(D1))
    assert counts == {"nights": 1, "calls": 3, "stopped": 0}
    assert record["reason"] == "chosen" and record["clean"] is True and record["title"]
    assert record["output_tokens"] == {"1": 60, "2": 60, "3": 60}
    assert record["thinking_tokens"] == {"1": 20, "2": 20, "3": 20}
    assert record["finish_reasons"] == {"1": "STOP", "2": "STOP", "3": "STOP"}


def test_a_stored_night_keeps_the_living_the_candidates_and_the_reason_for_the_owner_to_read():
    store = fresh(D1)
    replay(store, deps(good()), [D1])
    row = rp.export_rows(store)[0]
    assert row["living"] and row["candidates"] and row["pick_why"] == "ok" and "carries_why" not in row


def test_a_cut_reply_shows_in_the_stored_night():
    store = fresh(D1)
    replay(store, deps([reply('{"kind": "fe', finish="MAX_TOKENS")]), [D1])
    record = store.load_run_record(rp.replay_id(D1))
    assert record["reason"] == "reply_cut" and record["finish_reasons"] == {"1": "MAX_TOKENS"}


def test_nothing_is_published_the_edition_is_not_touched_and_no_other_kind_is_stored(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    store = fresh(D1)
    before = len(store.load_run_records(kind="daily_run", limit=50))
    replay(store, deps(good()), [D1])
    assert list(tmp_path.iterdir()) == [] and len(store.load_run_records(kind="daily_run", limit=50)) == before
    assert store.load_run_records(kind="soundtrack", limit=50) == []


def test_a_night_already_stored_is_never_asked_again():
    store = fresh(D1)
    replay(store, deps(good()), [D1])
    made = deps(good())
    assert replay(store, made, [D1]) == {"nights": 0, "calls": 0, "stopped": 0} and made.raw_client.prompts == []


def test_nights_run_in_date_order():
    store = fresh(D1, D2)
    made = deps(good() + good())
    replay(store, made, [D2, D1])
    assert [r["date"] for r in sorted(store.load_run_records(kind=rp.KIND, limit=9), key=lambda r: r["written_at"])] == [D1, D2]


def test_a_night_with_no_edition_is_recorded_without_a_call():
    store = fresh()
    made = deps(good())
    replay(store, made, [D1])
    assert store.load_run_record(rp.replay_id(D1))["reason"] == "no_new_edition" and made.raw_client.prompts == []


def test_the_total_is_hard_over_all_starts_and_a_night_that_cannot_finish_is_not_started():
    store = fresh(D1, D2, D3)
    made = deps(good() + good() + good())
    counts = replay(store, made, [D1, D2, D3], cap="0.2")
    assert counts["nights"] == 1 and counts["stopped"] == rp.STOP_CAP and len(made.raw_client.prompts) == 3
    again = deps(good() + good())
    assert replay(store, again, [D2, D3], cap="0.2")["nights"] == 0 and again.raw_client.prompts == []
    assert replay(store, again, [D2, D3], cap="0.25")["nights"] == 1


def test_a_night_whose_holds_were_not_clean_stops_the_run():
    store = fresh(D1, D2)
    made = deps(good() + good(), clean=False)
    counts = replay(store, made, [D1, D2])
    assert counts["nights"] == 1 and counts["stopped"] == rp.STOP_HOLD
    assert store.load_run_record(rp.replay_id(D1))["clean"] is False


def test_the_cap_is_required_positive_and_at_most_the_replay_money(capsys):
    for bad in ("0", "-1", "abc", "1.26", "nan"):
        assert rp.main(["run", "--max-usd", bad, D1]) == 2
    assert capsys.readouterr().out == (rp.REFUSED_LINE % rp.REFUSE_CAP + "\n") * 5
    with pytest.raises(SystemExit):
        rp.main(["run", D1])


def test_dates_come_from_the_command_line_or_the_environment_and_must_be_dates(monkeypatch, capsys):
    monkeypatch.setattr(rp.night, "real_deps", lambda: (_ for _ in ()).throw(RuntimeError("no key")))
    assert rp.main(["run", "--max-usd", "1", "not-a-date"]) == 2
    assert rp.main(["run", "--max-usd", "1"]) == 2
    monkeypatch.setenv(rp.DATES_ENV, D1 + "," + D2)
    assert rp.main(["run", "--max-usd", "1"]) == 2
    lines = capsys.readouterr().out.splitlines()
    assert lines == [rp.REFUSED_LINE % rp.REFUSE_DATES, rp.REFUSED_LINE % rp.REFUSE_DATES,
                     rp.REFUSED_LINE % rp.REFUSE_CLIENT]


def test_more_than_eleven_nights_are_refused():
    assert rp._dates([f"2026-12-{n:02d}" for n in range(1, 13)]) is None
    assert len(rp._dates([f"2026-12-{n:02d}" for n in range(1, 12)])) == 11


def test_export_refuses_inside_a_git_checkout_over_a_file_and_in_actions(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(rp, "_store", lambda: fresh())
    assert rp.main(["export", str(rp.ROOT / "out.json")]) == 2
    existing = tmp_path / "there.json"
    existing.write_text("x")
    monkeypatch.setattr(rp, "_inside_git_checkout", lambda path: False)
    assert rp.main(["export", str(existing)]) == 2
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    assert rp.main(["export", str(tmp_path / "o.json")]) == 2 and rp.main(["forget"]) == 2
    assert capsys.readouterr().out.split() == [f"[replay_music_choice]", f"refused={rp.REFUSE_CHECKOUT}"] + \
        ["[replay_music_choice]", f"refused={rp.REFUSE_EXISTS}"] + ["[replay_music_choice]", f"refused={rp.REFUSE_ACTIONS}"] * 2


def test_export_writes_the_stored_nights_for_the_owner_only_and_forget_deletes_them(tmp_path, monkeypatch):
    store = fresh(D1)
    replay(store, deps(good()), [D1])
    monkeypatch.setattr(rp, "_store", lambda: store)
    monkeypatch.setattr(rp, "_inside_git_checkout", lambda path: False)
    out = tmp_path / "rows.json"
    assert rp.main(["export", str(out)]) == 0
    rows = json.loads(out.read_text())
    assert [r["date"] for r in rows] == [D1] and rows[0]["output_tokens"] == {"1": 60, "2": 60, "3": 60}
    assert oct(out.stat().st_mode & 0o777) == "0o600"
    assert rp.forget(store) == 1 and rp.export_rows(store) == []
    assert [r["run_id"] for r in store.load_run_records(kind=rp.KIND, limit=9)] == [rp.KEPT_ID]
    assert store.load_run_records(kind="daily_run", limit=9)


def test_forget_keeps_the_sum_already_held_so_the_total_stays_hard():
    store = fresh(D1, D2, D3)
    replay(store, deps(good()), [D1], cap="0.2")
    assert rp.forget(store) == 1
    made = deps(good())
    assert replay(store, made, [D2], cap="0.2") == {"nights": 0, "calls": 0, "stopped": rp.STOP_CAP}
    assert made.raw_client.prompts == []
    assert replay(store, deps(good()), [D2], cap="0.29")["nights"] == 1


def test_forgetting_twice_keeps_the_same_sum_and_export_shows_only_nights(tmp_path, monkeypatch):
    store = fresh(D1)
    replay(store, deps(good()), [D1])
    rp.forget(store)
    assert rp.forget(store) == 0
    assert rp.export_rows(store) == []
    kept = store.load_run_records(kind=rp.KIND, limit=9)
    assert [r["held_usd"] for r in kept] == [["0.09"]]


def test_the_replay_stops_at_the_first_cut_reply_so_the_caps_can_be_raised():
    store = fresh(D1, D2)
    made = deps([reply('{"kind": "fe', finish="MAX_TOKENS")] + good())
    counts = replay(store, made, [D1, D2])
    assert counts == {"nights": 1, "calls": 1, "stopped": rp.STOP_CUT} and store.load_run_record(rp.replay_id(D2)) is None


def test_a_track_chosen_on_an_earlier_replayed_night_is_not_offered_again():
    store = fresh(D1, D2)
    replay(store, deps(good() + good(), prices=("0.03",) * 6), [D1, D2])
    first, second = (store.load_run_record(rp.replay_id(day)) for day in (D1, D2))
    assert first["reason"] == "chosen" and second["reason"] == "none_passed_checks"
    assert second["refusals"][0]["why"] == "track_recent"
