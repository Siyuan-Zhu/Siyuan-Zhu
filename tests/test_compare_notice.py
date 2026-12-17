"""The notice comparison: run on archived nights through fakes, the blind page, and the score. Invented posts only."""

from __future__ import annotations

import json
import os
import stat
from decimal import Decimal
from types import SimpleNamespace

import pytest

from scripts import compare_notice as cn
from src.state_store import InMemoryStateStore
from src.zeitgeist import adk_pipeline as pipeline
from src.zeitgeist import evidence_archive, notice
from src.zeitgeist.spend_guard import SpendBlocked

MODEL = "gemini-4-neon"
DATES = ("2026-12-01", "2026-12-02", "2026-12-03")


def _prompt(history="Ember, Tide", ids=("cluster_a", "cluster_b")):
    lines = ["You are the Editorial Director.", "", f"Forbidden 30-day history words: [{history}]",
             "Top Candidate Clusters:"]
    for cid in ids:
        titles = [f"Invented title one for {cid}", f"Invented title two for {cid}"]
        lines.append(f"- Cluster {cid}: commission_score=1.00, keywords=['kiln'], sample_titles={titles!r}")
    return "\n".join(lines) + "\nReturn JSON with keys: selected_cluster_id, word.\n" + pipeline._SLATE_LINE


def _reply(word="Lantern", chosen="cluster_a", posts=("1.1",)):
    return json.dumps({
        "selected_cluster_id": chosen, "word": word, "gloss": "A small light kept going",
        "commissioned_thesis": "An invented thesis.", "visual_anchor": "a lamp on a sill",
        "unsplash_queries": ["lamp on sill", "window at dusk", "kept flame"],
        "imagen_commission_prompt": "a lamp", "palette_hex": ["#000000"] * 5,
        "candidate_words": [{"word": w, "fit": "fits", "angle": "said", "posts": list(posts)}
                            for w in (word, "Kiln", "Ash", "Draft", "Hearth", "Ledger", "Spindle", "Gauge")],
        "says_beyond": "It says what the waiting did.", "objection": "Too soft.", "runner_up": "Kiln",
    })


class Reply:
    def __init__(self, text, usage=None):
        self.text = text
        self.usage_metadata = usage


class FakeModels:
    def __init__(self, answer):
        self.answer = answer
        self.calls = []

    def generate_content(self, **kwargs):
        self.calls.append(kwargs)
        result = self.answer(kwargs["contents"], len(self.calls))
        if isinstance(result, BaseException):
            raise result
        return result if isinstance(result, Reply) else Reply(result)

    def count_tokens(self, **kwargs):
        raise AssertionError("the fake guard never counts")


class FakeClient:
    def __init__(self, answer=lambda prompt, n: _reply()):
        self.models = FakeModels(answer)


class FakeGuard:
    """What guard_genai_client uses of a guard: each call reserves the cost; after block_after calls it refuses."""

    automatic_accounting_enabled = False

    def __init__(self, cost="0.40", block_after=None):
        self.cost = cost
        self.block_after = block_after
        self.dispatched = 0

    def bounded_genai_request(self, operation, kwargs, **_):
        return kwargs

    def counted_genai_admission(self, operation, bounded, count_tokens):
        return {"maximum": self.cost, "reference": "ref",
                "input_token_usd_per_million": "3", "output_token_usd_per_million": "15"}

    def call(self, provider, operation, maximum, fn, *, expected_reference=None):
        if self.block_after is not None and self.dispatched >= self.block_after:
            raise SpendBlocked("invented refusal")
        self.dispatched += 1
        return fn()


