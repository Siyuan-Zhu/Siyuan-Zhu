"""Rulings after the fresh reader: one list of posts for every check, exact-field exemption, the right cause."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from src.zeitgeist import adk_pipeline as pipeline
from src.zeitgeist import model_choice as mc
from src.zeitgeist import understanding as u
from src.zeitgeist.adk_pipeline import commission_daily_zeitgeist
from src.zeitgeist.spend_guard import SpendBlocked
from src.zeitgeist.understanding import LinkCandidate
from tests.test_source_check import (
    ACCOUNT, EXTRA_COPY, FIELDS, LINK_COPY, Night, commission_fields, plant,
)
from tests.test_understanding_pipeline import ECHO_TEXT, HISTORY, _clusters, _item, _reply, _scripted

COPY_CODE, UNCHECKED_CODE = "source-text-in-commission", "source-check-unavailable"


def _orbit_group(cid, text, account="o4_ig_other_account"):
    return SimpleNamespace(cluster_id=cid, items=[_item("A post", text, bucket="ORBIT", source_id=account)])


def _boom(*args, **kwargs):
    raise RuntimeError("secret words here")


def test_nothing_is_exempt_inside_a_longer_text():
    posts = [_orbit_group("c", "the second week of advent begins tonight", "o1_ig_demo")]
    assert u.source_verdict(["Join us, the second week of advent begins."], posts, ["Advent"])[0] == u.HIT
    account = [_orbit_group("c", "hello", "o3_ig_grace.notes")]
    assert u.source_verdict(["Thanks grace.notes"], account, ["Grace"])[0] == u.HIT
    assert u.source_verdict(["Thanks grace.notes"], account, ["grace.notes"])[0] == u.HIT
    assert u.source_verdict(["grace.notes"], account, ["grace.notes"])[0] == u.CLEAN
    assert u.source_verdict(["the second week of advent"], posts, ["The Second Week Of Advent"])[0] == u.CLEAN


def test_a_rewrite_gets_the_owners_real_words_never_the_directors_own():
    locks = {"enabled": True, "override_word": "Loom", "override_phrase": ECHO_TEXT, "personal_note": "note"}
    llm, prompts = _scripted([_reply(word="Loom", gloss=ECHO_TEXT)] * 3)
    with pytest.raises(u.SourceTextRefused):
        commission_daily_zeitgeist(_clusters(), HISTORY, llm_callable=llm, owner_override=locks, typed=[])
    assert len(prompts) == 3
    llm, _ = _scripted([_reply(word="Loom", gloss=ECHO_TEXT)])
    typed_here = commission_daily_zeitgeist(_clusters(), HISTORY, llm_callable=llm, owner_override=locks,
                                            typed=["LOOM", ECHO_TEXT])
    assert typed_here.gloss == ECHO_TEXT


def test_the_loop_the_older_form_a_rewrite_and_the_door_receive_the_same_list_of_posts(tmp_path, monkeypatch):
    night = Night(tmp_path, monkeypatch, link=True, extra=True, main=["echo", "echo"], rewrites=["clean"],
                  photo_fails=1)
    night.run()
    assert len(night.lists) >= 7
    assert len({tuple(each) for each in night.lists}) == 1
    assert {"syn_link", "syn_extra"} <= set(night.lists[0])


def test_a_rewrite_is_checked_against_the_whole_night_not_its_own_group(tmp_path, monkeypatch):
    night = Night(tmp_path, monkeypatch, link=True, rewrites=["link", "link", "clean"], photo_fails=1)
    staged = night.run()
    assert [t["status"] for t in staged.last_photo_recovery] == ["no_qualifying_photo", "rewrite_refused", "accepted"]
    assert night.calls["rewrite"] == 3


def test_the_older_form_is_checked_against_the_links_and_the_extra_group():
    one, two = _clusters()
    member = _orbit_group("m", LINK_COPY)
    link = LinkCandidate("link_1", ("c_two", "m"), ("a", "b", "c"), 3, 0.9, (two, member))
    for kwargs, copy in (({"links": [link]}, LINK_COPY), ({"extra_group": member}, LINK_COPY)):
        llm, prompts = _scripted([_reply(commissioned_thesis="See " + copy + " now."), _reply()])
        commission = commission_daily_zeitgeist([one, two], HISTORY, llm_callable=llm, **kwargs)
        assert len(prompts) == 2 and copy not in commission.commissioned_thesis


def test_a_live_night_refused_throughout_stops_with_the_copy_code_and_never_renders(tmp_path, monkeypatch):
    night = Night(tmp_path, monkeypatch, main=["echo"] * 3)
    with pytest.raises(u.SourceTextRefused) as stopped:
        night.run()
    assert stopped.value.code == COPY_CODE and night.rendered == 0


def test_a_check_that_fails_on_every_answer_stops_with_its_own_code(tmp_path, monkeypatch):
    night = Night(tmp_path, monkeypatch, check_ok_calls=1)
    with pytest.raises(u.SourceTextRefused) as stopped:
        night.run()
    assert stopped.value.code == UNCHECKED_CODE and night.rendered == 0 and night.calls["main"] == 3


def test_a_check_that_cannot_run_costs_nothing(tmp_path, monkeypatch):
    night = Night(tmp_path, monkeypatch)
    night.verdict_error = True
    with pytest.raises(u.SourceTextRefused) as stopped:
        night.run()
    assert stopped.value.code == UNCHECKED_CODE and night.calls == {"main": 0, "rewrite": 0}


def test_a_second_rewrite_answer_that_cannot_be_used_keeps_the_text_before_it(tmp_path, monkeypatch):
    night = Night(tmp_path, monkeypatch, rewrites=["echo", "junk", "clean"], photo_fails=1)
    staged = night.run()
    assert [t["status"] for t in staged.last_photo_recovery] == ["no_qualifying_photo", "rewrite_refused", "accepted"]


def test_a_stop_by_the_spend_guard_in_the_second_rewrite_answer_is_not_caught(tmp_path, monkeypatch):
    night = Night(tmp_path, monkeypatch, rewrites=["echo", "spend"], photo_fails=1)
    with pytest.raises(SpendBlocked):
        night.run()


def test_asking_a_copied_rewrite_once_more_is_one_call_on_the_same_model(tmp_path, monkeypatch):
    night = Night(tmp_path, monkeypatch, hydrogen=True, rewrites=["echo", "echo", "clean"], photo_fails=1)
    staged = night.run()
    assert [t["status"] for t in staged.last_photo_recovery] == ["no_qualifying_photo", "rewrite_refused", "accepted"]
    assert night.calls["rewrite"] == 3
    assert "PREVIOUS ATTEMPT REJECTED: Echoes source text" in night.rewrite_prompts[1]


def test_the_second_request_of_a_rewrite_carries_the_reason(tmp_path, monkeypatch):
    night = Night(tmp_path, monkeypatch, rewrites=["echo", "clean"], photo_fails=1)
    night.run()
    assert "PREVIOUS ATTEMPT REJECTED" not in night.rewrite_prompts[0]
    assert "PREVIOUS ATTEMPT REJECTED: Echoes source text" in night.rewrite_prompts[1]


def test_the_log_names_the_class_of_an_error_never_its_text(monkeypatch, capsys):
    monkeypatch.setattr(u, "_is_personal_orbit_item", _boom)
    u.echo_violation(["x"], _clusters())
    shown = capsys.readouterr().out
    assert "RuntimeError" in shown and "secret words" not in shown
    monkeypatch.undo()
    monkeypatch.setattr(pipeline, "source_verdict", _boom)
    pipeline._check_text(["x"], _clusters(), None, None, ())
    shown = capsys.readouterr().out
    assert "RuntimeError" in shown and "secret words" not in shown


@pytest.mark.parametrize("which, copy", [("link", LINK_COPY), ("extra", EXTRA_COPY)])
def test_the_last_door_checks_the_links_and_the_extra_group(tmp_path, monkeypatch, which, copy):
    night = Night(tmp_path, monkeypatch, **{"link" if which == "link" else "extra": True})
    night.after_render = lambda commission: setattr(commission, "commissioned_thesis", "They saw " + copy + " today.")
    with pytest.raises(u.SourceTextRefused) as stopped:
        night.run()
    assert stopped.value.code == COPY_CODE


def test_the_last_door_does_not_stop_the_owners_own_whole_field(tmp_path, monkeypatch):
    night = Night(tmp_path, monkeypatch, owner=True)
    staged = night.run()
    assert staged.last_commission.gloss == ECHO_TEXT and staged.last_published_pulse is not None


def test_a_refused_links_members_all_leave_the_last_attempt():
    one, two = _clusters()
    member = _orbit_group("m", LINK_COPY)
    link = LinkCandidate("link_1", ("c_two", "m"), ("a", "b", "c"), 3, 0.9, (two, member))
    assert pipeline._refused_theme_ids("link_1", [one, two], [link], None) == {"c_two", "m"}
    assert pipeline._refused_theme_ids("c_one", [one, two], None, None) == {"c_one"}
    assert pipeline._refused_theme_ids("nowhere", [one, two], None, None) == {"c_one"}


def test_a_copy_about_the_extra_group_takes_no_theme_away():
    one, two = _clusters()
    extra = _orbit_group("c_extra", LINK_COPY)
    assert pipeline._refused_theme_ids("c_extra", [one, two], None, extra) == set()


def test_a_theme_is_dropped_for_a_copy_and_not_for_a_check_that_could_not_run(monkeypatch):
    answers = iter([(u.CLEAN, None), (u.NOT_CHECKED, u.SOURCE_CHECK_UNAVAILABLE),
                    (u.NOT_CHECKED, u.SOURCE_CHECK_UNAVAILABLE), (u.CLEAN, None)])
    monkeypatch.setattr(pipeline, "source_verdict", lambda *a, **k: next(answers))
    llm, prompts = _scripted([_reply()] * 3)
    commission = commission_daily_zeitgeist(_clusters(), HISTORY, llm_callable=llm)
    assert len(prompts) == 3 and "c_one" in prompts[2] and commission.selected_cluster_id == "c_one"


def test_the_themes_refused_in_one_round_are_offered_again_in_the_next():
    prompts = []
    replies = [_reply()] * 0
    echo = _reply(commissioned_thesis="They wrote " + ECHO_TEXT + " somewhere.")
    replies = [echo] * 4 + [_reply(word="Entropy")] * 4  # the fifth answer is invalid, not a copy

    def generate(*, model, contents, config):
        prompts.append(contents)
        return SimpleNamespace(text=replies[len(prompts) - 1])

    client = SimpleNamespace(models=SimpleNamespace(generate_content=generate))
    models = mc.RunModels(director=mc.HYDROGEN, judge=mc.HYDROGEN, embedding="x")
    commission_daily_zeitgeist(_clusters(), HISTORY, genai_client=client, run_models=models, evidence_packet=True)
    assert len(prompts) == 8
    assert "Cluster c_one" not in prompts[4] and "Cluster c_one" in prompts[7]


def test_the_fallback_without_a_live_model_is_checked_at_the_door(tmp_path, monkeypatch):
    night = Night(tmp_path, monkeypatch, live=False, fallback_copy="commissioned_thesis")
    with pytest.raises(u.SourceTextRefused) as stopped:
        night.run()
    assert stopped.value.code == COPY_CODE and night.rendered == 1 and night.calls["main"] == 0


# A copy in every field, on every path, is never published.

def _no_copy(commission):
    assert not any(ECHO_TEXT in str(field) for field in commission_fields(commission))


def _unit(field, packet):
    llm, prompts = _scripted([_copy_reply(field), _reply()])
    commission = commission_daily_zeitgeist(_clusters(), HISTORY, llm_callable=llm, evidence_packet=packet)
    assert len(prompts) == 2 and commission.fallback_used is False
    _no_copy(commission)


def _copy_reply(field):
    import json
    data = json.loads(_reply())
    plant(data, field)
    return json.dumps(data)


@pytest.mark.parametrize("field", FIELDS)
def test_a_copy_in_the_packet_form_is_never_published(field):
    _unit(field, True)


@pytest.mark.parametrize("field", FIELDS)
def test_a_copy_in_the_older_form_is_never_published(field):
    _unit(field, False)


@pytest.mark.parametrize("field", FIELDS)
def test_a_copy_in_the_second_models_round_is_never_published(field):
    calls = []
    replies = [_reply(word="Entropy")] * 5 + [_copy_reply(field), _reply()]

    def generate(*, model, contents, config):
        calls.append(model)
        return SimpleNamespace(text=replies[len(calls) - 1])

    client = SimpleNamespace(models=SimpleNamespace(generate_content=generate))
    models = mc.RunModels(director=mc.HYDROGEN, judge=mc.HYDROGEN, embedding="x")
    commission = commission_daily_zeitgeist(HISTORY and _clusters(), HISTORY, genai_client=client, run_models=models,
                                            evidence_packet=True)
    assert calls[-1] == mc.FLASH and len(calls) == 7
    _no_copy(commission)


def _rewrite_outcome(night):
    try:
        staged = night.run()
    except ValueError as error:  # an answer that was invalid anyway may end the night; no text of a post in it
        assert ECHO_TEXT not in str(error)
        return
    _no_copy(staged.last_commission)


@pytest.mark.parametrize("field", FIELDS)
def test_a_copy_in_a_rewrite_that_keeps_the_word_is_never_published(tmp_path, monkeypatch, field):
    _rewrite_outcome(Night(tmp_path, monkeypatch, rewrites=["copy:" + field, "clean"], photo_fails=1))


@pytest.mark.parametrize("field", FIELDS)
def test_a_copy_in_a_rewrite_with_a_new_word_is_never_published(tmp_path, monkeypatch, field):
    _rewrite_outcome(Night(tmp_path, monkeypatch, rewrites=["clean", "copy:" + field, "clean"], photo_fails=2))


@pytest.mark.parametrize("field", FIELDS)
def test_a_copy_in_the_fallback_without_a_live_model_is_stopped_at_the_door(tmp_path, monkeypatch, field):
    night = Night(tmp_path, monkeypatch, live=False, fallback_copy=field)
    with pytest.raises(u.SourceTextRefused) as stopped:
        night.run()
    assert stopped.value.code == COPY_CODE


@pytest.mark.parametrize("field", FIELDS)
def test_a_copy_in_any_field_is_stopped_at_the_door(tmp_path, monkeypatch, field):
    night = Night(tmp_path, monkeypatch)
    night.after_render = lambda commission: plant(commission, field)
    with pytest.raises(u.SourceTextRefused) as stopped:
        night.run()
    assert stopped.value.code == COPY_CODE
