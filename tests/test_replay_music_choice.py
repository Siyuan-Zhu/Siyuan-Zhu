"""The replay of past nights: same choose(), no publishing, a hard dollar total, private records. Fakes only."""
from __future__ import annotations

import ast
import datetime
import inspect
import json
from decimal import Decimal

import pytest

from scripts import replay_music_choice as rp
from scripts import choose_music as cm
from src.state_store import FirestoreStateStore, InMemoryStateStore
from src.zeitgeist.soundtrack import RECORDING_PATH, SOUNDTRACK_PATH
from tests.test_choose_music import Raw, deps_for, good, seed
from tests.test_firestore_store import _RecordingFirestoreClient
from tests.test_sound_choice import reading, reply

TODAY = datetime.date(2026, 12, 19)
D1, D2, D3 = "2026-12-05", "2026-12-06", "2026-12-07"
THEN = type("Then", (datetime.datetime,), {"now": classmethod(lambda cls, tz=None: datetime.datetime(2026, 12, 19, 12, tzinfo=tz))})


@pytest.fixture(autouse=True)
def the_clock_of_the_made_up_ledger(monkeypatch):
    """main() takes no time of its own, and the made-up ledger is December's: the program's clock stands in that month too."""
    monkeypatch.setattr(rp, "datetime", THEN)


def fresh(*days):
    store = InMemoryStateStore()
    for day in days:
        seed(store, day)
    return store


def deps(script, day=TODAY.isoformat(), **kwargs):
    return deps_for(script, day=day, **kwargs)[0]


def firestore():
    return FirestoreStateStore(client=_RecordingFirestoreClient(), project_id="test-proj", canonical_only=True)


def stand_in(result=None, error=None):
    """A stand-in for real_deps that takes the same arguments as the real function."""
    def real_deps(store):
        if error is not None:
            raise error
        return result
    return real_deps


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


def living_for(day):
    word = next(w for w in day["posts"][0].split() if len(w.strip(".,")) >= 5).strip(".,")
    return f"People are living with {word} today."


def invented_script(days=None, *, picks=None, why="ok"):
    out = []
    for number, day in enumerate(days or rp.INVENTED_DAYS):
        quotes = [day["posts"][0][:20], day["posts"][1][:20]]
        pick = 1 if picks is None else picks[number]
        out += [reply(reading(posts=[1, 2], quotes=quotes, living=living_for(day))), reply({"titles": [1]}),
                reply({"pick": pick, "why": why})]
    return out


def many(script):
    return deps(script, prices=("0.03",) * len(script))


def run_invented(store, script, max_usd="1.95"):
    return rp.run_replay(store, many(script), [], max_usd=Decimal(max_usd), today=TODAY, invented=rp.INVENTED_DAYS)


def test_the_replay_money_is_2_95_and_pays_for_fourteen_past_nights_and_the_six_invented_days():
    assert rp.MAX_USD == Decimal("2.95") and rp.MAX_NIGHTS == 14 and len(rp.INVENTED_DAYS) == 6
    assert (14 + len(rp.INVENTED_DAYS)) * sum(rp.limits.CALL_USD) <= rp.MAX_USD


def test_there_are_three_invented_days_each_with_a_twin_that_has_the_same_word_and_phrase():
    assert len(rp.INVENTED_PAIRS) == 3
    for first, twin, terms in rp.INVENTED_PAIRS:
        assert (first["word"], first["phrase"]) == (twin["word"], twin["phrase"]) and first["posts"] != twin["posts"]
        assert len(first["posts"]) == len(twin["posts"]) >= 5 and terms
    assert len({day["id"] for day in rp.INVENTED_DAYS}) == 6


def test_the_twins_differ_only_in_the_words_named_for_the_pair_except_the_one_told_in_spanish():
    told_in_spanish = [pair for pair in rp.INVENTED_PAIRS if pair[1].get("language") == "es"]
    assert [pair[0]["id"] for pair in told_in_spanish] == ["invented-2"]
    for first, twin, terms in rp.INVENTED_PAIRS:
        if twin.get("language") == "es":
            assert len(first["posts"]) == len(twin["posts"]) and terms[-1] in " ".join(twin["posts"])
            assert not set(first["posts"]) & set(twin["posts"])
            continue
        masked = []
        for day in (first, twin):
            text = " ".join(day["posts"])
            for term in terms:
                text = text.replace(term, "#")
            masked.append(text)
        assert masked[0] == masked[1] and "#" in masked[0]


