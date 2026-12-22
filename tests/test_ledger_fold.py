"""A month of the spend ledger in its folded form: the same ledger, smaller, and refused by whoever cannot read it.

Synthetic ledgers only; no provider call and no cloud.
"""
import copy
from datetime import datetime, timezone
from decimal import Decimal
from types import SimpleNamespace

import pytest

from scripts import neon_listens, settle_unanswered_holds as settle
from src import state_store as state
from src.sound import limits
from src.spend import ledger_fold, shadow
from src.spend.ledger_fold import FIELD, FOLDED, LedgerUnreadable, fold, unfold
from src.zeitgeist import automatic_spend as auto, spend_guard as spend
from tests import test_apify_hold_reconcile as apify, test_automatic_spend_runtime as months, test_settle_unanswered_holds as booking
from tests import test_book_submitted_gemini_holds as gemini_booking
from tests.test_automatic_guard import budget, client, generate
from tests.test_automatic_spend import NOW
from tests.test_director_admission_probe import probe
from tests.test_ledger_conflict_transport import LedgerWire

TURN = datetime(2026, 12, 1, 8, 47, tzinfo=timezone.utc)
OP = "generate_content:gemini-3.8-flash"


def settled(**changes):
    return {"provider": "gemini", "operation": OP, "max_gross_usd": "0.05", "actual_gross_usd": "0.0125", "status": "settled",
            "created_at": "2026-10-30T09:00:00+00:00", "request_sha256": "d" * 64, "provider_request_id": "answer-1",
            "billing_reference": "provider_usage_v1:" + "b" * 64, "request_context": {"max_output_tokens": 4000}, **changes}


def opened(**changes):
    return {name: value for name, value in settled(status="reserved", **changes).items() if name != "actual_gross_usd"}


def ledger(**holds):
    return {"schema_version": 3, "month": "2026-10", "cash_spent_before_ledger_usd": "0", "providers": {"gemini": {"credit_baseline_usd": "0"}},
            "reservations": holds or {"a": settled(), "b": opened(), "c": settled(actual_gross_usd="0.02")}}


def through_the_store(document):
    return {name: state._firestore_value_to_py(state._py_to_firestore_value(value)) for name, value in document.items()}


def both_forms(document):
    return [document, fold(document)]


# The form itself.

def test_a_folded_month_is_the_same_ledger_again():
    tolerated = settled(actual_gross_usd="0.06", overrun_tolerated={"schema_version": 1, "overrun_usd": "0.01"}, usage_receipt={"n": [1, 2.5, None, True]})
    plain = ledger(a=settled(), open=opened(), over=tolerated, frozen=settled(reconciliation_required=True, reconciliation_reasons=["überzogen"]),
                   photo=settled(provider="bfl", actual_gross_usd="0.07"), none=settled(actual_gross_usd="0"))
    before = copy.deepcopy(plain)
    stored = fold(plain)
    assert plain == before and stored["schema_version"] == FOLDED and stored["reservations"] == {"open": opened()}
    assert stored[FIELD]["count"] == 5 and stored[FIELD]["actual_gross_usd"] == {"bfl": "0.07", "gemini": "0.0850"}
    read = unfold(through_the_store(stored))
    assert read == plain and auto.digest(read) == auto.digest(plain)
    assert type(read["reservations"]["over"]["usage_receipt"]["n"][1]) is float


@pytest.mark.parametrize("record", [
    opened(), settled(status="released"), settled(status="a word nobody knows"), settled(actual_gross_usd=None),
    settled(actual_gross_usd="NaN"), settled(actual_gross_usd="much"), settled(raw=b"bytes"), settled(provider=None), "no record",
    {name: value for name, value in settled().items() if name != "actual_gross_usd"},
])
def test_whatever_is_not_settled_with_an_amount_stays_in_plain_form(record):
    stored = fold(ledger(a=settled(), odd=record))
    assert stored["reservations"] == {"odd": record} and stored[FIELD]["count"] == 1
    assert unfold(stored) == ledger(a=settled(), odd=record)


