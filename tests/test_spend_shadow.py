"""The replay of old holds through the new guard: what an old hold becomes, the order, and what the log line says."""
from datetime import datetime, timezone
from decimal import Decimal
import json
from types import SimpleNamespace

import pytest

from src.spend import ledger
from src.spend.calls import Hold, Refusal
from src.spend.guard import Guard
from src.spend.limits import CODE_MAXIMUM
from src.spend import shadow
from tests.spend_memory_store import MemoryStore

D = Decimal
UTC = timezone.utc
NEON = "generate_content:gemini-4-neon"
LIMITS = '{"month":30,"day":5,"tests_month":10}'
SECRET = "request-secret-7"


@pytest.fixture(autouse=True)
def no_waiting(monkeypatch):
    monkeypatch.setattr(ledger, "wait", lambda attempt: None)


def old(created="2026-12-17T08:50:00+00:00", ended="2026-12-17T08:50:05+00:00", hold="0.045", cost="0.02", **more):
    """An old ledger record, as a Gemini call leaves it: 10000 tokens in and 1000 out cost 0.045 at the highest."""
    record = {
        "operation": NEON, "provider": "gemini", "status": "settled", "created_at": created, "max_gross_usd": hold,
        "actual_gross_usd": cost, "provider_request_id": SECRET, "credential_fingerprint": "fingerprint-secret",
        "execution_owner": "github-77-1", "request_context": {"admitted_input_tokens": 10000, "max_output_tokens": 1000},
        "usage_receipt": {"observed_at": ended}}
    return {**record, **more}


def replay(records, limits=LIMITS, store=None, kind="edition"):
    store, clock = store or MemoryStore(), shadow.ReplayClock()
    guard = Guard(store, clock, limits)
    return store, shadow.replay(guard, clock, records, lambda name, record: kind)


def holds_of(store, month="2026-12"):
    return ledger.decode(store.read(month).data)["holds"]


def test_a_gemini_hold_becomes_a_call_with_the_tokens_it_was_admitted_at():
    call = shadow.call_of(old(), "edition")
    assert (call.operation, call.kind, dict(call.input_tokens), call.max_output_tokens) == (NEON, "edition", {"text": 10000}, 1000)
    assert call.key is None  # the old record holds only a fingerprint, which the guard would hash again


def test_an_image_is_one_unit_and_a_scrape_is_priced_at_the_charge_limit_the_old_hold_had():
    image = shadow.call_of(old(operation="generate_image:flux-3-image", provider="bfl", request_context={}), "test")
    scrape = shadow.call_of(old(operation="instagram-post-scraper", provider="apify", hold="0.05", request_context={}), "test")
    assert (image.units, scrape.ceiling_usd) == (1, D("0.05"))


def test_a_record_with_no_request_details_is_booked_at_the_highest_cost():
    _, [outcome] = replay({"carried": old(request_context=None)})
    assert outcome.booked.amount == D("0.286608") and outcome.booked.alerts


def test_a_hold_is_booked_at_its_start_and_settled_at_the_old_cost():
    store, [outcome] = replay({"a": old()})
    assert outcome.booked.amount == D("0.045") and outcome.settlement.cost == D("0.02")
    [record] = holds_of(store).values()
    assert (record["created_at"], record["kind"], record["status"], record["cost"]) == (
        "2026-12-17T08:50:00+00:00", "edition", "settled", "0.02")


def test_events_run_in_time_order_so_an_open_hold_counts_until_it_settles():
    records = {  # the second starts while the first is open, the third after it has settled lower
        "third": old(created="2026-12-17T09:10:00+00:00", ended="2026-12-17T09:10:05+00:00"),
        "second": old(created="2026-12-17T08:52:00+00:00", ended="2026-12-17T08:52:05+00:00"),
        "first": old(created="2026-12-17T08:50:00+00:00", ended="2026-12-17T09:00:00+00:00"),
    }
    _, outcomes = replay(records, '{"month":0.07,"day":0.07,"tests_month":0}')
    booked = {item.name: item.booked for item in outcomes}
    assert isinstance(booked["first"], Hold) and booked["second"] == Refusal("month_limit")  # 0.045 open and 0.045 more
    assert isinstance(booked["third"], Hold)  # the first settled at 0.02, and 0.02 and 0.045 fit


