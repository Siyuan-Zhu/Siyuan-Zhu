"""Drills for the spend guard on a memory ledger and a fake clock. Money is Decimal; nothing here touches a network."""
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
import threading

import pytest

from src.spend import ledger
from src.spend.calls import Call, Hold, Receipt, Refusal, Settlement
from src.spend.catalogue import CATALOGUE, Operation
from src.spend.guard import Guard, counted, fingerprint
from src.spend.ledger import MemoryStore

D = Decimal
UTC = timezone.utc
NOON = datetime(2026, 12, 17, 12, 0, tzinfo=UTC)
LIMITS = '{"month":30,"day":5,"tests_month":10}'
KEY = "key-1"
NEON = "generate_content:gemini-4-neon"
FLASH = "generate_content:gemini-3.8-flash"
BFL = "generate_image:flux-3-image"
APIFY = "instagram-post-scraper"
FULL = D("0.286608")  # a Neon call with the whole input window and output allowance


@pytest.fixture(autouse=True)
def no_waiting(monkeypatch):
    monkeypatch.setattr(ledger, "wait", lambda attempt: None)


class Clock:
    def __init__(self, now=NOON):
        self.now = now

    def __call__(self):
        return self.now

    def advance(self, **delta):
        self.now += timedelta(**delta)


def make(limits=LIMITS, catalogue=CATALOGUE, store=None, clock=None):
    clock = clock or Clock()
    return Guard(store or MemoryStore(), clock, limits, catalogue), clock


def neon(kind="edition", text=65536, output=6000, **more):
    return Call(NEON, kind, input_tokens={"text": text}, max_output_tokens=output, key=KEY, **more)


def small(operation=FLASH, kind="edition"):
    return Call(operation, kind, input_tokens={"text": 5}, max_output_tokens=5, key=KEY)


def doc(guard, month="2026-12"):
    return guard.store.read(month).data


def spent(guard, month="2026-12"):
    return sum((counted(record) for record in doc(guard, month)["holds"].values()), D(0))


def walk(value):
    yield value
    if isinstance(value, dict):
        for child in value.values():
            yield from walk(child)
    elif isinstance(value, list):
        for child in value:
            yield from walk(child)


# booking and settling

def test_a_call_books_its_highest_possible_cost_before_it_is_made():
    guard, _ = make()
    hold = guard.book(neon(text=10000, output=1000))
    assert isinstance(hold, Hold) and hold.amount == D("0.045") and hold.month == "2026-12" and hold.alerts == ()
    assert spent(guard) == D("0.045")
    record = doc(guard)["holds"][hold.id]
    assert (record["status"], record["kind"], record["day"], record["provider"]) == (
        "open", "edition", "2026-12-17", "gemini")


def test_every_input_type_is_priced_and_the_full_window_equals_the_catalogue_cap():
    guard, _ = make()
    assert guard.book(neon()).amount == FULL
    mixed = Call(NEON, "edition", input_tokens={"text": 1000, "image": 2000, "audio": 3000}, key=KEY)
    assert guard.book(mixed).amount == D("0.018")


def test_the_ledger_holds_maps_and_strings_only():
    guard, _ = make()
    guard.book(neon())
    hold = guard.book(neon(text=5))
    guard.settle(hold, Receipt("r1", input_tokens={"text": 5}, output_tokens=1))
    assert not any(isinstance(value, (list, float, Decimal)) for value in walk(doc(guard)))


def test_settle_books_the_real_cost_when_it_is_lower_or_higher_than_the_hold():
    guard, _ = make()
    hold = guard.book(neon(text=10000, output=1000))
    low = guard.settle(hold, Receipt("r", input_tokens={"text": 4000}, output_tokens=200))
    assert low == Settlement(D("0.015"), True, ()) and spent(guard) == D("0.015")
    other = guard.book(neon(text=10000, output=1000))
    high = guard.settle(other, Receipt("r", input_tokens={"text": 10000}, output_tokens=2000))
    assert high.cost == D("0.06") and high.alerts and spent(guard) == D("0.075")


