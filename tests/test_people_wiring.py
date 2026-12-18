"""The people switch in the Director loop and the run record. Synthetic data only."""

from __future__ import annotations

import json
from dataclasses import asdict
from pathlib import Path

import pytest

from src.zeitgeist import adk_pipeline as pipeline
from src.zeitgeist import notice, people, run_record
from src.zeitgeist import model_choice as mc
from src.zeitgeist.adk_pipeline import commission_daily_zeitgeist
from tests.test_notice_wiring import _Client, _noticed, _record, _run, _words
from tests.test_run_record_wiring import SLATE, _edition_setup, _RecordingStore
from tests.test_understanding_pipeline import HISTORY, _clusters, _reply

NOW = "2026-11-21T12:00:00Z"
SAYS = "Synthetic sentence on what the people are going through."
GIVEN = {"people": SAYS, "people_posts": ["Loom study"]}
KINDS = {"instagram": 1, "feeds": 0, "world": 2}
OK = {"status": "ok", "reason": None, "says": SAYS, "posts": ["Loom study"], "found": 1, "kinds": KINDS}


@pytest.fixture(autouse=True)
def switches(monkeypatch):
    for name in (notice.SWITCH_ENV, notice.PHOTOS_ENV, people.SWITCH_ENV, "ZEITGEIST_WHY",
                 "ZEITGEIST_CHOSEN_GROUP_FIELDS"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("ZEITGEIST_RUN_RECORD", "1")
    return monkeypatch


def _today(packet=True, slate=True):
    return pipeline._director_prompt_and_block(_clusters(), HISTORY, evidence_packet=packet, now_utc=NOW, slate=slate)[0]


@pytest.mark.parametrize("value", [None, "0", "true"])
def test_with_the_switch_off_the_request_and_the_evidence_are_todays(switches, value):
    if value is not None:
        switches.setenv(people.SWITCH_ENV, value)
    commission, client = _run([_reply(candidate_words=_words(), **GIVEN)])
    assert client.prompts == [_today()]
    assert set(pipeline.director_evidence(commission)) == {"candidate_words", "evidence_text", "prompt_sha256"}


def test_with_the_switch_off_the_record_has_no_people_key():
    assert _record(_run([_reply(candidate_words=_words(), **GIVEN)])[0])["tests"] == {}


def test_with_the_switch_on_one_paragraph_is_added_and_no_second_call_is_made(switches):
    switches.setenv(people.SWITCH_ENV, "1")
    commission, client = _run([_reply(candidate_words=_words(), **GIVEN)])
    assert client.prompts == [people.add(_today())]
    assert pipeline.director_evidence(commission)["people"] == OK
    assert commission.attempts_used == 1


def test_with_the_notice_switch_on_too_the_prompt_still_ends_with_the_list_line(switches):
    switches.setenv(people.SWITCH_ENV, "1")
    switches.setenv(notice.SWITCH_ENV, "1")
    commission, client = _run([_noticed(**GIVEN)])
    [prompt] = client.prompts
    assert prompt.endswith(notice.LIST_LINE) and notice.QUESTION_TEXT in prompt
    assert prompt.index(people.PARAGRAPH) < prompt.index("Return JSON with keys")
    assert prompt.count(people.PARAGRAPH) == 1
    evidence = pipeline.director_evidence(commission)
    assert evidence["people"] == OK
    assert evidence["notice"]["status"] == "ok" and evidence["notice"]["objection"] == "Too neat."


@pytest.mark.parametrize("opening", ["Loom study", "1.1 Loom study"])
def test_with_numbered_titles_an_opening_is_found_with_or_without_its_number(switches, opening):
    switches.setenv(people.SWITCH_ENV, "1")
    switches.setenv(notice.SWITCH_ENV, "1")
    commission, _ = _run([_noticed(people=SAYS, people_posts=[opening])])
    assert pipeline.director_evidence(commission)["people"]["found"] == 1


@pytest.mark.parametrize("model, packet", [(mc.FLASH, True), (mc.HYDROGEN, False)])
def test_the_other_prompt_paths_get_the_paragraph_too(switches, model, packet):
    off = _run([_reply(**GIVEN)], model, packet)[1].prompts
    switches.setenv(people.SWITCH_ENV, "1")
    commission, client = _run([_reply(**GIVEN)], model, packet)
    assert client.prompts == [people.add(off[0])]
    assert pipeline.director_evidence(commission)["people"] == OK


def test_a_photo_revision_asks_the_same_question(switches):
    switches.setenv(people.SWITCH_ENV, "1")
    client = _Client([_reply(candidate_words=_words(), **GIVEN)])
    revised = commission_daily_zeitgeist(
        _clusters()[:1], HISTORY, genai_client=client, model_name=mc.HYDROGEN,
        run_models=mc.RunModels(mc.HYDROGEN, mc.HYDROGEN, mc.EMBED_001), max_retries=0, check_shown_ids=False,
        evidence_packet=True, now_utc=NOW)
    assert people.PARAGRAPH in client.prompts[0]
    assert pipeline.director_evidence(revised)["people"]["says"] == SAYS


@pytest.mark.parametrize("notice_on", [False, True])
def test_the_two_keys_are_taken_out_of_the_reply_before_the_commission_is_built(switches, notice_on):
    switches.setenv(people.SWITCH_ENV, "1")
    if notice_on:
        switches.setenv(notice.SWITCH_ENV, "1")
    seen = []
    real = pipeline._coerce_director_commission
    switches.setattr(pipeline, "_coerce_director_commission", lambda raw: seen.append(raw) or real(raw))
    _run([_noticed(**GIVEN) if notice_on else _reply(candidate_words=_words(), **GIVEN)])
    [reply] = seen
    assert "people" not in json.dumps(reply, default=str) and "people_posts" not in json.dumps(reply, default=str)


def test_the_published_fields_do_not_depend_on_the_answer_and_it_is_not_public(switches):
    off, _ = _run([_reply(candidate_words=_words())])
    switches.setenv(people.SWITCH_ENV, "1")
    on, _ = _run([_reply(candidate_words=_words(), **GIVEN)])
    assert asdict(on) == asdict(off)
    public = json.dumps(on.to_dict()) + json.dumps(asdict(on))
    assert SAYS not in public and "people" not in public and "Loom study" not in public


@pytest.mark.parametrize("given, status, reason, says", [
    ({"people": SAYS}, "ok", None, SAYS),
    ({"people": ""}, "ok", None, ""),
    ({}, "not_answered", "no_answer", None),
    ({"people": ["a"]}, "not_answered", "unreadable_answer", None),
])
def test_every_kind_of_answer_is_recorded_and_costs_no_attempt(switches, given, status, reason, says):
    switches.setenv(people.SWITCH_ENV, "1")
    commission, client = _run([_reply(candidate_words=_words(), **given)])
    kept = pipeline.director_evidence(commission)["people"]
    assert (kept["status"], kept["reason"], kept["says"]) == (status, reason, says)
    assert kept["kinds"] == KINDS
    assert len(client.prompts) == 1 and commission.attempts_used == 1 and not commission.fallback_used


def test_a_prompt_that_cannot_take_the_paragraph_is_sent_as_today_and_recorded(switches):
    switches.setenv(people.SWITCH_ENV, "1")
    switches.setattr(people, "add", lambda prompt: (_ for _ in ()).throw(ValueError("synthetic")))
    commission, client = _run([_reply(candidate_words=_words(), **GIVEN)])
    assert client.prompts == [_today()]
    kept = pipeline.director_evidence(commission)["people"]
    assert (kept["status"], kept["reason"], kept["says"]) == ("not_answered", "not_asked", None)


def test_a_failed_attempt_is_not_the_answer_that_is_kept(switches):
    switches.setenv(people.SWITCH_ENV, "1")
    commission, client = _run(["not json", _reply(candidate_words=_words(), people="Second.")])
    assert len(client.prompts) == 2 and all(people.PARAGRAPH in p for p in client.prompts)
    assert pipeline.director_evidence(commission)["people"]["says"] == "Second."


# The record


def test_the_record_holds_the_answer_in_tests(switches):
    switches.setenv(people.SWITCH_ENV, "1")
    record = _record(_run([_reply(candidate_words=_words(), **GIVEN)])[0])
    assert record["tests"] == {"people": OK}
    assert record["switches"][people.SWITCH_ENV] == "1"


def test_a_commission_with_no_director_reply_is_recorded_as_not_answered(switches):
    switches.setenv(people.SWITCH_ENV, "1")
    fallback = commission_daily_zeitgeist(_clusters(), HISTORY, llm_callable=lambda prompt: "not json")
    assert fallback.fallback_used is True
    assert _record(fallback)["tests"] == {"people": people.not_answered("no_director_reply")}


def test_the_record_holds_the_answer_of_the_commission_that_was_published(switches):
    switches.setenv(people.SWITCH_ENV, "1")
    main, _ = _run([_reply(candidate_words=_words(), people="Main.")])
    revised, _ = _run([_reply(candidate_words=_words(), people="Revised.")])
    revised.word = "Otherword"
    record = _record(main, revised)
    assert record["revised_by_photo_recovery"] is True
    assert record["tests"]["people"]["says"] == "Revised."


def test_no_public_file_or_log_line_holds_the_answer(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv(people.SWITCH_ENV, "1")
    client, events = _edition_setup(tmp_path, monkeypatch, switch="1")
    client.replies[0] = _reply(selected_cluster_id="cluster_0", candidate_words=SLATE, people="Zqsaid sentence.",
                               people_posts=["Zqopening words"])
    store = _RecordingStore(tmp_path, events)
    pipeline.ZeitgeistADKOrchestrator(tmp_path, state_store=store).run("2026-11-21", "blueprint", offline_demo=True)
    out = capsys.readouterr()
    assert people.PARAGRAPH in client.prompts[-1]
    [(_, record)] = store.records
    assert record["tests"]["people"]["says"] == "Zqsaid sentence."
    assert record["tests"]["people"]["posts"] == ["Zqopening words"]
    public = [p for p in tmp_path.rglob("*") if p.is_file()]
    assert public
    for path in public:
        text = path.read_bytes().decode("utf-8", "replace")
        assert "Zqsaid" not in text and "Zqopening" not in text and "people_posts" not in text, path.name
    assert "Zqsaid" not in out.out + out.err and "Zqopening" not in out.out + out.err


@pytest.mark.parametrize("name", ["private_run.yml", "comparison_run.yml"])
def test_the_workflows_pass_the_switch_once_and_default_to_off(name):
    lines = [line.strip() for line in (Path(__file__).resolve().parents[1] / ".github/workflows" / name)
             .read_text().splitlines()]
    switch = people.SWITCH_ENV
    assert lines.count(f"{switch}: " + chr(36) + "{{ vars." + switch + " || '0' }}") == 1


def test_the_switch_is_one_of_the_recorded_switches():
    assert people.SWITCH_ENV in run_record.SWITCH_NAMES