def _store(dates=DATES, *, archived=DATES, attempts=None):
    store = InMemoryStateStore()
    for day in dates:
        run_id = f"daily_run:{day}:77:1"
        store.save_run_record(run_id, {"kind": "daily_run", "date": day, "run_id": run_id,
                                       "written_at": f"{day}T06:00:00+00:00"})
        if day not in archived:
            continue
        entries = attempts if attempts is not None else [
            {"pass": "main", "attempt": 1, "packet": True, "model": MODEL, "request_text": _prompt(),
             "reply_text": "{}"},
        ]
        documents = evidence_archive.archive_documents(
            date_iso=day, run_id=run_id, parts={"director_attempts": entries})
        evidence_archive.write_archive(store, documents)
    return store


def _run(store, client=None, guard=None, max_usd="5"):
    return cn.run_comparison(store, client or FakeClient(), guard or FakeGuard(), model=MODEL,
                             max_usd=Decimal(max_usd))


def _stored(store):
    return {(r["date"], r["arm"]): r for r in store.load_run_records(kind=cn.KIND, limit=100)}


# The run


def test_each_night_sends_the_archived_prompt_and_the_notice_prompt_once():
    client = FakeClient()
    counts = _run(_store(dates=DATES[:1]), client)
    prompts = [call["contents"] for call in client.models.calls]
    assert sorted(prompts) == sorted([_prompt(), notice.apply(_prompt(), pipeline._SLATE_LINE)[0]])
    assert {call["model"] for call in client.models.calls} == {MODEL}
    assert counts == {"nights": 1, "calls": 2, "skipped": 0, "stopped": 0}


def test_records_hold_the_chosen_candidate_titles_searches_and_notice_reasons():
    store = _store(dates=DATES[:1])
    _run(store)
    records = _stored(store)
    today, new = records[(DATES[0], "today")], records[(DATES[0], "notice")]
    for record in (today, new):
        assert record["kind"] == "notice_compare_2"
        assert (record["word"], record["gloss"], record["chosen_cluster_id"]) == (
            "Lantern", "A small light kept going", "cluster_a")
        assert record["thesis"] == "An invented thesis."
        assert record["titles"] == ["Invented title one for cluster_a", "Invented title two for cluster_a"]
        assert record["searches"] == ["lamp on sill", "window at dusk", "kept flame"]
        assert record["valid"] is True and record["reason"] == "valid"
    assert "notice" not in today
    assert new["notice"]["supported"] is True and new["notice"]["posts"] == ["1.1"]
    assert new["notice"]["runner_up"] == "Kiln"
    assert today["run_id"] == f"notice_compare_2:{DATES[0]}:today"


def test_a_second_start_calls_nothing_for_stored_nights():
    store = _store()
    _run(store)
    client = FakeClient()
    counts = _run(store, client)
    assert client.models.calls == []
    assert counts["calls"] == 0


def test_which_arm_goes_first_alternates_by_night():
    client = FakeClient()
    _run(_store(dates=DATES[:2]), client)
    firsts = [client.models.calls[0]["contents"], client.models.calls[2]["contents"]]
    assert (firsts[0] == _prompt()) != (firsts[1] == _prompt())


def test_a_night_without_an_archive_is_skipped_and_counted():
    store = _store(archived=DATES[:2])
    counts = _run(store)
    assert counts["skipped"] == 1 and counts["nights"] == 3 and len(_stored(store)) == 4


def test_only_the_first_main_packet_attempt_that_was_not_a_retry_is_used():
    retry = _prompt(history="Ember").replace("Forbidden", "\nPREVIOUS ATTEMPT REJECTED: invented\nForbidden")
    attempts = [
        {"pass": "main", "attempt": 1, "packet": False, "request_text": _prompt(history="Legacy")},
        {"pass": "main", "attempt": 2, "packet": True, "request_text": retry},
        {"pass": "revision:1", "attempt": 1, "packet": True, "request_text": _prompt(history="Revision")},
        {"pass": "main", "attempt": 3, "packet": True, "request_text": _prompt(history="Chosen")},
    ]
    client = FakeClient()
    _run(_store(dates=DATES[:1], attempts=attempts), client)
    assert _prompt(history="Chosen") in [call["contents"] for call in client.models.calls]