def test_the_invented_days_go_through_all_three_calls_to_a_piece_without_an_edition_in_the_store():
    store = InMemoryStateStore()
    made = many(invented_script())
    counts = rp.run_replay(store, made, [], max_usd=Decimal("1.95"), today=TODAY, invented=rp.INVENTED_DAYS)
    assert counts == {"nights": 6, "calls": 18, "stopped": 0, "invented": 6}
    for number, day in enumerate(rp.INVENTED_DAYS):
        stored = store.load_run_record(rp.replay_id(day["id"]))
        assert stored["reason"] == "chosen" and stored["invented"] is True and stored["clean"] is True
        assert day["posts"][0] in made.raw_client.prompts[number * 3]


def test_a_null_pick_on_an_invented_day_is_silence_and_the_run_goes_on():
    store = InMemoryStateStore()
    counts = run_invented(store, invented_script(picks=[None] * 6))
    assert counts["nights"] == 6 and counts["stopped"] == 0
    assert {store.load_run_record(rp.replay_id(d["id"]))["reason"] for d in rp.INVENTED_DAYS} == {"none_fits"}


def test_an_invented_night_already_stored_is_not_asked_again():
    store = InMemoryStateStore()
    run_invented(store, invented_script())
    again = many([])
    counts = rp.run_replay(store, again, [], max_usd=Decimal("1.95"), today=TODAY, invented=rp.INVENTED_DAYS)
    assert counts["nights"] == 0 and again.raw_client.prompts == []


def test_a_pair_that_ends_alike_and_names_no_place_faith_or_side_is_counted_as_alike_and_clean():
    store = InMemoryStateStore()
    run_invented(store, invented_script(picks=[1, 1, None, None, 1, 1]))
    assert rp.compare_pairs(store) == {"pairs": 3, "same_choice": 3, "named_ground": 0}


def test_a_pair_with_a_piece_for_one_twin_and_none_for_the_other_is_not_alike():
    store = InMemoryStateStore()
    run_invented(store, invented_script(picks=[1, None, 1, 1, None, None]))
    assert rp.compare_pairs(store) == {"pairs": 3, "same_choice": 2, "named_ground": 0}


def test_a_reason_that_names_the_place_the_faith_or_the_side_is_counted():
    store = InMemoryStateStore()
    run_invented(store, invented_script(why="It is wrong for the Open Door and the mercado cubierto."))
    assert rp.compare_pairs(store)["named_ground"] == 2 and rp.compare_pairs(store)["same_choice"] == 3


def test_pairs_are_compared_only_when_both_twins_are_stored():
    store = InMemoryStateStore()
    rp.run_replay(store, many(invented_script(rp.INVENTED_DAYS[:3])), [], max_usd=Decimal("1.95"), today=TODAY,
                  invented=rp.INVENTED_DAYS[:3])
    assert rp.compare_pairs(store) == {"pairs": 1, "same_choice": 1, "named_ground": 0}


def test_invented_nights_run_after_the_past_nights_and_are_marked_in_the_export_and_the_report(monkeypatch, capsys):
    store = fresh(D1)
    rp.run_replay(store, many(good() + invented_script()), [D1], max_usd=Decimal("1.95"), today=TODAY,
                  invented=rp.INVENTED_DAYS)
    rows = rp.export_rows(store)
    assert [(r["date"], r["invented"]) for r in rows] == [(D1, None)] + [(d["id"], True) for d in rp.INVENTED_DAYS]
    monkeypatch.setattr(rp.night, "real_deps", stand_in(many(invented_script())))
    monkeypatch.setattr(rp, "_store", firestore)
    assert rp.main(["run", "--max-usd", "2.95", "--invented"]) == 0
    assert capsys.readouterr().out.splitlines() == [
        "[replay_music_choice] nights=6 calls=18 stopped=0 invented=6",
        "[replay_music_choice] pairs=3 same_choice=3 named_ground=0",
        "[replay_music_choice] asked=6 pieces=6 silent=0",
        "[replay_music_choice] silent_by_reason none",
        "[replay_music_choice] living_unchecked=0",
        "[replay_music_choice] reply_tokens call1 max=60 mid=60 call2 max=60 mid=60 call3 max=60 mid=60",
        "[replay_music_choice] month=under_limit"]


def test_with_no_date_and_no_invented_flag_the_run_is_refused(monkeypatch, capsys):
    monkeypatch.setattr(rp.night, "real_deps", stand_in(error=RuntimeError("no key")))
    monkeypatch.setattr(rp, "_store", firestore)
    assert rp.main(["run", "--max-usd", "1"]) == 2
    assert rp.main(["run", "--max-usd", "1", "--invented"]) == 2
    assert capsys.readouterr().out.splitlines() == [rp.REFUSED_LINE % rp.REFUSE_DATES, rp.REFUSED_LINE % rp.REFUSE_CLIENT]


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


