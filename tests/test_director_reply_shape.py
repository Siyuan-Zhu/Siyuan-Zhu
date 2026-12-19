"""A Director answer that is JSON but not an object is asked again like any other unreadable answer. Synthetic data only."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from src.zeitgeist import model_choice as mc
from src.zeitgeist.adk_pipeline import commission_daily_zeitgeist
from tests.test_understanding_pipeline import HISTORY, _clusters, _reply, _scripted

NOT_AN_OBJECT = ["[]", "[" + _reply() + "]", "null", "true", "3", '"Selvedge"']


@pytest.mark.parametrize("packet", [False, True])
@pytest.mark.parametrize("bad", NOT_AN_OBJECT)
def test_the_night_goes_on_and_the_next_answer_is_published(bad, packet):
    llm, prompts = _scripted([bad, _reply()])
    commission = commission_daily_zeitgeist(_clusters(), HISTORY, llm_callable=llm, evidence_packet=packet)
    assert commission.word == "Selvedge" and commission.fallback_used is False
    assert len(prompts) == 2 and commission.attempts_used == 2
    assert "Malformed director response: ValueError" in prompts[1]


@pytest.mark.parametrize("bad", NOT_AN_OBJECT)
def test_the_live_models_are_asked_again_too(bad):
    asked, replies = [], [bad, _reply()]

    def generate(*, model, contents, config):
        asked.append(model)
        return SimpleNamespace(text=replies[len(asked) - 1])

    commission = commission_daily_zeitgeist(
        _clusters(), HISTORY, genai_client=SimpleNamespace(models=SimpleNamespace(generate_content=generate)),
        run_models=mc.RunModels(director=mc.HYDROGEN, judge=mc.HYDROGEN, embedding="x"), evidence_packet=True)
    assert commission.word == "Selvedge" and commission.fallback_used is False and asked == [mc.HYDROGEN] * 2


@pytest.mark.parametrize("bad", NOT_AN_OBJECT)
def test_such_answers_alone_make_as_many_calls_as_text_that_is_no_json(bad):
    def calls(reply):
        llm, prompts = _scripted([reply] * 12)
        commission = commission_daily_zeitgeist(_clusters(), HISTORY, llm_callable=llm, evidence_packet=True)
        assert commission.fallback_used is True
        return len(prompts)
    assert calls(bad) == calls("no json at all")
