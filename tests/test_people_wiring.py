"""The people switch in the Director loop and the run record. Synthetic data only."""

from __future__ import annotations

import json
from dataclasses import asdict
from pathlib import Path
from types import SimpleNamespace

import pytest

from src.state_store import InMemoryStateStore

from src.zeitgeist import adk_pipeline as pipeline
from src.zeitgeist import notice, people, run_record
from src.zeitgeist import model_choice as mc
from src.zeitgeist.adk_pipeline import commission_daily_zeitgeist
from src.zeitgeist.understanding import LinkCandidate
from tests.test_notice_wiring import _Client, _noticed, _record, _run, _words
from tests.test_run_record_wiring import SLATE, _edition_setup, _RecordingStore
from tests.test_understanding_pipeline import ECHO_TEXT, HISTORY, _clusters, _EDITION_NOON, _FakeStore, _reply

NOW = "2026-11-21T12:00:00Z"
SAYS = "Synthetic sentence on what the people are going through."
GIVEN = {"people": SAYS, "people_posts": ["Loom study"]}
KINDS = {"instagram": 1, "feeds": 0, "world": 2}
OK = {"status": "ok", "reason": None, "says": SAYS, "posts": ["Loom study"], "found": 1, "kinds": KINDS,
      "dropped_at": None}
CUT = '{"people": "They wa'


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


# One reply that cannot be read costs the question, not the edition


def _cut_when_asked(reply, cut=CUT):
    """The model that cuts its reply whenever the paragraph is in the request."""
    client = _Client([reply])
    real = client.generate_content

    def generate_content(**kwargs):
        answer = real(**kwargs)
        return SimpleNamespace(text=cut) if people.PARAGRAPH in kwargs["contents"] else answer

    client.generate_content = generate_content
    return client


def _commissioned(client, model=mc.HYDROGEN, packet=True, **kwargs):
    run_models = mc.RunModels(model, model, mc.EMBED_001)
    return commission_daily_zeitgeist(_clusters(), HISTORY, genai_client=client, model_name=model,
                                      run_models=run_models, evidence_packet=packet, now_utc=NOW, **kwargs), run_models


@pytest.mark.parametrize("cut", [CUT, None, "[1, 2]"])
@pytest.mark.parametrize("model, packet", [(mc.HYDROGEN, True), (mc.FLASH, True), (mc.HYDROGEN, False)])
def test_a_model_that_cuts_whenever_it_is_asked_still_publishes_on_the_second_call(switches, model, packet, cut):
    switches.setenv(people.SWITCH_ENV, "1")
    client = _cut_when_asked(_reply(candidate_words=_words()), cut)
    commission, run_models = _commissioned(client, model, packet)
    assert [people.PARAGRAPH in prompt for prompt in client.prompts] == [True, False]
    assert not commission.fallback_used and commission.attempts_used == 2 and not run_models.fallback_fired
    kept = pipeline.director_evidence(commission)["people"]
    assert (kept["status"], kept["reason"], kept["dropped_at"]) == ("not_answered", "reply_refused", 1)


@pytest.mark.parametrize("refused", [
    {"word": HISTORY[0]}, {"gloss": "far too long a gloss " * 9}, {"commissioned_thesis": "They wrote " + ECHO_TEXT}])
def test_a_complete_reply_refused_for_another_reason_keeps_the_question(switches, refused):
    switches.setenv(people.SWITCH_ENV, "1")
    commission, client = _run([_reply(candidate_words=_words(), people="First.", **refused),
                               _reply(candidate_words=_words(), people="Second.")])
    assert [people.PARAGRAPH in prompt for prompt in client.prompts] == [True, True]
    kept = pipeline.director_evidence(commission)["people"]
    assert (kept["status"], kept["says"], kept["dropped_at"]) == ("ok", "Second.", None)


def test_an_answer_of_a_refused_reply_is_not_kept_after_a_later_cut(switches):
    switches.setenv(people.SWITCH_ENV, "1")
    commission, client = _run([_reply(people="Of another word.", word=HISTORY[0]), CUT, _reply()])
    assert [people.PARAGRAPH in prompt for prompt in client.prompts] == [True, True, False]
    kept = pipeline.director_evidence(commission)["people"]
    assert (kept["reason"], kept["says"], kept["dropped_at"]) == ("reply_refused", None, 2)


def test_the_second_models_round_is_not_asked_and_the_question_costs_no_attempt(switches):
    off = _run(["not json"] * 5 + [_reply()])[1].prompts
    switches.setenv(people.SWITCH_ENV, "1")
    commission, client = _run([CUT] + ["not json"] * 5 + [_reply()])
    assert [people.PARAGRAPH in prompt for prompt in client.prompts] == [True] + [False] * 6
    assert len(off) == 6 and client.prompts[-1] == off[-1] and not commission.fallback_used


