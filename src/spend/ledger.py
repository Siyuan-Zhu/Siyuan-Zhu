"""The month's record: one Firestore document per UTC month, written only with a condition.

A write whose outcome is unknown is settled by reading the document back and never by writing again.
"""
import copy
from dataclasses import dataclass
from datetime import timezone
import json
import random
from types import SimpleNamespace
import threading
import time
from typing import Callable, Protocol

from src.state_store import PublicationConflict, PublicationOutcomeUnknown, _commit_documents

COLLECTION = "spend_ledger"
# The edition books up to five paid calls at once: three FLUX images, a call the art director has been left running,
# and the main flow's own. Every round of contention lets one writer through, so twice five attempts leaves room.
ATTEMPTS = 10
MAX_WAIT_SECONDS = 0.05


class StoreUnavailable(Exception):
    """The store could not be read, or definitely refused the write: nothing was written."""


class Conflict(Exception):
    """Someone else changed the document first: nothing was written."""


class OutcomeUnknown(Exception):
    """The write may or may not have landed."""


class LedgerError(Exception):
    """The ledger cannot be trusted to count right now. The message says why."""


@dataclass(frozen=True)
class Snapshot:
    data: dict
    version: str


class Store(Protocol):
    def read(self, doc_id: str) -> Snapshot | None: ...

    def write(self, doc_id: str, data: dict, expected_version: str | None) -> None:
        """Create the document (expected_version None) or replace it at exactly that version."""


def _utc(now):
    if now.tzinfo is None:
        raise ValueError("The clock must carry a time zone")
    return now.astimezone(timezone.utc)


def month_id(now):
    return _utc(now).strftime("%Y-%m")


def day_id(now):
    return _utc(now).strftime("%Y-%m-%d")


class MemoryStore:
    """For tests. A fault is consumed by the next write; `unreadable` fails every read."""

    def __init__(self):
        self.lock = threading.Lock()
        self.docs = {}
        self.writes = 0
        self.unreadable = False
        self.faults = []  # conflict | refused | unknown_landed | unknown_lost | unknown_unreadable
        self.on_write = None  # runs once, just before the next write is checked: a rival acting at the same moment

    def read(self, doc_id):
        with self.lock:
            if self.unreadable:
                raise StoreUnavailable("unreadable")
            found = self.docs.get(doc_id)
            return None if found is None else Snapshot(copy.deepcopy(found[0]), str(found[1]))

    def write(self, doc_id, data, expected_version):
        with self.lock:
            self.writes += 1
            hook, self.on_write = self.on_write, None
        if hook:
            hook()
        with self.lock:
            fault = self.faults.pop(0) if self.faults else None
            found = self.docs.get(doc_id)
            if fault == "refused":
                raise StoreUnavailable("refused")
            if fault == "conflict" or (found is None) != (expected_version is None) or (
                    found is not None and str(found[1]) != expected_version):
                raise Conflict(doc_id)
            if fault != "unknown_lost":
                self.docs[doc_id] = (copy.deepcopy(data), (found[1] if found else 0) + 1)
            if fault and fault.startswith("unknown"):
                self.unreadable = fault == "unknown_unreadable"
                raise OutcomeUnknown(doc_id)


class FirestoreStore:
    """The existing REST client's read and its conditional commit, which checks the document's updateTime."""

    def __init__(self, client):
        self.client = client

    def read(self, doc_id):
        try:
            found = self.client.get_document(COLLECTION, doc_id)
            return Snapshot(found.to_dict(), found.update_time) if found.exists else None
        except Exception:
            raise StoreUnavailable("read failed") from None

    def write(self, doc_id, data, expected_version):
        before = SimpleNamespace(exists=expected_version is not None, update_time=expected_version)
        try:
            _commit_documents(self.client, [(COLLECTION, doc_id, data, before)])
        except PublicationConflict:
            raise Conflict(doc_id) from None
        except PublicationOutcomeUnknown:
            raise OutcomeUnknown(doc_id) from None
        except Exception:
            raise StoreUnavailable("write refused") from None


def encode(data):
    """The document as stored. Each hold is one compact JSON text, so Firestore indexes 2 entries for it, not ~36."""
    return dict(data, holds={key: json.dumps(record, separators=(",", ":"), sort_keys=True)
                             for key, record in data["holds"].items()})


def decode(data):
    """The stored document with every hold as a record. A hold that cannot be read is an error, never skipped."""
    try:
        holds = {key: json.loads(text) for key, text in data["holds"].items()}
        if not all(isinstance(text, str) for text in data["holds"].values()) or not all(
                isinstance(record, dict) for record in holds.values()):
            raise ValueError("not a record")
    except (KeyError, TypeError, ValueError, AttributeError):
        raise LedgerError("The spend ledger holds a record that cannot be read") from None
    return dict(data, holds=holds)


def read_document(store, doc_id, empty):
    """The document's data and version; when it does not exist yet, `empty` (a dict, or a function that makes one)."""
    try:
        found = store.read(doc_id)
    except StoreUnavailable:
        raise LedgerError("The spend ledger cannot be read") from None
    if found is None:
        return (empty() if callable(empty) else copy.deepcopy(empty)), None
    return decode(found.data), found.version


def wait(attempt):
    """A short random pause, longer each round, so writers that collided do not collide again."""
    time.sleep(random.uniform(0, MAX_WAIT_SECONDS * attempt))


def update(store, doc_id, empty, change: Callable, landed: Callable):
    """Run `change(data) -> (result, changed)` on the document and write it if it changed.

    A conflict waits, reads again and decides again. If the outcome of a write is unknown, `landed(data)` is asked
    of the document read back: true returns the result, false is an error. The write is never repeated.
    """
    for attempt in range(1, ATTEMPTS + 1):
        data, version = read_document(store, doc_id, empty)
        result, changed = change(data)
        if not changed:
            return result
        try:
            store.write(doc_id, encode(data), version)
            return result
        except Conflict:
            wait(attempt)
        except StoreUnavailable:
            raise LedgerError("The spend ledger cannot be written") from None
        except OutcomeUnknown:
            try:
                again, _ = read_document(store, doc_id, empty)
            except LedgerError:
                again = None
            if again is not None and landed(again):
                return result
            raise LedgerError("The spend ledger write outcome unknown; nothing was written twice") from None
    raise LedgerError("The spend ledger is under contention; no call was booked")
