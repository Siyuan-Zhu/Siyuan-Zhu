"""The test of the last seven scenes: twelve past nights asked once more, through fakes. Invented posts only."""

from __future__ import annotations

import json
import logging
import sys
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import pytest

from scripts import compare_notice as cn
from scripts import compare_scenes as cs
from src.state_store import InMemoryStateStore
from src.zeitgeist import adk_pipeline as pipeline
from src.zeitgeist import evidence_archive, last_scenes, notice
from tests.test_compare_notice import FakeClient, FakeGuard, _prompt, _reply

MODEL = "gemini-4-neon"
FIRST = date(2026, 12, 5)
DAYS = [(FIRST + timedelta(days=n)).isoformat() for n in range(19)]
DECEMBER_12 = DAYS.index("2026-12-12")


def _asked(day):
    """Each night's own request, so that a request sent for another night shows."""
    return _prompt(history=f"Ember, Word of {day}")


def _attempt(day, **changed):
    return {"pass": "main", "attempt": 1, "packet": True, "model": MODEL, "request_text": _asked(day),
            "reply_text": "{}", **changed}


def _store(*, without=(), attempts=None, scene="the real scene of {}"):
    store = InMemoryStateStore()
    for day in DAYS:
        if day in without:
            continue
        run_id = f"daily_run:{day}:77:1"
        store.save_run_record(run_id, {"kind": "daily_run", "date": day, "run_id": run_id,
                                       "written_at": f"{day}T06:00:00+00:00"})
        published = {"word": f"Word of {day}", "gloss": f"Sentence of {day}", "visual_anchor": scene.format(day)}
        evidence_archive.write_archive(store, evidence_archive.archive_documents(date_iso=day, run_id=run_id, parts={
            "director_attempts": (attempts or {}).get(day, [_attempt(day)]),
            "commissions": [{"pass": "main", "word": "Unpublished", "gloss": "", "visual_anchor": "an unpublished scene"},
                            {"pass": "published", **published}]}))
    return store


def _new(n):
    return f"later scene {n}"


WORDS = ("Lantern", "Kiln", "Ash", "Draft", "Hearth", "Ledger", "Spindle", "Gauge", "Tallow", "Quarry", "Ferry", "Loom")


def _answers(prompt, n, **changed):
    return json.dumps({**json.loads(_reply(word=WORDS[n - 1])), "visual_anchor": _new(n), **changed})


def _run(store, client=None, guard=None, max_usd="3.50", model=MODEL):
    return cs.run_test(store, client or FakeClient(_answers), guard or FakeGuard(cost="0.29"), model=model,
                       max_usd=Decimal(max_usd))


def _stored(store):
    return {record["date"]: record for record in store.load_run_records(kind=cs.KIND, limit=100)}


# What is asked


def test_the_twelve_nights_are_asked_once_each_in_the_order_of_their_dates():
    client, store = FakeClient(_answers), _store()
    assert _run(store, client) == {"nights": 12, "ready": 12, "calls": 12, "readable": 12, "stopped": 0}
    sent = [call["contents"] for call in client.models.calls]
    assert [day for text in sent for day in DAYS if f"Word of {day}]" in text] == DAYS[DECEMBER_12:]
    assert sorted(_stored(store)) == DAYS[DECEMBER_12:] and DAYS[-1] == "2026-12-23"
    assert {call["model"] for call in client.models.calls} == {MODEL}
    assert all(call["config"] == pipeline._director_config(MODEL, 0.3) for call in client.models.calls)
    assert all(record["valid"] is True for record in _stored(store).values())


def test_a_request_is_the_archived_one_with_the_seven_scenes_and_nothing_else():
    client = FakeClient(_answers)
    _run(_store(), client)
    real = [f"the real scene of {day}" for day in DAYS]
    assert client.models.calls[0]["contents"] == last_scenes.tell(_asked("2026-12-12"), real[6::-1])


def test_a_night_hears_the_new_scenes_of_the_test_and_the_real_ones_from_before_it():
    """In service each night would hear what the nights before it asked for with the same change on."""
    client = FakeClient(_answers)
    _run(_store(), client)
    assert last_scenes.told(client.models.calls[2]["contents"]) == [
        _new(2), _new(1), *(f"the real scene of {day}" for day in DAYS[DECEMBER_12 - 1:1:-1])]
    assert last_scenes.told(client.models.calls[11]["contents"]) == [_new(n) for n in range(11, 4, -1)]