def test_a_night_whose_prompt_has_no_list_line_is_skipped_without_a_call():
    attempts = [{"pass": "main", "attempt": 1, "packet": True, "request_text": "no list line here"}]
    client = FakeClient()
    counts = _run(_store(dates=DATES[:1], attempts=attempts), client)
    assert client.models.calls == [] and counts["skipped"] == 1


def test_an_invalid_reply_is_stored_as_such_and_never_asked_again():
    def answer(prompt, n):
        return "not json" if prompt != _prompt() else _reply(word="Ember")

    store = _store(dates=DATES[:1])
    _run(store, FakeClient(answer))
    records = _stored(store)
    assert records[(DATES[0], "notice")]["valid"] is False
    assert records[(DATES[0], "notice")]["reason"].startswith("unreadable")
    # Ember is in that night's history line, so today's arm is invalid too.
    assert records[(DATES[0], "today")]["valid"] is False
    assert "30 days" in records[(DATES[0], "today")]["reason"]
    again = FakeClient()
    _run(store, again)
    assert again.models.calls == []


def test_a_candidate_that_was_not_shown_is_mapped_to_the_top_group_as_live():
    store = _store(dates=DATES[:1])
    _run(store, FakeClient(lambda prompt, n: _reply(chosen="cluster_z")))
    for record in _stored(store).values():
        assert record["valid"] is True and record["chosen_mapped"] is True
        assert record["chosen_cluster_id"] == "cluster_a" and record["titles"][0].endswith("cluster_a")
    assert _stored(store)[(DATES[0], "notice")]["notice"]["support_reason"] == "chosen_id_not_shown"


def test_a_reply_that_copies_a_title_is_refused_for_both_arms():
    prompt = _prompt().replace("Invented title one for cluster_a", "the long night train waits beside the empty platform again")
    attempts = [{"pass": "main", "attempt": 1, "packet": True, "request_text": prompt}]
    copied = json.loads(_reply())
    copied["commissioned_thesis"] = "Here the long night train waits beside the empty platform again."
    store = _store(dates=DATES[:1], attempts=attempts)
    _run(store, FakeClient(lambda prompt, n: json.dumps(copied)))
    assert {record["reason"] for record in _stored(store).values()} == {"Echoes source text"}


def test_a_failed_call_is_stored_and_not_repeated():
    store = _store(dates=DATES[:1])
    _run(store, FakeClient(lambda prompt, n: TimeoutError("invented")))
    assert len(_stored(store)) == 2
    assert {r["reason"] for r in _stored(store).values()} == {"no_reply:TimeoutError"}


def test_the_run_stops_before_a_call_that_could_pass_the_cap():
    client = FakeClient()
    store = _store()
    counts = _run(store, client, FakeGuard(cost="0.40"), max_usd="1.00")
    assert len(client.models.calls) == 2 and counts["stopped"] == 1 and len(_stored(store)) == 2
    # A call that takes the total exactly to the cap is allowed.
    assert _run(_store(), FakeClient(), FakeGuard(cost="0.40"), max_usd="0.80")["calls"] == 2
    # Money stored by an earlier start counts against the cap.
    later = FakeClient()
    assert _run(store, later, FakeGuard(cost="0.40"), max_usd="1.00")["calls"] == 0
    assert later.models.calls == []


def test_a_reply_that_reports_its_tokens_counts_at_what_it_used():
    # 1,000 in at 3 and 3,000 out at 15 per million: 0.048, against a reserved 0.40.
    usage = SimpleNamespace(prompt_token_count=1000, total_token_count=4000)
    client = FakeClient(lambda prompt, n: Reply(_reply(), usage))
    store = _store()
    counts = _run(store, client, FakeGuard(cost="0.40"), max_usd="0.60")
    # Five calls use 0.240; a sixth, held at 0.40, could pass 0.60.
    assert counts["calls"] == min(5, 2 * len(DATES))
    assert {record["cost_usd"] for record in _stored(store).values()} == {"0.048"}


