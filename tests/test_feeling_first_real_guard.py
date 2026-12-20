"""Arm F's guard in front of the real spend guard and real admission, with only the SDK faked underneath.

The rule of the repo: a paid path has one test through the real guard, so that a call that would be sent is seen to pass it.
"""
from __future__ import annotations

import importlib
import json
from decimal import Decimal
from types import SimpleNamespace

import pytest
from google.genai import types

from src.sound import feeling, limits, roles
from src.sound.limits import LimitRefused
from src.zeitgeist.spend_guard import SpendBlocked, guard_genai_client
from tests.test_hydrogen_admission_allowance import successor_guard

GOOD = json.dumps({"version": 1, "weight": "light", "tension": "calm", "warmth": "warm", "pace": "still",
                   "moods": ["calm", "tender", "hopeful"], "rests_on": [1], "sure": "mid"})
POSTS = ["A synthetic post about a quiet evening."]


def reply(text, number=1):
    return types.GenerateContentResponse(
        response_id=f"synthetic-first-{number}", model_version="gemini-3.8-flash",
        candidates=[{"content": {"role": "model", "parts": [{"text": text}]}, "finish_reason": "STOP"}],
        usage_metadata={"prompt_token_count": 900, "candidates_token_count": 100, "total_token_count": 1000})


def own_guard(*replies):
    """The arm's guard over the real one, and the client the feeling reader would be given."""
    sent, saved, queue = [], [], iter(replies)

    def generate(**kwargs):
        sent.append(kwargs)
        return next(queue)

    raw = SimpleNamespace(models=SimpleNamespace(generate_content=generate, count_tokens=lambda **kw: SimpleNamespace(total_tokens=900)))
    base = successor_guard()
    watched = importlib.import_module("src.sound.feeling_first").feeling_guard(base, lambda holds: saved.append(list(holds)), Decimal("7"))
    return SimpleNamespace(client=guard_genai_client(raw, watched), watched=watched, base=base, sent=sent, saved=saved)


def test_a_feeling_call_at_1500_tokens_passes_the_arm_s_guard_and_the_real_one_and_reaches_the_sdk():
    run = own_guard(reply(GOOD))
    result = feeling.read_feeling(run.client, POSTS)
    assert result.reason == "read", (result.reason, result.refused_detail)
    assert len(run.sent) == 1 and run.sent[0]["config"]["max_output_tokens"] == 1500 and run.sent[0]["model"] == roles.MODEL
    call_usd = importlib.import_module("src.sound.feeling_first").CALL_USD[0]
    assert len(run.watched.held) == 1 and 0 < run.watched.held[0] < call_usd and run.saved == [[str(run.watched.held[0])]]


def test_a_malformed_reply_and_its_retry_use_both_slots_and_a_third_call_is_then_refused():
    run = own_guard(reply("not json"), reply(GOOD, 2), reply(GOOD, 3))
    assert feeling.read_feeling(run.client, POSTS).calls == 2 and len(run.watched.held) == 2
    refused = feeling.read_feeling(run.client, POSTS)
    assert (refused.feeling, refused.reason, refused.calls) == (None, "call_limit", 1)
    assert len(run.sent) == 2 and len(run.watched.held) == 2 and len(run.saved) == 2


def test_a_call_over_1500_tokens_is_refused_before_it_is_sent_or_held():
    run = own_guard(reply(GOOD))
    result = feeling.read_feeling(run.client, POSTS, max_tokens=4500)
    assert result.feeling is None and result.reason in {"spend_refused", "call_limit"} and result.calls == 1
    assert run.sent == [] and run.watched.held == [] and run.saved == []
    config = {"response_mime_type": "application/json", "max_output_tokens": 1501}
    with pytest.raises(SpendBlocked):
        run.client.models.generate_content(model=roles.MODEL, contents="x", config=config)
    assert run.sent == [] and run.watched.held == []


def test_its_holds_settle_cleanly_in_the_ledger_after_the_calls():
    run = own_guard(reply(GOOD))
    feeling.read_feeling(run.client, POSTS)
    assert limits.holds_clean(run.base, run.watched.digests) is True


def test_the_raw_request_is_refused_when_it_is_missing_a_plain_count_of_output_tokens_or_is_over_1500():
    run = own_guard(reply(GOOD))
    for tokens in ("1500", 1500.0, True, 1501, 4500, "missing"):
        config = {"response_mime_type": "application/json"}
        if tokens != "missing":
            config["max_output_tokens"] = tokens
        with pytest.raises(LimitRefused) as stopped:
            run.client.models.generate_content(model=roles.MODEL, contents="x", config=config)
        assert stopped.value.reason == "call_limit", tokens
    assert run.sent == [] and run.watched.held == [] and run.saved == []
    ok = {"response_mime_type": "application/json", "max_output_tokens": 1500}
    run.client.models.generate_content(model=roles.MODEL, contents="x", config=ok)
    assert len(run.sent) == 1 and len(run.watched.held) == 1