def test_a_scene_is_told_as_it_would_be_in_service_on_one_line_and_cut():
    client = FakeClient(_answers)
    _run(_store(scene="a  long\nscene of {} " + "x" * 300), client)
    told = last_scenes.told(client.models.calls[0]["contents"])[0]
    assert told.startswith("a long scene of 2026-12-11 xx") and len(told) == last_scenes.MAX_CHARS


def test_an_answer_that_cannot_be_read_leaves_the_real_scene_for_the_nights_after():
    client = FakeClient(lambda prompt, n: "no JSON" if n == 1 else _answers(prompt, n))
    store = _store()
    assert _run(store, client) == {"nights": 12, "ready": 12, "calls": 12, "readable": 11, "stopped": 0}
    assert last_scenes.told(client.models.calls[1]["contents"])[0] == "the real scene of 2026-12-12"


def test_a_refused_word_still_leaves_its_scene_to_read():
    """The night's rule on words is not what is tested, and a second question would cost a second time."""
    client = FakeClient(lambda prompt, n: _answers(prompt, n, word="Ember") if n == 1 else _answers(prompt, n))
    store = _store()
    assert _run(store, client)["readable"] == 12
    assert _stored(store)["2026-12-12"]["valid"] is False
    assert last_scenes.told(client.models.calls[1]["contents"])[0] == _new(1)


# What stops it before any question


@pytest.mark.parametrize("store, ready", [
    (lambda: _store(without=["2026-12-20"]), 8),        # and the three nights after it, which hear its scene
    (lambda: _store(attempts={"2026-12-14": []}), 11),
    (lambda: _store(attempts={"2026-12-14": [_attempt("2026-12-14", model="another-model")]}), 11),
    (lambda: _store(attempts={"2026-12-14": [_attempt("2026-12-14", request_text=last_scenes.tell(_asked("2026-12-14"), ["a"]))]}), 11),
    (lambda: _store(attempts={"2026-12-14": [_attempt("2026-12-14", request_text=_asked("2026-12-14").replace("Return JSON with keys", "Answer with"))]}), 11),
    (lambda: _store(attempts={"2026-12-14": [_attempt("2026-12-14", request_text=notice.apply(_asked("2026-12-14"), pipeline._SLATE_LINE)[0])]}), 11),
    (lambda: _store(attempts={"2026-12-14": [_attempt("2026-12-14", request_text=_asked("2026-12-14") + "Each sample title begins with its post number. Before the commission, list 8 candidate words.")]}), 11),
    (lambda: _store(attempts={"2026-12-14": [_attempt("2026-12-14", request_text=_asked("2026-12-14").replace("sample_titles=[", "sample_titles=["  "[", 1))]}), 11),
    (lambda: _store(attempts={"2026-12-14": [_attempt("2026-12-14", request_text=_prompt(ids=()))]}), 11),
], ids=["a night missing", "no request kept", "another model", "scenes heard already", "no place for the scenes",
        "asked with the notice", "asked with the notice as it was worded before", "titles that cannot be read", "no themes"])
def test_nothing_is_asked_when_a_night_is_not_ready(store, ready):
    client = FakeClient(_answers)
    counts = _run(store(), client)
    assert counts == {"nights": 12, "ready": ready, "calls": 0, "readable": 0, "stopped": cs.STOP_NOT_READY}
    assert client.models.calls == []


def test_a_night_without_a_scene_leaves_it_and_the_nights_that_would_hear_it_unready():
    store = _store()
    meta = "2026-12-10:daily_run:2026-12-10:77:1"
    chunk = store.load_evidence_archive_doc(f"{meta}:commissions:0")
    chunk["entries"][1]["visual_anchor"] = " "
    store.save_evidence_archive_doc(f"{meta}:commissions:0", chunk)
    assert _run(store)["ready"] == 6


def test_a_missing_night_before_the_test_leaves_the_nights_after_it_unready():
    assert _run(_store(without=["2026-12-11"]))["ready"] == 5


def test_a_limit_of_nothing_checks_the_nights_for_free():
    client, store = FakeClient(_answers), _store()
    assert _run(store, client, max_usd="0") == {"nights": 12, "ready": 12, "calls": 0, "readable": 0, "stopped": 0}
    assert client.models.calls == [] and _stored(store) == {}


# The money