@pytest.mark.parametrize("usage", [None, SimpleNamespace(prompt_token_count=None, total_token_count=10),
                                   SimpleNamespace(prompt_token_count=20, total_token_count=10)])
def test_a_reply_with_unusable_token_counts_keeps_its_reserved_cost(usage):
    store = _store(dates=DATES[:1])
    _run(store, FakeClient(lambda prompt, n: Reply(_reply(), usage)))
    assert {record["cost_usd"] for record in _stored(store).values()} == {"0.40"}


def test_spend_blocked_stops_the_run_and_keeps_what_is_stored():
    store = _store()
    counts = _run(store, FakeClient(), FakeGuard(block_after=3))
    assert counts["stopped"] == cn.STOP_BLOCKED and counts["calls"] == 3
    assert len(_stored(store)) == 3


class AfterCallGuard(FakeGuard):
    """Refuses after the call was made, as a ledger write with an unknown outcome does."""

    def call(self, provider, operation, maximum, fn, *, expected_reference=None):
        fn()
        raise SpendBlocked("invented outcome unknown")


def test_spend_blocked_after_a_call_stores_it_as_failed_and_stops():
    store = _store()
    client = FakeClient()
    counts = _run(store, client, AfterCallGuard())
    assert len(client.models.calls) == 1 and counts["stopped"] == cn.STOP_BLOCKED
    (record,) = _stored(store).values()
    assert record["reason"] == "no_reply:SpendBlocked" and record["cost_usd"] == "0.40"


def test_a_run_that_dies_after_the_paid_reply_never_pays_for_it_again():
    class Dies(BaseException):
        pass

    store, real_save, saves = _store(dates=DATES[:1]), InMemoryStateStore.save_run_record, []

    def save(run_id, document):
        saves.append(document["reason"])
        if len(saves) == 2:
            raise Dies()
        real_save(store, run_id, document)

    store.save_run_record = save
    first = FakeClient()
    with pytest.raises(Dies):
        _run(store, first)
    assert saves == ["no_reply:interrupted", "valid"] and len(first.models.calls) == 1
    del store.save_run_record
    second = FakeClient()
    _run(store, second)
    assert len(second.models.calls) == 1
    assert second.models.calls[0]["contents"] != first.models.calls[0]["contents"]
    (held,) = [r for r in _stored(store).values() if r["reason"] == "no_reply:interrupted"]
    assert held["cost_usd"] == "0.40"


def test_nothing_is_asked_when_a_record_cannot_be_stored():
    store = _store()

    def save(run_id, document):
        raise OSError("invented")

    store.save_run_record = save
    client = FakeClient()
    counts = _run(store, client)
    assert client.models.calls == [] and counts["stopped"] == cn.STOP_UNSTORED and counts["calls"] == 0


class AutomaticGuard(FakeGuard):
    """The automatic accounting path the workflow takes: the guard dispatches the call itself."""

    automatic_accounting_enabled = True

    def call(self, *args, **kwargs):
        raise AssertionError("the automatic path never uses call")

    def invoke_prepared_genai(self, operation, counted, bounded, target):
        return target(**bounded)


def test_the_cap_holds_on_the_automatic_accounting_path():
    client = FakeClient()
    counts = _run(_store(), client, AutomaticGuard(cost="0.40"), max_usd="1.00")
    assert len(client.models.calls) == 2 and counts["calls"] == 2 and counts["stopped"] == cn.STOP_CAP


def test_the_newest_daily_run_record_of_a_date_names_the_archive():
    store = _store(dates=DATES[:1])
    older = f"daily_run:{DATES[0]}:76:1"
    store.save_run_record(older, {"kind": "daily_run", "date": DATES[0], "run_id": older,
                                  "written_at": f"{DATES[0]}T05:00:00+00:00"})
    assert _run(store)["skipped"] == 0 and len(_stored(store)) == 2