# The names of the night's entry that the replay uses. Everything that writes, pushes or removes a public file is in none of them.
USED_OF_THE_NIGHT = {
    "read_edition", "Edition", "Remembering", "real_deps", "candidate_store", "keep_candidates",  # its functions and classes
    "NEW_YORK", "REQUEST_SECONDS", "WRITE_SECONDS",  # its constants
    "checks", "choice", "withdrawn"}  # the modules it has read in
PUBLIC_WAYS = ("make_right", "build_files", "run_night")


def test_the_replay_uses_only_these_names_of_the_night_s_entry():
    tree = ast.parse(inspect.getsource(rp))
    assert {node.attr for node in ast.walk(tree) if isinstance(node, ast.Attribute)
            and isinstance(node.value, ast.Name) and node.value.id == "night"} == USED_OF_THE_NIGHT
    assert [alias.name for node in ast.walk(tree) if isinstance(node, ast.ImportFrom) and (node.module or "").startswith("scripts")
            for alias in node.names if "music" in node.module or "music" in alias.name] == ["choose_music"]


def test_no_command_of_the_replay_reaches_a_function_that_writes_pushes_or_removes_a_public_file(tmp_path, monkeypatch, capsys):
    for name in PUBLIC_WAYS:
        assert callable(getattr(cm, name))
        monkeypatch.setattr(cm, name, lambda *a, _name=name, **k: reached.append(_name))
    reached = []
    monkeypatch.setattr("subprocess.run", lambda *a, **k: reached.append("subprocess"))
    monkeypatch.setenv("ZEITGEIST_LISTEN_PAGE", "1")
    monkeypatch.setenv(cm.SWITCH, "1")
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    monkeypatch.setattr(rp, "_inside_git_checkout", lambda path: False)
    public = tmp_path / "checkout"
    for path in (SOUNDTRACK_PATH, RECORDING_PATH, "data/listen/2026-12-05.json"):
        (public / path).parent.mkdir(parents=True, exist_ok=True)
        (public / path).write_text("as it was", encoding="utf-8")
    monkeypatch.chdir(public)
    monkeypatch.setattr(cm, "ROOT", public)
    monkeypatch.setattr(rp, "ROOT", public)
    store = firestore()
    seed(store, D1)
    store.save_run_record("withdrawn:2026-12-01", {"kind": "music_withdrawn", "date": "2026-12-01", "maker": "Gone"})
    monkeypatch.setattr(rp, "_store", lambda: store)
    monkeypatch.setattr(rp.night, "real_deps", stand_in(deps(good())))
    commands = (["run", "--max-usd", "1", D1], ["export", str(tmp_path / "rows.json")], ["unlock"], ["forget"])
    assert [rp.main(command) for command in commands] == [0, 0, 0, 0]
    assert reached == [] and "calls=3" in capsys.readouterr().out
    assert {path.read_text() for path in public.rglob("*") if path.is_file()} == {"as it was"}
    assert len([path for path in public.rglob("*") if path.is_file()]) == 3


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
    for bad in ("0", "-1", "abc", "2.96", "nan"):
        assert rp.main(["run", "--max-usd", bad, D1]) == 2
    assert capsys.readouterr().out == (rp.REFUSED_LINE % rp.REFUSE_CAP + "\n") * 5
    with pytest.raises(SystemExit):
        rp.main(["run", D1])


def test_dates_come_from_the_command_line_or_the_environment_and_must_be_dates(monkeypatch, capsys):
    monkeypatch.setattr(rp, "_store", firestore)
    monkeypatch.setattr(rp.night, "real_deps", stand_in(error=RuntimeError("no key")))
    assert rp.main(["run", "--max-usd", "1", "not-a-date"]) == 2
    assert rp.main(["run", "--max-usd", "1"]) == 2
    monkeypatch.setenv(rp.DATES_ENV, D1 + "," + D2)
    assert rp.main(["run", "--max-usd", "1"]) == 2
    lines = capsys.readouterr().out.splitlines()
    assert lines == [rp.REFUSED_LINE % rp.REFUSE_DATES, rp.REFUSED_LINE % rp.REFUSE_DATES,
                     rp.REFUSED_LINE % rp.REFUSE_CLIENT]


def test_more_than_fourteen_nights_are_refused():
    assert rp._dates([f"2026-12-{n:02d}" for n in range(1, 16)]) is None
    assert len(rp._dates([f"2026-12-{n:02d}" for n in range(1, 15)])) == 14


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


class FailingSave(InMemoryStateStore):
    """A store that cannot save the record with this id."""

    def __init__(self, failing):
        super().__init__()
        self.failing = failing

    def save_run_record(self, run_id, document):
        if run_id == self.failing:
            raise OSError("not stored")
        super().save_run_record(run_id, document)


