"""The panel through the repository's real spend guard on a memory ledger, behind the night's own limits: M11's calls and the
five panel calls fit a night of 0.75, a sixth or a call above its limit is refused, and a refusal leaves M11's pick. Synthetic data only."""
from __future__ import annotations

import itertools
import time
import json
from decimal import Decimal
from types import SimpleNamespace

import pytest
from google.genai import types

from src.sound import limits, panel, roles
from src.sound.measured import Night
from src.zeitgeist.spend_guard import guard_genai_client, refused_before_dispatch
from tests.test_neon_compatibility import NEON_VERSION, neon_guard
from tests.test_sound_panel import live

D = Decimal
DAY = "2026-12-19"
EVENING = Night("Kiln", "A small light kept going", ("The kiln stayed lit all night.", "Nobody went to bed."), (), DAY)
NIGHT = D("0.75")  # the night's limit once the cap is raised; passed here explicitly
IDS = itertools.count(1)


class Raw:
    """The model's transport: countTokens at a fixed count, and each reader ranks the pieces in the order shown."""

    def __init__(self, tokens=1500):
        self.tokens, self.sent, self.models = tokens, [], self

    def count_tokens(self, **kwargs):
        return SimpleNamespace(total_tokens=self.tokens)

    def generate_content(self, **kwargs):
        self.sent.append(kwargs)
        neon = kwargs["model"] == panel.MODEL
        if neon:
            letters = [line[0] for line in kwargs["contents"].split("\nPieces:\n", 1)[1].splitlines()]
            text = json.dumps({"ranking": letters, "harmful": [], "top_reason": "r", "harm_reasons": {}})
        else:
            text = json.dumps({"lines": ["a b c"]})
        return types.GenerateContentResponse(
            candidates=[{"content": {"parts": [{"text": text}], "role": "model"}, "finish_reason": "STOP"}],
            response_id=f"synthetic-response-{next(IDS)}", model_version=NEON_VERSION if neon else kwargs["model"],
            usage_metadata={"prompt_token_count": self.tokens, "candidates_token_count": 100, "thoughts_token_count": 50,
                            "total_token_count": self.tokens + 150})


class Slow(Raw):
    """A reader takes a moment to answer, as a live one does: the panel's holds are all open while the others are admitted."""

    def generate_content(self, **kwargs):
        if kwargs["model"] == panel.MODEL:
            time.sleep(0.5)
        return super().generate_content(**kwargs)


def m11(guard, raw, calls, night=NIGHT):
    """M11's own calls, through its NightGuard with roles' limits."""
    watched = limits.NightGuard(guard, lambda holds: None, D("4.65"), call_usd=roles.CALL_USD, night_usd=night, settles=True)
    client = guard_genai_client(raw, watched, request_timeout_seconds=60)
    for _ in range(calls):
        client.models.generate_content(model=roles.MODEL, contents="m11", config={"response_mime_type": "application/json",
                                                                                   "max_output_tokens": roles.TOKENS})
    return watched


CHECKS = [{"track_id": str(n), "check": "ok"} for n in (1, 2, 3, 4, 5)]
PIECES = {str(n): panel.piece(live(n)) for n in (1, 2, 3, 4, 5)}


def judge(client):
    return panel.judge(client, EVENING, day=DAY, checks=CHECKS, pieces=PIECES, m11_track="1")


@pytest.mark.parametrize("calls", [3, 7, 10])
def test_m11_s_calls_and_five_panel_calls_are_admitted_in_a_night_of_075(calls):
    guard, raw = neon_guard(), Raw()
    night = m11(guard, raw, calls)
    saved = []
    jury = panel.admission(guard, night.left(), lambda holds: saved.append(list(holds)))
    fields = judge(guard_genai_client(raw, jury, request_timeout_seconds=60))
    neon = [kw for kw in raw.sent if kw["model"] == panel.MODEL]
    assert fields["picked_by"] == "panel-gemini" and fields["picked_track_id"]
    assert len(night.held) == calls and len(jury.held) == 5 and len(neon) == 5 and len(saved) == 5
    assert all(hold <= panel.CALL_USD for hold in jury.held) and sum(night.held) + sum(jury.held) <= NIGHT
    assert {kw["config"]["thinking_config"]["thinking_level"] for kw in neon} == {"medium"}
    assert {kw["config"]["max_output_tokens"] for kw in neon} == {panel.TOKENS}
    assert len(guard.ledger.document["reservations"]) == calls + 5 and limits.holds_clean(guard, jury.digests, jury.before)