def test_a_rewrite_whose_reply_is_cut_is_asked_again_without_the_question(switches):
    switches.setenv(people.SWITCH_ENV, "1")
    client = _cut_when_asked(_reply())
    revised, run_models = _commissioned(client, packet=False, max_retries=0, check_shown_ids=False,
                                        owner_override={"enabled": True, "personal_note": "Keep the same story."})
    assert [people.PARAGRAPH in prompt for prompt in client.prompts] == [True, False]
    assert all("OWNER EDITORIAL CONSTRAINTS" in prompt for prompt in client.prompts)
    assert not revised.fallback_used and not run_models.fallback_fired
    assert pipeline.director_evidence(revised)["people"]["reason"] == "reply_refused"


def test_a_rewrite_refused_for_another_reason_gets_no_extra_call(switches):
    switches.setenv(people.SWITCH_ENV, "1")
    client = _Client([_reply(word=HISTORY[0])])
    with pytest.raises(ValueError, match="retain last publication"):
        _commissioned(client, mc.FLASH, packet=False, max_retries=0, check_shown_ids=False,
                      owner_override={"enabled": True, "personal_note": "Keep the same story."})
    assert len(client.prompts) == 1


# The whole night: the real photo rewrite, and the record


def _live_night(tmp_path, monkeypatch, answer, *, no_photo=0, links_for=None):
    """A live run with a fake model: `answer(prompt, call number)` is its reply, and the first `no_photo` renders find none."""
    from src.zeitgeist import spend_guard
    from src.zeitgeist.visual_router import PhotoSelectionUnavailable

    prompts, renders, scored = [], [], []

    def generate_content(*, model, contents, config):
        prompts.append(contents)
        return SimpleNamespace(text=answer(contents, len(prompts)))

    monkeypatch.setenv("GEMINI_API_KEY", "synthetic-key")
    monkeypatch.setenv("ZEITGEIST_LIVE_LLM", "1")
    monkeypatch.setenv("ZEITGEIST_UNDERSTANDING_V1", "1")
    monkeypatch.setenv(mc.DIRECTOR_ENV, mc.HYDROGEN)
    monkeypatch.setattr("google.genai.Client",
                        lambda **kw: SimpleNamespace(models=SimpleNamespace(generate_content=generate_content)))
    monkeypatch.setattr(spend_guard, "guard_genai_client", lambda client, **kw: client)
    if links_for is not None:
        monkeypatch.setenv("ZEITGEIST_LINKS", "1")
        monkeypatch.setattr(pipeline, "link_candidates", lambda clusters, realm_map: links_for(clusters))
    real_score, real_collect = pipeline.score_and_cluster_signals, pipeline.collect_96h_signals
    real_render = pipeline.select_and_render_pulse_assets

    def render(*args, **kwargs):
        renders.append(1)
        if len(renders) <= no_photo:
            raise PhotoSelectionUnavailable("synthetic: no photo")
        # The offline plate, which needs no network, stands for the photo that was found.
        return real_render(*args, **{**kwargs, "requested_medium": None, "offline_demo": True,
                                     "strict_photo_errors": False})

    monkeypatch.setattr(pipeline, "select_and_render_pulse_assets", render)
    monkeypatch.setattr(pipeline, "collect_96h_signals",
                        lambda *a, **kw: real_collect(*a, **{**kw, "offline_demo": True}))
    monkeypatch.setattr(pipeline, "score_and_cluster_signals",
                        lambda rows, **kw: scored.append(real_score(rows, **kw)) or scored[-1])
    (tmp_path / "config").mkdir(parents=True, exist_ok=True)
    (tmp_path / "config/orbit_sources.json").write_text("{}")
    roster = SimpleNamespace(load_orbit_roster=lambda: {}, save_orbit_roster=lambda r: None)
    staged = pipeline.ZeitgeistADKOrchestrator(tmp_path, state_store=_FakeStore(tmp_path, roster))
    staged._run_staged("2026-11-21", None, offline_demo=False, now_epoch=_EDITION_NOON)
    store = InMemoryStateStore()
    assert pipeline._write_pending_run_record(store, staged) is True
    [record] = store.load_run_records()
    return staged, prompts, record, scored[0]


def _story(**over):
    return _reply(**{"selected_cluster_id": "cluster_0", **over})


def _asked(prompts):
    return [people.PARAGRAPH in prompt for prompt in prompts]


def test_after_a_cut_in_the_main_pass_the_photo_rewrites_are_not_asked(tmp_path, switches):
    switches.setenv(people.SWITCH_ENV, "1")
    words = {4: "Plumbline"}

    def answer(prompt, call):
        return CUT if people.PARAGRAPH in prompt else _story(word=words.get(call, "Selvedge"))

    staged, prompts, record, _ = _live_night(tmp_path, switches, answer, no_photo=2)
    assert _asked(prompts) == [True, False, False, False]
    assert record["word"] == staged.last_commission.word == "Plumbline"
    kept = record["tests"]["people"]
    assert (kept["status"], kept["reason"], kept["says"], kept["dropped_at"]) == ("not_answered", "reply_refused", None, 1)


