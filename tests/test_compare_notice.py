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
    assert counts == {"nights": 1, "calls": 2, "skipped": 0, "stored": 2, "stopped": 0}


def test_records_hold_the_chosen_candidate_titles_searches_and_notice_reasons():
    store = _store(dates=DATES[:1])
    _run(store)
    records = _stored(store)
    today, new = records[(DATES[0], "today")], records[(DATES[0], "notice")]
    for record in (today, new):
        assert record["kind"] == "notice_compare"
        assert (record["word"], record["gloss"], record["chosen_cluster_id"]) == (
            "Lantern", "A small light kept going", "cluster_a")
        assert record["thesis"] == "An invented thesis."
        assert record["titles"] == ["Invented title one for cluster_a", "Invented title two for cluster_a"]
        assert record["searches"] == ["lamp on sill", "window at dusk", "kept flame"]
        assert record["valid"] is True and record["reason"] == "valid"
    assert "notice" not in today
    assert new["notice"]["supported"] is True and new["notice"]["posts"] == ["1.1"]
    assert new["notice"]["runner_up"] == "Kiln"
    assert today["run_id"] == f"notice_compare:{DATES[0]}:today"


def test_a_second_start_calls_nothing_for_stored_nights():
    store = _store()
    _run(store)
    client = FakeClient()
    counts = _run(store, client)
    assert client.models.calls == []
    assert counts["calls"] == 0 and counts["stored"] == 0


def test_which_arm_goes_first_alternates_by_night():
    client = FakeClient()
    _run(_store(dates=DATES[:2]), client)
    firsts = [client.models.calls[0]["contents"], client.models.calls[2]["contents"]]
    assert (firsts[0] == _prompt()) != (firsts[1] == _prompt())


def test_a_night_without_an_archive_is_skipped_and_counted():
    counts = _run(_store(archived=DATES[:2]))
    assert counts["skipped"] == 1 and counts["nights"] == 3 and counts["stored"] == 4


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


def test_a_candidate_that_was_not_shown_is_invalid():
    store = _store(dates=DATES[:1])
    _run(store, FakeClient(lambda prompt, n: _reply(chosen="cluster_z")))
    assert _stored(store)[(DATES[0], "today")]["valid"] is False


def test_a_failed_call_is_stored_and_not_repeated():
    store = _store(dates=DATES[:1])
    counts = _run(store, FakeClient(lambda prompt, n: TimeoutError("invented")))
    assert counts["stored"] == 2
    assert {r["reason"] for r in _stored(store).values()} == {"no_reply:TimeoutError"}


def test_the_run_stops_before_a_call_that_could_pass_the_cap():
    client = FakeClient()
    store = _store()
    counts = _run(store, client, FakeGuard(cost="0.40"), max_usd="1.00")
    assert len(client.models.calls) == 2 and counts["stopped"] == 1 and counts["stored"] == 2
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
    assert counts["stopped"] == cn.STOP_BLOCKED and counts["stored"] == 3 and counts["calls"] == 3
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
    assert len(client.models.calls) == 1 and counts["stopped"] == cn.STOP_BLOCKED and counts["stored"] == 1
    (record,) = _stored(store).values()
    assert record["reason"] == "no_reply:SpendBlocked" and record["cost_usd"] == "0.40"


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
    counts = _run(store)
    assert counts["stored"] == 2 and counts["skipped"] == 0


def test_main_refuses_a_cap_over_five_and_a_model_that_is_not_gemini_4(monkeypatch, capsys):
    monkeypatch.setattr(cn, "_store", lambda: pytest.fail("no store before a refusal"))
    assert cn.main(["run", "--max-usd", "5.01"]) == 2
    monkeypatch.setenv("ZEITGEIST_DIRECTOR_MODEL", "gemini-3.8-flash")
    assert cn.main(["run", "--max-usd", "1"]) == 2
    assert capsys.readouterr().out == "[compare_notice] refused=1\n[compare_notice] refused=2\n"


def test_main_prints_numbers_only(monkeypatch, capsys):
    store = _store()
    monkeypatch.setenv("ZEITGEIST_DIRECTOR_MODEL", MODEL)
    monkeypatch.setattr(cn, "_store", lambda: store)
    monkeypatch.setattr(cn, "_client_and_guard", lambda: (FakeClient(), FakeGuard()))
    assert cn.main(["run", "--max-usd", "5"]) == 0
    assert capsys.readouterr().out == "[compare_notice] nights=3 calls=6 skipped=0 stored=6 stopped=0\n"


# The page


def _records(notice_valid=True):
    def answer(prompt, n):
        if prompt == _prompt():
            return _reply(chosen="cluster_a")
        return _reply(chosen="cluster_b", posts=("2.1",)) if notice_valid else "not json"

    store = _store()
    _run(store, FakeClient(answer))
    return store.load_run_records(kind=cn.KIND, limit=100)


def test_page_letters_each_night_from_the_seed_and_shows_only_word_and_gloss():
    records = _records()
    page = cn.build_page(records, seed=7)
    assert page == cn.build_page(records, seed=7)
    assert set(page["editions.json"]) == set(DATES)
    for day in DATES:
        assert set(page["editions.json"][day]) == {"A", "B"}
        assert set(page["editions.json"][day]["A"]) == {"word", "gloss"}
        assert sorted(page["key.json"][day][letter] for letter in "AB") == ["notice", "today"]
    orders = {tuple(cn.build_page(records, seed=s)["key.json"][DATES[0]][x] for x in "AB") for s in range(20)}
    assert len(orders) == 2