def test_a_refused_hold_is_not_settled():
    _, [outcome] = replay({"a": old()}, '{"month":0.01,"day":0.01,"tests_month":0}')
    assert outcome.booked == Refusal("month_limit") and outcome.settlement is None


def test_a_hold_that_is_still_open_is_booked_and_stays_open():
    _, [outcome] = replay({"a": old(status="reserved", usage_receipt=None, actual_gross_usd=None)})
    assert isinstance(outcome.booked, Hold) and outcome.settlement is None


def test_a_hold_settled_at_zero_books_zero():
    _, [outcome] = replay({"a": old(cost="0")})
    assert outcome.settlement.cost == D(0)


def test_a_replay_made_twice_books_once():
    store, _ = replay({"a": old(), "b": old(created="2026-12-17T08:51:00+00:00", ended="2026-12-17T08:51:05+00:00")})
    before = holds_of(store)
    replay({"a": old(), "b": old(created="2026-12-17T08:51:00+00:00", ended="2026-12-17T08:51:05+00:00")}, store=store)
    assert holds_of(store) == before and len(before) == 2


def test_a_settlement_without_a_request_id_is_not_added_again_by_a_second_replay():
    store, _ = replay({"a": old(provider_request_id=None)})
    _, [again] = replay({"a": old(provider_request_id=None)}, store=store)
    assert again.settlement.cost == D("0.02")


def test_a_replay_cut_short_is_finished_by_the_next_without_booking_twice():
    first = {"a": old()}
    both = {**first, "b": old(created="2026-12-17T08:51:00+00:00", ended="2026-12-17T08:51:05+00:00")}
    store, _ = replay(first)
    store.faults = ["refused"]
    _, outcomes = replay(both, store=store)
    assert [item.booked for item in outcomes if item.name == "b"][0].reason == "ledger_unreadable"
    replay(both, store=store)
    assert len(holds_of(store)) == 2


def test_a_record_that_cannot_be_read_is_counted_and_the_others_go_on():
    _, outcomes = replay({"bad": old(created=None), "worse": "not a record", "nocost": old(actual_gross_usd=None), "ok": old()})
    assert {item.name: item.booked is None for item in outcomes} == {"bad": True, "worse": True, "nocost": True, "ok": False}


def test_a_hold_never_ends_before_it_began():
    assert shadow.ended_at(old(ended="2026-12-17T08:00:00+00:00")) == datetime(2026, 12, 17, 8, 50, tzinfo=UTC)


def test_the_end_comes_from_the_receipt_then_the_owner_booking_then_the_start():
    booked = old(usage_receipt=None, owner_booked={"booked_at": "2026-12-17T09:00:00+00:00"})
    assert shadow.ended_at(booked).hour == 9
    assert shadow.ended_at(old(usage_receipt=None)) == shadow.started_at(old())


def test_the_line_has_counts_and_reasons_and_nothing_that_names_an_account_a_key_or_a_request():
    records = {SECRET: old(), "b": old(created="2026-12-17T08:51:00+00:00"), "bad": old(created=None)}
    _, outcomes = replay(records, '{"month":0.05,"day":0.05,"tests_month":0}')
    text = shadow.line("edition", outcomes)
    assert text == "spend_shadow=ok kind=edition holds=3 admitted=1 refused=1 unreadable=1 settled=1 reasons=month_limit:1"
    assert SECRET not in text and "fingerprint" not in text


def test_the_name_of_a_new_hold_is_the_same_every_time_and_hides_the_old_name():
    created = datetime(2026, 12, 17, tzinfo=UTC)
    assert shadow.hold_name(SECRET, created) == shadow.hold_name(SECRET, created)
    assert shadow.hold_name(SECRET, created).startswith("2026-12-s") and SECRET not in shadow.hold_name(SECRET, created)


# which run, which kind, which limits

def test_the_owner_is_made_as_the_old_guard_makes_it():
    assert shadow.owner_of({"GITHUB_RUN_ID": "123", "GITHUB_RUN_ATTEMPT": "2"}) == "github-123-2"
    assert shadow.owner_of({"GITHUB_RUN_ID": "123"}) == "github-123-1"
    for environ in ({}, {"GITHUB_RUN_ID": ""}, {"GITHUB_RUN_ID": "12x"}, {"GITHUB_RUN_ID": "1", "GITHUB_RUN_ATTEMPT": "x"}):
        assert shadow.owner_of(environ) is None


