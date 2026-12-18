"""Every answer of the Director is checked against the posts it was shown. Synthetic data only."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from src.zeitgeist import adk_pipeline as pipeline
from src.zeitgeist import model_choice as mc
from src.zeitgeist import understanding as u
from src.zeitgeist.adk_pipeline import commission_daily_zeitgeist
from tests.test_understanding_pipeline import (
    ECHO_TEXT, HISTORY, _build_director_prompt, _clusters, _echo_reply, _item, _reply, _scripted,
)

ACCOUNT = "river.studio_7"
ACCOUNT_THESIS = "Thanks to " + ACCOUNT + " for the loom."


def _account_reply():
    return _reply(commissioned_thesis=ACCOUNT_THESIS)


def _account_clusters():
    one, two = _clusters()
    one.items.append(_item("Hello " + ACCOUNT, bucket="ORBIT", source_id="o3_ig_" + ACCOUNT))
    return [one, two]


def _boom(*args, **kwargs):
    raise RuntimeError("check broke")


COPIES = [(_echo_reply, _clusters), (_account_reply, _account_clusters)]


@pytest.mark.parametrize("bad, clusters", COPIES)
@pytest.mark.parametrize("packet", [False, True])
def test_a_copy_is_refused_in_every_form_and_a_clean_answer_after_it_is_published(bad, clusters, packet):
    llm, prompts = _scripted([bad(), _reply()])
    commission = commission_daily_zeitgeist(clusters(), HISTORY, llm_callable=llm, evidence_packet=packet)
    assert len(prompts) == 2 and "PREVIOUS ATTEMPT REJECTED" in prompts[1]
    assert commission.fallback_used is False and commission.word == "Selvedge"
    assert ECHO_TEXT not in commission.commissioned_thesis and ACCOUNT not in commission.commissioned_thesis


@pytest.mark.parametrize("bad, clusters", COPIES)
def test_a_copy_in_the_second_models_round_is_refused(bad, clusters):
    calls = []
    replies = [_reply(word="Entropy")] * 5 + [bad(), _reply()]

    def generate(*, model, contents, config):
        calls.append(model)
        return SimpleNamespace(text=replies[len(calls) - 1])

    client = SimpleNamespace(models=SimpleNamespace(generate_content=generate))
    models = mc.RunModels(director=mc.HYDROGEN, judge=mc.HYDROGEN, embedding="x")
    commission = commission_daily_zeitgeist(
        clusters(), HISTORY, genai_client=client, run_models=models, evidence_packet=True)
    assert calls[-1] == mc.FLASH and len(calls) == 7
    assert commission.fallback_used is False
    assert ECHO_TEXT not in commission.commissioned_thesis and ACCOUNT not in commission.commissioned_thesis


@pytest.mark.parametrize("packet", [False, True])
def test_a_check_that_cannot_run_stops_the_night_before_the_first_paid_call(monkeypatch, packet):
    monkeypatch.setattr(u, "_is_personal_orbit_item", _boom)
    llm, prompts = _scripted([_reply()] * 5)
    with pytest.raises(u.SourceTextRefused) as stopped:
        commission_daily_zeitgeist(_clusters(), HISTORY, llm_callable=llm, evidence_packet=packet)
    assert stopped.value.code == "source-check-unavailable" and prompts == []


def test_the_check_has_one_form_for_saved_nights():
    clusters = _clusters()
    assert u.source_verdict([ECHO_TEXT], clusters) == (u.HIT, "Echoes source text")
    assert u.source_verdict(["Selvedge", "A finished edge."], clusters) == (u.CLEAN, None)
    verdict, reason = u.source_verdict(["x"], [SimpleNamespace(items=_BrokenItems())])
    assert verdict == u.NOT_CHECKED and reason == "Source check unavailable"
    assert u.echo_violation(["x"], [SimpleNamespace(items=_BrokenItems())]) == "Source check unavailable"


class _BrokenItems:
    def __iter__(self):
        raise RuntimeError("unreadable")


def test_words_typed_by_the_owner_are_not_checked_but_the_rest_is():
    owner = {"enabled": True, "override_word": "Loom", "override_phrase": ECHO_TEXT, "personal_note": "A kind note"}
    typed = ["LOOM", ECHO_TEXT, "A kind note"]
    assert u.source_verdict(["LOOM", ECHO_TEXT, "Quiet craft."], _clusters(), typed) == (u.CLEAN, None)
    assert u.source_verdict(["LOOM", ECHO_TEXT, "They said alpha bravo charlie delta echo today"], _clusters(), typed)[0] == u.HIT
    llm, _ = _scripted([_reply(word="Loom", gloss=ECHO_TEXT)])
    commission = commission_daily_zeitgeist(_clusters(), HISTORY, llm_callable=llm, owner_override=owner)
    assert commission.fallback_used is False and commission.gloss == ECHO_TEXT
    llm, _ = _scripted([_reply(word="Loom", gloss=ECHO_TEXT, commissioned_thesis="They said alpha bravo charlie delta echo today")] * 3)
    with pytest.raises(ValueError, match="retain last publication"):
        commission_daily_zeitgeist(_clusters(), HISTORY, llm_callable=llm, owner_override=owner)


def _other_theme_reply():
    return _reply(selected_cluster_id="c_two", word="Kilnwork", commissioned_thesis="Fired clay keeps its shape.")


@pytest.mark.parametrize("packet, calls", [(False, 3), (True, 5)])
def test_the_last_attempt_does_not_offer_a_theme_whose_answers_were_refused_for_copying(packet, calls):
    bad = _echo_reply()
    llm, prompts = _scripted([bad] * (calls - 1) + [_other_theme_reply()])
    commission = commission_daily_zeitgeist(_clusters(), HISTORY, llm_callable=llm, evidence_packet=packet)
    assert len(prompts) == calls
    assert all("c_one" in p for p in prompts[:-1])
    assert "c_one" not in prompts[-1] and "c_two" in prompts[-1]
    assert commission.selected_cluster_id == "c_two" and commission.fallback_used is False


def test_with_one_theme_only_the_last_attempt_still_offers_it():
    llm, prompts = _scripted([_echo_reply(), _echo_reply(), _reply()])
    commission = commission_daily_zeitgeist(_clusters()[:1], HISTORY, llm_callable=llm)
    assert "c_one" in prompts[-1] and commission.word == "Selvedge" and commission.fallback_used is False


def test_the_legacy_form_shows_titles_cleaned_of_links_and_account_names():
    one = _account_clusters()[0]
    one.items[-1].title = "See https://example.test/a thanks " + ACCOUNT
    prompt = _build_director_prompt([one], HISTORY)
    assert "https" not in prompt and ACCOUNT not in prompt and "See thanks someone" in prompt


class _BrokenCluster:
    cluster_id = "c_x"

    @property
    def items(self):
        raise RuntimeError("unreadable")


def test_a_keyword_filter_that_fails_gives_only_the_word():
    with pytest.raises(RuntimeError):
        u.public_keywords(["kw"], _BrokenCluster())
    assert pipeline._published_keywords(["kw", "other"], _BrokenCluster(), "Loom") == ["Loom"]
    assert pipeline._published_keywords(["kw"], _clusters()[0], "Loom") == ["kw"]
    assert "kw" not in u.render_evidence_packet([_BrokenCluster()])


# A photo rewrite is checked too, and the last door closes on a copy

import dataclasses  # noqa: E402
import re  # noqa: E402
import sys  # noqa: E402
import types  # noqa: E402

from src.zeitgeist import owner_alert, photo_recovery  # noqa: E402
from src.zeitgeist.methodology import CachedItem  # noqa: E402
from src.zeitgeist.spend_guard import SpendBlocked  # noqa: E402
from src.zeitgeist.understanding import LinkCandidate  # noqa: E402
from src.zeitgeist.visual_router import PhotoSelectionUnavailable  # noqa: E402
from tests.test_director_cluster_choice import _EDITION_NOON  # noqa: E402
from tests.test_understanding_pipeline import _FakeStore  # noqa: E402

BAD_THESIS = {"echo": "They wrote " + ECHO_TEXT + " somewhere.", "account": ACCOUNT_THESIS,
              "link": "They saw harbor lantern festival opens tonight evening today.",
              "extra": "They saw quarry stone market sets prices early today."}


def test_a_refused_rewrite_is_skipped_and_the_search_goes_on_with_the_text_before_it():
    calls = []

    def render(c, *, photo_only):
        calls.append((c, photo_only))
        if photo_only:
            raise PhotoSelectionUnavailable("none")
        return "image"

    def revise(c, *, change_word):
        raise photo_recovery.RewriteRefused("copy")

    text, image, trace = photo_recovery.recover_visual(
        "story", render=render, revise=revise, history=["PHOTOGRAPHY"] * 4)
    assert (text, image) == ("story", "image")
    assert [t["status"] for t in trace] == [
        "no_qualifying_photo", "rewrite_refused", "rewrite_refused", "accepted"]
    assert calls == [("story", True), ("story", False)]


def test_a_refused_rewrite_with_photo_required_ends_with_no_new_edition():
    def render(c, *, photo_only):
        raise PhotoSelectionUnavailable("none")

    def revise(c, *, change_word):
        raise photo_recovery.RewriteRefused("copy")

    with pytest.raises(PhotoSelectionUnavailable, match="exhausted"):
        photo_recovery.recover_visual("story", render=render, revise=revise, history=[], photo_required=True)


LINK_COPY = "harbor lantern festival opens tonight evening"
EXTRA_COPY = "quarry stone market sets prices early"
FIELDS = ["word", "gloss", "commissioned_thesis", "visual_anchor", "q0", "q1", "q2", "imagen_commission_prompt"]
OWNER_RAW = {"enabled": True, "override_word": "Loom", "override_phrase": ECHO_TEXT, "personal_note": "A note"}


def plant(data, field, text=ECHO_TEXT):
    """Put `text` into one field of a reply (a dict) or of a commission (an object)."""
    if field.startswith("q"):
        queries = list(data["unsplash_queries"] if isinstance(data, dict) else data.unsplash_queries)
        queries[int(field[1])] = text
        field, text = "unsplash_queries", queries
    if isinstance(data, dict):
        data[field] = text
    else:
        setattr(data, field, text)


def commission_fields(commission):
    return [commission.word, commission.gloss, commission.commissioned_thesis, commission.visual_anchor,
            *commission.unsplash_queries, commission.imagen_commission_prompt]


class Night:
    """A staged run with a fake model. Main answers are clean unless `main` says otherwise; rewrites are scripted."""

    def __init__(self, tmp_path, monkeypatch, *, rewrites=(), photo_fails=0, bad="echo", break_check=False,
                 main=(), hydrogen=False, check_ok_calls=None, link=False, extra=False, live=True, owner=False,
                 fallback_copy=None):
        self.break_check = break_check
        self.tmp_path, self.monkeypatch, self.bad = tmp_path, monkeypatch, bad
        self.rewrites, self.photo_fails = list(rewrites), photo_fails
        self.main = list(main)
        self.calls = {"main": 0, "rewrite": 0}
        self.rewrite_kinds, self.rewrite_prompts, self.rendered = [], [], 0
        self.before_render = self.after_render = None
        self.verdict_error = False
        self.check_ok_calls, self.verdict_calls = check_ok_calls, 0
        self.lists = []
        self.link, self.extra, self.live, self.owner, self.fallback_copy = link, extra, live, owner, fallback_copy
        self.hydrogen = hydrogen
        self._wire()

    def _apply(self, kind, data):
        if kind in BAD_THESIS:
            data["commissioned_thesis"] = BAD_THESIS[kind]
        elif kind.startswith("copy:"):
            plant(data, kind[5:])
        return data

    def _reply(self, prompt):
        cid = re.search(r"- Cluster (\S+?):", prompt).group(1)
        if "OWNER EDITORIAL" not in prompt or self.owner and "Keep the same factual story" not in prompt:
            self.calls["main"] += 1
            data = json.loads(_reply(selected_cluster_id=cid))
            if self.owner:
                data.update(word="Loom", gloss=ECHO_TEXT)
            kind = self.main.pop(0) if self.main else "clean"
            return json.dumps(self._apply(kind, data))
        self.calls["rewrite"] += 1
        self.rewrite_prompts.append(prompt)
        self.verdict_error = self.break_check
        kind = self.rewrites.pop(0)
        self.rewrite_kinds.append(kind)
        if kind == "junk":
            return "not json at all"
        if kind == "spend":
            raise SpendBlocked("blocked")
        reword = "Choose a subtler word" in prompt
        data = json.loads(_reply(selected_cluster_id=cid, word="Hemline" if reword else "Selvedge"))
        return json.dumps(self._apply(kind, data))

    def _synthetic(self, cid, text):
        return SimpleNamespace(
            cluster_id=cid, commission_score=0.5, velocity=0.5, orbit_resonance=1.0, breakout_surge=1.0,
            silhouette_score=0.5, cluster_keywords=[], w_recent=1.0,
            items=[CachedItem(url_hash=cid, source_id="o4_ig_other_account", bucket="ORBIT", title="Another post",
                              summary=text, published_at="2026-11-20T10:00:00Z")])

    def _wire(self):
        monkeypatch = self.monkeypatch
        night = self
        if self.live:
            monkeypatch.setenv("GEMINI_API_KEY", "synthetic-key")
            monkeypatch.setenv("ZEITGEIST_LIVE_LLM", "1")
        if self.hydrogen:
            monkeypatch.setenv("ZEITGEIST_DIRECTOR_MODEL", mc.HYDROGEN)
        if self.link or self.extra:
            monkeypatch.setenv("ZEITGEIST_UNDERSTANDING_V1", "1")
        if self.link:
            monkeypatch.setenv("ZEITGEIST_LINKS", "1")
            self.link_group = self._synthetic("syn_link", LINK_COPY)
            monkeypatch.setattr(pipeline, "link_candidates", lambda clusters, realm_map: [LinkCandidate(
                "link_1", (clusters[1].cluster_id, night.link_group.cluster_id), ("civic", "markets", "tech"), 4, 0.9,
                (clusters[1], night.link_group))])
        if self.extra:
            from src.zeitgeist import reflector
            monkeypatch.setenv("ZEITGEIST_CHOSEN_GROUP_FIELDS", "1")
            self.extra_group = self._synthetic("syn_extra", EXTRA_COPY)
            monkeypatch.setattr(reflector, "candidate_enabled", lambda *a, **k: True)
            monkeypatch.setattr(pipeline, "_reflector_candidate",
                                lambda store, clusters: {"group": night.extra_group, "lookup": "found"})
        if self.owner:
            real_owner = pipeline.validate_owner_interjection
            monkeypatch.setattr(pipeline, "validate_owner_interjection",
                                lambda raw: real_owner(OWNER_RAW if not raw else raw))
        real_groups = pipeline._night_groups if hasattr(pipeline, "_night_groups") else None
        if real_groups is not None:
            def spy(*a, **kw):
                out = real_groups(*a, **kw)
                night.lists.append([g.cluster_id for g in out])
                return out

            monkeypatch.setattr(pipeline, "_night_groups", spy)

        def generate(*, model, contents, config):
            return SimpleNamespace(text=night._reply(contents))

        fake_genai = types.ModuleType("google.genai")
        fake_genai.Client = lambda **kw: SimpleNamespace(models=SimpleNamespace(generate_content=generate))
        monkeypatch.setitem(sys.modules, "google.genai", fake_genai)
        google = sys.modules.get("google") or types.ModuleType("google")
        monkeypatch.setitem(sys.modules, "google", google)
        monkeypatch.setattr(google, "genai", fake_genai, raising=False)
        from src.zeitgeist import spend_guard
        monkeypatch.setattr(spend_guard, "guard_genai_client", lambda client, **kw: client)
        real_render = pipeline.select_and_render_pulse_assets

        def render(*a, **kw):
            if kw.get("requested_medium") == "photo" and night.photo_fails > 0:
                night.photo_fails -= 1
                raise PhotoSelectionUnavailable("none")
            night.rendered += 1
            if night.before_render is not None:
                night.before_render(kw["commission"])
            out = real_render(*a, **{**kw, "offline_demo": True, "strict_photo_errors": False,
                                     "requested_medium": "blueprint"})
            if night.after_render is not None:
                night.after_render(kw["commission"])
            return out

        monkeypatch.setattr(pipeline, "select_and_render_pulse_assets", render)
        real_collect = pipeline.collect_96h_signals
        monkeypatch.setattr(pipeline, "collect_96h_signals",
                            lambda *a, **kw: real_collect(*a, **{**kw, "offline_demo": True}))
        real_score = pipeline.score_and_cluster_signals

        def score(rows, **kw):
            out = real_score(rows, **kw)
            out[0].items.append(CachedItem(
                url_hash="own", source_id="o3_ig_" + ACCOUNT, bucket="ORBIT", title="Own post", summary=ECHO_TEXT,
                published_at="2026-11-20T10:00:00Z"))
            return out

        monkeypatch.setattr(pipeline, "score_and_cluster_signals", score)
        real_verdict = pipeline.source_verdict

        def verdict(*a, **kw):
            night.verdict_calls += 1
            if night.verdict_error or (night.check_ok_calls is not None and night.verdict_calls > night.check_ok_calls):
                raise RuntimeError("check broke")
            return real_verdict(*a, **kw)

        monkeypatch.setattr(pipeline, "source_verdict", verdict)
        if self.fallback_copy:
            real_commission = pipeline.commission_daily_zeitgeist

            def fallback(*a, **kw):
                out = real_commission(*a, **kw)
                plant(out, night.fallback_copy)
                return out

            monkeypatch.setattr(pipeline, "commission_daily_zeitgeist", fallback)

    def run(self):
        (self.tmp_path / "config").mkdir(parents=True, exist_ok=True)
        (self.tmp_path / "config/orbit_sources.json").write_text("{}")
        roster = SimpleNamespace(load_orbit_roster=lambda: {}, save_orbit_roster=lambda r: None)
        self.staged = pipeline.ZeitgeistADKOrchestrator(self.tmp_path, state_store=_FakeStore(self.tmp_path, roster))
        self.staged._run_staged("2026-11-21", None, offline_demo=False, now_epoch=_EDITION_NOON)
        return self.staged


@pytest.mark.parametrize("bad", ["echo", "account"])
def test_a_copy_in_the_requery_rewrite_is_asked_once_more_with_the_reason(tmp_path, monkeypatch, bad):
    night = Night(tmp_path, monkeypatch, rewrites=[bad, "clean"], photo_fails=1, bad=bad)
    night.verdict_error = False
    staged = night.run()
    assert night.calls["rewrite"] == 2
    assert BAD_THESIS[bad] not in staged.last_commission.commissioned_thesis
    assert [t["status"] for t in staged.last_photo_recovery] == ["no_qualifying_photo", "accepted"]


@pytest.mark.parametrize("bad", ["echo", "account"])
def test_a_rewrite_refused_twice_keeps_the_text_from_before_it(tmp_path, monkeypatch, bad):
    night = Night(tmp_path, monkeypatch, rewrites=[bad, bad, "clean"], photo_fails=1, bad=bad)
    staged = night.run()
    assert night.calls["rewrite"] == 3
    assert [t["status"] for t in staged.last_photo_recovery] == [
        "no_qualifying_photo", "rewrite_refused", "accepted"]
    assert staged.last_commission.word == "Hemline"


@pytest.mark.parametrize("bad", ["echo", "account"])
def test_a_reword_refused_twice_ends_with_the_last_page_and_never_the_copy(tmp_path, monkeypatch, bad, capsys):
    night = Night(tmp_path, monkeypatch, rewrites=["clean", bad, bad], photo_fails=2, bad=bad)
    with pytest.raises(PhotoSelectionUnavailable):
        night.run()
    assert night.calls["rewrite"] == 3
    shown = capsys.readouterr()
    assert BAD_THESIS[bad] not in shown.out + shown.err


def test_an_error_in_the_check_in_a_rewrite_is_asked_once_more_and_never_passes(tmp_path, monkeypatch):
    night = Night(tmp_path, monkeypatch, rewrites=["clean"] * 4, photo_fails=2, break_check=True)
    with pytest.raises(PhotoSelectionUnavailable):
        night.run()
    # The first answer was refused as unchecked; the check cannot run, so no further call is paid for.
    assert night.calls["rewrite"] == 1


def _door_error(night, *, keep_mark):
    def flip(commission):
        night.verdict_error = True
        if not keep_mark:
            delattr(commission, pipeline._CHECKED_ATTR)

    night.after_render = flip


def test_the_last_door_stops_the_edition_on_a_copy_with_no_text_in_the_message(tmp_path, monkeypatch, capsys):
    night = Night(tmp_path, monkeypatch)
    night.before_render = lambda commission: setattr(
        commission, "commissioned_thesis", commission.commissioned_thesis + " " + ECHO_TEXT)
    with pytest.raises(u.SourceTextRefused) as stopped:
        night.run()
    assert stopped.value.code == "source-text-in-commission"
    assert str(stopped.value) == "source-text-in-commission; retain last publication"
    shown = capsys.readouterr()
    assert ECHO_TEXT not in shown.out + shown.err


def test_an_error_at_the_last_door_does_not_stop_a_text_that_passed_before(tmp_path, monkeypatch):
    night = Night(tmp_path, monkeypatch)
    _door_error(night, keep_mark=True)
    assert night.run().last_published_pulse.word == "Selvedge"


def test_an_error_at_the_last_door_stops_a_text_that_never_passed(tmp_path, monkeypatch):
    night = Night(tmp_path, monkeypatch)
    _door_error(night, keep_mark=False)
    with pytest.raises(u.SourceTextRefused) as stopped:
        night.run()
    assert stopped.value.code == "source-check-unavailable"


def test_a_changed_text_does_not_inherit_the_mark_of_the_text_before_it(tmp_path, monkeypatch):
    night = Night(tmp_path, monkeypatch)

    def change(commission):
        night.verdict_error = True
        commission.commissioned_thesis += " and more"

    night.after_render = change
    with pytest.raises(u.SourceTextRefused) as stopped:
        night.run()
    assert stopped.value.code == "source-check-unavailable"


def test_the_mark_of_a_checked_text_is_never_written_out():
    commission = commission_daily_zeitgeist(_clusters(), HISTORY, llm_callable=_scripted([_reply()])[0])
    assert getattr(commission, pipeline._CHECKED_ATTR)
    assert pipeline._CHECKED_ATTR not in json.dumps(commission.to_dict())
    assert getattr(dataclasses.replace(commission, gloss="Another gloss."), pipeline._CHECKED_ATTR, None) is None


@pytest.mark.parametrize("code, category, cls", [
    ("source-text-in-commission", "source_copy", "owner-act"),
    ("source-check-unavailable", "source_check", "owner-approve"),
])
def test_a_night_that_ends_at_the_door_gives_the_owner_a_notice_with_its_own_cause(
        tmp_path, monkeypatch, code, category, cls):
    from scripts import owner_alert_step
    from src.zeitgeist.daily_outcomes import new_outcome, record_generation_failure, save_outcome
    from datetime import datetime, timezone
    now = datetime(2026, 11, 21, 7, tzinfo=timezone.utc)
    path = tmp_path / ".daily-outcomes/attempt.json"
    env = {"DAILY_OUTCOME_PATH": str(path), "GITHUB_RUN_ID": "123", "GITHUB_RUN_ATTEMPT": "1"}
    outcome = new_outcome(env, now, now.date())
    outcome["stage"] = "generation"
    save_outcome(path, outcome)
    record_generation_failure(tmp_path, u.SourceTextRefused(code), env)
    saved = json.loads(path.read_text())
    assert saved["failure_category"] == category and saved["failure_code"] == code
    assert saved["canonical_commit"] == "not_committed" and saved["recovery_action"] == "retain_last_digest"
    sent = []
    monkeypatch.setattr(owner_alert, "emit", lambda entry, *, env: sent.append(entry) or True)
    owner_alert_step.main(["--outcome", "failure"], root=tmp_path, env=env)
    [entry] = sent
    payload = entry["jsonPayload"]
    reason = owner_alert.resolve(stage="generation", failure_category=category)[1]
    assert (payload["code"], payload["class"], payload["headline"]) == (category, cls, reason.headline)
    assert reason is not owner_alert.resolve(stage="generation", failure_category="photo_quality")[1]
    text = json.dumps(entry) + path.read_text()
    assert ECHO_TEXT not in text and "post" not in (reason.headline + reason.tonight + reason.fix).lower()
