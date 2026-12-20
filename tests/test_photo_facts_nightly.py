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


PUBLICATION = "pub-1"  # in the state, and ignored: it changes with a footer refresh though the photograph does not
KEY = nightly.photo_key(PHOTO_ID)
OLD = "2026-12-17T09:00:00+00:00"  # eight hours before NOON


def state(day=TODAY, asset=PHOTO_ID, provider="unsplash", publication=PUBLICATION):
    return {"date": day, "date_iso": day, "publication_id": publication, "media_provenance": {"provider": provider, "asset_id": asset}}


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
                   "written_at": f"{day}T09:00:00+00:00", "charged_usd": str(charge), "photo_key": KEY}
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
    assert placeholder["tries"] == 1 and placeholder["facts"] is None and placeholder["photo_key"] == KEY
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


def test_the_month_is_counted_in_new_york_not_in_utc_through_the_real_run(world, capsys):
    # 01:30 UTC on 1 January is still the evening of 31 December in New York.
    seed(world.store, "2026-12-01", "0.495")
    world.now, world.state = datetime(2027, 1, 1, 1, 30, tzinfo=timezone.utc), state("2026-12-31")
    assert go() == 2
    assert printed(capsys)["refused"] == nightly.REFUSE_CAP and world.client.models.calls == []


def test_the_first_new_york_morning_of_the_year_starts_a_new_month_through_the_real_run(world, capsys):
    seed(world.store, "2026-12-01", "0.50")
    world.now, world.state = datetime(2027, 1, 1, 6, 0, tzinfo=timezone.utc), state("2027-01-01")
    assert go() == 0
    assert printed(capsys)["calls"] == 1


def test_a_month_record_with_a_charge_that_cannot_be_read_counts_as_the_night_cap(world):
    world.store.save_run_record(f"{KIND}:2026-12-02", {"kind": KIND, "date": "2026-12-02", "written_at": "2026-12-02T01:00:00+00:00"})
    seed(world.store, "2026-12-01", "0.48")
    assert nightly.room(world.store, TODAY) is None


def test_records_of_the_trial_are_not_counted(world, capsys):
    world.store.save_run_record("photo_facts_trial:2026-12-01", {"kind": "photo_facts_trial", "date": "2026-12-01",
                                                                  "written_at": "2026-12-01T09:00:00+00:00", "charged_usd": "0.50"})
    assert go() == 0 and printed(capsys)["calls"] == 1


# quiet hours


@pytest.mark.parametrize("when", [at(2, 45), at(3, 0), at(4, 59), datetime(2026, 12, 17, 9, 59, 59, tzinfo=timezone.utc),
                                  datetime(2026, 12, 17, 7, 45, 0, tzinfo=timezone.utc)])
def test_no_call_is_made_between_02_45_and_05_00_in_new_york(world, capsys, when):
    world.now = when
    out = refused(world, capsys)
    assert out["refused"] == nightly.REFUSE_QUIET and record(world) is None


@pytest.mark.parametrize("when", [at(2, 44), at(5, 0), at(5, 20), at(12), datetime(2026, 12, 17, 10, 0, 0, tzinfo=timezone.utc),
                                  datetime(2026, 12, 17, 7, 44, 59, tzinfo=timezone.utc)])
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


@pytest.mark.parametrize("shape", [None, {}, [], "text", {"date_iso": "junk", "media_provenance": {"provider": "unsplash", "asset_id": PHOTO_ID}},
                                   {"date_iso": "2026-12-16", "media_provenance": {"provider": "unsplash", "asset_id": PHOTO_ID}},
                                   {"date_iso": TODAY, "media_provenance": {"provider": "unsplash"}},
                                   {"date_iso": TODAY, "media_provenance": {"provider": "unsplash", "asset_id": None}},
                                   {"date_iso": TODAY, "media_provenance": {"provider": "unsplash", "asset_id": ""}},
                                   {"date_iso": TODAY, "media_provenance": "text"}])
def test_a_state_that_is_broken_or_of_another_date_is_refused(world, capsys, shape):
    world.state = shape
    out = refused(world, capsys)
    assert out["refused"] == nightly.REFUSE_STATE


