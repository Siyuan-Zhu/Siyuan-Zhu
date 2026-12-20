"""The nightly photograph-facts step: tonight's photograph, asked once through the real guard, capped per night and month."""

from __future__ import annotations

import io
import json
from datetime import datetime, timezone
from decimal import Decimal
from types import SimpleNamespace

import pytest
from PIL import Image

from scripts import photo_facts_nightly as nightly
from src.state_store import InMemoryStateStore
from tests import test_photo_facts as base

TODAY = "2026-12-17"
NOON = datetime(2026, 12, 17, 17, 0, tzinfo=timezone.utc)  # 12:00 in New York
KIND = "photo_facts"
RECORD = f"{KIND}:{TODAY}"
PHOTO_ID = "abcdef"


def at(hour, minute=0, day=17):
    """A New York wall time in December, as UTC."""
    return datetime(2026, 12, day, hour + 5, minute, tzinfo=timezone.utc)


def state(day=TODAY, asset=PHOTO_ID, provider="unsplash"):
    return {"date": day, "date_iso": day, "media_provenance": {"provider": provider, "asset_id": asset}}


@pytest.fixture
def world(monkeypatch):
    w = SimpleNamespace(fetch=base.Fetcher(), client=base.FakeClient(), guard=base.FakeGuard(cost="0.01"), now=NOON,
                        store=InMemoryStateStore(), state=state(), real_gate=nightly._is_firestore)
    monkeypatch.setenv("GITHUB_REPOSITORY", base.PUBLIC)
    monkeypatch.setattr(nightly, "_store", lambda: w.store)
    monkeypatch.setattr(nightly, "_is_firestore", lambda store: True)
    monkeypatch.setattr(nightly, "_fetch", lambda url: w.fetch(url))
    monkeypatch.setattr(nightly, "_client_and_guard", lambda: (w.client, w.guard))
    monkeypatch.setattr(nightly, "_load_state", lambda: w.state)
    monkeypatch.setattr(nightly, "_now", lambda: w.now)
    return w


def go():
    return nightly.main([])


def printed(capsys):
    lines = capsys.readouterr().out.strip().splitlines()
    assert len(lines) == 1
    return json.loads(lines[0])


def record(world, day=TODAY):
    return world.store.load_run_record(f"{KIND}:{day}")


def seed(store, day, charge, **fields):
    base_fields = {"kind": KIND, "date": day, "by": base.pf.BY, "run_id": f"{KIND}:{day}",
                   "written_at": f"{day}T09:00:00+00:00", "charged_usd": str(charge)}
    store.save_run_record(f"{KIND}:{day}", {**base_fields, **fields})


def refused(world, capsys, code=2, fetched=False):
    assert go() == code
    out = printed(capsys)
    assert world.client is None or world.client.models.calls == []
    assert fetched or world.fetch.urls == []
    return out


# the whole step through the real guard


def test_the_whole_step_goes_through_the_real_guard_and_the_room_falls_by_exactly_the_charge(world, capsys):
    from google.genai import types

    from tests.test_hydrogen_admission_allowance import counter, successor_guard

    seen, sent = [], []

    def generate(**kwargs):
        sent.append(kwargs)
        seen.append(record(world))
        return types.GenerateContentResponse(
            candidates=[{"content": {"parts": [{"text": base.good()}]}, "finish_reason": "STOP"}],
            model_version="gemini-3.8-flash",
            usage_metadata={"prompt_token_count": 1400, "candidates_token_count": 300, "total_token_count": 1700})

    world.client = SimpleNamespace(models=SimpleNamespace(generate_content=generate, count_tokens=counter(1400)))
    world.guard = successor_guard()
    before = nightly.room(world.store, TODAY)
    assert before == nightly.NIGHT_CAP
    assert go() == 0
    out = printed(capsys)
    assert out["calls"] == 1 and out["reason"] == "ok" and out["stopped"] is None, out
    (call,) = sent
    assert "temperature" not in call["config"]
    part = next(item for item in call["contents"] if not isinstance(item, str))
    with Image.open(io.BytesIO(part.inline_data.data)) as picture:
        assert max(picture.size) <= 384 and picture.format == "JPEG"
    (placeholder,) = seen
    assert placeholder["kind"] == KIND and placeholder["final"] is False and placeholder["reason"] == "failed"
    assert placeholder["tries"] == 1 and placeholder["facts"] is None
    reserve = Decimal(placeholder["charged_usd"])
    final = record(world)
    assert final["final"] is True and final["reason"] == "ok" and final["settled_from_usage"] is True
    assert final["facts"] == base.GOOD_FACTS and final["run_id"] == RECORD
    charged = Decimal(final["charged_usd"])
    assert 0 < charged < reserve
    assert nightly.room(world.store, TODAY) == before - charged


