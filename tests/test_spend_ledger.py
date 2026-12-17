"""The month document and the stores under it: UTC months, conditional writes, and outcomes that are never guessed."""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from src.spend import ledger

from src.spend.ledger import (
    COLLECTION, decode, encode, Conflict, FirestoreStore, LedgerError, MemoryStore, OutcomeUnknown, StoreUnavailable, day_id,
    month_id, update)
from src.state_store import PublicationConflict, PublicationOutcomeUnknown

UTC = timezone.utc
REAL_WAIT = ledger.wait


@pytest.fixture(autouse=True)
def pauses(monkeypatch):
    """Record the waits between attempts instead of sleeping them."""
    recorded = []
    monkeypatch.setattr(ledger, "wait", recorded.append)
    return recorded
EMPTY = {"month": "2026-12", "holds": {}}


def add(key):
    """A change that adds one hold-shaped record; it reports whether the record landed."""
    def change(data):
        data["holds"][key] = {"hold": "1"}
        return key, True
    return change, lambda data: key in data["holds"]


def test_months_and_days_are_cut_in_utc_not_local_time():
    new_york = timezone(timedelta(hours=-5))
    evening = datetime(2026, 12, 31, 20, 0, tzinfo=new_york)  # 01:00 UTC on 1 January
    assert (month_id(evening), day_id(evening)) == ("2027-01", "2027-01-01")
    assert month_id(datetime(2026, 12, 31, 23, 59, 59, tzinfo=UTC)) == "2026-12"


def test_a_clock_without_a_zone_is_refused():
    with pytest.raises(ValueError):
        month_id(datetime(2026, 12, 1))


def test_the_memory_store_creates_once_and_checks_the_version():
    store = MemoryStore()
    assert store.read("2026-12") is None
    store.write("2026-12", {"a": 1}, None)
    with pytest.raises(Conflict):
        store.write("2026-12", {"a": 2}, None)
    first = store.read("2026-12")
    store.write("2026-12", {"a": 2}, first.version)
    with pytest.raises(Conflict):
        store.write("2026-12", {"a": 3}, first.version)
    assert store.read("2026-12").data == {"a": 2}


def test_the_memory_store_hands_out_copies():
    store = MemoryStore()
    store.write("d", {"x": {"y": 1}}, None)
    store.read("d").data["x"]["y"] = 99
    assert store.read("d").data == {"x": {"y": 1}}


def test_the_first_change_creates_the_document_and_the_next_one_updates_it():
    store = MemoryStore()
    assert update(store, "2026-12", EMPTY, *add("a")) == "a"
    assert update(store, "2026-12", EMPTY, *add("b")) == "b"
    assert set(store.read("2026-12").data["holds"]) == {"a", "b"}
    assert store.writes == 2


def test_a_change_that_reports_no_change_writes_nothing():
    store = MemoryStore()
    assert update(store, "m", EMPTY, lambda data: ("refused", False), lambda data: False) == "refused"
    assert store.writes == 0 and store.read("m") is None


def test_a_conflict_rereads_and_decides_again():
    store = MemoryStore()
    update(store, "m", EMPTY, *add("a"))
    seen = []

    def change(data):
        seen.append(sorted(data["holds"]))
        data["holds"]["me"] = {}
        return "me", True
    store.on_write = lambda: update(store, "m", EMPTY, *add("rival"))
    assert update(store, "m", EMPTY, change, lambda data: "me" in data["holds"]) == "me"
    assert seen == [["a"], ["a", "rival"]]
    assert set(store.read("m").data["holds"]) == {"a", "rival", "me"}


def test_endless_conflict_gives_up_without_a_blind_write(pauses):
    store = MemoryStore()
    store.faults = ["conflict"] * 40
    with pytest.raises(LedgerError, match="contention"):
        update(store, "m", EMPTY, *add("a"))
    assert store.read("m") is None
    assert pauses == list(range(1, ledger.ATTEMPTS + 1))


def test_there_are_attempts_enough_for_the_calls_the_edition_makes_at_once():
    assert ledger.ATTEMPTS >= 2 * 5  # three FLUX images, an art director call and the main flow, with room to spare


def test_the_wait_between_attempts_is_short_random_and_grows(monkeypatch):
    slept = []
    monkeypatch.setattr(ledger.time, "sleep", slept.append)
    for attempt in (1, 4, 12):
        for _ in range(50):
            REAL_WAIT(attempt)
    assert len(slept) == 150 and len(set(slept)) > 100
    assert all(0 <= pause <= ledger.MAX_WAIT_SECONDS * 12 for pause in slept) and ledger.MAX_WAIT_SECONDS * 12 < 1


def test_an_unreadable_store_is_a_ledger_error_at_read_and_at_write():
    store = MemoryStore()
    store.unreadable = True
    with pytest.raises(LedgerError, match="cannot be read"):
        update(store, "m", EMPTY, *add("a"))
    store.unreadable = False
    store.faults = ["refused"]
    with pytest.raises(LedgerError):
        update(store, "m", EMPTY, *add("a"))
    assert store.read("m") is None


