"""The grave-day switch in the Director loop and the run record. Synthetic data only."""

from __future__ import annotations

import json
from dataclasses import asdict
from pathlib import Path

import pytest

from src.zeitgeist import adk_pipeline as pipeline
from src.zeitgeist import grave_day, notice, run_record
from src.zeitgeist import model_choice as mc
from src.zeitgeist.adk_pipeline import commission_daily_zeitgeist
from tests.test_notice_wiring import _Client, _Store, _noticed, _record, _run, _words
from tests.test_run_record_wiring import SLATE, _edition_setup, _RecordingStore
from tests.test_understanding_pipeline import HISTORY, _clusters, _reply

NOW = "2026-11-21T12:00:00Z"
WHY = "Synthetic sentence about the day."
ASKED = {"about_deaths_or_attack": True, "about_deaths_why": WHY}
OK_TRUE = {"status": "ok", "reason": None, "answer": True, "why": WHY}


@pytest.fixture(autouse=True)
def switches(monkeypatch):
    for name in (notice.SWITCH_ENV, notice.PHOTOS_ENV, grave_day.SWITCH_ENV, "ZEITGEIST_WHY",
                 "ZEITGEIST_CHOSEN_GROUP_FIELDS"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("ZEITGEIST_RUN_RECORD", "1")
    return monkeypatch


def _today(packet=True, slate=True):
    return pipeline._director_prompt_and_block(_clusters(), HISTORY, evidence_packet=packet, now_utc=NOW, slate=slate)[0]


@pytest.mark.parametrize("value", [None, "0", "true"])
def test_with_the_switch_off_the_request_and_the_evidence_are_todays(switches, value):
    if value is not None:
        switches.setenv(grave_day.SWITCH_ENV, value)
    commission, client = _run([_reply(candidate_words=_words(), **ASKED)])
    assert client.prompts == [_today()]
    assert set(pipeline.director_evidence(commission)) == {"candidate_words", "evidence_text", "prompt_sha256"}


def test_with_the_switch_off_the_record_has_no_grave_day_key():
    assert _record(_run([_reply(candidate_words=_words(), **ASKED)])[0])["tests"] == {}


def test_with_the_switch_on_one_paragraph_is_added_and_no_second_call_is_made(switches):
    switches.setenv(grave_day.SWITCH_ENV, "1")
    commission, client = _run([_reply(candidate_words=_words(), **ASKED)])
    assert client.prompts == [grave_day.add(_today())]
    assert pipeline.director_evidence(commission)["grave_day"] == OK_TRUE
    assert commission.attempts_used == 1


def test_with_the_notice_switch_on_too_the_prompt_still_ends_with_the_list_line(switches):
    switches.setenv(grave_day.SWITCH_ENV, "1")
    switches.setenv(notice.SWITCH_ENV, "1")
    commission, client = _run([_noticed(**ASKED)])
    [prompt] = client.prompts
    assert prompt.endswith(notice.LIST_LINE) and notice.QUESTION_TEXT in prompt
    assert prompt.index(grave_day.PARAGRAPH) < prompt.index("Return JSON with keys")
    assert prompt.count(grave_day.PARAGRAPH) == 1
    evidence = pipeline.director_evidence(commission)
    assert evidence["grave_day"] == OK_TRUE and evidence["notice"]["status"] == "ok"


@pytest.mark.parametrize("model, packet", [(mc.FLASH, True), (mc.HYDROGEN, False)])
def test_the_other_prompt_paths_get_the_paragraph_too(switches, model, packet):
    off = _run([_reply(**ASKED)], model, packet)[1].prompts
    switches.setenv(grave_day.SWITCH_ENV, "1")
    commission, client = _run([_reply(**ASKED)], model, packet)
    assert client.prompts == [grave_day.add(off[0])]
    assert pipeline.director_evidence(commission)["grave_day"] == OK_TRUE


def test_a_photo_revision_asks_the_same_question(switches):
    switches.setenv(grave_day.SWITCH_ENV, "1")
    client = _Client([_reply(candidate_words=_words(), **ASKED)])
    revised = commission_daily_zeitgeist(
        _clusters()[:1], HISTORY, genai_client=client, model_name=mc.HYDROGEN,
        run_models=mc.RunModels(mc.HYDROGEN, mc.HYDROGEN, mc.EMBED_001), max_retries=0, check_shown_ids=False,
        evidence_packet=True, now_utc=NOW)
    assert grave_day.PARAGRAPH in client.prompts[0]
    assert pipeline.director_evidence(revised)["grave_day"] == OK_TRUE


def test_the_published_fields_do_not_depend_on_the_answer(switches):
    off, _ = _run([_reply(candidate_words=_words())])
    switches.setenv(grave_day.SWITCH_ENV, "1")
    on, _ = _run([_reply(candidate_words=_words(), **ASKED)])
    assert asdict(on) == asdict(off)
    assert not hasattr(on, "about_deaths_or_attack")
    assert WHY not in json.dumps(on.to_dict()) and "grave" not in json.dumps(on.to_dict())


@pytest.mark.parametrize("given, block", [
    (True, OK_TRUE),
    ("yes", OK_TRUE),
    (False, {"status": "ok", "reason": None, "answer": False, "why": WHY}),
    (None, grave_day.not_answered("no_answer")),
    (["yes"], grave_day.not_answered("unreadable_answer")),
])
def test_every_kind_of_answer_is_recorded_and_costs_no_attempt(switches, given, block):
    switches.setenv(grave_day.SWITCH_ENV, "1")
    reply = {"about_deaths_why": WHY} if given is None else {"about_deaths_or_attack": given, "about_deaths_why": WHY}
    commission, client = _run([_reply(candidate_words=_words(), **reply)])
    expected = {**block, "why": None} if block["status"] == "not_answered" and given is not None else block
    kept = pipeline.director_evidence(commission)["grave_day"]
    assert (kept["status"], kept["reason"], kept["answer"]) == (expected["status"], expected["reason"], expected["answer"])
    assert len(client.prompts) == 1 and commission.attempts_used == 1 and not commission.fallback_used


def test_a_very_long_why_is_cut_in_the_record(switches):
    switches.setenv(grave_day.SWITCH_ENV, "1")
    commission, _ = _run([_reply(candidate_words=_words(), about_deaths_or_attack=True, about_deaths_why="x" * 9000)])
    assert len(pipeline.director_evidence(commission)["grave_day"]["why"]) == 400


def test_a_prompt_that_cannot_take_the_paragraph_is_sent_as_today_and_recorded(switches):
    switches.setenv(grave_day.SWITCH_ENV, "1")
    switches.setattr(grave_day, "add", lambda prompt: (_ for _ in ()).throw(ValueError("synthetic")))
    commission, client = _run([_reply(candidate_words=_words(), **ASKED)])
    assert client.prompts == [_today()]
    assert pipeline.director_evidence(commission)["grave_day"] == grave_day.not_answered("not_asked")


def test_a_failed_attempt_is_not_the_answer_that_is_kept(switches):
    switches.setenv(grave_day.SWITCH_ENV, "1")
    commission, client = _run(["not json", _reply(candidate_words=_words(), about_deaths_or_attack=False)])
    assert len(client.prompts) == 2 and all(grave_day.PARAGRAPH in p for p in client.prompts)
    assert pipeline.director_evidence(commission)["grave_day"]["answer"] is False


# The record


def test_the_record_holds_the_answer_in_tests(switches):
    switches.setenv(grave_day.SWITCH_ENV, "1")
    record = _record(_run([_reply(candidate_words=_words(), **ASKED)])[0])
    assert record["tests"] == {"grave_day": OK_TRUE}
    assert record["switches"][grave_day.SWITCH_ENV] == "1"


def test_a_commission_with_no_director_reply_is_recorded_as_not_answered(switches):
    switches.setenv(grave_day.SWITCH_ENV, "1")
    fallback = commission_daily_zeitgeist(_clusters(), HISTORY, llm_callable=lambda prompt: "not json")
    assert fallback.fallback_used is True
    assert _record(fallback)["tests"] == {"grave_day": grave_day.not_answered("no_director_reply")}


def test_the_record_holds_the_answer_of_the_commission_that_was_published(switches):
    switches.setenv(grave_day.SWITCH_ENV, "1")
    main, _ = _run([_reply(candidate_words=_words(), about_deaths_or_attack=True, about_deaths_why="Main.")])
    revised, _ = _run([_reply(candidate_words=_words(), about_deaths_or_attack=False, about_deaths_why="Revised.")])
    revised.word = "Otherword"
    record = _record(main, revised)
    assert record["revised_by_photo_recovery"] is True
    assert record["tests"]["grave_day"] == {"status": "ok", "reason": None, "answer": False, "why": "Revised."}


def test_no_public_file_holds_the_answer(tmp_path, monkeypatch):
    monkeypatch.setenv(grave_day.SWITCH_ENV, "1")
    client, events = _edition_setup(tmp_path, monkeypatch, switch="1")
    client.replies[0] = _reply(selected_cluster_id="cluster_0", candidate_words=SLATE, **ASKED)
    store = _RecordingStore(tmp_path, events)
    pipeline.ZeitgeistADKOrchestrator(tmp_path, state_store=store).run("2026-11-21", "blueprint", offline_demo=True)
    assert grave_day.PARAGRAPH in client.prompts[-1]
    [(_, record)] = store.records
    assert record["tests"]["grave_day"] == OK_TRUE
    public = [p for p in tmp_path.rglob("*") if p.is_file()]
    assert public
    for path in public:
        text = path.read_bytes().decode("utf-8", "replace")
        assert WHY not in text and "about_deaths" not in text and "grave_day" not in text, path.name


@pytest.mark.parametrize("name", ["private_run.yml", "comparison_run.yml"])
def test_the_workflows_pass_the_switch_once_and_default_to_off(name):
    lines = [line.strip() for line in (Path(__file__).resolve().parents[1] / ".github/workflows" / name)
             .read_text().splitlines()]
    name_ = grave_day.SWITCH_ENV
    assert lines.count(f"{name_}: " + chr(36) + "{{ vars." + name_ + " || '0' }}") == 1


def test_the_switch_is_one_of_the_recorded_switches():
    assert grave_day.SWITCH_ENV in run_record.SWITCH_NAMES