def test_twelve_questions_fit_the_limit_at_their_full_price_and_a_dearer_one_is_not_sent():
    assert _run(_store(), guard=FakeGuard(cost="0.29"))["calls"] == 12
    client = FakeClient(_answers)
    counts = _run(_store(), client, FakeGuard(cost="0.40"))
    assert (counts["calls"], counts["stopped"]) == (8, cn.STOP_CAP) and len(client.models.calls) == 8


def test_what_earlier_starts_cost_counts_against_the_same_limit():
    store = _store()
    assert _run(store, guard=FakeGuard(cost="0.40"))["calls"] == 8
    client = FakeClient(_answers)
    assert _run(store, client, FakeGuard(cost="0.40"))["calls"] == 0
    assert client.models.calls == []


def test_a_second_start_goes_on_where_the_first_ended_and_asks_nothing_twice():
    store = _store()
    _run(store, guard=FakeGuard(cost="0.29", block_after=3))
    assert sorted(_stored(store)) == DAYS[DECEMBER_12:DECEMBER_12 + 3]
    client = FakeClient(lambda prompt, n: _answers(prompt, n + 3))
    assert _run(store, client)["calls"] == 9
    assert last_scenes.told(client.models.calls[0]["contents"])[:3] == [_new(3), _new(2), _new(1)]
    assert _run(store, client)["calls"] == 0 and len(client.models.calls) == 9


def test_a_refusal_of_the_spend_guard_ends_the_run():
    counts = _run(_store(), guard=FakeGuard(cost="0.29", block_after=3))
    assert (counts["calls"], counts["stopped"]) == (3, cn.STOP_BLOCKED)


def test_a_question_that_brings_no_answer_ends_the_run_at_its_full_price():
    """Otherwise an outage would pay for twelve questions and answer none."""
    store = _store()
    client = FakeClient(lambda prompt, n: ConnectionError("invented outage") if n == 2 else _answers(prompt, n))
    counts = _run(store, client)
    assert (counts["calls"], counts["stopped"], len(client.models.calls)) == (2, cs.STOP_NO_REPLY, 2)
    assert _stored(store)["2026-12-13"]["cost_usd"] == "0.29"


def test_an_answer_that_cannot_be_stored_ends_the_run(monkeypatch):
    monkeypatch.setattr(cn.run_record, "write_run_record", lambda *_: False)
    client = FakeClient(_answers)
    assert _run(_store(), client)["stopped"] == cn.STOP_UNSTORED and client.models.calls == []


@pytest.mark.parametrize("text", ["3.51", "-1", "nan", "inf", "", "three"])
def test_a_limit_above_three_and_a_half_dollars_is_refused(text, capsys):
    assert cs.main(["run", "--max-usd", text] if text != "-1" else ["run", "--max-usd=-1"]) == 2
    assert capsys.readouterr().out == cs.REFUSED_LINE % cn.REFUSE_CAP + "\n"


def test_it_stands_apart_from_the_comparison_it_borrows_from():
    store = _store()
    _run(store)
    assert store.load_run_records(kind=cn.KIND, limit=10) == []
    assert {record["run_id"] for record in _stored(store).values()} == {f"{cs.KIND}:{day}:scenes" for day in DAYS[DECEMBER_12:]}


# What it says in public


class MonthGuard(FakeGuard):
    """A guard whose month has a ceiling of 30 and this much of it in use."""

    def __init__(self, used="5"):
        super().__init__(cost="0.29")
        self.used = used

    def snapshot(self):
        return {"cash_ceiling_usd": "30", "cash_exposure_usd": self.used}


def _main(monkeypatch, store, client, *args, used="5", today="2026-12-24"):
    monkeypatch.setattr(cs, "_store", lambda: store)
    monkeypatch.setattr(cs, "_today", lambda: today)
    monkeypatch.setattr(cs, "_client_and_guard", lambda: (client, MonthGuard(used)) if client else (None, None))
    monkeypatch.setenv("ZEITGEIST_DIRECTOR_MODEL", MODEL)
    return cs.main(["run", "--max-usd", *args])


def test_the_log_holds_numbers_only(monkeypatch, capsys):
    assert _main(monkeypatch, _store(), FakeClient(_answers), "3.50") == 0
    assert capsys.readouterr() == ("[compare_scenes] nights=12 ready=12 calls=12 readable=12 stopped=0\n", "")