# the night's record


def test_a_run_stores_a_placeholder_then_the_final_record_with_the_flag(world, capsys):
    seen = []
    inner = world.client.models.generate_content

    def spy(**kwargs):
        seen.append(record(world))
        return inner(**kwargs)

    world.client.models.generate_content = spy
    assert go() == 0
    (placeholder,) = seen
    assert placeholder["final"] is False and placeholder["kind"] == KIND and placeholder["reason"] == "failed"
    assert placeholder["charged_usd"] == "0.01"
    final = record(world)
    assert final["final"] is True and final["kind"] == KIND and final["reason"] == "ok" and final["date"] == TODAY
    assert world.store.load_run_record(f"photo_facts_trial:{TODAY}") is None
    out = printed(capsys)
    assert out["calls"] == 1 and out["skipped"] is False and out["final"] is True


def test_the_photograph_is_fetched_by_the_state_s_id_and_sent_shrunk_with_no_temperature(world):
    assert go() == 0
    assert len(world.fetch.urls) == 1 and PHOTO_ID in world.fetch.urls[0]
    (call,) = world.client.models.calls
    assert "temperature" not in call["config"]
    part = next(item for item in call["contents"] if not isinstance(item, str))
    with Image.open(io.BytesIO(part.inline_data.data)) as picture:
        assert picture.size == (384, 256)


@pytest.mark.parametrize("fields", [
    {"facts": base.GOOD_FACTS, "reason": "ok"}, {"facts": None, "reason": "no_subject"}, {"facts": None, "reason": "empty"},
    {"facts": None, "reason": "low_confidence"}, {"facts": None, "reason": "unreadable"}, {"facts": None, "reason": "given_up"},
    {"facts": None, "reason": "malformed", "tries": 2}])
def test_a_night_with_facts_or_a_final_reason_is_skipped_with_no_fetch_and_no_call(world, capsys, fields):
    seed(world.store, TODAY, "0.006", **{"tries": 1, "final": True, **fields})
    out = refused(world, capsys, code=0)
    assert out["skipped"] is True and out["calls"] == 0


def test_dispatching_twice_makes_one_call(world, capsys):
    assert go() == 0 and printed(capsys)["calls"] == 1
    assert go() == 0
    out = printed(capsys)
    assert out["skipped"] is True and out["calls"] == 0 and len(world.client.models.calls) == 1


@pytest.mark.parametrize("reply", ["not json", "{}"])
def test_a_second_unsure_try_is_given_up(world, capsys, reply):
    world.client = base.FakeClient(lambda n: reply)
    assert go() == 0 and printed(capsys)["reason"] == "malformed" and record(world)["reason"] == "malformed"
    assert go() == 0
    out = printed(capsys)
    assert out["reason"] == "given_up" and record(world)["reason"] == "given_up" and record(world)["tries"] == 2
    assert go() == 0 and printed(capsys)["skipped"] is True and len(world.client.models.calls) == 2


def test_a_failed_placeholder_left_by_a_dead_run_counts_as_a_try(world, capsys):
    seed(world.store, TODAY, "0.01", tries=1, final=False, facts=None, reason="failed")
    world.client = base.FakeClient(lambda n: "not json")
    assert go() == 0
    assert printed(capsys)["reason"] == "given_up" and record(world)["tries"] == 2