@pytest.mark.parametrize("provenance", [
    "missing", None, {}, {"provider": "other"}, {"provider": "other", "asset_id": ""}, {"provider": "other", "asset_id": PHOTO_ID}, {"asset_id": PHOTO_ID}, {"provider": None, "asset_id": PHOTO_ID}])
def test_a_night_with_no_photograph_of_unsplash_is_skipped_green_with_no_fetch_and_no_call(world, capsys, provenance):
    world.state = {"date_iso": TODAY} if provenance == "missing" else {"date_iso": TODAY, "media_provenance": provenance}
    assert go() == 0
    out = printed(capsys)
    assert out["skipped"] == "no_photograph" and "refused" not in out and "calls" not in out
    assert world.client.models.calls == [] and world.fetch.urls == [] and world.store.load_run_records() == []


@pytest.mark.parametrize("asset", ["abc", "a" * 21, "ab/cdefg", "abc def", "abcdef?x=1", "../abcdef", 12345678, ["abcdef"]])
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


# daylight saving time: the quiet hours follow New York's clock


def utc(year, month, day, hour, minute=0):
    return datetime(year, month, day, hour, minute, tzinfo=timezone.utc)


@pytest.mark.parametrize("when, quiet", [
    (utc(2026, 7, 15, 6, 44), False), (utc(2026, 7, 15, 6, 45), True), (utc(2026, 7, 15, 8, 59), True),
    (utc(2026, 7, 15, 9, 0), False),
    (utc(2027, 3, 14, 6, 59), False),  # 01:59 EST, a minute before the clocks jump
    (utc(2027, 3, 14, 7, 0), True),  # 03:00 EDT
    (utc(2027, 3, 14, 8, 59), True), (utc(2027, 3, 14, 9, 0), False),
    (utc(2026, 11, 1, 6, 45), False),  # 01:45 EST on the night the clocks go back
    (utc(2026, 11, 1, 7, 45), True), (utc(2026, 11, 1, 10, 0), False)])
def test_the_quiet_hours_follow_the_new_york_clock_through_daylight_saving_time(world, capsys, when, quiet):
    local = when.astimezone(nightly.NEW_YORK).date().isoformat()
    world.now, world.state = when, state(local)
    code = go()
    out = printed(capsys)
    if quiet:
        assert code == 2 and out["refused"] == nightly.REFUSE_QUIET and world.client.models.calls == []
    else:
        assert code == 0 and out["calls"] == 1


# two starts at once


def test_a_start_inside_the_first_one_s_call_makes_no_call_and_the_night_is_asked_once(world, capsys):
    inner, inside = world.client.models.generate_content, []

    def spy(**kwargs):
        inside.append(nightly._run())
        return inner(**kwargs)

    world.client.models.generate_content = spy
    assert go() == 0
    assert printed(capsys)["calls"] == 1
    (line, code), = inside
    assert code == 2 and line["refused"] == nightly.REFUSE_CLAIMED and line["why"] == "claimed" and line["by"] == base.pf.BY
    assert len(world.client.models.calls) == 1


def test_a_start_that_began_before_the_first_one_wrote_anything_is_stopped_by_the_claim(world, capsys):
    inner, inside, begun = world.fetch, [], []

    def fetch(url):
        if not begun:
            begun.append(1)
            inside.append(nightly._run())  # the other start runs to its end while this one fetches
        return inner(url)

    world.fetch = fetch
    assert go() == 2
    out = printed(capsys)
    assert out["refused"] == nightly.REFUSE_CLAIMED and out["why"] == "claimed"
    (line, code), = inside
    assert code == 0 and line["calls"] == 1 and len(world.client.models.calls) == 1
    assert record(world)["final"] is True and record(world)["tries"] == 1


def test_each_try_is_claimed_once_by_the_night_the_photograph_and_the_try(world, capsys):
    assert go() == 0
    claimed = world.store.load_run_record(nightly.claim_id(TODAY, KEY, 1))
    assert claimed is not None and claimed["kind"] == "photo_facts_claim" and claimed["tries"] == 1
    assert world.store.load_run_record(nightly.claim_id(TODAY, KEY, 2)) is None
    assert nightly.claim_id(TODAY, KEY, 1) != nightly.claim_id(TODAY, nightly.photo_key("ghijkl"), 1)
    assert nightly.claim_id(TODAY, KEY, 1).startswith(f"{KIND}:{TODAY}:") and nightly.claim_id(TODAY, KEY, 1).endswith(":try1")
    assert world.store.load_run_records(kind=KIND) and all(r["kind"] == KIND for r in world.store.load_run_records(kind=KIND))