def test_what_a_library_prints_stays_inside(monkeypatch, capsys):
    def loud(prompt, n):
        print("a private title")
        print("a private title", file=sys.stderr)
        logging.getLogger("invented").critical("a private title")
        return _answers(prompt, n)
    earlier = logging.StreamHandler(sys.stderr)      # set up before the tool, so it writes past the redirect
    logging.getLogger("invented").addHandler(earlier)
    try:
        assert _main(monkeypatch, _store(), FakeClient(loud), "3.50") == 0
    finally:
        logging.getLogger("invented").removeHandler(earlier)
    assert capsys.readouterr() == ("[compare_scenes] nights=12 ready=12 calls=12 readable=12 stopped=0\n", "")


def test_another_model_than_a_gemini_4_is_refused(monkeypatch, capsys):
    monkeypatch.setattr(cs, "_model", lambda: "gemini-3.8-flash")
    assert cs.main(["run", "--max-usd", "0"]) == 2
    assert capsys.readouterr().out == cs.REFUSED_LINE % cn.REFUSE_MODEL + "\n"


@pytest.mark.parametrize("error", [RuntimeError, KeyboardInterrupt, SystemExit])
def test_an_error_prints_no_message_of_its_own(monkeypatch, capsys, error):
    def broken():
        raise error("a private title")
    monkeypatch.setattr(cs, "_store", broken)
    monkeypatch.setattr(cs, "_client_and_guard", lambda: (FakeClient(), FakeGuard()))
    monkeypatch.setenv("ZEITGEIST_DIRECTOR_MODEL", MODEL)
    assert cs.main(["run", "--max-usd", "3.50"]) == 3
    assert capsys.readouterr() == (cs.FAILED_LINE + "\n", "")


def test_a_free_check_needs_no_key_and_a_question_does(monkeypatch, capsys):
    assert _main(monkeypatch, _store(), None, "0") == 0
    assert "ready=12 calls=0" in capsys.readouterr().out
    assert _main(monkeypatch, _store(), None, "3.50") == 2
    assert capsys.readouterr().out == cs.REFUSED_LINE % cn.REFUSE_CLIENT + "\n"


@pytest.mark.parametrize("today, used, asked", [
    ("2026-12-24", "21.70", 12),        # 3.50 for the test, and 0.60 for each of the eight editions from the 24th to the 31st
    ("2026-12-24", "21.71", 0),
    ("2026-12-31", "25.90", 12),
    ("2026-12-31", "25.91", 0),
])
def test_a_month_that_could_not_also_pay_the_editions_to_come_is_refused(monkeypatch, capsys, today, used, asked):
    store, client = _store(), FakeClient(_answers)
    assert _main(monkeypatch, store, client, "3.50", used=used, today=today) == (0 if asked else 2)
    assert len(_stored(store)) == asked
    if not asked:
        assert capsys.readouterr().out == cs.REFUSED_LINE % cs.REFUSE_NO_ROOM + "\n"


def test_the_day_goes_by_the_clock_of_the_ledger(monkeypatch):
    class Evening(datetime):
        @classmethod
        def now(cls, tz=None):      # 20:30 on December 31 in New York; the ledger is January's already
            return datetime(2027, 1, 1, 1, 30, tzinfo=timezone.utc).astimezone(tz)
    monkeypatch.setattr(cs, "datetime", Evening)
    assert cs._today() == "2027-01-01"


def test_the_free_check_reads_no_month(monkeypatch, capsys):
    assert _main(monkeypatch, _store(), FakeClient(), "0", used="30") == 0
    assert "ready=12 calls=0" in capsys.readouterr().out


def test_an_unready_night_fails_the_step(monkeypatch, capsys):
    assert _main(monkeypatch, _store(without=["2026-12-23"]), None, "0") == 3
    assert f"ready=11 calls=0 readable=0 stopped={cs.STOP_NOT_READY}" in capsys.readouterr().out


# The page for the reader


def _page(store=None, seed="7"):
    store = store or _store()
    if not _stored(store):
        _run(store)
    return cs.build_page(cs.load_nights(store, MODEL), list(_stored(store).values()), seed=seed)


def test_each_night_stands_as_two_unlabelled_wishes_with_their_own_word_and_sentence():
    page = _page()
    assert sorted(page["pairs"]) == DAYS[DECEMBER_12:]
    for day, pair in page["pairs"].items():
        real = {"word": f"Word of {day}", "gloss": f"Sentence of {day}", "scene": f"the real scene of {day}"}
        letter = next(letter for letter, arm in page["key"]["pairs"][day].items() if arm == cs.REAL)
        assert pair[letter] == real
        other = pair["B" if letter == "A" else "A"]
        assert other["word"] in WORDS and other["scene"].startswith("later scene") and set(other) == set(real)
    assert {letters["A"] for letters in page["key"]["pairs"].values()} == {cs.REAL, cs.NEW}


