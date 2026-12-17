"""The notice and why switches in the Director loop and the run record. Synthetic data only."""

from __future__ import annotations

import json
from dataclasses import asdict, replace
from types import SimpleNamespace

import pytest

from src.zeitgeist import adk_pipeline as pipeline
from src.zeitgeist import model_choice as mc
from src.zeitgeist import notice
from src.zeitgeist.adk_pipeline import commission_daily_zeitgeist
from tests.test_understanding_pipeline import HISTORY, _clusters, _reply

NOW = "2026-11-21T12:00:00Z"
PLAIN = json.loads(_reply())


class _Client:
    def __init__(self, replies):
        self.replies, self.prompts, self.models = list(replies), [], self

    def generate_content(self, *, model, contents, config):
        self.prompts.append(contents)
        reply = self.replies[min(len(self.prompts), len(self.replies)) - 1]
        return SimpleNamespace(text=reply)


def _words(post="1.1", listed=None):
    words = [{"word": f"Synthword{i}", "fit": f"fit {i}", "angle": "said", "posts": [post]} for i in range(9)]
    return words + [{"word": listed or PLAIN["word"], "fit": "own fit", "angle": "tension", "posts": [post]}]


def _noticed(**extra):
    return _reply(candidate_words=_words(), says_beyond="More than the topic.", objection="Too neat.",
                  runner_up="Synthword1", **extra)


def _run(replies, model=mc.HYDROGEN, packet=True):
    client = _Client(replies)
    commission = commission_daily_zeitgeist(
        _clusters(), HISTORY, genai_client=client, model_name=model,
        run_models=mc.RunModels(model, model, mc.EMBED_001), evidence_packet=packet, now_utc=NOW)
    return commission, client