def test_a_sixth_panel_call_is_refused_before_it_is_sent():
    guard, raw = neon_guard(), Raw()
    jury = panel.admission(guard, m11(guard, raw, 7).left(), lambda holds: None)
    client = guard_genai_client(raw, jury, request_timeout_seconds=60)
    judge(client)
    sent = len(raw.sent)
    with pytest.raises(limits.LimitRefused) as stopped:
        client.models.generate_content(model=panel.MODEL, contents="sixth", config={"response_mime_type": "application/json",
                                                                                     "max_output_tokens": panel.TOKENS})
    assert stopped.value.reason == "call_limit" and refused_before_dispatch(stopped.value) and len(raw.sent) == sent


def test_a_panel_call_whose_hold_passes_its_limit_is_refused_and_m11_s_pick_stands():
    guard, raw = neon_guard(), Raw()
    night = m11(guard, raw, 7)
    raw.tokens = 9000  # 9,256 input tokens and 5,000 output tokens hold about 0.103
    jury = panel.admission(guard, night.left(), lambda holds: None)
    fields = judge(guard_genai_client(raw, jury, request_timeout_seconds=60))
    assert fields["picked_by"] == "m11:guard_refused" and "picked_track_id" not in fields
    assert {ballot["said"] for ballot in fields["jury"]["ballots"]} == {"call_limit"} and jury.held == []
    assert [kw for kw in raw.sent if kw["model"] == panel.MODEL] == []


def test_a_night_with_too_little_left_refuses_every_panel_call_and_m11_s_pick_stands():
    guard, raw = neon_guard(), Raw()
    m11(guard, raw, 7)
    jury = panel.admission(guard, D("0.05"), lambda holds: None)
    fields = judge(guard_genai_client(raw, jury, request_timeout_seconds=60))
    assert fields["picked_by"] == "m11:guard_refused" and jury.held == [] and fields["jury"]["valid"] == 0
    assert [kw for kw in raw.sent if kw["model"] == panel.MODEL] == []



@pytest.mark.parametrize("night_usd, picked_by", [(D("0.25"), "m11:guard_refused"), (D("0.75"), "panel-gemini")])
def test_the_panel_s_room_is_the_night_s_limit_of_limits_py_less_what_m11_counted(monkeypatch, night_usd, picked_by):
    """M11 keeps its own ten 0.025 limits and roles' 0.25; the panel gets what limits.NIGHT_USD leaves: main's 0.25, or 0.75 with the cap."""
    monkeypatch.setattr(limits, "NIGHT_USD", night_usd)
    guard, raw = neon_guard(), Slow()
    night = m11(guard, raw, 7, night=roles.NIGHT_USD)
    left = panel.left(D("4.65"), sum(night.costs(), D("0")))
    jury = panel.admission(guard, left, lambda holds: None)
    fields = judge(guard_genai_client(raw, jury, request_timeout_seconds=60))
    assert left == night_usd - sum(night.costs(), D("0")) and fields["picked_by"] == picked_by
    assert sum(night.held) + sum(jury.held) <= night_usd


def test_the_room_of_the_run_bounds_the_panel_too():
    assert panel.left(D("0.10"), D("0.05")) == D("0.05") and panel.left(D("0.01"), D("0.05")) == D("0")
    assert panel.left(D("4.65"), D("0.05")) == limits.NIGHT_USD - D("0.05")