@pytest.mark.parametrize("workflow, prefix, kind", [
    ("o/r/.github/workflows/daily_zeitgeist.yml@refs/heads/main", "", "edition"),
    ("o/r/.github/workflows/daily_zeitgeist.yml@refs/heads/main", "staging_", "test"),
    ("o/r/.github/workflows/private_run.yml@refs/heads/main", "", "test"),
    ("o/r/.github/workflows/comparison_run.yml@refs/heads/main", "", "test"),
    ("o/r/.github/workflows/provider_canary.yml@refs/heads/main", "", "test"),
    ("o/r/.github/workflows/not_daily_zeitgeist.yml@refs/heads/main", "", "test"),
    ("", "", "test"),
])
def test_only_the_nightly_workflow_on_the_production_collections_is_an_edition(workflow, prefix, kind):
    assert shadow.kind_of_run({"GITHUB_WORKFLOW_REF": workflow, "FIRESTORE_COLLECTION_PREFIX": prefix}) == kind


def test_limits_are_spend_limits_when_set_and_the_code_maxima_otherwise():
    maxima = json.loads(shadow.limits_text({}))
    assert maxima == {"month": 30, "day": 5, "tests_month": 10}
    assert shadow.limits_text({"SPEND_LIMITS": "  "}) == shadow.limits_text({})
    assert shadow.limits_text({"SPEND_LIMITS": "{broken"}) == "{broken"
    assert {key: D(value) for key, value in maxima.items()} == {key: getattr(CODE_MAXIMUM, key) for key in maxima}


def test_limits_that_are_set_and_wrong_refuse_every_hold():
    _, [outcome] = replay({"a": old()}, limits="{broken")
    assert outcome.booked.reason == "limits_invalid"


class Client:
    def __init__(self, months):
        self.months = months

    def get_document(self, collection, doc_id):
        assert collection == "spend_control"
        found = self.months.get(doc_id)
        return SimpleNamespace(exists=found is not None, to_dict=lambda: found)


NOW = datetime(2026, 12, 17, 9, 0, tzinfo=UTC)


def test_only_this_runs_own_holds_are_read_from_this_month_and_the_one_before():
    client = Client({
        "2026-12": {"reservations": {"mine": old(), "theirs": old(execution_owner="github-78-1"), "none": old(execution_owner=None),
                                      "odd": "not a record"}},
        "2026-11": {"reservations": {"turn": old()}}})
    assert set(shadow.own_holds(client, "github-77-1", NOW)) == {"mine", "turn"}


def test_a_month_that_does_not_exist_or_holds_no_reservations_gives_nothing():
    assert shadow.own_holds(Client({"2026-12": {}}), "github-77-1", NOW) == {}


ENVIRON = {"GITHUB_RUN_ID": "77", "GITHUB_RUN_ATTEMPT": "1",
           "GITHUB_WORKFLOW_REF": "o/r/.github/workflows/daily_zeitgeist.yml@refs/heads/main"}


def test_a_run_replays_its_own_holds_and_reports_them():
    store = MemoryStore()
    client = Client({"2026-12": {"reservations": {"mine": old(), "theirs": old(execution_owner="github-78-1")}}})
    text = shadow.run(client, store, ENVIRON, NOW)
    assert text == "spend_shadow=ok kind=edition holds=1 admitted=1 refused=0 unreadable=0 settled=1 reasons=none"
    assert shadow.run(client, store, ENVIRON, NOW) == text and len(holds_of(store)) == 1


def test_outside_a_github_run_nothing_is_read_or_written():
    store = MemoryStore()
    assert shadow.run(None, store, {}, NOW) == "spend_shadow=skipped reason=no_run" and store.writes == 0


def test_a_closed_store_refuses_everything():
    inner = MemoryStore()
    closable = shadow.Closable(inner)
    closable.write("2026-12", {"a": 1}, None)
    closable.close()
    with pytest.raises(ledger.StoreUnavailable):
        closable.read("2026-12")
    with pytest.raises(ledger.StoreUnavailable):
        closable.write("2026-12", {"a": 2}, "1")
    assert inner.writes == 1