def test_a_first_cut_in_a_rewrite_never_loses_the_edition_and_the_main_answer_is_kept(tmp_path, switches):
    switches.setenv(people.SWITCH_ENV, "1")
    words = {4: "Plumbline"}

    def answer(prompt, call):
        if call == 1:
            return _story(people="Main.")
        return CUT if people.PARAGRAPH in prompt else _story(word=words.get(call, "Selvedge"))

    staged, prompts, record, _ = _live_night(tmp_path, switches, answer, no_photo=2)
    assert _asked(prompts) == [True, True, False, False]
    assert record["word"] == "Plumbline" and record["models"]["fallback_fired"] is False
    # The rewrites keep the main pass's theme, so its answer is still the one about the published theme.
    kept = record["tests"]["people"]
    assert (kept["status"], kept["says"], kept["dropped_at"]) == ("ok", "Main.", 2)


@pytest.mark.parametrize("cut_rewrite", [False, True])
def test_an_answer_about_a_theme_that_was_not_shown_has_no_kinds_and_is_not_kept_for_a_rewrite(switches, cut_rewrite):
    switches.setenv(people.SWITCH_ENV, "1")
    switches.setenv("ZEITGEIST_CHOSEN_GROUP_FIELDS", "1")
    night = people.Night()
    main, _ = _commissioned(_Client([_reply(candidate_words=_words(), selected_cluster_id="c_never_shown", **GIVEN)]),
                            people_night=night)
    assert pipeline.chosen_id_mapped(main) is True and main.selected_cluster_id == "c_one"
    kept = pipeline.director_evidence(main)["people"]
    assert (kept["status"], kept["says"], kept["kinds"]) == ("ok", SAYS, None)
    if cut_rewrite:
        revised, _ = _commissioned(_cut_when_asked(_reply()), packet=False, max_retries=0, check_shown_ids=False,
                                   people_night=night,
                                   owner_override={"enabled": True, "personal_note": "Keep the same story."})
        kept = pipeline.director_evidence(revised)["people"]
        assert (kept["reason"], kept["says"], kept["dropped_at"]) == ("reply_refused", None, 2)


def _count(items):
    posts = {item.url_hash: item for item in items}.values()
    kinds = [("instagram" if run_record.is_instagram_item(p) else "feeds" if p.bucket == "ORBIT" else "world")
             for p in posts]
    return {name: kinds.count(name) for name in ("instagram", "feeds", "world")}


@pytest.mark.parametrize("cut_rewrite", [False, True])
@pytest.mark.parametrize("no_photo", [0, 1, 2])
def test_the_kinds_of_a_chosen_link_count_all_its_posts_also_after_a_rewrite(tmp_path, switches, no_photo, cut_rewrite):
    switches.setenv(people.SWITCH_ENV, "1")
    members, shown = [], []

    def answer(prompt, call):
        if call == 1:
            return _story(selected_cluster_id="link_1", people="Main.")
        if cut_rewrite and people.PARAGRAPH in prompt:
            return CUT
        word = "Plumbline" if "Choose a subtler word" in prompt else "Selvedge"
        return _story(selected_cluster_id=shown[0], word=word, people="Rewritten.")

    def links_for(clusters):
        for number, item in enumerate(item for cluster in clusters for item in cluster.items):
            object.__setattr__(item, "url_hash", f"post{number}")  # The demo posts all carry one hash.
        members.extend([clusters[0], next(c for c in clusters if c.items[0].bucket != "ORBIT")])
        shown.append(str(clusters[0].cluster_id))
        return [LinkCandidate("link_1", tuple(str(c.cluster_id) for c in members), ("civic", "tech"), 2, 0.9,
                              tuple(members))]

    staged, prompts, record, _ = _live_night(tmp_path, switches, answer, no_photo=no_photo, links_for=links_for)
    assert len(prompts) == 1 + no_photo + (1 if cut_rewrite and no_photo else 0)
    assert staged.last_commission.selected_cluster_id == "link_1"
    every = _count([item for member in members for item in member.items])
    assert every != _count(members[0].items)
    kept = record["tests"]["people"]
    assert kept["kinds"] == every and kept["status"] == "ok"
    assert kept["says"] == ("Main." if no_photo == 0 or cut_rewrite else "Rewritten.")