def test_a_provider_reported_cost_is_booked_as_reported():
    guard, _ = make()
    hold = guard.book(Call(BFL, "edition", units=1, key=KEY))
    assert hold.amount == D("0.07")
    assert guard.settle(hold, Receipt("r", cost=D("0.08"))).cost == D("0.08")


def test_a_later_price_never_reprices_an_old_call():
    guard, _ = make()
    hold = guard.book(neon(text=10000, output=1000))
    assert doc(guard)["holds"][hold.id]["rates"] == {"text": "3.00", "output": "15.00"}
    assert guard.settle(hold, Receipt("r", input_tokens={"text": 10000}, output_tokens=1000)).cost == D("0.045")


# one hold is one request

def test_a_second_receipt_with_another_request_id_is_added_to_the_first():
    guard, _ = make()
    hold = guard.book(neon(text=10000, output=1000))
    guard.settle(hold, Receipt("a", cost=D("0.01")))
    assert guard.settle(hold, Receipt("b", cost=D("0.02"))).cost == D("0.03")
    assert spent(guard) == D("0.03")


def test_the_same_request_id_again_keeps_the_higher_figure():
    guard, _ = make()
    hold = guard.book(neon(text=10000, output=1000))
    guard.settle(hold, Receipt("a", cost=D("0.01")))
    assert guard.settle(hold, Receipt("a", cost=D("0.01"))).cost == D("0.01")
    assert guard.settle(hold, Receipt("a", cost=D("0.005"))).cost == D("0.01")
    assert guard.settle(hold, Receipt("a", cost=D("0.015"))).cost == D("0.015")
    guard.settle(hold, Receipt(None, cost=D("0.002")))  # a receipt that names no request is one more request
    assert spent(guard) == D("0.017")


# settling and releasing never raise

@pytest.mark.parametrize("receipt", [
    Receipt("r"), Receipt("r", cost=D("-1")), Receipt("r", cost=D("NaN")), Receipt("r", cost="0.1"),
    Receipt("r", input_tokens={"text": -4}, output_tokens=1), Receipt("r", input_tokens={"text": 1.5}),
    Receipt("r", input_tokens=None, output_tokens=None),
])
def test_a_receipt_with_no_usable_figure_leaves_the_hold_open_at_its_maximum(receipt):
    guard, _ = make()
    hold = guard.book(neon())
    settled = guard.settle(hold, receipt)
    assert settled.cost is None and not settled.settled and settled.alerts
    assert spent(guard) == FULL and doc(guard)["holds"][hold.id]["status"] == "open"


def test_a_lost_write_of_a_second_receipt_is_not_mistaken_for_a_landed_one():
    guard, _ = make()
    hold = guard.book(neon(text=10000, output=1000))
    guard.settle(hold, Receipt("a", cost=D("0.01")))
    guard.store.faults = ["unknown_lost"]
    settled = guard.settle(hold, Receipt("b", cost=D("0.02")))
    assert settled.cost is None and settled.alerts and doc(guard)["holds"][hold.id]["receipts"] == {"a": "0.01"}
    guard.store.faults = ["unknown_lost"]
    assert guard.settle(hold, Receipt("a", cost=D("0.015"))).cost is None
    guard.store.faults = ["unknown_landed"]
    assert guard.settle(hold, Receipt("a", cost=D("0.015"))).cost == D("0.015")
    assert spent(guard) == D("0.015")


class Broken(MemoryStore):
    """A store that fails in a way nothing expected."""
    armed = False

    def read(self, doc_id):
        if self.armed:
            raise RuntimeError("boom")
        return super().read(doc_id)

    def write(self, doc_id, data, expected_version):
        if self.armed:
            raise RuntimeError("boom")
        return super().write(doc_id, data, expected_version)