def test_main_refuses_a_cap_over_the_limit_and_a_model_that_is_not_gemini_4(monkeypatch, capsys):
    monkeypatch.setattr(cn, "_store", lambda: pytest.fail("no store before a refusal"))
    assert cn.main(["run", "--max-usd", "2.51"]) == 2
    monkeypatch.setenv("ZEITGEIST_DIRECTOR_MODEL", "gemini-3.8-flash")
    assert cn.main(["run", "--max-usd", "1"]) == 2
    assert capsys.readouterr().out == "[compare_notice] refused=1\n[compare_notice] refused=2\n"


def test_main_prints_numbers_only(monkeypatch, capsys):
    store = _first_test(DATES)
    monkeypatch.setenv("ZEITGEIST_DIRECTOR_MODEL", MODEL)
    monkeypatch.setattr(cn, "_store", lambda: store)
    monkeypatch.setattr(cn, "_client_and_guard", lambda: (FakeClient(), FakeGuard()))
    assert cn.main(["run", "--max-usd", "2.5"]) == 0
    # None of these dates is one of the first nights, so the run stops at the first of them.
    assert capsys.readouterr().out == "[compare_notice] nights=1 calls=0 skipped=0 stopped=4\n"
    monkeypatch.setattr(cn, "_store", _store)
    assert cn.main(["run", "--max-usd", "2.5"]) == 3
    assert capsys.readouterr().out == "[compare_notice] nights=0 calls=0 skipped=0 stopped=6\n"


def test_text_a_library_prints_never_leaves_the_process(monkeypatch, capsys):
    def noisy():
        print("invented private text")
        raise RuntimeError("invented private text")

    monkeypatch.setenv("ZEITGEIST_DIRECTOR_MODEL", MODEL)
    monkeypatch.setattr(cn, "_store", noisy)
    assert cn.main(["run", "--max-usd", "2.5"]) == 3
    out = capsys.readouterr()
    assert out.out == "[compare_notice] failed=1\n" and out.err == ""


# The second test


NIGHTS = cn.FIRST_NIGHTS + tuple(f"2026-12-{day:02d}" for day in range(1, 17, 2))


def _first_test(days=NIGHTS, *, model=MODEL, **fields):
    """A store as the first test left it: each night has a "today" reply and a longer "notice" reply."""
    store = _store(dates=days, archived=days)
    for day in days:
        for arm in ("today", "notice"):
            run_id = f"{cn.FIRST_KIND}:{day}:{arm}"
            store.save_run_record(run_id, {
                "run_id": run_id, "kind": cn.FIRST_KIND, "date": day, "arm": arm, "model": model, "valid": True,
                "reason": "valid", "word": "Ledger", "gloss": "g", "titles": [f"invented {day}"], "cost_usd": "1.50",
                "written_at": f"{day}T06:00:00+00:00", **fields})
    return store


def _used(output, text=None):
    usage = SimpleNamespace(prompt_token_count=1400, total_token_count=1400 + output, thoughts_token_count=output - 900)
    reply = Reply(text or _reply(), usage)
    reply.model_version, reply.candidates = "invented-version", [SimpleNamespace(finish_reason="STOP")]
    return reply


def _second(store, answer=lambda prompt, n: _used(4000), **kwargs):
    client = FakeClient(answer)
    counts = cn.run_comparison(store, client, FakeGuard(cost="0.09"), model=MODEL, max_usd=Decimal("2.5"), second=True,
                               **kwargs)
    return counts, client.models.calls


def test_the_second_test_asks_only_the_new_instructions_and_pairs_them_with_the_stored_replies():
    store = _first_test()
    counts, calls = _second(store)
    changed = notice.apply(_prompt(), pipeline._SLATE_LINE)[0]
    assert [call["contents"] for call in calls] == [changed] * len(NIGHTS)
    assert counts == {"nights": len(NIGHTS), "calls": len(NIGHTS), "skipped": 0, "stopped": 0}
    records = _stored(store)
    assert {records[(day, "today")]["word"] for day in NIGHTS} == {"Ledger"}
    assert {records[(day, "today")]["cost_usd"] for day in NIGHTS} == {"0"}
    page, left_out = cn.build_page(list(records.values()), seed=1)
    assert set(page["key"]) == set(NIGHTS) and left_out == 0
    assert _second(store)[1] == []