# the caps


def test_the_caps_are_two_cents_a_night_and_fifty_cents_a_month():
    assert nightly.NIGHT_CAP == Decimal("0.02") and nightly.MONTH_CAP == Decimal("0.50")


def test_the_night_cap_refuses_a_call_whose_reserve_does_not_fit_the_room(world, capsys):
    seed(world.store, TODAY, "0.015", tries=1, final=False, facts=None, reason="failed")
    out = refused(world, capsys, fetched=True)
    assert out["refused"] == nightly.REFUSE_CAP


def test_a_reserve_that_just_fits_the_night_is_asked(world, capsys):
    seed(world.store, TODAY, "0.01", tries=1, final=False, facts=None, reason="failed")
    assert go() == 0 and printed(capsys)["calls"] == 1
    assert Decimal(record(world)["charged_usd"]) == Decimal("0.02")


def test_a_reserve_over_the_night_cap_makes_no_call(world, capsys):
    world.guard = base.FakeGuard(cost="0.021")
    assert go() == 2
    assert printed(capsys)["refused"] == nightly.REFUSE_CAP
    assert world.client.models.calls == [] and record(world) is None


@pytest.mark.parametrize("fields", [{"charged_usd": None}, {"charged_usd": "abc"}, {"charged_usd": "-1"}, {}])
def test_a_charge_that_cannot_be_read_counts_as_the_whole_night_cap(world, capsys, fields):
    seed(world.store, TODAY, "0", tries=1, final=False, facts=None, reason="failed")
    stored = record(world)
    stored.pop("charged_usd")
    stored.update(fields)
    world.store.save_run_record(RECORD, stored)
    out = refused(world, capsys)
    assert out["refused"] == nightly.REFUSE_CAP


def test_the_month_cap_counts_the_stored_charges_of_the_same_new_york_month(world, capsys):
    seed(world.store, "2026-12-01", "0.495", tries=1, final=True, facts=None, reason="no_subject")
    out = refused(world, capsys, fetched=True)
    assert out["refused"] == nightly.REFUSE_CAP


def test_a_month_with_room_for_the_reserve_is_asked(world, capsys):
    seed(world.store, "2026-12-01", "0.49", tries=1, final=True, facts=None, reason="no_subject")
    assert go() == 0 and printed(capsys)["calls"] == 1


def test_a_charge_in_the_month_before_does_not_count(world, capsys):
    seed(world.store, "2026-11-30", "0.50", tries=1, final=True, facts=None, reason="no_subject")
    assert go() == 0 and printed(capsys)["calls"] == 1


def test_the_first_of_the_month_starts_a_new_count(world, capsys):
    seed(world.store, "2026-11-30", "0.50", tries=1, final=True, facts=None, reason="ok")
    world.now, world.state = at(12, day=1), state("2026-12-01")
    assert go() == 0 and printed(capsys)["calls"] == 1
    assert nightly.room(world.store, "2026-11-30") is None


def test_the_month_is_counted_in_new_york_not_in_utc(world, capsys):
    # 01:30 UTC on 1 January is still 31 December in New York.
    assert nightly.month_of(datetime(2027, 1, 1, 1, 30, tzinfo=timezone.utc)) == "2026-12"


def test_a_month_record_with_a_charge_that_cannot_be_read_counts_as_the_night_cap(world):
    world.store.save_run_record(f"{KIND}:2026-12-02", {"kind": KIND, "date": "2026-12-02", "written_at": "2026-12-02T01:00:00+00:00"})
    seed(world.store, "2026-12-01", "0.48")
    assert nightly.room(world.store, TODAY) is None


def test_records_of_the_trial_are_not_counted(world, capsys):
    world.store.save_run_record("photo_facts_trial:2026-12-01", {"kind": "photo_facts_trial", "date": "2026-12-01",
                                                                  "written_at": "2026-12-01T09:00:00+00:00", "charged_usd": "0.50"})
    assert go() == 0 and printed(capsys)["calls"] == 1