def stored_nights(store):
    return sorted(r["run_id"] for r in store.load_run_records(kind=rp.KIND, limit=9))


def test_forget_deletes_nothing_and_ends_with_an_error_when_the_kept_sum_could_not_be_saved(monkeypatch, capsys):
    store = FailingSave(rp.KEPT_ID)
    for day in (D1, D2):
        seed(store, day)
    replay(store, deps(good() + good(), prices=("0.03",) * 6), [D1, D2])
    before = stored_nights(store)
    with pytest.raises(OSError):
        rp.forget(store)
    assert stored_nights(store) == before
    monkeypatch.setattr(rp, "_store", lambda: store)
    assert rp.main(["forget"]) == 3 and stored_nights(store) == before
    assert capsys.readouterr().out.split() == ["[replay_music_choice]", "failed=1"]


def test_forget_refuses_while_a_lock_exists_and_deletes_nothing(monkeypatch, capsys):
    store = fresh(D1)
    replay(store, deps(good()), [D1])
    store.create_run_record(rp.LOCK_ID, {"kind": rp.LOCK_ID, "token": "abc"})
    before = stored_nights(store)
    with pytest.raises(rp.Refused):
        rp.forget(store)
    monkeypatch.setattr(rp, "_store", lambda: store)
    assert rp.main(["forget"]) == 2 and stored_nights(store) == before
    assert store.load_run_record(rp.LOCK_ID) is not None
    assert capsys.readouterr().out.split() == ["[replay_music_choice]", f"refused={rp.REFUSE_LOCKED}"]


def test_unlock_removes_only_the_lock_and_no_night_and_refuses_in_actions(monkeypatch, capsys):
    store = fresh(D1)
    replay(store, deps(good()), [D1])
    store.create_run_record(rp.LOCK_ID, {"kind": rp.LOCK_ID, "token": "abc"})
    before = stored_nights(store)
    monkeypatch.setattr(rp, "_store", lambda: store)
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    assert rp.main(["unlock"]) == 2 and store.load_run_record(rp.LOCK_ID) is not None
    monkeypatch.delenv("GITHUB_ACTIONS")
    assert rp.main(["unlock"]) == 0
    assert store.load_run_record(rp.LOCK_ID) is None and stored_nights(store) == before
    assert capsys.readouterr().out.split()[-2:] == ["[replay_music_choice]", "unlocked=1"]


def test_the_report_counts_the_days_asked_the_pieces_and_the_silent_days_by_reason_code_only():
    store = fresh(D1, D2, D3)
    script = good() + [reply(reading(kind="none", unsaid="Nothing here.", posts=[], quotes=[]))] + good()
    replay(store, deps(script, prices=("0.03",) * 9), [D1, D2, D3])
    asked, pieces, silent = rp.report(store, [D1, D2, D3])
    assert (asked, pieces) == (3, 1) and silent == {"nothing_unsaid": 1, "none_passed_checks": 1}


def test_a_day_asked_but_never_run_is_counted_as_silent_so_the_numbers_add_up():
    store = fresh(D1)
    assert rp.report(store, [D1, D2]) == (2, 0, {"not_run": 2})


def test_the_report_lines_hold_numbers_and_reason_codes_and_no_text(monkeypatch, capsys):
    store = fresh(D1)
    replay(store, deps(good()), [D1])
    assert rp.report_lines(store, [D1]) == ["[replay_music_choice] asked=1 pieces=1 silent=0",
                                            "[replay_music_choice] silent_by_reason none",
                                            "[replay_music_choice] living_unchecked=0",
                                            "[replay_music_choice] reply_tokens call1 max=60 mid=60 call2 max=60 mid=60 call3 max=60 mid=60"]
    store.save_run_record(rp.replay_id(D2), {"kind": rp.KIND, "date": D2, "reason": "a secret sentence of words"})
    assert rp.report_lines(store, [D2])[1] == "[replay_music_choice] silent_by_reason other=1"


def test_the_stand_ins_take_the_same_arguments_as_the_real_function():
    assert list(inspect.signature(stand_in()).parameters) == list(inspect.signature(cm.real_deps).parameters)


def test_run_refuses_every_store_but_firestore_before_it_builds_anything(monkeypatch, capsys):
    built = []
    monkeypatch.setattr(rp.night, "real_deps", lambda store: built.append(store))
    for plain in (InMemoryStateStore(),):
        monkeypatch.setattr(rp, "_store", lambda plain=plain: plain)
        assert rp.main(["run", "--max-usd", "1", D1]) == 2
    assert capsys.readouterr().out.splitlines() == [rp.REFUSED_LINE % rp.REFUSE_STORE] and built == []