def test_a_month_without_holds_folds_and_stays_folded():
    stored = fold({**ledger(), "reservations": {}})
    assert ledger_fold.is_folded(stored) and unfold(stored)["reservations"] == {}


@pytest.mark.parametrize("damage", [
    lambda kept: kept.update(count=1), lambda kept: kept.update(sha256="0" * 64), lambda kept: kept.update(actual_gross_usd={"gemini": "0"}),
    lambda kept: kept.update(zlib_json=kept["zlib_json"][:-3]), lambda kept: kept.update(zlib_json=b"nothing"), lambda kept: kept.pop("zlib_json"),
    lambda kept: kept.update(zlib_json="text"), lambda kept: kept.clear(),
    lambda kept: kept.update(zlib_json=fold(ledger(a=settled(), c=settled(actual_gross_usd="0.01")))[FIELD]["zlib_json"]),
])
def test_a_damaged_month_is_refused(damage):
    stored = fold(ledger())
    damage(stored[FIELD])
    with pytest.raises(LedgerUnreadable):
        unfold(stored)


def test_a_month_that_holds_a_hold_twice_or_both_forms_is_refused():
    stored = fold(ledger())
    stored["reservations"]["a"] = settled()
    with pytest.raises(LedgerUnreadable):
        unfold(stored)
    with pytest.raises(LedgerUnreadable):
        unfold({**ledger(), FIELD: fold(ledger())[FIELD]})
    for document in (fold(ledger()), {**ledger(), "schema_version": 2}, {**ledger(), FIELD: None}, {"schema_version": 3}):
        with pytest.raises(LedgerUnreadable):
            fold(document)


def test_a_month_of_real_holds_takes_a_quarter_of_the_room(monkeypatch):
    plain, _policy, _observation = months.month_of_holds(monkeypatch, 500, TURN)

    def entries(value):
        return 1 + sum(map(entries, value.values())) if isinstance(value, dict) else 1
    stored = fold(plain)
    assert months.firestore_document_size("2026-11", stored) * 4 < months.firestore_document_size("2026-11", plain)
    assert 2 * entries(stored) < 1000 < 20_000 < 2 * entries(plain)


# Code that cannot unfold: both guards, the refresh and the turn of the month.

@pytest.mark.parametrize("version", [FOLDED, FOLDED + 1, "3", None])
def test_both_guards_refuse_a_version_they_do_not_know(version):
    guard = budget()
    api, calls = client(guard)
    document = fold(guard.ledger.document) if version == FOLDED else {**guard.ledger.document, "schema_version": version}
    guard.ledger.document = document  # this ledger hands it out as it is stored, as code from before the folding does
    with pytest.raises(spend.SpendBlocked, match="automatic accounting epoch"):
        generate(api)
    plain = spend.BudgetGuard(guard.ledger, lambda: NOW, credential_fingerprints={"gemini": "a" * 16}, require_credential_binding=True)
    with pytest.raises(spend.SpendBlocked, match="credential-bound budget epoch"):
        plain.reserve("gemini", OP, ".01")
    assert not calls and guard.ledger.document == document


@pytest.mark.parametrize("now", [NOW, datetime(2026, 11, 1, 0, 1, tzinfo=timezone.utc)])
def test_the_refresh_and_the_turn_of_the_month_refuse_a_version_they_do_not_know(monkeypatch, now):
    wire, sha, observe, _ = months.setup(monkeypatch, now)
    wire.docs["2026-10"]["schema_version"] = FOLDED + 1
    with pytest.raises(spend.SpendBlocked):
        months.run(wire, sha, observe, now)
    assert not wire.posts and wire.observations == 0


# Paid calls on the stored month.