def test_an_unknown_outcome_that_landed_is_settled_by_reading_back_not_by_writing_again():
    store = MemoryStore()
    store.faults = ["unknown_landed"]
    assert update(store, "m", EMPTY, *add("a")) == "a"
    assert store.writes == 1
    assert set(store.read("m").data["holds"]) == {"a"}


def test_an_unknown_outcome_that_did_not_land_stops_without_a_second_write():
    store = MemoryStore()
    store.faults = ["unknown_lost"]
    with pytest.raises(LedgerError, match="outcome unknown"):
        update(store, "m", EMPTY, *add("a"))
    assert store.writes == 1 and store.read("m") is None


def test_an_unknown_outcome_whose_readback_fails_stops_too():
    store = MemoryStore()
    store.faults = ["unknown_unreadable"]
    with pytest.raises(LedgerError, match="outcome unknown"):
        update(store, "m", EMPTY, *add("a"))
    assert store.writes == 1


class FakeClient:
    """Stands in for the Firestore REST client: get_document and commit_documents are the two calls the store makes."""

    def __init__(self):
        self.snapshot = SimpleNamespace(exists=False, update_time=None, to_dict=lambda: {})
        self.commits = []
        self.commit_error = None
        self.read_error = None

    def get_document(self, collection, doc_id):
        if self.read_error:
            raise self.read_error
        self.read = (collection, doc_id)
        return self.snapshot

    def commit_documents(self, writes):
        self.commits.append(writes)
        if self.commit_error:
            raise self.commit_error


def test_the_firestore_store_reads_the_spend_ledger_collection():
    assert COLLECTION == "spend_ledger"
    client = FakeClient()
    store = FirestoreStore(client)
    assert store.read("2026-12") is None and client.read == ("spend_ledger", "2026-12")
    client.snapshot = SimpleNamespace(exists=True, update_time="t1", to_dict=lambda: {"month": "2026-12"})
    found = store.read("2026-12")
    assert (found.data, found.version) == ({"month": "2026-12"}, "t1")


def test_the_firestore_store_creates_only_if_absent_and_updates_only_at_the_version_it_read():
    client = FakeClient()
    store = FirestoreStore(client)
    store.write("2026-12", {"month": "2026-12"}, None)
    collection, doc_id, data, snapshot = client.commits[-1][0]
    assert (collection, doc_id, data, snapshot.exists) == ("spend_ledger", "2026-12", {"month": "2026-12"}, False)
    store.write("2026-12", {"month": "2026-12"}, "t1")
    snapshot = client.commits[-1][0][3]
    assert (snapshot.exists, snapshot.update_time) == (True, "t1")


@pytest.mark.parametrize("raised, expected", [
    (PublicationConflict("changed"), Conflict),
    (PublicationOutcomeUnknown("lost"), OutcomeUnknown),
    (ConnectionError("reset"), OutcomeUnknown),
])
def test_the_firestore_store_names_each_write_outcome(raised, expected):
    client = FakeClient()
    client.commit_error = raised
    with pytest.raises(expected):
        FirestoreStore(client).write("2026-12", {}, None)


def test_a_definite_rejection_is_an_unavailable_store(monkeypatch):
    def rejected(client, writes):
        raise RuntimeError("Canonical atomic commit rejected (HTTP 403)")
    monkeypatch.setattr("src.spend.ledger._commit_documents", rejected)
    with pytest.raises(StoreUnavailable):
        FirestoreStore(FakeClient()).write("2026-12", {}, None)


def test_a_failed_read_is_an_unavailable_store():
    client = FakeClient()
    client.read_error = OSError("no route")
    with pytest.raises(StoreUnavailable):
        FirestoreStore(client).read("2026-12")


def test_each_hold_is_stored_as_one_compact_text_and_read_back_as_a_record():
    record = {"hold": "0.1", "alerts": ["a", "b"], "receipts": {"r": "0.2"}, "cost": None, "overrun": False}
    stored = encode({"month": "2026-12", "holds": {"h1": record}, "keys": {"p": "k"}})
    assert stored["holds"]["h1"] == '{"alerts":["a","b"],"cost":null,"hold":"0.1","overrun":false,"receipts":{"r":"0.2"}}'
    assert stored["keys"] == {"p": "k"}
    assert decode(stored)["holds"]["h1"] == record


def test_the_store_only_ever_sees_the_text_form():
    store = MemoryStore()
    update(store, "m", EMPTY, *add("a"))
    assert store.read("m").data["holds"] == {"a": '{"hold":"1"}'}


@pytest.mark.parametrize("holds", [{"a": "{not json"}, {"a": "[1]"}, {"a": {"hold": "1"}}, {"a": None}, ["a"], None])
def test_a_hold_whose_text_cannot_be_read_makes_the_ledger_unreadable_and_is_never_skipped(holds):
    store = MemoryStore()
    store.write("m", {"month": "m", "holds": holds}, None)
    with pytest.raises(LedgerError, match="cannot be read"):
        update(store, "m", EMPTY, *add("b"))


def test_a_new_document_may_start_from_what_a_function_returns():
    store = MemoryStore()
    update(store, "m", lambda: {"month": "m", "holds": {}, "keys": {"p": "k"}}, *add("a"))
    assert store.read("m").data["keys"] == {"p": "k"}