def test_nothing_the_store_raises_escapes_the_guard():
    guard, _ = make(store=Broken())
    hold = guard.book(neon())
    guard.store.armed = True
    assert guard.book(neon()).reason == "ledger_unreadable"
    assert guard.settle(hold, Receipt("r", cost=D("0.01"))).alerts
    assert guard.release(hold, refused_status=400)
    guard.store.armed = False
    assert spent(guard) == FULL


def test_a_settle_that_cannot_be_written_keeps_the_hold_at_its_maximum_and_says_so():
    guard, _ = make()
    hold = guard.book(neon())
    for fault in ("refused", "unknown_lost"):
        guard.store.faults = [fault]
        settled = guard.settle(hold, Receipt("r", cost=D("0.01")))
        assert settled.cost is None and not settled.settled and settled.alerts
    guard.store.unreadable = True
    assert guard.settle(hold, Receipt("r", cost=D("0.01"))).alerts
    guard.store.unreadable = False
    assert spent(guard) == FULL


def test_settling_or_releasing_a_hold_the_ledger_does_not_know_only_alerts():
    guard, _ = make()
    guard.book(neon())
    ghost = Hold("2026-12-nothing", "2026-12", D(1))
    assert guard.settle(ghost, Receipt("r", cost=D("1"))).alerts
    assert guard.release(ghost, refused_status=400)
    assert guard.release(Hold("x", "2026-11", D(1)), refused_status=400)


@pytest.mark.parametrize("status", [400, 403, 404, 429, 499])
def test_a_definite_refusal_by_the_provider_releases_the_hold(status):
    guard, _ = make()
    hold = guard.book(neon())
    assert guard.release(hold, refused_status=status) == ()
    assert spent(guard) == 0 and doc(guard)["holds"][hold.id]["status"] == "released"


@pytest.mark.parametrize("status", [None, 200, 399, 408, 500, 503, "400"])
def test_an_unclear_refusal_keeps_the_hold_and_alerts(status):
    guard, _ = make()
    hold = guard.book(neon())
    assert guard.release(hold, refused_status=status)
    assert spent(guard) == FULL


def test_a_release_that_cannot_be_written_keeps_the_hold_and_alerts():
    guard, _ = make()
    hold = guard.book(neon())
    guard.store.faults = ["refused"]
    assert guard.release(hold, refused_status=400)
    assert spent(guard) == FULL


def test_a_hold_that_already_settled_is_not_released():
    guard, _ = make()
    hold = guard.book(neon(text=10000, output=1000))
    guard.settle(hold, Receipt("r", cost=D("0.02")))
    assert guard.release(hold, refused_status=400) == ()
    assert spent(guard) == D("0.02") and doc(guard)["holds"][hold.id]["status"] == "settled"


def test_a_reply_that_arrives_after_a_release_is_still_booked():
    guard, _ = make()
    hold = guard.book(neon(text=10000, output=1000))
    guard.release(hold, refused_status=400)
    guard.settle(hold, Receipt("r", cost=D("0.02")))
    assert spent(guard) == D("0.02")


# nothing is written after 24 hours: an open hold keeps counting at its full amount

def test_an_open_hold_counts_at_its_full_amount_for_as_long_as_it_is_open():
    guard, clock = make()
    hold = guard.book(neon())
    clock.advance(days=6)
    assert spent(guard) == FULL and doc(guard)["holds"][hold.id]["status"] == "open"


def test_no_provider_has_a_sub_limit_in_the_guard():
    guard, clock = make('{"month":30,"day":5,"tests_month":10}')
    for day in range(30):
        assert isinstance(guard.book(Call(APIFY, "edition", ceiling_usd=D("0.2"))), Hold)  # 6 USD in all
        if day % 20 == 19:
            clock.advance(days=1)
    booked = 0
    for _ in range(2):
        clock.advance(days=1)
        booked += sum(isinstance(guard.book(Call(BFL, "edition", units=1, key=KEY)), Hold) for _ in range(40))
    assert booked == 80  # 5.60 USD of one provider in a month


# the price page is not an input

def test_a_call_is_booked_at_the_catalogue_rate():
    guard, _ = make()
    assert guard.book(neon(text=50000, output=0)).amount == D("0.15")