def test_each_new_record_says_where_its_tokens_went():
    store = _first_test()
    _second(store)
    record = _stored(store)[(NIGHTS[0], "notice")]
    assert (record["output_tokens"], record["thinking_tokens"]) == (4000, 3100)
    assert (record["model_version"], record["finish_reason"]) == ("invented-version", "STOP")


def test_a_night_the_first_test_did_not_answer_is_not_asked():
    store = _first_test()
    newer = "daily_run:2026-12-18:77:1"
    store.save_run_record(newer, {"kind": "daily_run", "date": "2026-12-18", "run_id": newer,
                                  "written_at": "2026-12-18T06:00:00+00:00"})
    assert _second(store)[0]["nights"] == len(NIGHTS)
    assert not any(day == "2026-12-18" for day, _ in _stored(store))


@pytest.mark.parametrize("reply, goes_on", [
    (_used(5000), True), (_used(5001), False), (_used(4000, "{"), False), (Reply(_reply()), False),
    (TimeoutError("invented"), False)])
def test_the_run_stops_after_the_first_nights_unless_each_reply_was_read_and_short_enough(reply, goes_on):
    store = _first_test()
    counts, calls = _second(store, lambda prompt, n: reply if n == 2 else _used(4000))
    assert len(calls) == (len(NIGHTS) if goes_on else 4)
    assert counts["stopped"] == (0 if goes_on else cn.STOP_FIRST_NIGHTS)
    assert {day for day, arm in _stored(store) if arm == "notice"} >= set(cn.FIRST_NIGHTS)
    if not goes_on:
        again, calls = _second(store)
        assert calls == [] and again["stopped"] == cn.STOP_FIRST_NIGHTS


def test_the_run_stops_when_the_pass_mark_is_out_of_reach():
    # The new replies of 27 to 29 November share their titles, so those are one story; with 25 November and the eight
    # later nights that makes 10, and 10 stories need 9 wins. One lost night leaves 9, a second ends it.
    assert cn.needed_wins(10) == 9
    counts, calls = _second(_first_test(), lambda prompt, n: _used(4000) if n <= 4 else _used(6000, "{"))
    assert counts["stopped"] == cn.STOP_LOST and len(calls) == 4 + 2
    counts, calls = _second(_first_test(), lambda prompt, n: _used(6000, "{") if n == 5 else _used(4000))
    assert counts["stopped"] == 0 and len(calls) == len(NIGHTS)


@pytest.mark.parametrize("fields", [{"model": "gemini-4-hydrogen"}, {"valid": False}])
def test_nothing_is_asked_without_stored_replies_from_the_same_model(fields):
    counts, calls = _second(_first_test(**fields))
    assert calls == [] and counts["stopped"] == cn.STOP_NO_PAIR


# The page


def _records(today=None, new=None):
    """Both arms of every night; by default "notice" chooses the other candidate."""
    def answer(prompt, n):
        if prompt == _prompt():
            return today or _reply(chosen="cluster_a")
        return new or _reply(chosen="cluster_b", posts=("2.1",))

    store = _store()
    _run(store, FakeClient(answer))
    return store.load_run_records(kind=cn.KIND, limit=100)


def _page(**kwargs):
    page, left_out = cn.build_page(_records(**kwargs), seed=3)
    assert left_out == 0
    return page