def test_the_two_rows_of_nights_show_neither_which_is_which_nor_link_to_the_pairs():
    page = _page()
    assert list(page["rows"]) == ["C", "D"] == list(page["key"]["rows"])
    assert all(list(pair) == ["A", "B"] for pair in page["pairs"].values())
    row = next(name for name, arm in page["key"]["rows"].items() if arm == cs.NEW)
    assert page["rows"][row] == {day: _new(n) for n, day in enumerate(DAYS[DECEMBER_12:], 1)}
    assert not any(name in json.dumps([page["pairs"], page["rows"]]) for name in (cs.REAL, f'"{cs.NEW}"', "valid", MODEL))


@pytest.mark.parametrize("changed", [{"word": "Ember"}, {"gloss": "long " * 24}, {"gloss": "one\nline"},
                                     {"visual_anchor": "Invented title one for cluster_a"}])
def test_a_refused_answer_would_show_itself_beside_a_published_one(changed):
    store = _store()
    _run(store, FakeClient(lambda prompt, n: _answers(prompt, n, **(changed if n == 1 else {}))))
    page = _page(store)
    assert "2026-12-12" not in page["pairs"] and page["key"]["only_in_rows"] == ["2026-12-12"]
    assert all("2026-12-12" in row for row in page["rows"].values()) and page["key"]["left_out"] == []


@pytest.mark.parametrize("word, night", [("Lantern", "2026-12-14"), ("Word of 2026-12-13", "2026-12-14")])
def test_a_word_that_stands_twice_would_show_a_new_side_so_only_its_first_pair_stays(word, night):
    """No published word comes back within thirty days."""
    store = _store()
    _run(store)
    record = store.load_run_record(f"{cs.KIND}:{night}:scenes")
    cn.run_record.write_run_record(store, record["run_id"], {**record, "word": word})
    page = _page(store)
    assert page["key"]["only_in_rows"] == [night] and len(page["pairs"]) == 11 and night in page["rows"]["C"]


def test_the_page_needs_no_setting_of_the_model():
    store = _store()
    _run(store)
    page = cs.build_page(cs.load_nights(store, "another-model"), list(_stored(store).values()), seed="7")
    assert len(page["pairs"]) == 12


def test_the_reader_sees_a_long_scene_whole():
    page = _page(_store(scene="{} " + "long " * 80 + "end"))
    assert all(any(shown["scene"].endswith("end") for shown in pair.values()) for pair in page["pairs"].values())


def test_a_night_without_a_readable_answer_is_left_out_of_both_and_named_in_the_key():
    store = _store()
    _run(store, FakeClient(lambda prompt, n: "no JSON" if n == 1 else _answers(prompt, n)))
    page = _page(store)
    assert "2026-12-12" not in page["pairs"] and all("2026-12-12" not in row for row in page["rows"].values())
    assert page["key"]["left_out"] == ["2026-12-12"]


def test_the_letters_of_the_rows_are_drawn_too():
    assert {_page(seed=str(n))["key"]["rows"]["C"] for n in range(8)} == {cs.REAL, cs.NEW}


def test_the_same_seed_gives_the_same_letters_and_another_seed_others():
    assert _page(seed="7") == _page(seed="7") and _page(seed="7")["key"] != _page(seed="8")["key"]


def test_the_page_is_written_for_the_owner_only_and_never_in_actions_or_a_checkout(monkeypatch, tmp_path, capsys):
    store = _store()
    _run(store)
    monkeypatch.setattr(cs, "_store", lambda: store)
    monkeypatch.setenv("ZEITGEIST_DIRECTOR_MODEL", MODEL)
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    out = tmp_path / "page"
    assert cs.main(["page", str(out), "--seed", "7"]) == 0
    assert {p.relative_to(out).as_posix() for p in out.rglob("*.json")} == set(cs.PAGE_FILES.values())
    assert all(p.stat().st_mode & 0o077 == 0 for p in out.rglob("*"))
    assert capsys.readouterr().out == "[compare_scenes] pairs=12 only_in_rows=0 left_out=0\n"
    assert cs.main(["page", str(out), "--seed", "7"]) == 2                              # never over an earlier page
    assert cs.main(["page", str(cs.ROOT / "page"), "--seed", "7"]) == 2
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    assert cs.main(["page", str(tmp_path / "other"), "--seed", "7"]) == 2