# an edition call is refused only for money, limits, the ledger or an unknown model

@pytest.mark.parametrize("call", [
    Call(FLASH, "edition", input_tokens={"text": 65537}, max_output_tokens=1, key=KEY),
    Call(FLASH, "edition", input_tokens={"text": 1}, max_output_tokens=1501, key=KEY),
    Call(FLASH, "edition", input_tokens={"text": 1}, images=10, max_output_tokens=1, key=KEY),
    Call(FLASH, "edition", input_tokens={"text": 1}, input_bytes=2_000_001, max_output_tokens=1, key=KEY),
    Call(FLASH, "edition", input_tokens={"text": 1}, max_output_tokens=1, thinking_level="xhigh", key=KEY),
    Call(FLASH, "edition", input_tokens={"audio": 10}, max_output_tokens=1, key=KEY),
    Call(FLASH, "edition", input_tokens={"text": -1}, max_output_tokens=1, key=KEY),
    Call(FLASH, "edition", input_tokens={"text": 1.5}, max_output_tokens=1, key=KEY),
    Call(FLASH, "edition", key=KEY),
    Call(APIFY, "edition"),
    Call(APIFY, "edition", ceiling_usd=D("0.21")),
    Call(APIFY, "edition", ceiling_usd=D("NaN")),
    Call(BFL, "edition", units=2, key=KEY),
    Call(BFL, "edition", input_tokens={"text": 5}, key=KEY),
])
def test_a_call_outside_the_catalogue_is_booked_and_reported_not_refused(call):
    guard, _ = make()
    hold = guard.book(call)
    assert isinstance(hold, Hold) and hold.amount > 0 and hold.alerts
    assert spent(guard) == hold.amount


def test_a_call_that_cannot_be_priced_is_booked_at_the_operations_highest_cost():
    guard, _ = make()
    assert guard.book(Call(FLASH, "edition", key=KEY)).amount == D("0.109554")
    assert guard.book(Call(APIFY, "edition")).amount == D("0.20")
    assert guard.book(Call(FLASH, "edition", input_tokens={"audio": 10}, max_output_tokens=1, key=KEY)).amount == (
        D("0.000015") + D("0.0000075"))  # an audio rate the table lacks is priced at the dearest input rate


def test_an_edition_call_is_never_stopped_by_what_only_limits_tests():
    guard, _ = make('{"month":30,"day":5,"tests_month":0.01}')
    for _ in range(10):
        assert isinstance(guard.book(neon()), Hold)  # 2.87 booked: inside the last 2 USD of the day for a test
    assert isinstance(guard.book(neon()), Hold)
    first = guard.book(small(kind="test"))
    assert guard.settle(first, Receipt("r", cost=D("1"))).alerts  # a cost above the hold stops tests of that operation
    assert isinstance(guard.book(small()), Hold)


@pytest.mark.parametrize("limits, reason", [
    ('{"month":30,"day":0.5,"tests_month":10}', "day_limit"), ('{"month":0.5,"day":0.5,"tests_month":10}', "month_limit")])
def test_money_refuses_an_edition_call(limits, reason):
    guard, _ = make(limits)
    assert isinstance(guard.book(neon()), Hold)
    refused = guard.book(neon())
    assert isinstance(refused, Refusal) and refused.reason == reason


def test_limits_that_cannot_be_read_refuse_every_call_without_touching_the_ledger():
    for text in (None, "", "{}", '{"month":0,"day":5,"tests_month":10}', "not json"):
        guard, _ = make(limits=text)
        refused = guard.book(neon())
        assert isinstance(refused, Refusal) and refused.reason == "limits_invalid" and refused.detail
        assert guard.store.writes == 0 and guard.store.read("2026-12") is None


def test_a_model_that_is_not_in_the_table_cannot_be_paid_for():
    guard, _ = make()
    refused = guard.book(Call("generate_content:gemini-9-unlisted", "edition", input_tokens={"text": 1}))
    assert isinstance(refused, Refusal) and refused.reason == "unknown_operation"
    assert guard.store.read("2026-12") is None


