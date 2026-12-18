"""The people switch in the Director loop and the run record. Synthetic data only."""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from src.state_store import InMemoryStateStore

from src.zeitgeist import adk_pipeline as pipeline
from src.zeitgeist import notice, people, run_record
from src.zeitgeist import model_choice as mc
from src.zeitgeist.adk_pipeline import commission_daily_zeitgeist
from src.zeitgeist.understanding import LinkCandidate
from tests import test_returning_live as returning
from tests.test_notice_wiring import _Client, _noticed, _record, _run, _words
from tests.test_run_record_wiring import SLATE, _edition_setup, _RecordingStore
from tests.test_source_check import Night as CopyNight
from tests.test_understanding_pipeline import ECHO_TEXT, HISTORY, _clusters, _EDITION_NOON, _FakeStore, _reply

NOW = "2026-11-21T12:00:00Z"
SAYS = "Synthetic sentence on what the people are going through."
GIVEN = {"people": SAYS, "people_posts": ["Loom study"]}
KINDS = {"instagram": 1, "feeds": 0, "world": 2}
OK = {"status": "ok", "reason": None, "says": SAYS, "posts": ["Loom study"], "found": 1, "kinds": KINDS,
      "published_reply": True, "repeats": False}
CUT = '{"people": "They wa'
LONG_LINE = "a line that is far too long to print under the word of the day"


