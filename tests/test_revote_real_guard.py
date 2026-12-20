"""The revote's reader call through the real spend guard and real admission, with only the SDK faked underneath."""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from google.genai import types

from scripts import revote_music as rv
from src.sound import roles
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