def test_the_kinds_of_the_chosen_extra_group_count_all_its_posts(switches):
    switches.setenv(people.SWITCH_ENV, "1")
    one, extra = _clusters()
    client = _Client([_reply(selected_cluster_id="c_two", candidate_words=_words(), **GIVEN)])
    commission = commission_daily_zeitgeist(
        [one], HISTORY, genai_client=client, model_name=mc.HYDROGEN,
        run_models=mc.RunModels(mc.HYDROGEN, mc.HYDROGEN, mc.EMBED_001), evidence_packet=True, now_utc=NOW,
        extra_group=extra)
    assert "c_two" in client.prompts[0] and people.PARAGRAPH in client.prompts[0]
    assert pipeline.director_evidence(commission)["people"]["kinds"] == {"instagram": 0, "feeds": 0, "world": 1}


def test_a_real_photo_rewrite_asks_the_question_beside_the_owner_constraints(tmp_path, switches):
    switches.setenv(people.SWITCH_ENV, "1")
    staged, prompts, record, _ = _live_night(
        tmp_path, switches, lambda prompt, call: _story(people="Main." if call == 1 else "Rewritten."), no_photo=1)
    assert _asked(prompts) == [True, True]
    rewrite = prompts[1]
    assert rewrite.index(people.PARAGRAPH) < rewrite.index("Return JSON with keys") < rewrite.index(
        "OWNER EDITORIAL CONSTRAINTS")
    assert '"override_word": "selvedge"' in rewrite.casefold()
    kept = record["tests"]["people"]
    assert (kept["status"], kept["says"], kept["dropped_at"]) == ("ok", "Rewritten.", None)
    assert staged.last_commission.word == "Selvedge"


@pytest.mark.parametrize("live", [False, True])
def test_no_log_line_holds_text_when_every_reply_is_refused(tmp_path, switches, capsys, caplog, live):
    caplog.set_level("DEBUG")
    switches.setenv(people.SWITCH_ENV, "1")
    reply = _story(word="Zqrepeated Zqword Zqthree", people="Zqsaid sentence.", people_posts=["Zqopening words"])
    if live:
        with pytest.raises(ValueError) as stopped:
            _live_night(tmp_path, switches, lambda prompt, call: reply)
        assert "Zq" not in str(stopped.value)
    else:
        assert _run([reply])[0].fallback_used
    out = capsys.readouterr()
    assert "Zqsaid" not in out.out + out.err + caplog.text and "Zqopening" not in out.out + out.err + caplog.text


def test_the_record_of_text_that_stays_says_that_a_later_rewrite_dropped_the_question(switches):
    switches.setenv(people.SWITCH_ENV, "1")
    night = people.Night()
    main, _ = _commissioned(_Client([_reply(candidate_words=_words(), people="Main.")]), people_night=night)
    with pytest.raises(ValueError):
        _commissioned(_Client([CUT]), mc.FLASH, packet=False, max_retries=0, people_night=night,
                      owner_override={"enabled": True, "personal_note": "Keep the same story."})
    kept = _record(main)["tests"]["people"]
    assert (kept["status"], kept["says"], kept["dropped_at"]) == ("ok", "Main.", 2)


# The record


def test_the_record_holds_the_answer_in_tests(switches):
    switches.setenv(people.SWITCH_ENV, "1")
    record = _record(_run([_reply(candidate_words=_words(), **GIVEN)])[0])
    assert record["tests"] == {"people": OK}
    assert record["switches"][people.SWITCH_ENV] == "1"


def test_replies_that_were_all_refused_are_told_from_no_reply(switches):
    switches.setenv(people.SWITCH_ENV, "1")
    cut = commission_daily_zeitgeist(_clusters(), HISTORY, llm_callable=lambda prompt: "not json")
    repeated = commission_daily_zeitgeist(_clusters(), HISTORY, llm_callable=lambda prompt: _reply(word=HISTORY[0]))
    none = commission_daily_zeitgeist(_clusters(), HISTORY)
    assert cut.fallback_used and repeated.fallback_used and none.fallback_used
    assert _record(cut)["tests"] == {"people": {**people.not_answered("replies_refused"), "dropped_at": 1}}
    assert _record(repeated)["tests"] == {"people": people.not_answered("replies_refused")}
    assert _record(none)["tests"] == {"people": people.not_answered("no_director_reply")}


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


@pytest.mark.parametrize("name", ["daily_zeitgeist.yml", "private_run.yml", "comparison_run.yml"])
def test_the_workflows_pass_the_switch_once_and_default_to_off(name):
    lines = [line.strip() for line in (Path(__file__).resolve().parents[1] / ".github/workflows" / name)
             .read_text().splitlines()]
    switch = people.SWITCH_ENV
    assert lines.count(f"{switch}: " + chr(36) + "{{ vars." + switch + " || '0' }}") == 1


def test_the_switch_is_one_of_the_recorded_switches():
    assert people.SWITCH_ENV in run_record.SWITCH_NAMES
