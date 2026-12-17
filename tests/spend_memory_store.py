"""An in-memory ledger store for the spend tests, with the faults a real store can show."""
import copy
import threading

from src.spend.ledger import Conflict, OutcomeUnknown, Snapshot, StoreUnavailable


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
