"""The two stored forms of a month of the spend ledger.

Firestore allows one document 1 MiB and 40,000 index entries, and each hold takes about 1.5 kB and 70 entries. In the folded form
the settled holds stand together in one compressed field and the open ones stay as they are. Everything that decides about money
sees the plain form only: the ledger and the private store unfold what they read and write it back in the form they found.

A folded month has a version of its own, so code that cannot unfold it refuses it instead of counting only the open holds.
"""
from decimal import Decimal, InvalidOperation
import hashlib
import json
import zlib

PLAIN, FOLDED = 3, 4
FIELD = "settled_holds"
DOCUMENT_LIMIT, ENTRY_LIMIT = 1_048_576, 40_000
ROOM_BYTES, ROOM_ENTRIES = 150_000, 7_000  # about 100 more holds: a month is only put in a form that leaves this much room
EXEMPT = ("reservations",)  # spend_control.reservations is exempt from single-field indexing in the live database
TEXT_LIMIT = 64 * 1024 * 1024  # the settled holds of one month unpack to far less; more is a damaged or hostile month


class LedgerUnreadable(ValueError):
    """A stored month that cannot be trusted; no paid call may start on it."""


def is_folded(document) -> bool:
    return document.get("schema_version") == FOLDED


def measure(month, document, exempt=()) -> tuple[int, int]:
    """The bytes and the index entries that a stored month takes, as Firestore counts them. The limits are 1,048,576 and 40,000.
    A map is indexed by its leaves, two entries each; an array by one entry for each different value; a top-level field named in
    exempt not at all. https://firebase.google.com/docs/firestore/storage-size"""
    def size(value) -> int:
        if isinstance(value, dict):
            return sum(len(name.encode()) + 1 + size(item) for name, item in value.items())
        if isinstance(value, list):
            return sum(map(size, value))
        if isinstance(value, (str, bytes)):
            return len(value.encode()) + 1 if isinstance(value, str) else len(value)
        return 1 if value is None or isinstance(value, bool) else 8

    def entries(value) -> int:
        if isinstance(value, dict):
            return sum(map(entries, value.values()))
        return len({json.dumps(item, sort_keys=True, default=repr) for item in value}) if isinstance(value, list) else 2
    indexed = {name: value for name, value in document.items() if name not in exempt}
    return len("spend_control") + 1 + len(month) + 1 + 16 + size(document) + 32, entries(indexed)


def _text(value) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def _foldable(record) -> bool:
    """A settled hold with its amount that comes back from text as it went in. Any other stays in plain form."""
    try:
        return (record["status"] == "settled" and isinstance(record["provider"], str)
                and Decimal(record["actual_gross_usd"]).is_finite() and json.loads(_text(record)) == record)
    except (InvalidOperation, KeyError, TypeError, ValueError):
        return False


def _sums(records) -> dict:
    sums = {}
    for record in records.values():
        sums[record["provider"]] = sums.get(record["provider"], Decimal(0)) + Decimal(record["actual_gross_usd"])
    return {provider: str(amount) for provider, amount in sorted(sums.items())}


def fold(document) -> dict:
    """The folded form of a plain month. The document given is not changed."""
    holds = document.get("reservations")
    if document.get("schema_version") != PLAIN or FIELD in document or not isinstance(holds, dict):
        raise LedgerUnreadable("Only a plain month can be folded")
    settled = {name: holds[name] for name in sorted(holds) if _foldable(holds[name])}
    text = _text(settled)
    return {**document, "schema_version": FOLDED,
            "reservations": {name: record for name, record in holds.items() if name not in settled},
            FIELD: {"count": len(settled), "actual_gross_usd": _sums(settled),
                    "sha256": hashlib.sha256(text).hexdigest(), "zlib_json": zlib.compress(text, 9)}}


def unfold(document) -> dict:
    """The plain form of a stored document. One that is not folded comes back as it is."""
    if not is_folded(document):
        if FIELD in document:
            raise LedgerUnreadable("Both forms in one month")
        return document
    try:
        kept, opened = document[FIELD], document["reservations"]
        unpacking = zlib.decompressobj()
        text = unpacking.decompress(kept["zlib_json"], TEXT_LIMIT)
        if unpacking.unconsumed_tail or not unpacking.eof:
            raise ValueError("more than the bound, or cut short")
        settled = json.loads(text)
        sound = (hashlib.sha256(text).hexdigest() == kept["sha256"] and len(settled) == kept["count"]
                 and _sums(settled) == kept["actual_gross_usd"] and not settled.keys() & opened.keys())
    except (ArithmeticError, AttributeError, KeyError, RecursionError, TypeError, ValueError, zlib.error):
        sound = False
    if not sound:
        raise LedgerUnreadable("The settled holds of the month do not agree with their count, sum or hash")
    plain = {name: value for name, value in document.items() if name != FIELD}
    return {**plain, "schema_version": PLAIN, "reservations": dict(sorted({**opened, **settled}.items()))}