@pytest.fixture(autouse=True)
def switches(monkeypatch):
    for name in (notice.SWITCH_ENV, notice.PHOTOS_ENV, "ZEITGEIST_WHY", "ZEITGEIST_CHOSEN_GROUP_FIELDS"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("ZEITGEIST_RUN_RECORD", "1")
    return monkeypatch


@pytest.mark.parametrize("value", [None, "0", "true"])
def test_with_the_switch_off_the_prompt_and_the_evidence_are_todays(switches, value):
    if value is not None:
        switches.setenv(notice.SWITCH_ENV, value)
        switches.setenv(notice.PHOTOS_ENV, "1")
    commission, client = _run([_noticed()])
    expected, _ = pipeline._director_prompt_and_block(
        _clusters(), HISTORY, evidence_packet=True, now_utc=NOW, slate=True)
    assert client.prompts == [expected]
    assert set(pipeline.director_evidence(commission)) == {"candidate_words", "evidence_text", "prompt_sha256"}


def test_with_the_switch_on_the_question_is_asked_and_the_reasons_stay_private(switches):
    switches.setenv(notice.SWITCH_ENV, "1")
    commission, client = _run([_noticed()])
    assert notice.QUESTION_TEXT in client.prompts[0] and notice.PHOTO_TEXT not in client.prompts[0]
    evidence = pipeline.director_evidence(commission)
    assert evidence["notice"]["status"] == "ok"
    assert evidence["notice"]["objection"] == "Too neat."
    assert "1.1 " in evidence["evidence_text"]
    assert len(evidence["candidate_words"]) == 10 and commission.slate_count == 10
    assert "Too neat." not in json.dumps(asdict(commission))
    assert "objection" not in commission.to_dict()


def test_the_published_fields_do_not_depend_on_the_reasons(switches):
    off, _ = _run([_reply(candidate_words=_words())])
    switches.setenv(notice.SWITCH_ENV, "1")
    on, _ = _run([_noticed()])
    assert asdict(on) == asdict(off)


def test_the_photo_text_has_its_own_switch(switches):
    switches.setenv(notice.SWITCH_ENV, "1")
    switches.setenv(notice.PHOTOS_ENV, "1")
    assert notice.PHOTO_TEXT in _run([_noticed()])[1].prompts[0]


def test_a_word_with_no_posts_is_published_and_marked(switches):
    switches.setenv(notice.SWITCH_ENV, "1")
    commission, client = _run([_reply(candidate_words=_words(post="9.9"))])
    assert len(client.prompts) == 1 and commission.word == PLAIN["word"]
    kept = pipeline.director_evidence(commission)["notice"]
    assert (kept["supported"], kept["support_reason"]) == (False, "no_posts_cited")


def test_a_refused_reply_goes_back_to_todays_instructions(switches):
    switches.setenv(notice.SWITCH_ENV, "1")
    commission, client = _run(["not json", _reply(candidate_words=_words())])
    assert notice.QUESTION_TEXT in client.prompts[0] and notice.QUESTION_TEXT not in client.prompts[1]
    assert "PREVIOUS ATTEMPT REJECTED" in client.prompts[1] and pipeline._SLATE_LINE in client.prompts[1]
    assert pipeline.director_evidence(commission)["notice"] == {"status": "skipped", "reason": "reply_refused"}


def test_when_the_posts_cannot_be_numbered_todays_prompt_is_sent(switches):
    switches.setenv(notice.SWITCH_ENV, "1")
    switches.setattr(notice, "number_posts", lambda text: (_ for _ in ()).throw(ValueError("synthetic")))
    commission, client = _run([_reply(candidate_words=_words())])
    assert pipeline._SLATE_LINE in client.prompts[0] and notice.QUESTION_TEXT not in client.prompts[0]
    assert pipeline.director_evidence(commission)["notice"] == {"status": "skipped", "reason": "ValueError"}


@pytest.mark.parametrize("model, packet", [(mc.FLASH, True), (mc.HYDROGEN, False)])
def test_other_models_and_the_older_prompt_are_left_alone(switches, model, packet):
    off = _run([_reply()], model, packet)[1].prompts
    switches.setenv(notice.SWITCH_ENV, "1")
    commission, client = _run([_reply()], model, packet)
    assert client.prompts == off
    assert pipeline.director_evidence(commission)["notice"] == {
        "status": "skipped", "reason": "no_gemini_4_packet_attempt"}


def test_an_id_the_director_was_not_shown_is_never_supported(switches):
    switches.setenv(notice.SWITCH_ENV, "1")
    switches.setenv("ZEITGEIST_CHOSEN_GROUP_FIELDS", "1")
    commission, _ = _run([_noticed(selected_cluster_id="c_never_shown")])
    assert pipeline.chosen_id_mapped(commission) is True
    kept = pipeline.director_evidence(commission)["notice"]
    assert (kept["supported"], kept["support_reason"]) == (False, "chosen_id_not_shown")


# ---- the why block ----


class _Store:
    def __init__(self):
        self.saved = {}

    def save_run_record(self, run_id, document):
        self.saved[run_id] = json.loads(json.dumps(document))


def _record(main, published_commission=None, **extra):
    store = _Store()
    models = mc.RunModels(mc.HYDROGEN, mc.HYDROGEN, mc.EMBED_001)
    assert pipeline._write_daily_run_record(
        store, "2026-11-21", models, None, _clusters(), published_commission or main, main, **extra)
    return next(iter(store.saved.values()))


def _rows(count):
    return [{"index": i, "photo_id": f"p{i}", "unsplash_url": f"https://example.org/p{i}", "safety_pass": True,
             "composite_score": 0.5 + i / 10, "semantic_alignment": 0.5, "image_bytes": b"raw"} for i in range(count)]


def _published(index):
    return SimpleNamespace(selected_candidate_index=index, visual_medium="PHOTOGRAPHY")


def test_with_both_switches_off_the_record_has_no_why_key():
    assert "why" not in _record(_run([_noticed()])[0])


def test_the_reasons_are_kept_when_only_the_notice_switch_is_on(switches):
    switches.setenv(notice.SWITCH_ENV, "1")
    block = _record(_run([_noticed()])[0])["why"]
    assert block["word"]["objection"] == "Too neat." and block["photos"] == []


def test_the_why_block_is_stored_without_image_bytes(switches):
    switches.setenv(notice.SWITCH_ENV, "1")
    block = _record(_run([_noticed()])[0], photo_phases=[_rows(5)], published=_published(0))["why"]
    assert block["status"] == "ok" and block["word"]["posts"] == ["1.1"]
    assert block["visual_medium"] == "PHOTOGRAPHY"
    assert [photo["photo_id"] for photo in block["photos"]] == ["p4", "p3", "p2", "p0"]
    assert block["photos"][-1] == {"photo_id": "p0", "link": "https://example.org/p0", "semantic_alignment": 0.5,
                                   "compositional_clarity": None, "editorial_memorability": None,
                                   "composite_score": 0.5, "safety_pass": True, "published": True}


def test_when_the_photo_step_changes_the_word_the_reasons_stay_with_the_first():
    main = _run([_reply(candidate_words=_words())])[0]
    word = _record(main, replace(main, word="Warp"), photo_phases=[], published=_published(None))["why"]["word"]
    assert (word["first_pass"], word["published"], word["applies"]) == (main.word, "Warp", False)
    assert word["fit"] == "own fit"


def test_a_photo_list_that_cannot_be_read_costs_only_the_block():
    record = _record(_run([_reply()])[0], photo_phases=[[{"index": object(), "photo_id": object()}]],
                     published=_published(0))
    assert record["why"]["status"] == "ok" and record["why"]["photos"][0]["photo_id"] is None
