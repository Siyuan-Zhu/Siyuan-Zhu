"""Replay the old ledger's holds through the new guard, to show what it would have decided. Nothing here is paid for.

An old hold becomes a Call in one place, call_of, so the replay on the Mac and the night's shadow cannot differ.
"""
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
import hashlib
import json
import re
import threading
from typing import Callable, Mapping

from .calls import Call, Hold, Receipt, Refusal, Settlement
from .guard import Guard
from .ledger import StoreUnavailable, month_id
from .ledger_fold import unfold
from .limits import CODE_MAXIMUM

SWITCH = "ZEITGEIST_SPEND_SHADOW"
BUDGET_SECONDS = 30.0
OLD_COLLECTION = "spend_control"
EDITION_WORKFLOW = re.compile(r"\.github/workflows/daily_zeitgeist\.yml@")
UNREADABLE = (ArithmeticError, AttributeError, KeyError, TypeError, ValueError)


class ReplayClock:
    """A clock that shows the moment of the event being replayed."""

    def __init__(self):
        self.now = None

    def __call__(self):
        return self.now


class Closable:
    """A store that refuses every read and write once closed, so an abandoned thread stores nothing more.

    The store to wrap may be set after the fact, for a store that is slow to make.
    """

    def __init__(self, store=None):
        self.store, self.closed = store, threading.Event()

    def close(self):
        self.closed.set()

    def read(self, doc_id):
        if self.closed.is_set():
            raise StoreUnavailable("closed")
        return self.store.read(doc_id)

    def write(self, doc_id, data, expected_version):
        if self.closed.is_set():
            raise StoreUnavailable("closed")
        self.store.write(doc_id, data, expected_version)


@dataclass(frozen=True)
class Outcome:
    name: str  # the old record's name in its ledger
    booked: Hold | Refusal | None  # None: the old record could not be read
    settlement: Settlement | None = None


def _moment(text):
    moment = datetime.fromisoformat(text)
    if moment.tzinfo is None:
        raise ValueError("no time zone")
    return moment


def call_of(record, kind) -> Call:
    """The Call an old hold stands for. A record from before request details were kept books at the highest cost."""
    context = record.get("request_context") or {}
    provider = record["provider"]
    tokens = context.get("admitted_input_tokens")
    return Call(
        record["operation"], kind,
        input_tokens={} if tokens is None else {"text": tokens},
        max_output_tokens=context.get("max_output_tokens", 0),
        units=1 if provider == "bfl" else 0,  # one image for each hold
        ceiling_usd=Decimal(record["max_gross_usd"]) if provider == "apify" else None)


def started_at(record):
    return _moment(record["created_at"])


def ended_at(record):
    """When the old ledger settled the hold, or None while it is open. Never before it began."""
    if record["status"] != "settled":
        return None
    receipt, booked = record.get("usage_receipt") or {}, record.get("owner_booked") or {}
    found = receipt.get("observed_at") or booked.get("booked_at") or record.get("submitted_at") or record["created_at"]
    return max(_moment(found), started_at(record))


def receipt_of(name, record) -> Receipt:
    """What the old ledger booked. Without a request id the record's own name is used, so a repeat adds nothing."""
    return Receipt(request_id=record.get("provider_request_id") or name, cost=Decimal(record["actual_gross_usd"]))


def hold_name(name, created):
    """The new hold's name for an old one: the same every time, so a repeated replay finds its hold."""
    return f"{month_id(created)}-s{hashlib.sha256(name.encode()).hexdigest()[:15]}"


def replay(guard: Guard, clock: ReplayClock, records: Mapping, kind_of: Callable) -> list:
    """Book every record at its start and settle it at its end, in time order. kind_of(name, record) -> kind."""
    outcomes, events = {}, []
    for name, record in records.items():
        try:
            start, end = started_at(record), ended_at(record)
            call, receipt = call_of(record, kind_of(name, record)), receipt_of(name, record) if end else None
        except UNREADABLE:
            outcomes[name] = Outcome(name, None)
            continue
        events.append((start, 0, name, call, receipt))
        if end:
            events.append((end, 1, name, call, receipt))
    holds = {}
    for moment, phase, name, call, receipt in sorted(events, key=lambda event: event[:3]):
        clock.now = moment
        if phase == 0:
            holds[name] = guard.book(call, hold_name(name, moment))
            outcomes[name] = Outcome(name, holds[name])
        elif isinstance(holds[name], Hold):
            outcomes[name] = Outcome(name, holds[name], guard.settle(holds[name], receipt))
    return list(outcomes.values())


def line(kind, outcomes) -> str:
    """One public line for the log: counts, and the reasons for refusals. No name, key, amount or request."""
    refused = Counter(item.booked.reason for item in outcomes if isinstance(item.booked, Refusal))
    reasons = ",".join(f"{reason}:{count}" for reason, count in sorted(refused.items())) or "none"
    return (f"spend_shadow=ok kind={kind} holds={len(outcomes)} admitted={sum(isinstance(i.booked, Hold) for i in outcomes)}"
            f" refused={sum(refused.values())} unreadable={sum(i.booked is None for i in outcomes)}"
            f" settled={sum(i.settlement is not None and i.settlement.cost is not None for i in outcomes)}"
            f" reasons={reasons}")


def owner_of(environ):
    """The name the old guard gives this run's holds, or None outside a GitHub run (the old guard's own rule)."""
    run, attempt = environ.get("GITHUB_RUN_ID", ""), environ.get("GITHUB_RUN_ATTEMPT", "1")
    if re.fullmatch(r"[0-9]{1,24}", run) and re.fullmatch(r"[0-9]{1,6}", attempt):
        return f"github-{run}-{attempt}"
    return None


def kind_of_run(environ):
    """"edition" only for the nightly workflow on the production collections; every other run is a test."""
    nightly = EDITION_WORKFLOW.search(environ.get("GITHUB_WORKFLOW_REF", "")) is not None
    return "edition" if nightly and not environ.get("FIRESTORE_COLLECTION_PREFIX", "").strip() else "test"


def limits_text(environ):
    """SPEND_LIMITS when set, else the code maxima. A set value that is wrong is left to refuse."""
    text = environ.get("SPEND_LIMITS")
    if text is not None and text.strip():
        return text
    return json.dumps({key: int(getattr(CODE_MAXIMUM, key)) for key in CODE_MAXIMUM.__dataclass_fields__})


def own_holds(client, owner, now):
    """This run's holds in the old ledger: its month, and the month before in case the run crossed a turn."""
    months = (month_id(now), month_id(now.replace(day=1) - timedelta(days=1)))
    found = {}
    for month in months:
        document = client.get_document(OLD_COLLECTION, month)
        if document.exists:
            found.update({name: record for name, record in (unfold(document.to_dict()).get("reservations") or {}).items()
                          if isinstance(record, dict) and record.get("execution_owner") == owner})
    return found


def run(client, store, environ, now) -> str:
    """Replay this run's own old holds into the new ledger; the log line. May raise: the caller bounds it."""
    owner = owner_of(environ)
    if owner is None:
        return "spend_shadow=skipped reason=no_run"
    kind, clock = kind_of_run(environ), ReplayClock()
    guard = Guard(store, clock, limits_text(environ))
    return line(kind, replay(guard, clock, own_holds(client, owner, now), lambda name, record: kind))