class Wire(LedgerWire):
    """The real ledger client in front of a pretended store that holds the month in one of the two forms."""

    def __init__(self, monkeypatch, folded, replies=(), meanwhile=None):
        super().__init__(monkeypatch, replies)
        self.guard = budget()
        month = self.guard.ledger.document
        month["reservations"] = {"a": settled(), "b": opened(provider_request_id="answer-2")}
        self.doc, self.guard.ledger = fold(month) if folded else month, self.ledger
        self.meanwhile = meanwhile

    def handle(self, request):
        if request.method == "PATCH" and self.meanwhile:
            self.methods.append("CONFLICT")
            change, self.meanwhile = self.meanwhile, None
            self.doc, self.revision = change(self.doc), self.revision + 1
            return spend.httpx.Response(409, json={"error": {"status": "ABORTED"}})
        return super().handle(request)

    @property
    def holds(self):
        return unfold(self.doc)["reservations"]


@pytest.mark.parametrize("folded", [False, True])
def test_a_paid_call_is_held_and_settled_in_the_form_that_was_found(monkeypatch, folded):
    wire = Wire(monkeypatch, folded)
    api, calls = client(wire.guard)
    generate(api)
    (new,) = wire.holds.keys() - {"a", "b"}
    assert len(calls) == 1 and wire.holds[new]["status"] == "settled" and Decimal(wire.holds[new]["actual_gross_usd"]) > 0
    assert (wire.holds["a"], wire.holds["b"]) == (settled(), opened(provider_request_id="answer-2"))
    assert ledger_fold.is_folded(wire.doc) is folded
    if folded:
        assert set(wire.doc["reservations"]) == {"b"} and wire.doc[FIELD]["count"] == 2
    exposure = Decimal("0.0125") + Decimal("0.05") + Decimal(wire.holds[new]["actual_gross_usd"])
    assert Decimal(wire.guard.snapshot()["cash_exposure_usd"]) == exposure


def test_a_call_without_an_answer_stays_open_and_counts_in_full(monkeypatch):
    wire = Wire(monkeypatch, True)
    api, _calls = client(wire.guard, failure=TimeoutError())
    with pytest.raises(TimeoutError):
        generate(api)
    (new,) = wire.doc["reservations"].keys() - {"b"}
    record = wire.doc["reservations"][new]
    assert record["status"] == "reserved" and wire.doc[FIELD]["count"] == 1
    assert Decimal(wire.guard.snapshot()["cash_exposure_usd"]) == Decimal("0.0625") + Decimal(record["max_gross_usd"])


def test_settled_holds_still_count_against_the_ceiling(monkeypatch):
    wire = Wire(monkeypatch, True)
    month = unfold(wire.doc)
    month["reservations"]["a"] = settled(max_gross_usd="2.45", actual_gross_usd="2.45")
    wire.doc = fold(month)
    api, calls = client(wire.guard)
    with pytest.raises(spend.SpendBlocked, match="cash ceiling"):
        generate(api)
    assert not calls and wire.doc == fold(month)


@pytest.mark.parametrize("folded", [False, True])
def test_a_late_receipt_for_a_settled_hold_is_judged_as_in_the_plain_form(monkeypatch, folded):
    wire = Wire(monkeypatch, folded)
    api, _calls = client(wire.guard)
    generate(api)
    (new,) = wire.holds.keys() - {"a", "b"}
    before, receipt = wire.holds, wire.holds[new]["usage_receipt"]

    def admit(**changes):
        def change(document):
            after = auto.admit_usage_receipt(document, wire.guard.automatic_policy, {**receipt, **changes},
                                             expected_policy_sha=wire.guard.expected_policy_sha, now=NOW)
            document.clear()
            document.update(after)
        wire.ledger.mutate(change)
    admit()  # the same again
    assert wire.holds == before
    admit(accounted_gross_usd="0.04")  # one that disagrees
    record = wire.holds[new]
    assert record["actual_gross_usd"] == "0.04" and record["usage_receipt_conflict"]["first_receipt"] == receipt
    assert unfold(wire.doc)["reconciliation_required"] is True and ledger_fold.is_folded(wire.doc) is folded
    taken = {**receipt, "reservation_id": "b", "request_sha256": "d" * 64}
    month = unfold(wire.doc)
    month["reservations"]["b"].update(provider_request_id=receipt["provider_request_id"], created_at=NOW.isoformat())
    with pytest.raises(spend.SpendBlocked, match="already belongs to another reservation"):
        auto.admit_usage_receipt(month, wire.guard.automatic_policy, taken, expected_policy_sha=wire.guard.expected_policy_sha, now=NOW)