def test_a_claim_that_cannot_be_stored_makes_no_call(world, capsys):
    def broken(run_id, document):
        raise OSError("down")

    world.store.create_run_record = broken
    assert go() == 3
    out = printed(capsys)
    assert out["stopped"] == "unstored" and out["calls"] == 0 and world.client.models.calls == []


def test_a_call_the_guard_refused_before_dispatch_gives_its_claim_back(world, capsys):
    world.guard = base.FakeGuard(block_after=0)
    assert go() == 3 and printed(capsys)["stopped"] == "blocked"
    assert record(world) is None and world.store.load_run_record(nightly.claim_id(TODAY, KEY, 1)) is None
    world.guard = base.FakeGuard(cost="0.01")
    assert go() == 0 and printed(capsys)["calls"] == 1


def test_a_try_that_died_long_ago_is_asked_again_under_the_next_claim(world, capsys):
    seed(world.store, TODAY, "0.01", tries=1, final=False, facts=None, reason="failed")
    world.store.create_run_record(nightly.claim_id(TODAY, KEY, 1), {"kind": "photo_facts_claim", "written_at": OLD})
    assert go() == 0 and printed(capsys)["calls"] == 1
    assert record(world)["tries"] == 2 and world.store.load_run_record(nightly.claim_id(TODAY, KEY, 2)) is not None


def test_a_try_written_a_minute_ago_is_still_in_flight(world, capsys):
    seed(world.store, TODAY, "0.01", tries=1, final=False, facts=None, reason="failed", written_at=NOON.isoformat())
    out = refused(world, capsys)
    assert out["refused"] == nightly.REFUSE_CLAIMED


# a night stuck on a second try


def test_a_second_try_that_never_finished_is_rewritten_once_as_given_up_with_no_call(world, capsys):
    seed(world.store, TODAY, "0.015", tries=2, final=False, facts=None, reason="failed")
    assert go() == 0
    out = printed(capsys)
    assert out["calls"] == 0 and out["reason"] == "given_up" and out["final"] is True and world.client.models.calls == []
    stored = record(world)
    assert stored["reason"] == "given_up" and stored["final"] is True and stored["tries"] == 2
    assert Decimal(stored["charged_usd"]) == Decimal("0.015")
    assert go() == 0 and printed(capsys)["skipped"] is True


def test_a_second_try_that_cannot_be_rewritten_stops_with_its_own_word(world, capsys):
    seed(world.store, TODAY, "0.015", tries=2, final=False, facts=None, reason="failed")

    def broken(run_id, document):
        raise OSError("down")

    world.store.save_run_record = broken
    assert go() == 3 and printed(capsys)["stopped"] == "unstored"


def test_a_record_with_no_flag_and_two_tries_is_final_as_before(world, capsys):
    seed(world.store, TODAY, "0.01", tries=2, facts=None, reason="malformed")
    out = refused(world, capsys, code=0)
    assert out["skipped"] is True


# a store that fails while the placeholder is written


def test_a_placeholder_that_fails_to_store_puts_the_earlier_record_back(world, capsys):
    seed(world.store, TODAY, "0.005", tries=1, final=True, facts=None, reason="malformed")
    real, failed = world.store.save_run_record, []

    def stores_then_fails(run_id, document):
        real(run_id, document)
        if run_id == RECORD and not failed:
            failed.append(1)
            raise OSError("down")

    world.store.save_run_record = stores_then_fails
    assert go() == 3
    out = printed(capsys)
    assert out["stopped"] == "unstored" and out["calls"] == 0 and world.client.models.calls == []
    stored = record(world)
    assert stored["reason"] == "malformed" and stored["tries"] == 1 and stored["final"] is True
    assert Decimal(stored["charged_usd"]) == Decimal("0.005")
    assert world.store.load_run_record(nightly.claim_id(TODAY, KEY, 2)) is None