def test_a_ledger_that_cannot_be_read_or_written_refuses_the_call():
    guard, _ = make()
    guard.store.unreadable = True
    assert guard.book(neon()).reason == "ledger_unreadable"
    guard.store.unreadable = False
    guard.store.faults = ["refused"]
    assert guard.book(neon()).reason == "ledger_unreadable"
    assert guard.store.read("2026-12") is None


def test_a_record_that_cannot_be_read_refuses_the_call():
    guard, _ = make()
    guard.book(neon())
    guard.store.docs["2026-12"] = ({"month": "2026-12", "holds": {"x": {"status": "open", "hold": "not money"}}}, 9)
    assert guard.book(neon()).reason == "ledger_unreadable"


def test_a_write_of_unknown_outcome_that_landed_is_found_by_reading_back_not_written_twice():
    guard, _ = make()
    guard.store.faults = ["unknown_landed"]
    hold = guard.book(neon())
    assert isinstance(hold, Hold) and guard.store.writes == 1 and list(doc(guard)["holds"]) == [hold.id]


def test_a_write_of_unknown_outcome_that_did_not_land_refuses_and_is_not_repeated():
    guard, _ = make()
    guard.store.faults = ["unknown_lost"]
    assert guard.book(neon()).reason == "ledger_unreadable"
    assert guard.store.writes == 1


# the kind has no default

def test_the_kind_of_call_has_no_default():
    with pytest.raises(TypeError):
        Call(NEON)


def test_a_kind_that_is_neither_edition_nor_test_is_treated_as_a_test_and_reported():
    guard, _ = make()
    hold = guard.book(neon("party"))
    assert doc(guard)["holds"][hold.id]["kind"] == "test" and hold.alerts


# the limits

def test_the_day_limit_refuses_until_the_utc_day_turns():
    guard, clock = make('{"month":30,"day":0.5,"tests_month":10}')
    assert isinstance(guard.book(neon()), Hold)
    assert guard.book(neon()).reason == "day_limit"
    clock.now = datetime(2026, 12, 17, 23, 59, 59, tzinfo=UTC)
    assert guard.book(neon()).reason == "day_limit"
    clock.advance(seconds=1)
    assert isinstance(guard.book(neon()), Hold)


def test_the_month_ceiling_stops_spending_until_the_first():
    guard, clock = make('{"month":0.6,"day":0.5,"tests_month":10}')
    assert isinstance(guard.book(neon()), Hold)
    clock.advance(days=1)
    assert isinstance(guard.book(neon()), Hold)
    clock.advance(days=1)
    assert guard.book(neon()).reason == "month_limit"
    clock.now = datetime(2027, 1, 1, tzinfo=UTC)
    assert isinstance(guard.book(neon()), Hold)


def test_a_test_never_uses_the_last_two_dollars_of_a_day():
    guard, _ = make()
    for _ in range(10):
        assert isinstance(guard.book(neon()), Hold)  # 2.86608 booked today
    assert guard.book(neon("test")).reason == "test_reserve"
    assert isinstance(guard.book(neon("test", text=1000, output=1000)), Hold)  # 0.018 still fits under 3 USD
    assert isinstance(guard.book(neon()), Hold)  # the edition may use the reserve


def test_tests_share_a_monthly_budget_that_editions_do_not_use():
    guard, clock = make('{"month":30,"day":5,"tests_month":0.5}')
    assert isinstance(guard.book(neon("test")), Hold)
    assert guard.book(neon("test")).reason == "tests_share"
    assert isinstance(guard.book(neon()), Hold)
    clock.advance(days=1)
    assert guard.book(neon("test")).reason == "tests_share"