# Two writers at once, and a store that refuses or does not answer.

def add_a_hold(document):
    month = unfold(document)
    month["reservations"]["other-writer"] = settled(provider_request_id="answer-3")
    return fold(month)


@pytest.mark.parametrize("folded,meanwhile,ends_folded", [(True, add_a_hold, True), (False, fold, True), (True, unfold, False)])
def test_another_writer_between_reading_and_writing_is_never_lost(monkeypatch, folded, meanwhile, ends_folded):
    wire = Wire(monkeypatch, folded, meanwhile=meanwhile)
    name, _cap = wire.guard.reserve("gemini", OP, ".01")
    assert wire.methods == ["GET", "CONFLICT", "GET", "PATCH"] and ledger_fold.is_folded(wire.doc) is ends_folded
    assert set(wire.holds) == {"a", "b", name} | ({"other-writer"} if meanwhile is add_a_hold else set())


def test_a_damaged_month_starts_no_paid_call(monkeypatch):
    wire = Wire(monkeypatch, True)
    wire.doc[FIELD]["sha256"] = "0" * 64
    before = copy.deepcopy(wire.doc)
    api, calls = client(wire.guard)
    with pytest.raises(spend.SpendBlocked) as stop:
        generate(api)
    assert stop.value.public_diagnostics["code"] == "shared-ledger-unavailable"
    assert stop.value.public_diagnostics["error_type"] == "LedgerUnreadable"
    assert not calls and wire.doc == before and "PATCH" not in wire.methods


@pytest.mark.parametrize("start,folded", [(False, True), (True, False)])
def test_the_form_changes_only_when_asked_and_the_other_one_is_gone(monkeypatch, start, folded):
    wire = Wire(monkeypatch, start)
    before = unfold(wire.doc)
    wire.ledger.mutate(lambda document: None, folded=folded)
    assert ledger_fold.is_folded(wire.doc) is folded and (FIELD in wire.doc) is folded and unfold(wire.doc) == before


@pytest.mark.parametrize("reply,kept", [((400, "INVALID_ARGUMENT"), True), ((503, "UNAVAILABLE"), True), ("lost", False)])
def test_a_fold_that_is_refused_or_gets_no_answer_leaves_one_readable_month(monkeypatch, reply, kept):
    wire = Wire(monkeypatch, False, [reply])
    before = copy.deepcopy(wire.doc)
    with pytest.raises(spend.SpendBlocked):
        wire.ledger.mutate(lambda document: None, folded=True)
    assert wire.methods == ["GET", "PATCH"] and (wire.doc == before) is kept and unfold(wire.doc) == before
    assert ledger_fold.is_folded(wire.doc) is not kept


# The private store: the nightly refresh and the turn of the month.

def test_the_refresh_gives_the_same_month_in_both_forms(monkeypatch):
    ends = []
    for folded in (False, True):
        wire, sha, observe, _ = months.setup(monkeypatch)
        wire.docs["2026-10"]["reservations"] = {"a": settled(), "b": opened()}
        wire.docs["2026-10"] = both_forms(wire.docs["2026-10"])[folded]
        assert months.run(wire, sha, observe).status == "refreshed"
        assert ledger_fold.is_folded(wire.docs["2026-10"]) is folded
        ends.append(unfold(wire.docs["2026-10"]))
    assert ends[0] == ends[1] and set(ends[0]["reservations"]) == {"a", "b"}


def test_a_damaged_month_stops_the_refresh_before_any_request(monkeypatch):
    wire, sha, observe, _ = months.setup(monkeypatch)
    wire.docs["2026-10"] = fold(wire.docs["2026-10"])
    wire.docs["2026-10"][FIELD]["count"] = 7
    with pytest.raises(spend.SpendBlocked):
        months.run(wire, sha, observe)
    assert not wire.posts and wire.observations == 0


