"""The revote's reader call through the real spend guard and real admission, with only the SDK faked underneath."""
from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace

import pytest
from google.genai import types

from scripts import replay_music_choice as old
from scripts import revote_music as rv
from src.sound import limits, roles
from src.zeitgeist.model_choice import HYDROGEN, NEON
from src.zeitgeist.spend_guard import guard_genai_client
from tests.test_hydrogen_admission_allowance import successor_guard
from tests.test_neon_compatibility import NEON_VERSION, neon_guard
from tests.test_successor_compatibility import HYDROGEN_VERSION

VERSIONS = {HYDROGEN: HYDROGEN_VERSION, NEON: NEON_VERSION}
NO_NEON = pytest.mark.xfail(strict=True, reason=(
    "the Hydrogen-only successor_guard policy has no Neon entry: the real guard refuses gemini-4-neon with code "
    "'unverified-model-policy' (spend_guard admission); Neon is admitted only once build_neon_successor is installed"))


@pytest.mark.parametrize("model,make_guard", [
    pytest.param(HYDROGEN, successor_guard, id="hydrogen"),
    pytest.param(NEON, neon_guard, id="neon"),
    pytest.param(NEON, successor_guard, id="neon-on-hydrogen-only-policy", marks=NO_NEON)])
def test_a_revote_reader_call_is_admitted_by_the_real_guard_and_reaches_the_sdk(model, make_guard):
    calls = []

    def generate(**kwargs):
        calls.append(kwargs)
        return types.GenerateContentResponse(
            response_id="synthetic", model_version=VERSIONS[model],
            usage_metadata={"prompt_token_count": 900, "candidates_token_count": 100, "thoughts_token_count": 100, "total_token_count": 1100})

    raw = SimpleNamespace(models=SimpleNamespace(generate_content=generate, count_tokens=lambda **kw: SimpleNamespace(total_tokens=900)))
    asked = roles.Asked(guard_genai_client(raw, make_guard()), voter=model, voter_tokens=rv.VOTER_TOKENS)
    asked._ask(roles.READERS[0], "A synthetic reader prompt", lambda reply: True)
    assert asked.said[roles.READERS[0]] == "answered", (asked.said, asked.refused)
    assert not asked.refused
    assert len(calls) == 1
    assert calls[0]["model"] == model
    assert calls[0]["config"]["max_output_tokens"] == 4000 == rv.VOTER_TOKENS
    assert calls[0]["config"]["response_mime_type"] == "application/json"


@pytest.mark.parametrize("model,make_guard", [pytest.param(HYDROGEN, successor_guard, id="hydrogen"), pytest.param(NEON, neon_guard, id="neon")])
def test_a_full_size_reader_call_goes_through_the_night_guard_the_marking_client_and_the_real_guard_inside_the_limit_of_a_call(model, make_guard):
    """As revote_evening wraps it: the limit of a call from call_limit, the call marked as sent just before it leaves, a prompt that counts
    READER_TOKENS, so that a limit that is too low for a full-size reader would refuse it here."""
    calls, marks, saved = [], [], []

    def generate(**kwargs):
        calls.append(kwargs)
        return types.GenerateContentResponse(
            response_id=f"synthetic-{len(calls)}", model_version=VERSIONS[model],
            usage_metadata={"prompt_token_count": rv.READER_TOKENS, "candidates_token_count": 100, "thoughts_token_count": 3000, "total_token_count": rv.READER_TOKENS + 3100})

    raw = SimpleNamespace(models=SimpleNamespace(generate_content=generate, count_tokens=lambda **kw: SimpleNamespace(total_tokens=rv.READER_TOKENS)))
    limit, guard_calls = rv.call_limit(model), len(roles.READERS)
    night = limits.NightGuard(make_guard(), saved.append, Decimal("2"), call_usd=(limit,) * guard_calls, night_usd=limit * guard_calls)
    asked = roles.Asked(guard_genai_client(old._Marking(raw, lambda: marks.append(1)), night), voter=model, voter_tokens=rv.VOTER_TOKENS)
    for role in roles.READERS:
        asked._ask(role, "word " * rv.READER_TOKENS, lambda reply: True)
    assert asked.said == {role: "answered" for role in roles.READERS}, (asked.said, asked.refused)
    assert len(calls) == len(marks) == guard_calls and not asked.refused
    assert len(night.held) == guard_calls and all(0 < hold <= limit for hold in night.held) and len(saved[-1]) == guard_calls