def test_a_limit_above_the_code_maximum_is_booked_at_the_lowered_value_and_reported():
    guard, _ = make('{"month":300,"day":50,"tests_month":10,"colour":1}')
    hold = guard.book(neon())
    assert len(hold.alerts) == 3
    for _ in range(17):
        guard.book(neon())  # 5.16 would be reached at the code maximum of 5 USD a day, not at 50
    assert guard.book(neon()).reason == "day_limit" and spent(guard) <= D(5)


# a cost above the hold stops tests of that operation, never an edition call

def test_a_cost_above_the_hold_is_booked_in_full_and_stops_tests_of_that_operation_for_the_day():
    guard, clock = make()
    hold = guard.book(neon(text=10000, output=1000))
    settled = guard.settle(hold, Receipt("r", cost=D("0.05")))
    assert settled.cost == D("0.05") and settled.alerts and spent(guard) == D("0.05")
    assert guard.book(neon("test", text=1, output=1)).reason == "test_stopped_today"
    assert isinstance(guard.book(small(kind="test")), Hold)  # another operation
    assert isinstance(guard.book(neon("edition", text=1, output=1)), Hold)  # never an edition call
    clock.advance(days=1)
    assert isinstance(guard.book(neon("test", text=1, output=1)), Hold)


# a changed key alerts and stops nothing

def test_only_a_short_hash_of_a_key_is_stored():
    guard, _ = make()
    guard.book(neon())
    keys = doc(guard)["keys"]
    assert keys["gemini"] == fingerprint(KEY) and len(keys["gemini"]) == 16 and KEY not in str(doc(guard))
    assert fingerprint(" key-1 ") == fingerprint(KEY) and fingerprint("") is None and fingerprint(None) is None


def test_a_changed_key_is_reported_once_and_stops_nothing():
    guard, _ = make()
    assert guard.book(neon()).alerts == ()
    changed = guard.book(replace(neon(), key="key-2"))
    assert isinstance(changed, Hold) and any("gemini" in alert for alert in changed.alerts)
    assert guard.book(replace(neon(), key="key-2")).alerts == ()
    assert guard.book(Call(BFL, "edition", units=1, key="other-provider-key")).alerts == ()
    assert guard.book(neon()).alerts  # going back is a change too


# adding a model

def test_adding_a_model_is_one_catalogue_entry_and_one_test():
    """A made-up model with audio input, added to a copy of the table, is booked and settled by the same guard."""
    made_up = Operation("gemini", "generate_content:gemini-9-future",
                        input_rates=(("text", D("2.00")), ("image", D("2.00")), ("audio", D("4.00"))),
                        output_rate=D("10.00"), max_cost=D("0.40"), max_input_tokens=50_000, max_output_tokens=2000,
                        max_input_bytes=1_000_000, thinking_levels=("low",))
    table = replace(CATALOGUE, operations=CATALOGUE.operations + (made_up,))
    call = Call(made_up.name, "edition", input_tokens={"text": 1000, "audio": 6000}, max_output_tokens=500,
                thinking_level="low", key=KEY)
    plain, _ = make()
    assert plain.book(call).reason == "unknown_operation"
    guard, _ = make(catalogue=table)
    hold = guard.book(call)
    assert hold.amount == D("0.002") + D("0.024") + D("0.005") == D("0.031") and hold.alerts == ()
    settled = guard.settle(hold, Receipt("r", input_tokens={"text": 1000, "audio": 6000}, output_tokens=400))
    assert settled.cost == D("0.030")
    assert len(CATALOGUE.operations) == len(plain.catalogue.operations) == 7  # the live table is untouched


# calls at the same moment

def test_two_calls_at_the_same_moment_cannot_both_take_the_last_room():
    store = MemoryStore()
    first, clock = make('{"month":30,"day":0.5,"tests_month":10}', store=store)
    second, _ = make('{"month":30,"day":0.5,"tests_month":10}', store=store, clock=clock)
    results = []
    store.on_write = lambda: results.append(second.book(neon()))
    results.append(first.book(neon()))
    assert sorted(type(item).__name__ for item in results) == ["Hold", "Refusal"]
    assert [item.reason for item in results if isinstance(item, Refusal)] == ["day_limit"]
    assert len(doc(first)["holds"]) == 1 and spent(first) == FULL


