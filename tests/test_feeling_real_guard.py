"""The feeling reader's real requests through the real spend guard and real admission, with only the SDK faked underneath."""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from google.genai import types

from src.sound import feeling, roles
from src.zeitgeist.spend_guard import guard_genai_client
from tests.test_hydrogen_admission_allowance import successor_guard

GOOD = json.dumps({"version": 1, "weight": "light", "tension": "calm", "warmth": "warm", "pace": "still",
                   "moods": ["calm", "tender", "hopeful"], "rests_on": [1], "sure": "mid"})
POSTS = ["A synthetic post about a quiet evening."]


def reply(text, finish):
    return types.GenerateContentResponse(
        response_id="synthetic-feeling", model_version="gemini-3.8-flash",
        candidates=[{"content": {"role": "model", "parts": [{"text": text}]}, "finish_reason": finish}],
        usage_metadata={"prompt_token_count": 900, "candidates_token_count": 100, "total_token_count": 1000})


def through_real_guard(replies):
    calls = []
    queue = iter(replies)

    def generate(**kwargs):
        calls.append(kwargs)
        return next(queue)

    raw = SimpleNamespace(models=SimpleNamespace(generate_content=generate, count_tokens=lambda **kw: SimpleNamespace(total_tokens=900)))
    return feeling.read_feeling(guard_genai_client(raw, successor_guard()), POSTS), calls


def test_the_first_feeling_call_at_1500_tokens_is_admitted_by_the_real_guard_and_reaches_the_sdk():
    result, calls = through_real_guard([reply(GOOD, "STOP")])
    assert result.reason == "read", (result.reason, result.refused_detail)
    assert result.calls == 1 and result.feeling is not None
    assert len(calls) == 1
    assert calls[0]["model"] == roles.MODEL
    assert calls[0]["config"]["max_output_tokens"] == 1500
    assert calls[0]["config"]["response_mime_type"] == "application/json"


@pytest.mark.xfail(strict=True, reason=(
    "the real guard refuses the retry at 2250 tokens: code 'output-token-bound' (SpendBlocked 'Requested output exceeds verified "
    "monetary bound', src/zeitgeist/spend_guard.py:1091); Flash's output limit is pinned at 1500 (spend_guard.py:930-934)"))
def test_the_retry_at_2250_tokens_is_admitted_by_the_real_guard_and_reaches_the_sdk():
    result, calls = through_real_guard([reply('{"version": 1', "MAX_TOKENS"), reply(GOOD, "STOP")])
    assert result.reason == "read", (result.reason, result.refused_detail)
    assert [call["config"]["max_output_tokens"] for call in calls] == [1500, 2250]