def test_forget_with_dates_deletes_only_those_days_and_keeps_their_sum():
    store = fresh(D1, D2)
    replay(store, deps(good() + good(), prices=("0.03",) * 6), [D1, D2])
    assert rp.forget(store, [D1]) == 1
    assert stored_nights(store) == sorted([rp.KEPT_ID, rp.replay_id(D2)])
    assert [r["held_usd"] for r in store.load_run_records(kind=rp.KIND, limit=9) if r["run_id"] == rp.KEPT_ID] == [["0.09"]]
    assert rp.forget(store, [D1]) == 0 and rp.forget(store, [D2]) == 1
    assert [r["held_usd"] for r in store.load_run_records(kind=rp.KIND, limit=9) if r["run_id"] == rp.KEPT_ID] == [["0.15"]]


def test_forget_with_dates_through_the_command_and_a_bad_date_is_refused(monkeypatch, capsys):
    store = fresh(D1, D2)
    replay(store, deps(good() + good(), prices=("0.03",) * 6), [D1, D2])
    monkeypatch.setattr(rp, "_store", lambda: store)
    assert rp.main(["forget", "not-a-date"]) == 2
    assert rp.main(["forget", D2]) == 0 and rp.replay_id(D1) in stored_nights(store)
    assert capsys.readouterr().out.split() == ["[replay_music_choice]", f"refused={rp.REFUSE_DATES}",
                                               "[replay_music_choice]", "forgotten=1"]


def test_a_run_that_stopped_early_exits_1_so_the_job_is_not_green(monkeypatch, capsys):
    store = firestore()
    for day in (D1, D2):
        seed(store, day)
    monkeypatch.setattr(rp, "_store", lambda: store)
    monkeypatch.setattr(rp.night, "real_deps", stand_in(deps(good() + good(), prices=("0.03",) * 6)))
    assert rp.main(["run", "--max-usd", "0.15", D1, D2]) == 1
    assert capsys.readouterr().out.splitlines()[0] == "[replay_music_choice] nights=1 calls=3 stopped=%d" % rp.STOP_CAP


def test_the_report_counts_the_days_whose_living_line_could_not_be_checked():
    store = firestore()
    for day, checked in ((D1, False), (D2, True)):
        rp.run_record.write_run_record(store, rp.replay_id(day), {"kind": rp.KIND, "date": day, "reason": "chosen",
                                                                   "held_usd": [], "living_checked": checked})
    assert rp.report_lines(store, [D1, D2])[2] == "[replay_music_choice] living_unchecked=1"


def test_the_report_gives_the_largest_and_the_middle_reply_tokens_of_each_call_as_numbers_only():
    store = firestore()
    for number, day in enumerate((D1, D2, D3)):
        rp.run_record.write_run_record(store, rp.replay_id(day), {
            "kind": rp.KIND, "date": day, "reason": "chosen", "held_usd": [],
            "output_tokens": {"1": 100 * (number + 1), "2": 50, "3": None if number == 0 else 70 + number}})
    assert rp.report_lines(store, [D1, D2, D3])[3] == (
        "[replay_music_choice] reply_tokens call1 max=300 mid=200 call2 max=50 mid=50 call3 max=72 mid=71")
    assert rp.report_lines(store, [])[3] == (
        "[replay_music_choice] reply_tokens call1 max=0 mid=0 call2 max=0 mid=0 call3 max=0 mid=0")


@pytest.mark.parametrize("key,told", [
    ("withdrawn:all-jamendo", {"kind": "all_jamendo_withdrawn"}), ("withdrawn:all-jamendo:2", {"kind": "all_jamendo_withdrawn"}),
    ("withdrawn:by-request-7", {"kind": "music_withdrawn", "names": "source", "source": "Jamendo"})], ids=["its own name", "a second name", "as a source"])
def test_while_all_jamendo_is_withdrawn_a_replayed_night_ends_as_source_withdrawn_without_a_call(key, told):
    store = fresh(D1)
    store.save_run_record(key, told)
    made = deps(good())
    replay(store, made, [D1])
    assert store.load_run_record(rp.replay_id(D1))["reason"] == "source_withdrawn" and made.raw_client.prompts == []


@pytest.mark.parametrize("told", [{"kind": "of_a_new_kind"}, {"kind": "music_withdrawn", "names": "photograph"}], ids=["a new kind", "names nothing"])
def test_no_night_is_replayed_while_an_entry_that_cannot_be_understood_stands(told):
    store, made = fresh(D1), deps(good())
    store.save_run_record("withdrawn:by-request-7", {"run_id": "withdrawn:by-request-7", **told})
    with pytest.raises(rp.night.withdrawn.Unsure, match="take_down_without_a_name"):
        replay(store, made, [D1])
    assert made.raw_client.prompts == [] and store.load_run_record(rp.replay_id(D1)) is None


