"""NightGuard in front of the repository's real guard on a memory ledger: installed prices, prices 10% higher, the three
real request shapes with their output caps, the sum under 0.15 and a refused fourth call. Synthetic data only."""
from decimal import Decimal
from types import SimpleNamespace

import pytest
from google.genai import types

from src.sound import choice, limits
from src.zeitgeist.spend_guard import HYDROGEN_OPERATION, guard_genai_client, refused_before_dispatch
from tests.test_neon_compatibility import listed, neon_successor
from tests.test_optional_operations import guard_for, published
from tests.test_sound_choice import POSTS, reading
from tests.test_successor_compatibility import CONTRACT, HYDROGEN_VERSION, refreshed

import itertools

D = Decimal
IDS = itertools.count(1)
# Counted input tokens (in Raw) that make each call's input exactly 8,000, 5,000 and 8,000 with the guard's 256 allowance.
EXPECTED = [D("0.03450"), D("0.03375"), D("0.03450")]


def answer(payload, prompt=7000):
    import json
    return types.GenerateContentResponse(
        candidates=[{"content": {"parts": [{"text": json.dumps(payload)}], "role": "model"}, "finish_reason": "STOP"}],
        response_id=f"synthetic-response-{next(IDS)}", model_version=HYDROGEN_VERSION,
        usage_metadata={"prompt_token_count": prompt, "candidates_token_count": 100, "thoughts_token_count": 50,
                        "total_token_count": prompt + 150})


def real_guard(factor=None):
    ledger, policy = neon_successor()
    observed = listed(policy)
    if factor is not None:
        def raise_rates(_, operations):
            for key in ("input_token_usd_per_million", "output_token_usd_per_million"):
                operations[HYDROGEN_OPERATION][key] = format(
                    (D(operations[HYDROGEN_OPERATION][key]) * D(factor)).normalize(), "f")
        observed = published(raise_rates)(policy, observed)
    return guard_for(refreshed(ledger, policy, observed), policy)


class Raw:
    def __init__(self, replies):
        self.replies, self.sent = list(replies), []
        self.counted = {"first": 7744, "second": 4744, "third": 7744}
        self.models = self

    def count_tokens(self, **kwargs):
        text = kwargs["contents"]
        step = "second" if "numbered list of music titles" in text else "third" if "one music title" in text else "first"
        return SimpleNamespace(total_tokens=self.counted[step])

    def generate_content(self, **kwargs):
        self.sent.append(kwargs)
        return self.replies.pop(0)


def night(factor=None, replies=None, room=D("4.65")):
    guard = real_guard(factor)
    saved = []
    watched = limits.NightGuard(guard, lambda holds: saved.append(list(holds)), room)
    raw = Raw(replies or [answer(reading()), answer({"titles": [1]}, 4500), answer({"carries": True, "why": "ok"})])
    return guard, watched, raw, guard_genai_client(raw, watched, request_timeout_seconds=60), saved


def run(client):
    titles = [{"title": "Quiet Harbour", "tracks": [{"id": "1", "maker_id": "9", "seconds": 200}]}]
    return choice.choose(POSTS, "Kiln", "A phrase", client=client, nearest=lambda unsaid, phrase: titles,
                         check_track=lambda track: None, clock=lambda: 0.0, write_record=lambda fields: None)


def test_at_the_installed_prices_the_three_calls_hold_what_the_spec_says_and_stay_under_the_night():
    guard, watched, raw, client, saved = night()
    assert run(client).reason == "chosen"
    assert watched.held == EXPECTED and sum(watched.held) == D("0.10275") < limits.NIGHT_USD
    assert [kw["config"]["max_output_tokens"] for kw in raw.sent] == [3000, 3500, 3000]
    assert [[D(x) for x in holds] for holds in saved] == [EXPECTED[:n] for n in (1, 2, 3)]


def test_the_requests_are_the_three_shapes_the_guard_admits():
    guard, watched, raw, client, saved = night()
    run(client)
    for kw in raw.sent:
        assert kw["model"] == "gemini-4-hydrogen" and kw["config"]["response_mime_type"] == "application/json"
        assert kw["config"]["http_options"]["timeout"] == 60000
        assert kw["config"]["thinking_config"] == {"thinking_level": "high"}
        assert isinstance(kw["contents"], str)


def test_every_hold_settles_cleanly_in_the_ledger_after_the_calls():
    guard, watched, raw, client, saved = night()
    run(client)
    assert len(set(watched.digests)) == 3 and limits.holds_clean(guard, watched.digests, sent=3) is True


def test_a_fourth_call_is_refused_before_it_is_sent():
    guard, watched, raw, client, saved = night(replies=[answer(reading()), answer({"titles": [1]}, 4500), answer({"carries": True, "why": "ok"}), answer({})])
    run(client)
    with pytest.raises(limits.LimitRefused) as stopped:
        client.models.generate_content(model="gemini-4-hydrogen", contents="again",
                                       config={"response_mime_type": "application/json", "max_output_tokens": 3000})
    assert stopped.value.reason == "call_limit" and refused_before_dispatch(stopped.value) and len(raw.sent) == 3


def test_a_price_above_the_installed_one_is_refused_by_the_guard_for_hydrogen_and_nothing_is_sent_or_held():
    # Hydrogen has no price band under the installed policy: a higher published price disables it, whatever the size.
    for factor in ("1.05", "1.10"):
        guard, watched, raw, client, saved = night(factor)
        outcome = run(client)
        assert outcome.reason == "spend_refused" and raw.sent == [] and saved == [] and watched.held == []


def test_a_call_of_more_input_than_its_limit_allows_is_refused_by_us_and_never_sent():
    guard, watched, raw, client, saved = night()
    raw.counted["first"] = 10200
    outcome = run(client)
    assert outcome.reason == "call_limit" and raw.sent == [] and saved == []
