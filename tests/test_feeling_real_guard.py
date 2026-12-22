"""The feeling reader's real requests through the real spend guard and real admission, with only the SDK faked underneath."""
from __future__ import annotations

import json
from types import SimpleNamespace

from google.genai import types

from src.sound import feeling, roles
from src.zeitgeist.spend_guard import guard_genai_client
from tests.test_hydrogen_admission_allowance import successor_guard

GOOD = json.dumps({"version": 1, "weight": "light", "tension": "calm", "warmth": "warm", "pace": "still",
                   "moods": ["calm", "tender", "hopeful"], "rests_on": [1], "sure": "mid"})
POSTS = ["A synthetic post about a quiet evening."]


def reply(text, finish, number=1):
    return types.GenerateContentResponse(
        response_id=f"synthetic-feeling-{number}", model_version="gemini-3.8-flash",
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


def test_a_malformed_first_reply_and_its_retry_at_1500_are_both_admitted_by_the_real_guard():
    result, calls = through_real_guard([reply("not json", "STOP"), reply(GOOD, "STOP", 2)])
    assert result.reason == "read", (result.reason, result.refused_detail)
    assert result.calls == 2 and [call["config"]["max_output_tokens"] for call in calls] == [1500, 1500]
    # A ledger with one request twice is taken for a payment made twice (limits.holds_clean).
    assert calls[0]["contents"] != calls[1]["contents"]


def test_a_cut_off_reply_makes_exactly_one_call_through_the_real_guard():
    result, calls = through_real_guard([reply('{"version": 1', "MAX_TOKENS"), reply(GOOD, "STOP")])
    assert (result.reason, result.calls, len(calls)) == ("feeling_unread_cut_off", 1, 1)