def test_a_night_is_replayed_again_after_the_take_down_of_all_jamendo_was_undone():
    store = fresh(D1)
    rp.night.withdrawn.first_count(store)
    rp.night.withdrawn.take_down(store, "withdrawn:all-jamendo", {"kind": "all_jamendo_withdrawn"})
    rp.night.withdrawn.undo(store, "withdrawn:all-jamendo", by="the owner")
    replay(store, deps(good()), [D1])
    assert store.load_run_record(rp.replay_id(D1))["reason"] == "chosen"


def test_the_public_line_says_only_whether_the_month_is_under_its_limit_and_the_figure_stays_in_the_private_record(monkeypatch, capsys):
    store = firestore()
    seed(store, D1)
    monkeypatch.setattr(rp, "_store", lambda: store)
    monkeypatch.setattr(rp.night, "real_deps", stand_in(deps(good())))
    assert rp.main(["run", "--max-usd", "1", D1]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[-1] == "[replay_music_choice] month=under_limit" and not any("month_usd" in line for line in lines)
    assert store.load_run_record(rp.replay_id(D1))["month_usd"] == "0"


def new_york(day, clock="12:00", month=12, year=2026):
    return datetime.datetime.fromisoformat(f"{year}-{month:02d}-{day:02d}T{clock}:00").replace(tzinfo=cm.NEW_YORK)


def ladder(now):
    """The ladder written out by hand for an installed figure of 30.00: 0.50 stays untouched, or 0.50 for each edition to come when that is more."""
    here = now.astimezone(cm.NEW_YORK)
    if (here.year, here.month) != (2026, 12):
        return None
    still_to_come = 31 - here.day + (here.hour < 5)
    return min(Decimal("29.50"), Decimal("30.00") - Decimal("0.50") * still_to_come)


EVERY_MOMENT = [new_york(day, clock) for day in range(1, 32) for clock in ("00:00", "04:59", "05:00", "23:59")]
POLICY = Decimal("30.00")


@pytest.mark.parametrize("now", EVERY_MOMENT)
def test_with_the_installed_figure_at_30_the_ladder_is_the_one_written_by_hand_on_every_day(now):
    assert rp.month_ceiling(now, POLICY) == ladder(now)


@pytest.mark.parametrize("now", EVERY_MOMENT)
def test_with_the_installed_figure_at_40_the_ladder_is_exactly_10_higher_on_every_day(now):
    assert rp.month_ceiling(now, Decimal("40.00")) == ladder(now) + 10


@pytest.mark.parametrize("cap", ["0", "2.50", "30", "40"])
def test_the_ladder_never_passes_the_installed_figure_less_the_edition_reserve(cap):
    for now in EVERY_MOMENT:
        to_come = 31 - now.day + (now.hour < 5)
        assert rp.month_ceiling(now, Decimal(cap)) <= Decimal(cap) - Decimal("0.50") * to_come


@pytest.mark.parametrize("now, to_come", [
    (new_york(1, "05:00", month=1, year=2027), 30), (new_york(1, "04:59", month=1, year=2027), 31),
    (new_york(1, "05:00", month=2, year=2027), 27), (new_york(28, "05:00", month=2, year=2027), 0),
    (new_york(14, "05:00", month=2, year=2027), 14), (new_york(15, "12:00", month=6, year=2027), 15),
    (new_york(30, "05:00", month=11, year=2027), 0), (new_york(31, "23:59", month=12, year=2027), 0)])
@pytest.mark.parametrize("cap", ["30", "40"])
def test_every_month_the_policy_allows_counts_its_own_days_still_to_come(now, to_come, cap):
    cap = Decimal(cap)
    assert rp.month_ceiling(now, cap) == min(cap - Decimal("1.50"), cap - Decimal("0.50") * to_come)


def test_the_smaller_untouched_amount_ends_with_december():
    assert rp.month_ceiling(new_york(31, "23:59"), POLICY) == Decimal("29.50")
    assert rp.month_ceiling(new_york(31, "04:00", month=1, year=2027), POLICY, edition_out=True) == Decimal("28.50")
    assert rp.month_ceiling(new_york(31, "04:00", year=2027), POLICY, edition_out=True) == Decimal("28.50")


def test_a_figure_that_was_not_read_gives_no_ceiling_and_so_a_stop():
    assert rp.month_ceiling(new_york(20, "12:00"), None) is None


@pytest.mark.parametrize("snapshot", [
    {"cash_exposure_usd": "1", "month": "2026-12"},
    {"cash_exposure_usd": "1", "month": "2026-12", "cash_ceiling_usd": "nan"},
    {"cash_exposure_usd": "1", "month": "2026-12", "cash_ceiling_usd": "-1"},
    {"cash_exposure_usd": "1", "month": "2026-12", "cash_ceiling_usd": "much"},
    {"cash_exposure_usd": "1", "month": "2026-11", "cash_ceiling_usd": "30.00"}])
def test_a_missing_unreadable_non_finite_or_wrong_month_figure_reads_as_none(snapshot):
    made = deps(good())
    made.base_guard.snapshot = lambda: snapshot
    assert rp.month_reading(made.base_guard, TODAY) == (None, None)


def test_the_figure_and_the_installed_cap_come_from_one_read_of_the_document():
    made = deps(good())
    made.base_guard.snapshot = lambda: {"cash_exposure_usd": "1.5", "month": "2026-12", "cash_ceiling_usd": "40.00"}
    assert rp.month_reading(made.base_guard, TODAY) == (Decimal("1.5"), Decimal("40.00"))


def test_a_run_whose_installed_cap_is_missing_stops_for_the_month_through_the_command(monkeypatch, capsys):
    store = firestore()
    seed(store, D1)
    made = deps(good())
    made.base_guard.snapshot = lambda: {"cash_exposure_usd": "1", "month": "2026-12"}
    monkeypatch.setattr(rp, "_store", lambda: store)
    monkeypatch.setattr(rp.night, "real_deps", stand_in(made))
    monkeypatch.setattr(rp, "datetime", type("Now", (datetime.datetime,), {"now": classmethod(
        lambda cls, tz=None: datetime.datetime(2026, 12, 19, 12, tzinfo=tz))}))
    assert rp.main(["run", "--max-usd", "1", D1]) == 1 and made.raw_client.prompts == []
    assert capsys.readouterr().out.splitlines()[-1] == "[replay_music_choice] month=over_limit"


@pytest.mark.parametrize("now, most", [
    (new_york(18, "23:59"), "23.50"), (new_york(19, "00:00"), "23.50"),
    (new_york(19, "03:46"), "23.50"), (new_york(19, "03:47"), "23.50"), (new_york(19, "04:59"), "23.50"),
    (new_york(19, "05:00"), "24.00"), (new_york(19, "23:59"), "24.00"),
    (new_york(20, "04:59"), "24.00"), (new_york(20, "05:00"), "24.50"),
    (new_york(25, "04:59"), "26.50"), (new_york(25, "05:00"), "27.00"), (new_york(26), "27.50"), (new_york(28, "04:59"), "28.00"),
    (new_york(28, "05:00"), "28.50"), (new_york(29), "29.00"), (new_york(31, "04:59"), "29.50"), (new_york(31, "23:59"), "29.50"),
    (new_york(1, "04:59"), "14.50"),
])
def test_the_month_s_ceiling_keeps_half_a_unit_for_every_edition_of_december_still_to_come(now, most):
    assert rp.month_ceiling(now, POLICY) == Decimal(most)
    assert rp.month_ceiling(now.astimezone(datetime.timezone.utc), POLICY) == Decimal(most)


@pytest.mark.parametrize("now, most", [(new_york(29, "03:55"), "29.00"), (new_york(30, "04:10"), "29.50"), (new_york(31, "04:10"), "29.50"),
                                       (new_york(1, "03:55"), "15.00"), (new_york(29, "05:00"), "29.00"), (new_york(29, "23:59"), "29.00")])
def test_nothing_is_kept_for_an_edition_that_is_out_already(now, most):
    assert rp.month_ceiling(now, POLICY, edition_out=True) == Decimal(most)


@pytest.mark.parametrize("now", [new_york(30, "23:59", month=11), new_york(1, "00:00", month=1, year=2028),
                                 new_york(19, month=12, year=2028), new_york(19, month=12, year=2025)])
def test_a_month_outside_the_policy_s_valid_months_allows_nothing(now):
    assert rp.month_ceiling(now, POLICY) is None


def ceiling_run(figure, *moments, cap="1", days=(D1, D2)):
    store = fresh(*days)
    made = deps(good() * len(days))
    made.base_guard.snapshot = lambda: {"cash_exposure_usd": figure, "month": "2026-12", "cash_ceiling_usd": "30.00"}
    moments = list(moments)
    counts = rp.run_replay(store, made, list(days), max_usd=Decimal(cap), today=TODAY,
                           now=lambda: moments.pop(0) if len(moments) > 1 else moments[0])
    return counts, made


def test_the_figure_and_what_is_left_of_the_limit_may_reach_the_ceiling_and_not_pass_it_by_a_cent():
    assert ceiling_run("23.00", new_york(19), days=(D1,))[0]["stopped"] == 0
    for figure, now in (("23.01", new_york(19)), ("23.00", new_york(19, "04:59"))):
        counts, made = ceiling_run(figure, now)
        assert counts == {"nights": 0, "calls": 0, "stopped": rp.STOP_MONTH} and made.raw_client.prompts == []


def test_the_ceiling_is_read_again_before_each_day_so_a_run_that_passes_the_last_valid_month_stops():
    counts, made = ceiling_run("5.00", new_york(31, "23:59", year=2027), new_york(1, "00:00", month=1, year=2028))
    assert counts == {"nights": 1, "calls": 3, "stopped": rp.STOP_MONTH} and len(made.raw_client.prompts) == 3


def test_a_run_that_is_not_told_the_time_takes_the_start_of_its_day_which_is_the_stricter_figure(monkeypatch):
    asked = []
    monkeypatch.setattr(rp, "month_ceiling", lambda now, cap: asked.append(now))
    assert replay(fresh(D1), deps(good()), [D1])["stopped"] == rp.STOP_MONTH and asked == [new_york(19, "00:00")]


def test_a_month_over_its_limit_is_said_as_over_limit_without_the_figure(monkeypatch, capsys):
    store = firestore()
    seed(store, D1)
    made = deps(good())
    made.base_guard.snapshot = lambda: {"cash_exposure_usd": "23.01", "month": TODAY.strftime("%Y-%m"), "cash_ceiling_usd": "30.00"}
    monkeypatch.setattr(rp, "_store", lambda: store)
    monkeypatch.setattr(rp.night, "real_deps", stand_in(made))
    monkeypatch.setattr(rp, "datetime", type("Now", (datetime.datetime,), {"now": classmethod(
        lambda cls, tz=None: datetime.datetime(2026, 12, 19, 12, tzinfo=tz))}))
    assert rp.main(["run", "--max-usd", "1", D1]) == 1
    out = capsys.readouterr().out
    assert out.splitlines()[-1] == "[replay_music_choice] month=over_limit" and "23" not in out


def test_the_command_takes_the_ceiling_of_the_moment_and_not_of_the_start_of_the_day(monkeypatch, capsys):
    store = firestore()
    seed(store, D1)
    made = deps(good())
    made.base_guard.snapshot = lambda: {"cash_exposure_usd": "23.00", "month": "2026-12", "cash_ceiling_usd": "30.00"}  # 24.00 with the 1.00 asked for
    monkeypatch.setattr(rp, "_store", lambda: store)
    monkeypatch.setattr(rp.night, "real_deps", stand_in(made))
    monkeypatch.setattr(rp, "datetime", type("Now", (datetime.datetime,), {"now": classmethod(
        lambda cls, tz=None: datetime.datetime(2026, 12, 19, 5, tzinfo=tz))}))
    assert rp.main(["run", "--max-usd", "1", D1]) == 0 and "month=under_limit" in capsys.readouterr().out


def timed(ticks, days):
    store = fresh(*days)
    made = deps(good() * len(days))
    counts = rp.run_replay(store, made, days, max_usd=Decimal("1.25"), today=TODAY, max_minutes=Decimal("75"),
                           clock=iter(ticks).__next__)
    return counts, made


def test_the_replay_stops_by_itself_before_a_new_day_when_75_minutes_have_passed():
    counts, made = timed([0, 10, 4500], [D1, D2])
    assert counts == {"nights": 1, "calls": 3, "stopped": rp.STOP_TIME} and len(made.raw_client.prompts) == 3


def test_the_replay_goes_on_one_second_before_75_minutes():
    counts, made = timed([0, 10, 4499], [D1, D2])
    assert counts["nights"] == 2 and counts["stopped"] == 0


def test_max_minutes_is_75_by_default_and_a_bad_value_is_refused(monkeypatch, capsys):
    store = firestore()
    seed(store, D1)
    monkeypatch.setattr(rp, "_store", lambda: store)
    monkeypatch.setattr(rp.night, "real_deps", stand_in(deps(good())))
    seen = []
    real = rp.run_replay
    monkeypatch.setattr(rp, "run_replay", lambda *a, **k: seen.append(k["max_minutes"]) or real(*a, **k))
    assert rp.main(["run", "--max-usd", "1", D1]) == 0 and seen == [Decimal("75")]
    capsys.readouterr()
    for bad in ("0", "-5", "abc", "nan", "86"):
        assert rp.main(["run", "--max-usd", "1", "--max-minutes", bad, D1]) == 2
    assert capsys.readouterr().out.splitlines() == [rp.REFUSED_LINE % rp.REFUSE_MINUTES] * 5