class Racing(MemoryStore):
    """Every thread reads the document before any of them writes, so all but one must collide."""

    def __init__(self, threads):
        super().__init__()
        self.gate, self.seen, self.armed = threading.Barrier(threads), threading.local(), True

    def read(self, doc_id):
        found = super().read(doc_id)
        if self.armed and not getattr(self.seen, "gone", False):
            self.seen.gone = True
            self.gate.wait(timeout=10)
        return found


def run_together(guard, calls):
    results = [None] * len(calls)

    def work(index):
        results[index] = guard.book(calls[index])
    threads = [threading.Thread(target=work, args=(index,)) for index in range(len(calls))]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
    guard.store.armed = False
    return results


def test_five_bookings_at_the_same_moment_all_land_once():
    """The edition books up to five paid calls at once: three FLUX images, an art director call and the main flow."""
    guard, _ = make(store=Racing(5))
    results = run_together(guard, [neon(text=1000 + n, output=0) for n in range(5)])
    assert all(isinstance(item, Hold) for item in results)
    assert len({item.id for item in results}) == 5 and len(doc(guard)["holds"]) == 5
    assert spent(guard) == sum(item.amount for item in results) and guard.store.writes >= 5 + 4  # four collided at least once


def test_bookings_at_the_same_moment_share_the_last_room_without_overbooking():
    guard, _ = make('{"month":30,"day":1,"tests_month":10}', store=Racing(5))
    results = run_together(guard, [neon() for _ in range(5)])
    booked = [item for item in results if isinstance(item, Hold)]
    assert len(booked) == 3 and [item.reason for item in results if isinstance(item, Refusal)] == ["day_limit"] * 2
    assert spent(guard) == 3 * FULL


# holds that stay open across a boundary

def test_a_hold_open_over_midnight_counts_on_the_day_it_started_and_settles_there():
    guard, clock = make('{"month":30,"day":0.5,"tests_month":10}')
    clock.now = datetime(2026, 12, 17, 23, 50, tzinfo=UTC)
    hold = guard.book(neon())
    clock.advance(minutes=20)  # 00:10 UTC on the 18th
    assert isinstance(guard.book(neon()), Hold)  # the new day has its own room
    guard.settle(hold, Receipt("r", cost=D("0.1")))
    assert doc(guard)["holds"][hold.id]["day"] == "2026-12-17" and spent(guard) == D("0.1") + FULL
    assert guard.book(neon()).reason == "day_limit"


@pytest.mark.parametrize("start, month, next_month", [
    (datetime(2026, 12, 31, 23, 50, tzinfo=UTC), "2026-12", "2027-01"),
    (datetime(2027, 1, 31, 23, 50, tzinfo=UTC), "2027-01", "2027-02"),
    (datetime(2028, 2, 29, 23, 50, tzinfo=UTC), "2028-02", "2028-03"),
])
def test_a_hold_open_over_a_month_end_settles_in_the_month_it_started(start, month, next_month):
    guard, clock = make('{"month":1,"day":1,"tests_month":10}', clock=Clock(start))
    hold = guard.book(neon())
    assert hold.month == month
    clock.advance(minutes=20)
    assert isinstance(guard.book(neon()), Hold)  # the new month starts empty, so its ceiling is untouched
    guard.settle(hold, Receipt("r", cost=D("0.2")))
    assert spent(guard, month) == D("0.2") and spent(guard, next_month) == FULL
    assert list(doc(guard, month)["holds"]) == [hold.id]


def test_the_guard_names_no_provider_or_model():
    for name in ("guard.py", "calls.py", "pricing.py"):
        source = (Path(__file__).resolve().parents[1] / "src" / "spend" / name).read_text().lower()
        for word in ("gemini", "neon", "hydrogen", "flash", "bfl", "apify", "flux", "embedding", "music"):
            assert word not in source, (name, word)