def test_page_letters_each_night_from_the_seed_and_shows_only_word_and_gloss():
    records = _records()
    page, _ = cn.build_page(records, seed=7)
    assert (page, 0) == cn.build_page(records, seed=7)
    assert set(page["editions"]) == set(DATES)
    for day in DATES:
        assert set(page["editions"][day]) == {"A", "B"}
        assert set(page["editions"][day]["A"]) == {"word", "gloss"}
        assert sorted(page["key"][day][letter] for letter in "AB") == ["notice", "today"]
    orders = {tuple(cn.build_page(records, seed=s)[0]["key"][DATES[0]][x] for x in "AB") for s in range(20)}
    assert len(orders) == 2


def test_posts_follow_the_letters_and_the_key_says_the_candidate_changed():
    page, day = _page(), DATES[0]
    key = page["key"][day]
    letter = next(x for x in "AB" if key[x] == "notice")
    assert page["posts"][day][letter] == ["Invented title one for cluster_b", "Invented title two for cluster_b"]
    assert key["chosen"] == {"today": "cluster_a", "notice": "cluster_b"}
    assert key["changed"] is True and key["lost_by"] is None and key["invalid"] == {} and key["supported"] is True
    assert page["searches"][day]["notice"] == ["lamp on sill", "window at dusk", "kept flame"]


def test_an_unreadable_notice_reply_loses_its_night_and_an_unreadable_today_reply_does_not():
    key = _page(new="not json")["key"][DATES[0]]
    assert key["lost_by"] == "notice" and key["invalid"]["notice"].startswith("unreadable")
    key = _page(today="not json")["key"][DATES[0]]
    assert key["lost_by"] is None and key["invalid"]["today"].startswith("unreadable")


@pytest.mark.parametrize("arm", ["today", "new"])
def test_a_night_whose_call_left_no_reply_is_left_out_whichever_arm_it_was(arm):
    page, left_out = cn.build_page(_records(**{arm: TimeoutError("invented")}), seed=1)
    assert page["key"] == {} and left_out == len(DATES)


def test_page_and_score_refuse_on_github_actions_and_the_page_in_a_checkout_or_an_existing_folder(monkeypatch, tmp_path):
    monkeypatch.setattr(cn, "_store", lambda: pytest.fail("no store read on a refusal"))
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    assert cn.main(["page", str(tmp_path / "out"), "--seed", "1"]) == 2
    assert cn.main(["score", str(tmp_path / "out"), "votes.json"]) == 2
    monkeypatch.delenv("GITHUB_ACTIONS")
    (tmp_path / "repo" / ".git").mkdir(parents=True)
    assert cn.main(["page", str(tmp_path / "repo" / "out"), "--seed", "1"]) == 2
    assert cn.main(["page", str(tmp_path), "--seed", "1"]) == 2


def test_page_writes_private_files_with_the_key_apart_and_score_reads_them(monkeypatch, tmp_path, capsys):
    store = _store()
    _run(store)
    monkeypatch.setattr(cn, "_store", lambda: store)
    out = tmp_path / "out"
    assert cn.main(["page", str(out), "--seed", "5"]) == 0
    files = {str(path.relative_to(out)): path for path in out.rglob("*.json")}
    assert set(files) == {"first/editions.json", "second/posts.json", "key/key.json", "key/searches.json"}
    assert all(stat.S_IMODE(os.stat(path).st_mode) == 0o600 for path in files.values())
    key = json.loads(files["key/key.json"].read_text())
    votes = {day: _votes(["A" if entry["A"] == "notice" else "B"] * 3) for day, entry in key.items()}
    (tmp_path / "votes.json").write_text(json.dumps(votes))
    assert cn.main(["score", str(out), str(tmp_path / "votes.json")]) == 0
    # The three nights rest on the same titles, so they are one story and count once.
    assert capsys.readouterr().out == ("[compare_notice] nights=3 left_out=0\n"
                                       "[compare_notice] stories=1 won=1 needed=None passed=0 nights=3 "
                                       "changed=0 unsupported=0\n")


# The score


def _days(count):
    return [f"2026-12-{day:02d}" for day in range(1, count + 1)]