# quiet hours


@pytest.mark.parametrize("when", [at(2, 45), at(3, 0), at(4, 59)])
def test_no_call_is_made_between_02_45_and_05_00_in_new_york(world, capsys, when):
    world.now = when
    out = refused(world, capsys)
    assert out["refused"] == nightly.REFUSE_QUIET and record(world) is None


@pytest.mark.parametrize("when", [at(2, 44), at(5, 0), at(5, 20), at(12)])
def test_a_call_is_allowed_before_02_45_and_from_05_00(world, capsys, when):
    world.now = when
    assert go() == 0 and printed(capsys)["calls"] == 1


def test_the_clock_passing_02_45_while_the_photograph_is_fetched_stops_the_call_at_admission(world, monkeypatch, capsys):
    ticks = []

    def clock():
        ticks.append(1)
        return at(2, 40) if len(ticks) <= 2 else at(2, 50)

    monkeypatch.setattr(nightly, "_now", clock)
    assert go() == 2
    out = printed(capsys)
    assert out["refused"] == nightly.REFUSE_QUIET and world.client.models.calls == [] and record(world) is None


# what it refuses before anything is touched


@pytest.mark.parametrize("repository", [None, "", "Siyuan-Zhu/readme-live-sandbox", "someone/Siyuan-Zhu", "Siyuan-Zhu/Siyuan-Zhu-fork",
                                         "siyuan-zhu/siyuan-zhu"])
def test_outside_the_public_repository_it_is_refused_before_anything_is_touched(world, monkeypatch, capsys, repository):
    if repository is None:
        monkeypatch.delenv("GITHUB_REPOSITORY")
    else:
        monkeypatch.setenv("GITHUB_REPOSITORY", repository)
    out = refused(world, capsys)
    assert out["refused"] == nightly.REFUSE_REPO and world.store.load_run_records() == []


def test_a_store_that_is_not_firestore_is_refused(world, monkeypatch, capsys):
    monkeypatch.setattr(nightly, "_is_firestore", world.real_gate)
    monkeypatch.setenv("STATE_STORE_BACKEND", "firestore")
    out = refused(world, capsys)
    assert out["refused"] == nightly.REFUSE_STORE
    monkeypatch.setenv("STATE_STORE_BACKEND", "json")
    assert go() == 2 and printed(capsys)["refused"] == nightly.REFUSE_STORE


def test_without_a_live_client_it_is_refused(world, capsys):
    world.client = None
    world.guard = None
    out = refused(world, capsys)
    assert out["refused"] == nightly.REFUSE_CLIENT


def test_a_state_of_another_date_is_refused_with_no_call(world, capsys):
    world.state = state("2026-12-16")
    out = refused(world, capsys)
    assert out["refused"] == nightly.REFUSE_STATE and record(world) is None


def test_today_is_the_date_in_new_york_not_in_utc(world, capsys):
    world.now = datetime(2026, 12, 18, 3, 30, tzinfo=timezone.utc)  # 22:30 on 17 December in New York
    assert go() == 0 and printed(capsys)["date"] == TODAY


@pytest.mark.parametrize("shape", [None, {}, {"date_iso": TODAY}, {"date_iso": TODAY, "media_provenance": None},
                                   {"date_iso": TODAY, "media_provenance": {"provider": "unsplash"}},
                                   {"date_iso": TODAY, "media_provenance": {"provider": "unsplash", "asset_id": None}},
                                   {"date_iso": TODAY, "media_provenance": {"provider": "other", "asset_id": PHOTO_ID}},
                                   {"date_iso": "junk", "media_provenance": {"provider": "unsplash", "asset_id": PHOTO_ID}}])
def test_a_state_without_a_usable_photograph_is_refused(world, capsys, shape):
    world.state = shape
    out = refused(world, capsys)
    assert out["refused"] == nightly.REFUSE_STATE