# the night is keyed on the photograph


def test_the_record_keeps_a_short_key_of_the_photograph_and_never_its_id_or_the_publication(world):
    import hashlib

    assert go() == 0
    stored = record(world)
    assert stored["photo_key"] == hashlib.sha256(PHOTO_ID.encode("utf-8")).hexdigest()[:16] and len(stored["photo_key"]) == 16
    assert PHOTO_ID not in json.dumps(stored) and "publication_id" not in stored


def test_a_new_publication_of_the_same_photograph_is_skipped_and_the_record_is_not_overwritten(world, capsys):
    assert go() == 0 and printed(capsys)["calls"] == 1
    before = record(world)
    world.state = state(publication="pub-2")
    for _ in range(2):
        assert go() == 0
        assert printed(capsys)["skipped"] is True
    assert record(world) == before and len(world.client.models.calls) == 1


def test_another_photograph_on_the_same_night_is_asked_again_from_the_first_try_and_adds_its_charge(world, capsys):
    seed(world.store, TODAY, "0.005", tries=1, final=True, facts=None, reason="no_subject")
    world.state = state(asset="ghijkl")
    assert go() == 0
    out = printed(capsys)
    assert out["calls"] == 1 and out["skipped"] is False and out["tries"] == 1
    stored = record(world)
    assert stored["photo_key"] == nightly.photo_key("ghijkl") and stored["tries"] == 1 and stored["final"] is True
    assert Decimal(stored["charged_usd"]) == Decimal("0.015")
    assert "ghijkl" in world.fetch.urls[0]


def test_another_photograph_stays_inside_the_night_cap_that_counts_every_charge_of_the_night(world, capsys):
    seed(world.store, TODAY, "0.015", tries=1, final=True, facts=None, reason="no_subject")
    world.state = state(asset="ghijkl")
    assert go() == 2
    assert printed(capsys)["refused"] == nightly.REFUSE_CAP and world.client.models.calls == []
    assert record(world)["photo_key"] == KEY and Decimal(record(world)["charged_usd"]) == Decimal("0.015")


def test_another_photograph_stays_inside_the_month_cap(world, capsys):
    seed(world.store, TODAY, "0.005", tries=1, final=True, facts=None, reason="no_subject")
    seed(world.store, "2026-12-01", "0.495")
    world.state = state(asset="ghijkl")
    assert go() == 2 and printed(capsys)["refused"] == nightly.REFUSE_CAP


def test_the_night_cap_holds_through_a_run_of_photographs(world, capsys):
    assert go() == 0 and printed(capsys)["calls"] == 1
    world.state = state(asset="ghijkl")
    assert go() == 0 and printed(capsys)["calls"] == 1
    world.state = state(asset="mnopqr")
    assert go() == 2 and printed(capsys)["refused"] == nightly.REFUSE_CAP
    assert len(world.client.models.calls) == 2


# a start still in flight


def test_a_placeholder_younger_than_the_window_refuses_whatever_its_photograph(world, capsys):
    seed(world.store, TODAY, "0.01", tries=1, final=False, facts=None, reason="failed", written_at=NOON.isoformat(),
         photo_key=nightly.photo_key("zzzzzz"))
    out = refused(world, capsys)
    assert out["refused"] == nightly.REFUSE_CLAIMED


def test_a_placeholder_of_another_photograph_older_than_the_window_is_a_new_ask(world, capsys):
    seed(world.store, TODAY, "0.005", tries=1, final=False, facts=None, reason="failed", written_at=OLD,
         photo_key=nightly.photo_key("zzzzzz"))
    assert go() == 0 and printed(capsys)["calls"] == 1 and record(world)["tries"] == 1


# claims that died


def test_a_claim_older_than_the_window_with_no_placeholder_is_dead_and_the_next_try_is_taken(world, capsys):
    world.store.create_run_record(nightly.claim_id(TODAY, KEY, 1), {"kind": "photo_facts_claim", "written_at": OLD})
    assert go() == 0 and printed(capsys)["calls"] == 1
    assert record(world)["tries"] == 2
    assert world.store.load_run_record(nightly.claim_id(TODAY, KEY, 2)) is not None