def _key(days=("2026-12-01",), notice_letter="A", **fields):
    other = "B" if notice_letter == "A" else "A"
    return {day: {notice_letter: "notice", other: "today", "lost_by": None, "invalid": {}, **fields} for day in days}


def _votes(picks, unsupported=((), (), ())):
    return {f"r{i}": {"pick": pick, "unsupported": list(unsupported[i])} for i, pick in enumerate(picks)}


def _posts(days, shared=()):
    """Different titles every night, except the nights in `shared`, which rest on one title."""
    return {day: {"A": ["the same invented title" if day in shared else f"invented {day}"], "B": []} for day in days}


def _score(votes, key, shared=()):
    return cn.score(votes, key, _posts(key, shared))


@pytest.mark.parametrize("count, needed", [(5, 5), (10, 9), (20, 15), (23, 16)])
def test_needed_comes_from_the_binomial_tail(count, needed):
    days = _days(count)
    votes = {day: _votes("AAA" if i < needed else "BBB") for i, day in enumerate(days)}
    result = _score(votes, _key(days))
    assert (result["stories"], result["needed"], result["won"], result["passed"]) == (count, needed, needed, True)
    votes[days[0]] = _votes("BBB")
    assert _score(votes, _key(days))["passed"] is False


def test_too_few_nights_can_never_pass():
    result = _score({"2026-12-01": _votes("AAA")}, _key())
    assert result["needed"] is None and result["passed"] is False


@pytest.mark.parametrize("picks, unsupported, won", [
    ("AAB", ((), (), ()), 1), (["A", "B", "neither"], ((), (), ()), 0), ("AAA", (["A"], ["A"], ()), 0),
    ("AAA", (["B"], ["B"], ["A"]), 1)])
def test_a_night_is_won_only_by_most_picks_and_most_not_calling_it_unsupported(picks, unsupported, won):
    assert _score({"2026-12-01": _votes(picks, unsupported)}, _key())["won"] == won


def test_a_night_lost_by_notice_is_not_won_whatever_the_votes():
    assert _score({"2026-12-01": _votes("AAA")}, _key(lost_by="notice"))["won"] == 0


def test_a_night_with_an_invalid_today_reply_is_left_out():
    key = {**_key(["2026-12-01"]), **_key(["2026-12-02"], invalid={"today": "unreadable:JSONDecodeError"})}
    result = _score({"2026-12-01": _votes("AAA")}, key)
    assert result["stories"] == 1 and result["won"] == 1


def test_nights_in_a_row_on_the_same_post_count_once_by_majority():
    days = _days(4)
    votes = {day: _votes(picks) for day, picks in zip(days, ("AAA", "AAA", "BBB", "BBB"))}
    result = _score(votes, _key(days), shared=days[:3])
    assert (result["stories"], result["won"]) == (2, 1)
    tied = _score(votes, _key(days), shared=days[1:3])
    assert (tied["stories"], tied["won"]) == (3, 1)


def test_nights_apart_are_never_joined():
    days = ["2026-12-01", "2026-12-03"]
    assert _score({day: _votes("AAA") for day in days}, _key(days), shared=days)["stories"] == 2


@pytest.mark.parametrize("bad", [
    {}, {"r1": {"pick": "A", "unsupported": []}}, _votes(["a", "A", "A"]),
    {**_votes("AA", ((), ())), "r2": {"pick": "A", "unsupported": "Both"}}, {**_votes("AA", ((), ())), "r2": {"pick": "A"}}])
def test_votes_that_are_incomplete_or_misspelled_are_refused(bad):
    with pytest.raises(ValueError):
        _score({"2026-12-01": bad}, _key())


def test_the_result_says_how_often_the_candidate_changed_and_how_often_a_word_had_no_post():
    key = {**_key(["2026-12-01"], changed=True, supported=False), **_key(["2026-12-03"], changed=False, supported=True)}
    result = _score({day: _votes("AAA") for day in key}, key)
    assert (result["changed"], result["unsupported"]) == (1, 1)