@pytest.mark.parametrize("asset", ["abc", "a" * 21, "ab/cdefg", "abc def", "", "abcdef?x=1", "../abcdef", 12345678, ["abcdef"]])
def test_a_bad_photograph_id_is_refused_before_any_fetch_or_call(world, capsys, asset):
    world.state = state(asset=asset)
    out = refused(world, capsys)
    assert out["refused"] == nightly.REFUSE_STATE


def test_a_state_that_cannot_be_read_is_refused(world, monkeypatch, capsys):
    def broken():
        raise OSError("private path")

    monkeypatch.setattr(nightly, "_load_state", broken)
    out = refused(world, capsys)
    assert out["refused"] == nightly.REFUSE_STATE and "private" not in json.dumps(out)


# stores that fail, fetches that fail


def test_a_placeholder_that_cannot_be_stored_makes_no_call(world, capsys):
    def broken(run_id, document):
        raise OSError("down")

    world.store.save_run_record = broken
    assert go() == 3
    out = printed(capsys)
    assert out["stopped"] == "unstored" and out["calls"] == 0 and world.client.models.calls == []


def test_a_final_record_that_cannot_be_stored_stops_with_its_own_word(world, capsys):
    real = world.store.save_run_record
    writes = []

    def second_fails(run_id, document):
        writes.append(run_id)
        if len(writes) > 1:
            raise OSError("down")
        real(run_id, document)

    world.store.save_run_record = second_fails
    assert go() == 3 and printed(capsys)["stopped"] == "unstored"
    assert record(world)["final"] is False


def test_a_photograph_that_cannot_be_fetched_costs_nothing_and_exits_four(world, capsys):
    world.fetch = base.Fetcher(missing=[PHOTO_ID])
    assert go() == 4
    out = printed(capsys)
    assert out["calls"] == 0 and out["not_fetched"] is True and record(world) is None


def test_a_guard_refusal_stops_with_a_fixed_word_and_exit_three(world, capsys):
    world.guard = base.FakeGuard(block_after=0)
    assert go() == 3
    assert printed(capsys)["stopped"] == "blocked"


@pytest.mark.parametrize("where", ["_store", "_client_and_guard", "_load_state"])
def test_any_exception_prints_only_the_fixed_failed_line_and_exits_three(world, monkeypatch, capsys, where):
    def boom(*a, **k):
        raise RuntimeError("private text photo id abcdef")

    monkeypatch.setattr(nightly, where, boom)
    code = go()
    out = capsys.readouterr().out
    assert code in (2, 3) and "private" not in out and PHOTO_ID not in out


# what is printed


def test_it_prints_one_json_line_of_numbers_and_fixed_words_and_no_photo_id_or_model_text(world, capsys):
    assert go() == 0
    raw = capsys.readouterr().out
    assert len(raw.strip().splitlines()) == 1
    assert PHOTO_ID not in raw and "lamp" not in raw and "quiet" not in raw
    out = json.loads(raw)
    assert out["date"] == TODAY and out["by"] == base.pf.BY
    for value in out.values():
        assert value is None or isinstance(value, (bool, int, str))
    assert out["reason"] in base.pf.REASONS and out["stopped"] is None


def test_a_refusal_is_one_json_line_with_a_fixed_code(world, capsys):
    world.state = state("2020-01-01")
    assert go() == 2
    raw = capsys.readouterr().out
    assert json.loads(raw) == {"by": base.pf.BY, "refused": nightly.REFUSE_STATE, "why": "state"}


def test_the_facts_are_never_printed_or_written_to_a_file(world, capsys):
    assert go() == 0
    out = capsys.readouterr().out
    assert not {"keep", "heart", "subject", "resonance", "mood", "facts"} & set(json.loads(out))
    import inspect

    source = inspect.getsource(nightly)
    for word in ("write_text", "open(", "write_bytes", "json.dump("):
        assert word not in source, word
    assert record(world)["facts"] == base.GOOD_FACTS


def test_no_handle_or_private_path_is_in_the_script():
    import inspect

    source = inspect.getsource(nightly)
    for word in ("/Users/", "davidzhu", "@"):
        assert word not in source, word