@pytest.fixture(autouse=True)
def switches(monkeypatch):
    for name in (notice.SWITCH_ENV, notice.PHOTOS_ENV, people.SWITCH_ENV, "ZEITGEIST_WHY",
                 "ZEITGEIST_CHOSEN_GROUP_FIELDS"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("ZEITGEIST_RUN_RECORD", "1")
    return monkeypatch


def _kept(commission, main=None):
    """The people block that the night's record gets."""
    return pipeline.people_extra(commission, main)["people"]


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
    assert _kept(commission) == OK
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
    assert _kept(commission) == OK
    assert evidence["notice"]["status"] == "ok" and evidence["notice"]["objection"] == "Too neat."


@pytest.mark.parametrize("opening", ["Loom study", "1.1 Loom study"])
def test_with_numbered_titles_an_opening_is_found_with_or_without_its_number(switches, opening):
    switches.setenv(people.SWITCH_ENV, "1")
    switches.setenv(notice.SWITCH_ENV, "1")
    commission, _ = _run([_noticed(people=SAYS, people_posts=[opening])])
    assert _kept(commission)["found"] == 1


@pytest.mark.parametrize("model, packet", [(mc.FLASH, True), (mc.HYDROGEN, False)])
def test_the_other_prompt_paths_get_the_paragraph_too(switches, model, packet):
    off = _run([_reply(**GIVEN)], model, packet)[1].prompts
    switches.setenv(people.SWITCH_ENV, "1")
    commission, client = _run([_reply(**GIVEN)], model, packet)
    assert client.prompts == [people.add(off[0])]
    assert _kept(commission) == OK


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
    kept = _kept(commission)
    assert (kept["status"], kept["reason"], kept["says"]) == (status, reason, says)
    assert kept["kinds"] == KINDS
    assert len(client.prompts) == 1 and commission.attempts_used == 1 and not commission.fallback_used


def test_a_prompt_that_cannot_take_the_paragraph_is_sent_as_today_and_recorded(switches):
    switches.setenv(people.SWITCH_ENV, "1")
    switches.setattr(people, "add", lambda prompt: (_ for _ in ()).throw(ValueError("synthetic")))
    commission, client = _run([_reply(candidate_words=_words(), **GIVEN)])
    assert client.prompts == [_today()]
    kept = _kept(commission)
    assert (kept["status"], kept["reason"], kept["says"]) == ("not_answered", "not_asked", None)


# The question is asked once a night, in the first request of the main pass: it costs no call and no edition


def _commissioned(client, model=mc.HYDROGEN, packet=True, **kwargs):
    return commission_daily_zeitgeist(_clusters(), HISTORY, genai_client=client, model_name=model,
                                      run_models=mc.RunModels(model, model, mc.EMBED_001), evidence_packet=packet,
                                      now_utc=NOW, **kwargs)


@pytest.mark.parametrize("bad", [CUT, _reply(gloss=LONG_LINE), _reply(word=HISTORY[0])])
def test_a_model_that_answers_badly_whenever_it_is_asked_publishes_on_the_second_call(switches, bad):
    switches.setenv(people.SWITCH_ENV, "1")
    client = _Client([_reply(candidate_words=_words())])
    real = client.generate_content

    def generate_content(**kwargs):
        answer = real(**kwargs)
        return SimpleNamespace(text=bad) if people.PARAGRAPH in kwargs["contents"] else answer

    client.generate_content = generate_content
    commission = _commissioned(client)
    assert _asked(client.prompts) == [True, False]
    assert not commission.fallback_used and commission.attempts_used == 2


COPIED = {"commissioned_thesis": "They wrote " + ECHO_TEXT}


@pytest.mark.parametrize("model, packet", [(mc.HYDROGEN, True), (mc.FLASH, True), (mc.HYDROGEN, False)])
@pytest.mark.parametrize("bad", [CUT, "", _reply(gloss=LONG_LINE, **GIVEN), _reply(word=HISTORY[0], **GIVEN),
                                 _reply(**COPIED, **GIVEN)], ids=["cut", "empty", "long line", "old word", "copied"])
@pytest.mark.parametrize("times", [1, 2, 3, 5, 99])
def test_a_night_makes_as_many_calls_as_with_the_switch_off(switches, model, packet, bad, times):
    def night():
        client = _Client([bad] * times + [_reply(candidate_words=_words())])
        try:
            return asdict(_commissioned(client, model, packet)), client.prompts
        except ValueError as stopped:  # A line refused to the last attempt keeps yesterday's page.
            return str(stopped), client.prompts

    off, off_prompts = night()
    switches.setenv(people.SWITCH_ENV, "1")
    on, on_prompts = night()
    assert on == off and len(on_prompts) == len(off_prompts)
    assert on_prompts == [people.add(off_prompts[0])] + off_prompts[1:]


def test_when_the_first_model_fails_the_second_one_is_sent_todays_request(switches):
    def night():
        client, sent, attempts = _Client([_reply(candidate_words=_words())]), [], []
        real = client.generate_content

        def generate_content(**kwargs):
            sent.append(kwargs["contents"])
            if len(sent) == 1:
                raise ConnectionError("synthetic")
            return real(**kwargs)

        client.generate_content = generate_content
        return _commissioned(client, attempts_out=attempts), sent, attempts

    _, off, off_attempts = night()
    switches.setenv(people.SWITCH_ENV, "1")
    commission, on, attempts = night()
    assert on == [people.add(off[0]), off[1]]
    assert attempts == off_attempts  # The archive holds the request that was answered.
    kept = _kept(commission)
    assert (kept["status"], kept["reason"], kept["published_reply"]) == ("not_answered", "asked_request_failed", False)


@pytest.mark.parametrize("model, packet", [(mc.HYDROGEN, True), (mc.FLASH, True), (mc.HYDROGEN, False)])
def test_the_archive_and_the_digest_are_of_the_request_with_the_question(switches, model, packet):
    switches.setenv(people.SWITCH_ENV, "1")
    client, attempts = _Client([_reply(candidate_words=_words(), **GIVEN)]), []
    commission = _commissioned(client, model, packet, attempts_out=attempts)
    [sent] = client.prompts
    assert people.PARAGRAPH in sent and [attempt["request_text"] for attempt in attempts] == [sent]
    assert pipeline.director_evidence(commission)["prompt_sha256"] == hashlib.sha256(sent.encode()).hexdigest()


@pytest.mark.parametrize("model, packet", [(mc.HYDROGEN, True), (mc.FLASH, True), (mc.HYDROGEN, False)])
def test_the_key_list_names_the_two_keys_after_the_theme_and_before_the_word_only_when_asked(switches, model, packet):
    named = "selected_cluster_id (one of the provided cluster IDs), people, people_posts, word, gloss,"
    assert "people_posts" not in _run([_reply()], model, packet)[1].prompts[0]
    switches.setenv(people.SWITCH_ENV, "1")
    asked, later = _run([CUT, _reply()], model, packet)[1].prompts
    assert asked.count(named) == 1 and "people_posts" not in later


def test_a_reply_without_a_theme_id_counts_the_theme_that_the_night_takes_for_it(switches):
    switches.setenv(people.SWITCH_ENV, "1")
    reply = json.loads(_reply(candidate_words=_words(), **GIVEN))
    del reply["selected_cluster_id"]
    commission, _ = _run([json.dumps(reply)])
    # Without an id the night takes cluster_0, as today. It was not shown here, so nothing is counted.
    assert commission.selected_cluster_id == "cluster_0" and _kept(commission) == {**OK, "kinds": None}
    shown = _clusters()
    shown[0].cluster_id = "cluster_0"
    commission = commission_daily_zeitgeist(shown, HISTORY, llm_callable=lambda prompt: json.dumps(reply))
    assert commission.selected_cluster_id == "cluster_0" and _kept(commission) == OK


def test_when_the_packet_cannot_be_built_the_older_form_is_the_first_request(switches):
    switches.setenv(people.SWITCH_ENV, "1")
    real = pipeline._director_prompt_and_block

    def build(*args, evidence_packet=False, **kwargs):
        if evidence_packet:
            raise RuntimeError("synthetic")
        return real(*args, **kwargs)

    switches.setattr(pipeline, "_director_prompt_and_block", build)
    commission, client = _run([_reply(**GIVEN)])
    assert _asked(client.prompts) == [True] and _kept(commission) == OK


@pytest.mark.parametrize("refused", [
    {"word": HISTORY[0]}, {"gloss": LONG_LINE}, COPIED, {"selected_cluster_id": "c_two", "word": HISTORY[0]}])
def test_the_answer_of_a_refused_first_reply_is_kept_and_the_record_says_the_word_is_not_from_it(switches, refused):
    switches.setenv(people.SWITCH_ENV, "1")
    commission, _ = _run([_reply(candidate_words=_words(), **GIVEN, **refused), _reply(people="Never asked.")])
    about = {"instagram": 0, "feeds": 0, "world": 1} if "selected_cluster_id" in refused else KINDS
    assert _kept(commission) == {**OK, "kinds": about, "published_reply": False}


# A new field is never a reason to refuse an answer that was good without it

ODD = [{"people": ""}, {"people": None}, {"people": ["a", {"b": 1}]}, {"people": {"word": "Other"}}, {"people": 7.5},
       {"people": True}, {"people": "They wait. " * 4000}, {"people": "They wrote " + ECHO_TEXT},
       {"people": "one line\nthe next " + chr(0) + chr(0x1F600)},
       {"people": SAYS, "people_posts": ["In no post at all"] * 50},
       {"people": SAYS, "people_posts": {"a": 1}}, {"people": SAYS, "people_posts": [None, 3, ["x"], "y" * 9000]},
       {"people_posts": [ECHO_TEXT]}]
GOOD = {
    "short": {"word": "Ox", "gloss": "Ox.", "commissioned_thesis": "Ox."},
    "long": {"word": "Interdependencies Counterbalanced", "gloss": "x" * 24 + " " + "y" * 25,
             "commissioned_thesis": "Quiet craft converges on durable edges. " * 60},
    "plain": {},
}


@pytest.mark.parametrize("model, packet", [(mc.HYDROGEN, True), (mc.FLASH, True), (mc.HYDROGEN, False)])
@pytest.mark.parametrize("good", GOOD.values(), ids=GOOD)
def test_no_people_field_makes_a_good_reply_refused_or_changes_what_is_published(switches, model, packet, good):
    without, client = _run([_reply(candidate_words=_words(), **good)], model, packet)
    assert len(client.prompts) == 1 and not without.fallback_used
    switches.setenv(people.SWITCH_ENV, "1")
    for odd in [{}, *ODD]:
        commission, client = _run([_reply(candidate_words=_words(), **good, **odd)], model, packet)
        assert len(client.prompts) == 1 and asdict(commission) == asdict(without), odd
        assert _kept(commission)["published_reply"] is True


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


@pytest.mark.parametrize("bad", [CUT, _story(gloss=LONG_LINE)])
def test_a_rewrite_answered_badly_whenever_it_is_asked_does_not_lose_the_edition(tmp_path, switches, bad):
    switches.setenv(people.SWITCH_ENV, "1")

    def answer(prompt, call):
        if call == 1:
            return _story(people="Main.")
        return bad if people.PARAGRAPH in prompt else _story(word="Plumbline" if call == 3 else "Selvedge")

    staged, prompts, record, _ = _live_night(tmp_path, switches, answer, no_photo=2)
    assert _asked(prompts) == [True, False, False]
    assert record["word"] == staged.last_commission.word == "Plumbline"
    assert record["tests"]["people"]["says"] == "Main." and record["models"]["fallback_fired"] is False


@pytest.mark.parametrize("no_photo, word, from_first", [
    (0, "Selvedge", True), (1, "Selvedge", True), (2, "Plumbline", False)])
def test_the_record_says_if_the_published_word_is_from_the_asked_reply(tmp_path, switches, no_photo, word, from_first):
    # The first rewrite keeps the word and looks for another picture; the second one takes a new word.
    switches.setenv(people.SWITCH_ENV, "1")
    _, _, record, _ = _live_night(
        tmp_path, switches, lambda prompt, call: _story(people="Main.", word="Plumbline" if call == 3 else "Selvedge"),
        no_photo=no_photo)
    kept = record["tests"]["people"]
    assert record["word"] == word and (kept["says"], kept["published_reply"]) == ("Main.", from_first)


@pytest.mark.parametrize("given, repeats", [
    ("The people here say Quiet, craft converges on durable things.", True),  # Five words of the thesis in a row.
    ("The people here say quiet craft converges on.", False), ("", False), (None, False)])
def test_the_record_says_if_five_words_of_the_sentence_stand_in_a_public_field(switches, given, repeats):
    switches.setenv(people.SWITCH_ENV, "1")
    commission, _ = _run([_reply(people=given)])
    assert _kept(commission)["repeats"] is repeats and not commission.fallback_used


def test_repeats_is_about_the_published_text_also_after_a_rewrite(switches):
    switches.setenv(people.SWITCH_ENV, "1")
    main, _ = _run([_reply(people="They keep one more lamp lit tonight.")])
    published = replace(main, visual_anchor="One more lamp lit tonight in a window")
    assert _kept(main)["repeats"] is False and _kept(published, main)["repeats"] is True


@pytest.mark.parametrize("main, rewrites, photo_fails", [
    ([], ["echo", "clean"], 1),
    ([], ["echo", "echo", "clean"], 1),
    (["echo"], ["echo", "clean"], 1),
    (["echo"] * 7, ["echo", "clean", "echo", "clean"], 2),  # Twelve calls: eight in the main pass, four in rewrites.
])
def test_a_copied_rewrite_is_asked_once_more_as_today_and_never_with_the_question(
        tmp_path, switches, main, rewrites, photo_fails):
    def night(name):
        with switches.context() as patch:
            patch.setenv("ZEITGEIST_UNDERSTANDING_V1", "1")
            if name == "on":
                patch.setenv(people.SWITCH_ENV, "1")
            night = CopyNight(tmp_path / name, patch, main=main, rewrites=rewrites, photo_fails=photo_fails,
                              hydrogen=True)
            staged = night.run()
            return (asdict(staged.last_commission), night.calls, night.rewrite_prompts,
                    [step["status"] for step in staged.last_photo_recovery])

    off, on = night("off"), night("on")
    assert on == off and on[1] == {"main": len(main) + 1, "rewrite": len(rewrites)}
    assert not any(_asked(on[2]))


def test_the_question_rests_on_the_themes_that_were_shown_with_the_returning_rule_on(tmp_path, switches, capsys):
    def night(name, chosen):
        switches.setattr(returning, "_reply", lambda **kw: _reply(**{**kw, "selected_cluster_id": chosen, **GIVEN}))
        return returning._edition(tmp_path / name, switches, capsys, live="1", history=returning._led("seed0"),
                                  env={people.SWITCH_ENV: "1"})

    shown = night("shown", "cluster_1")
    assert _asked(shown.prompts) == [True] and "cluster_0" not in dict(returning._asked(shown.prompt))
    tests = shown.record["tests"]
    assert [row["cluster_id"] for row in tests["returning_live"]["taken_out"]] == ["cluster_0"]
    assert tests["people"]["kinds"] == _count(shown.seen["all"][1].items) and tests["people"]["published_reply"] is True
    # The answer is about the theme that was taken out: it was not shown, so nothing is counted for it.
    assert night("taken", "cluster_0").record["tests"]["people"]["kinds"] is None


def test_an_answer_about_a_theme_that_was_not_shown_has_no_kinds(switches):
    switches.setenv(people.SWITCH_ENV, "1")
    switches.setenv("ZEITGEIST_CHOSEN_GROUP_FIELDS", "1")
    main, _ = _run([_reply(candidate_words=_words(), selected_cluster_id="c_never_shown", **GIVEN)])
    assert pipeline.chosen_id_mapped(main) is True and main.selected_cluster_id == "c_one"
    assert _kept(main) == {**OK, "kinds": None}


def _count(items):
    posts = {item.url_hash: item for item in items}.values()
    kinds = [("instagram" if run_record.is_instagram_item(p) else "feeds" if p.bucket == "ORBIT" else "world")
             for p in posts]
    return {name: kinds.count(name) for name in ("instagram", "feeds", "world")}


@pytest.mark.parametrize("no_photo", [0, 1, 2])
def test_the_kinds_of_a_chosen_link_count_all_its_posts_also_after_a_rewrite(tmp_path, switches, no_photo):
    switches.setenv(people.SWITCH_ENV, "1")
    members, shown = [], []

    def answer(prompt, call):
        if call == 1:
            return _story(selected_cluster_id="link_1", people="Main.")
        return _story(selected_cluster_id=shown[0],
                      word="Plumbline" if "Choose a subtler word" in prompt else "Selvedge")

    def links_for(clusters):
        for number, item in enumerate(item for cluster in clusters for item in cluster.items):
            object.__setattr__(item, "url_hash", f"post{number}")  # The demo posts all carry one hash.
        members.extend([clusters[0], next(c for c in clusters if c.items[0].bucket != "ORBIT")])
        shown.append(str(clusters[0].cluster_id))
        return [LinkCandidate("link_1", tuple(str(c.cluster_id) for c in members), ("civic", "tech"), 2, 0.9,
                              tuple(members))]

    staged, prompts, record, _ = _live_night(tmp_path, switches, answer, no_photo=no_photo, links_for=links_for)
    assert len(prompts) == 1 + no_photo
    assert staged.last_commission.selected_cluster_id == "link_1"
    every = _count([item for member in members for item in member.items])
    assert every != _count(members[0].items)
    kept = record["tests"]["people"]
    assert (kept["kinds"], kept["status"], kept["says"]) == (every, "ok", "Main.")


def test_the_kinds_of_the_chosen_extra_group_count_all_its_posts(switches):
    switches.setenv(people.SWITCH_ENV, "1")
    one, extra = _clusters()
    client = _Client([_reply(selected_cluster_id="c_two", candidate_words=_words(), **GIVEN)])
    commission = commission_daily_zeitgeist(
        [one], HISTORY, genai_client=client, model_name=mc.HYDROGEN,
        run_models=mc.RunModels(mc.HYDROGEN, mc.HYDROGEN, mc.EMBED_001), evidence_packet=True, now_utc=NOW,
        extra_group=extra)
    assert "c_two" in client.prompts[0] and people.PARAGRAPH in client.prompts[0]
    assert _kept(commission)["kinds"] == {"instagram": 0, "feeds": 0, "world": 1}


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


# The record


def test_the_record_holds_the_answer_in_tests(switches):
    switches.setenv(people.SWITCH_ENV, "1")
    record = _record(_run([_reply(candidate_words=_words(), **GIVEN)])[0])
    assert record["tests"] == {"people": OK}
    assert record["switches"][people.SWITCH_ENV] == "1"


def test_the_record_of_a_night_without_an_accepted_reply_says_what_became_of_the_question(switches):
    switches.setenv(people.SWITCH_ENV, "1")

    def block(llm):
        commission = commission_daily_zeitgeist(_clusters(), HISTORY, llm_callable=llm)
        assert commission.fallback_used
        return _record(commission)["tests"]["people"]

    last = {"published_reply": False, "repeats": False}
    assert block(lambda prompt: "not json") == {**people.not_answered("unreadable_reply"), **last}
    assert block(None) == {**people.not_answered("no_director_reply"), **last}
    assert block(lambda prompt: _reply(word=HISTORY[0], **GIVEN))["says"] == SAYS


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