@pytest.mark.parametrize("lost", [None, 2])
def test_the_turn_of_the_month_keeps_the_form_and_carries_the_open_holds(monkeypatch, lost):
    now, ends = datetime(2026, 11, 1, 0, 1, tzinfo=timezone.utc), []
    for folded in (False, True):
        wire, sha, observe, _ = months.setup(monkeypatch, now)
        wire.docs["2026-10"]["reservations"] = {"a": settled(), "b": opened()}
        wire.docs["2026-10"] = both_forms(wire.docs["2026-10"])[folded]
        wire.unknown_post = lost
        assert months.run(wire, sha, observe, now).status == "handed_off"
        old, new = wire.docs["2026-10"], wire.docs["2026-11"]
        assert ledger_fold.is_folded(old) is folded and ledger_fold.is_folded(new) is folded
        assert unfold(old)["closed_for_rollover"] is True and unfold(old)["reservations"] == {"a": settled(), "b": opened()}
        assert set(new["reservations"]) == {"b"} and new["reservations"]["b"]["carried_from_month"] == "2026-10"
        ends.append(({**unfold(old), "automatic_handoff_id": None}, {**unfold(new), "automatic_handoff_id": None}))
        assert months.run(wire, sha, observe, now).status == "refreshed" and ledger_fold.is_folded(wire.docs["2026-11"]) is folded
    assert ends[0] == ends[1]


def test_a_full_month_opens_no_new_one_and_the_same_month_folded_does(monkeypatch):
    plain, policy, observation = months.month_of_holds(monkeypatch, 900, TURN)
    sha = auto.digest(policy)
    assert months.firestore_document_size("2026-11", plain) > months.FIRESTORE_DOCUMENT_LIMIT
    for document, opens in zip(both_forms(plain), (False, True)):
        wire = months.SizeLimitedWire(monkeypatch, {"policy_" + sha: policy, "2026-11": document})

        def turn():
            return months.run(wire, sha, lambda policy_copy, now: copy.deepcopy(observation), TURN).status
        if opens:
            assert turn() == "handed_off" and unfold(wire.docs["2026-11"])["reservations"] == plain["reservations"]
        else:
            with pytest.raises(RuntimeError):
                turn()
        assert ("2026-12" in wire.docs) is opens


# Everybody else who reads the holds.

def test_the_replay_of_the_new_guard_finds_the_settled_holds():
    month = ledger(a=settled(execution_owner="github-7-1"), b=opened(execution_owner="github-7-1"), c=settled(execution_owner="github-8-1"))
    for document in both_forms(month):
        reader = SimpleNamespace(get_document=lambda _collection, name: SimpleNamespace(exists=name == "2026-10", to_dict=lambda: document))
        assert shadow.own_holds(reader, "github-7-1", NOW) == {name: month["reservations"][name] for name in "ab"}


def test_the_admission_probe_reads_a_folded_month(monkeypatch):
    name = f"projects/{probe.PROJECT}/databases/{probe.DATABASE}/documents/spend_control/2026-10"
    body = {"name": name, "fields": {key: state._py_to_firestore_value(value) for key, value in fold(ledger()).items()}}
    original = probe.httpx.Client
    monkeypatch.setattr(probe.httpx, "Client", lambda **options: original(
        transport=probe.httpx.MockTransport(lambda request: probe.httpx.Response(200, json=body)), **options))
    monkeypatch.setattr(state._FirestoreRestClient, "_resolve_token", lambda self: "synthetic")
    assert probe._read_shared_ledger({"GCP_PROJECT_ID": probe.PROJECT, "FIRESTORE_DATABASE_ID": probe.DATABASE}, NOW) == ledger()


def test_the_limits_of_the_music_see_the_settled_holds(monkeypatch):
    wire = Wire(monkeypatch, True)
    assert limits.reservation_ids(wire.guard) == {"a", "b"}
    assert limits.holds_clean(wire.guard, ["d" * 64], frozenset({"b"}))
    wire.ledger.mutate(lambda document: document["reservations"]["a"].update(actual_gross_usd="0.06"))
    assert not limits.holds_clean(wire.guard, ["d" * 64], frozenset({"b"}))