def test_a_claim_written_a_minute_ago_holds_its_try(world, capsys):
    world.store.create_run_record(nightly.claim_id(TODAY, KEY, 1), {"kind": "photo_facts_claim", "written_at": NOON.isoformat()})
    out = refused(world, capsys, fetched=True)
    assert out["refused"] == nightly.REFUSE_CLAIMED and record(world) is None


@pytest.mark.parametrize("written", [None, "", "junk", 5, "2026-12-17"])
def test_a_claim_whose_time_cannot_be_read_counts_as_in_flight(world, capsys, written):
    world.store.create_run_record(nightly.claim_id(TODAY, KEY, 1), {"kind": "photo_facts_claim", "written_at": written})
    out = refused(world, capsys, fetched=True)
    assert out["refused"] == nightly.REFUSE_CLAIMED and record(world) is None


def test_a_claim_with_no_time_at_all_counts_as_in_flight(world, capsys):
    world.store.create_run_record(nightly.claim_id(TODAY, KEY, 1), {"kind": "photo_facts_claim"})
    out = refused(world, capsys, fetched=True)
    assert out["refused"] == nightly.REFUSE_CLAIMED


def test_a_placeholder_whose_time_cannot_be_read_counts_as_in_flight(world, capsys):
    seed(world.store, TODAY, "0.01", tries=1, final=False, facts=None, reason="failed", written_at="junk")
    out = refused(world, capsys)
    assert out["refused"] == nightly.REFUSE_CLAIMED


def test_dead_claims_on_every_try_say_so_and_make_no_fetch_and_no_call(world, capsys):
    for number in (1, 2):
        world.store.create_run_record(nightly.claim_id(TODAY, KEY, number), {"kind": "photo_facts_claim", "written_at": OLD})
    out = refused(world, capsys)
    assert out["refused"] == nightly.REFUSE_CLAIMED == 7 and out["why"] == "claims_dead" and record(world) is None


def test_a_dead_claim_on_the_only_try_left_says_so_too(world, capsys):
    seed(world.store, TODAY, "0.01", tries=1, final=False, facts=None, reason="failed")
    world.store.create_run_record(nightly.claim_id(TODAY, KEY, 2), {"kind": "photo_facts_claim", "written_at": OLD})
    out = refused(world, capsys)
    assert out["refused"] == nightly.REFUSE_CLAIMED and out["why"] == "claims_dead"


def test_one_dead_claim_and_one_live_one_is_a_start_still_running(world, capsys):
    world.store.create_run_record(nightly.claim_id(TODAY, KEY, 1), {"kind": "photo_facts_claim", "written_at": OLD})
    world.store.create_run_record(nightly.claim_id(TODAY, KEY, 2), {"kind": "photo_facts_claim", "written_at": NOON.isoformat()})
    out = refused(world, capsys, fetched=True)
    assert out["refused"] == nightly.REFUSE_CLAIMED and out["why"] == "claimed"


def test_a_missing_claim_among_the_tries_left_is_not_dead_claims(world, capsys):
    world.store.create_run_record(nightly.claim_id(TODAY, KEY, 1), {"kind": "photo_facts_claim", "written_at": OLD})
    assert go() == 0 and printed(capsys)["calls"] == 1


def test_a_refused_claim_gives_back_its_admission(world):
    from scripts import photo_facts_trial as trial

    world.store.create_run_record(nightly.claim_id(TODAY, KEY, 1), {"kind": "photo_facts_claim", "written_at": NOON.isoformat()})
    claim, unclaim = nightly._claimer(world.store, KEY, lambda: NOON)
    result = trial.run_trial([(TODAY, PHOTO_ID)], lambda url: (base.PHOTO, "image/png"), world.client, world.guard,
                             world.store, max_usd=Decimal("0.01"), now=lambda: NOON, kind=KIND, quiet_now=nightly.quiet_now,
                             mark_final=True, extra={"photo_key": KEY}, claim=claim, unclaim=unclaim)
    # The room before the ask was 0.01, the whole reserve; the refusal leaves all of it, and nothing was dispatched.
    assert result["stopped"] == "claimed" and result["calls"] == 0 and Decimal(result["spent_usd"]) == 0
    assert world.guard.dispatched == 0 and world.client.models.calls == [] and record(world) is None