def test_posts_follow_the_letters_and_the_key_says_the_candidate_changed():
    page = cn.build_page(_records(), seed=3)
    day = DATES[0]
    key = page["key.json"][day]
    letter = next(x for x in "AB" if key[x] == "notice")
    assert page["posts.json"][day][letter] == ["Invented title one for cluster_b", "Invented title two for cluster_b"]
    assert key["chosen"] == {"today": "cluster_a", "notice": "cluster_b"}
    assert key["changed"] is True and key["lost_by"] is None and key["invalid"] == {}
    assert page["searches.json"][day]["notice"] == ["lamp on sill", "window at dusk", "kept flame"]


def test_a_night_with_an_invalid_notice_reply_is_kept_and_lost_by_notice():
    page = cn.build_page(_records(notice_valid=False), seed=1)
    key = page["key.json"][DATES[0]]
    assert key["lost_by"] == "notice"
    assert key["invalid"]["notice"].startswith("unreadable")


def test_page_refuses_on_github_actions_and_inside_a_git_checkout(monkeypatch, tmp_path):
    monkeypatch.setattr(cn, "_store", lambda: pytest.fail("no store read on a refusal"))
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    assert cn.main(["page", str(tmp_path / "out"), "--seed", "1"]) == 2
    monkeypatch.delenv("GITHUB_ACTIONS")
    (tmp_path / "repo" / ".git").mkdir(parents=True)
    assert cn.main(["page", str(tmp_path / "repo" / "out"), "--seed", "1"]) == 2


def test_page_writes_four_private_files(monkeypatch, tmp_path):
    store = _store()
    _run(store)
    monkeypatch.setattr(cn, "_store", lambda: store)
    out = tmp_path / "out"
    assert cn.main(["page", str(out), "--seed", "5"]) == 0
    names = {"editions.json", "posts.json", "key.json", "searches.json"}
    assert {path.name for path in out.iterdir()} == names
    for name in names:
        assert stat.S_IMODE(os.stat(out / name).st_mode) == 0o600
        json.loads((out / name).read_text())


# The score


def _key(nights=("n1",), notice_letter="A", lost_by=None, changed=False):
    other = "B" if notice_letter == "A" else "A"
    return {night: {notice_letter: "notice", other: "today", "lost_by": lost_by, "changed": changed}
            for night in nights}


def _votes(picks, unsupported=()):
    return {f"r{i}": {"pick": pick, "unsupported": list(unsupported[i]) if i < len(unsupported) else []}
            for i, pick in enumerate(picks)}


def test_needed_comes_from_the_binomial_tail():
    for n, needed in ((5, 5), (10, 9), (20, 15)):
        nights = [f"n{i}" for i in range(n)]
        result = cn.score({night: _votes("AAA") for night in nights}, _key(nights), [])
        assert result["needed"] == needed and result["nights"] == n and result["passed"] is True
    small = cn.score({"n1": _votes("AAA")}, _key(), [])
    assert small["needed"] is None and small["passed"] is False


def test_a_night_is_won_only_by_most_picks_and_most_not_calling_it_unsupported():
    assert cn.score({"n1": _votes("AAB")}, _key(), [])["won"] == 1
    assert cn.score({"n1": _votes(["A", "B", "neither"])}, _key(), [])["won"] == 0
    assert cn.score({"n1": _votes("AAA", [["A"], ["A"], []])}, _key(), [])["won"] == 0
    assert cn.score({"n1": _votes("BBA")}, _key(notice_letter="B"), [])["won"] == 1


def test_a_night_lost_by_notice_is_not_won_whatever_the_votes():
    assert cn.score({"n1": _votes("AAA")}, _key(lost_by="notice"), [])["won"] == 0


def test_a_night_with_an_invalid_today_reply_is_left_out():
    key = {**_key(("n1",)), **_key(("n2",))}
    key["n2"]["invalid"] = {"today": "unreadable:JSONDecodeError"}
    result = cn.score({"n1": _votes("AAA"), "n2": _votes("AAA")}, key, [])
    assert result["nights"] == 1 and result["won"] == 1


def test_nights_whose_posts_overlap_count_once_by_majority():
    nights = ("n1", "n2", "n3", "n4")
    votes = {"n1": _votes("AAA"), "n2": _votes("AAA"), "n3": _votes("BBB"), "n4": _votes("BBB")}
    result = cn.score(votes, _key(nights), [["n1", "n2", "n3"]])
    assert result["nights"] == 2 and result["won"] == 1
    tied = cn.score(votes, _key(nights), [["n1", "n3"]])
    assert tied["nights"] == 3 and tied["won"] == 1


def test_an_even_number_of_readers_is_refused():
    with pytest.raises(ValueError):
        cn.score({"n1": _votes("AB")}, _key(), [])


def test_changed_counts_the_nights_whose_chosen_candidate_moved():
    key = {**_key(("n1",), changed=True), **_key(("n2",), changed=False)}
    result = cn.score({"n1": _votes("AAA"), "n2": _votes("AAA")}, key, [])
    assert result["changed"] == 1 and result["changed_of"] == 2