def test_the_listening_questions_book_a_settled_hold(monkeypatch):
    wire = Wire(monkeypatch, True)
    purse = SimpleNamespace(spent=Decimal("0.05"), last=Decimal("0.05"))
    store = SimpleNamespace(load_run_record=lambda name: None)
    assert neon_listens.book(wire.guard, "d" * 64, purse, store, "day:1:pick", {"b"}) is True
    assert purse.spent == purse.last == Decimal("0.0125")


def test_holds_without_an_answer_are_booked_into_a_folded_month(monkeypatch):
    wire, sha, _ledger, _policy = booking.setup(monkeypatch)
    plain = booking.run(wire, sha)
    wire.docs[booking.MONTH] = fold(wire.docs[booking.MONTH])
    planned = booking.run(wire, sha)
    assert planned == plain
    assert booking.run(wire, sha, apply=True, expected_plan_sha=planned["plan_sha256"])["mode"] == "applied"
    stored = wire.docs[booking.MONTH]
    assert ledger_fold.is_folded(stored) and stored["reservations"] == {} and stored[FIELD]["count"] == 4
    assert booking.run(wire, sha)["mode"] == "already_booked" and settle.receipt_id(booking.MONTH) in wire.docs


def test_submitted_gemini_holds_are_booked_into_a_folded_month(monkeypatch):
    wire, sha, _ledger, _policy = gemini_booking.setup(monkeypatch)
    plain = gemini_booking.run(wire, sha)
    wire.docs[gemini_booking.MONTH] = fold(wire.docs[gemini_booking.MONTH])
    planned = gemini_booking.run(wire, sha)
    assert planned == plain
    assert gemini_booking.run(wire, sha, apply=True, plan_digest=planned["plan_sha256"])["mode"] == "applied"
    stored = wire.docs[gemini_booking.MONTH]
    assert ledger_fold.is_folded(stored) and set(stored["reservations"]) == {"never-sent"} and stored[FIELD]["count"] == 3
    again = gemini_booking.run(wire, sha, apply=True, plan_digest=planned["plan_sha256"])
    assert again["mode"] == "already_booked" and planned["receipt_id"] in wire.docs


def test_a_stale_apify_hold_is_settled_in_a_folded_month(monkeypatch):
    wire, sha, _ledger, _policy = apify.setup(monkeypatch)
    wire.docs["2026-11"] = fold(wire.docs["2026-11"])
    result = apify.hold.reconcile(wire.store, sha, fetch_run=apify.stable(), reader_fingerprint=apify.NEW_TOKEN, apply=True, now=apify.NOW)
    stored = wire.docs["2026-11"]
    assert result["status"] == "applied_or_reconciled" and ledger_fold.is_folded(stored) and stored["reservations"] == {}
    assert unfold(stored)["reservations"][apify.hold.RESERVATION_ID]["actual_gross_usd"] == "0.0034"



def _folded_by_hand(holds, sums):
    import hashlib, json, zlib
    text = json.dumps(holds, sort_keys=True, separators=(",", ":")).encode()
    return {**ledger(), "schema_version": FOLDED, "reservations": {},
            FIELD: {"count": len(holds), "actual_gross_usd": sums, "sha256": hashlib.sha256(text).hexdigest(), "zlib_json": zlib.compress(text, 9)}}


def test_a_month_that_would_unpack_to_more_than_its_bound_is_unreadable(monkeypatch):
    import zlib
    monkeypatch.setattr(ledger_fold, "TEXT_LIMIT", 1_000)
    month = fold(ledger(**{"s%03d" % number: settled(provider_request_id="s%03d" % number) for number in range(40)}))
    assert len(zlib.decompress(month[FIELD]["zlib_json"])) > 1_000
    with pytest.raises(LedgerUnreadable):
        unfold(month)


def test_amounts_whose_sum_overflows_are_unreadable():
    huge = {"a": settled(actual_gross_usd="9E+999999"), "b": settled(actual_gross_usd="9E+999999", provider_request_id="b")}
    with pytest.raises(LedgerUnreadable):
        unfold(_folded_by_hand(huge, {"gemini": "1"}))
