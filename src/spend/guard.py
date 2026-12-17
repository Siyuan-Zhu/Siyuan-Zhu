"""Decide whether a paid call may happen, and keep the books before and after it.

An edition call is refused only for money (the month or the day limit), because SPEND_LIMITS cannot be read, because the
ledger cannot be read or written, or because the model is not in the catalogue. Anything else is booked and reported
in the alerts that come back with the hold. The pure decisions come first; the Guard class only reads and writes.
"""
from datetime import timedelta, timezone
from decimal import Decimal
import hashlib
import uuid

from .calls import KINDS, Call, Hold, Receipt, Refusal, Settlement
from .catalogue import CATALOGUE
from .ledger import LedgerError, day_id, month_id, update
from .limits import LimitsError, read_limits
from .pricing import plan_call, settle_cost

TEST_DAY_RESERVE_USD = Decimal(2)
FORMAT = "f"


def counted(record) -> Decimal:
    """What a record adds to the books: an open hold counts at its maximum for as long as it is open.

    A status this code does not know counts as open. Raises ValueError when the money figure cannot be read.
    """
    status = record.get("status")
    if status == "released":
        return Decimal(0)
    try:
        value = Decimal(record["cost"] if status == "settled" else record["hold"])
    except (ArithmeticError, KeyError, TypeError, ValueError):
        raise ValueError("no readable money figure") from None
    if not value.is_finite() or value < 0:
        raise ValueError("no readable money figure")
    return value


def _day(record, today):
    created = record.get("created_at")
    return created[:10] if isinstance(created, str) and len(created) >= 10 else today  # created_at is UTC


def decide(*, holds, today, limits, operation, kind, amount):
    """The reason a call must be refused, or None. holds: the month's records, whatever else they hold."""
    month = day = tests = Decimal(0)
    stopped = False
    for name, record in holds.items():
        try:
            value = counted(record)
        except ValueError:
            raise LedgerError(f"The spend ledger record {name!r} has no readable money figure") from None
        month += value
        tests += value if record.get("kind", "test") == "test" else 0
        if _day(record, today) == today:
            day += value
        stopped = stopped or (record.get("overrun") == today and record.get("operation") == operation)
    if month + amount > limits.month:
        return "month_limit"
    if day + amount > limits.day:
        return "day_limit"
    if kind != "test":
        return None
    if day + amount > limits.day - TEST_DAY_RESERVE_USD:
        return "test_reserve"
    if tests + amount > limits.tests_month:
        return "tests_share"
    return "test_stopped_today" if stopped else None


def fingerprint(key):
    """What is stored of a provider key: the short hash the old guard's ledger keeps, never the key."""
    return hashlib.sha256(key.strip().encode()).hexdigest()[:16] if isinstance(key, str) and key.strip() else None


def _empty(month):
    return {"month": month, "holds": {}}


class Guard:
    def __init__(self, store, clock, limits_text, catalogue=CATALOGUE):
        self.store, self.clock, self.limits_text, self.catalogue = store, clock, limits_text, catalogue

    def book(self, call: Call, hold_id: str | None = None) -> Hold | Refusal:
        """Put the highest possible cost of the call on the ledger. Call the provider only if a Hold comes back.

        A caller that may repeat itself names the hold: it must start with the clock's month, and a hold already on
        the ledger under that name is returned as it is and not booked again.
        """
        try:
            limits, alerts = read_limits(self.limits_text)
        except LimitsError as error:
            return Refusal("limits_invalid", str(error))
        plan = plan_call(self.catalogue, call)
        if isinstance(plan, Refusal):
            return plan
        kind = call.kind
        if kind not in KINDS:
            kind = "test"  # the stricter of the two
            alerts += (f"The call's kind {call.kind!r} is not edition or test, so it is treated as a test",)
        try:
            now = self.clock()
            month, today = month_id(now), day_id(now)
            created = now.astimezone(timezone.utc).isoformat()
        except Exception as error:
            return Refusal("ledger_unreadable", f"The clock cannot be read: {error}")
        hold_id, used = hold_id or f"{month}-{uuid.uuid4().hex[:16]}", fingerprint(call.key)

        def change(data):
            booked = data["holds"].get(hold_id)
            if booked is not None:
                return Hold(hold_id, month, Decimal(booked["hold"]), tuple(booked["alerts"])), False
            reason = decide(holds=data["holds"], today=today, limits=limits, operation=call.operation, kind=kind,
                            amount=plan.amount)
            if reason:
                return Refusal(reason), False
            keys = data.setdefault("keys", {})  # the key each provider was last booked with
            more = ()
            if used is not None:  # a call that names no key neither changes the stored one nor counts as a change
                more = (f"The key for {plan.provider} changed",) if keys.get(plan.provider, used) != used else ()
                keys[plan.provider] = used
            notes = alerts + plan.alerts + more
            data["holds"][hold_id] = {
                "operation": call.operation, "kind": kind,
                "created_at": created, "hold": format(plan.amount, FORMAT),
                "rates": {name: format(rate, FORMAT) for name, rate in plan.rates.items()},
                "status": "open", "cost": None, "receipts": {}, "overrun": None, "alerts": list(notes)}
            return Hold(hold_id, month, plan.amount, notes), True
        try:
            return update(self.store, month, lambda: self._new_month(month, now), change,
                          lambda data: hold_id in data["holds"])
        except Exception as error:
            return Refusal("ledger_unreadable", str(error))

    def _new_month(self, month, now):
        """A month's first document starts with the keys of the month before, so a key changed over the turn is seen."""
        data = _empty(month)
        try:
            before = month_id(now.replace(day=1) - timedelta(days=1))
            found = self.store.read(before)
            if found is not None and isinstance(found.data.get("keys"), dict):
                data["keys"] = dict(found.data["keys"])
        except Exception:
            pass  # without the month before, go on
        return data

    def settle(self, hold: Hold, receipt: Receipt) -> Settlement:
        """Book the real cost, even when it is higher than the hold. Never raises.

        A receipt is added to the hold's others by its request id; the same id again keeps the higher figure, and a
        receipt with no id is a request of its own. If the cost cannot be worked out or written, the hold stays open
        at its maximum and the alert says so. An overrun is dated by the day it is settled.
        """
        name = str(receipt.request_id) if receipt.request_id is not None else f"unnamed-{uuid.uuid4().hex[:16]}"
        box = {}

        def change(data):
            record = data["holds"].get(hold.id)
            if record is None:
                return Settlement(None, ("The ledger has no such hold",)), False
            cost = settle_cost({kind: Decimal(rate) for kind, rate in record["rates"].items()}, receipt)
            if cost is None:
                return Settlement(None, ("The receipt has no usable cost; the hold stays open at its maximum",)), False
            receipts = record["receipts"]
            receipts[name] = format(max(cost, Decimal(receipts.get(name, 0))), FORMAT)
            box["cost"] = receipts[name]
            total = sum((Decimal(value) for value in receipts.values()), Decimal(0))
            held = Decimal(record["hold"])
            notes = ((f"Cost {total} is above the hold {held}",) if total > held else ())
            overrun = day_id(self.clock()) if total > held else record["overrun"]
            if record["status"] == "settled" and Decimal(record["cost"]) == total and record["overrun"] == overrun:
                return Settlement(total, notes), False
            record.update(status="settled", cost=format(total, FORMAT), overrun=overrun,
                          alerts=record["alerts"] + [note for note in notes if note not in record["alerts"]])
            return Settlement(total, notes), True
        try:
            return update(self.store, hold.month, _empty(hold.month), change,
                          lambda data: Decimal(data["holds"][hold.id]["receipts"][name]) >= Decimal(box["cost"]))
        except Exception as error:
            return Settlement(None, (f"The hold stays open at its maximum: {error}",))

    def release(self, hold: Hold, *, refused_status) -> tuple:
        """Take the hold back after a definite refusal by the provider (a 4xx answer, not 408). Never raises.

        Returns the alerts; for anything less clear than a refusal the hold stays open at its maximum.
        """
        if type(refused_status) is not int or not 400 <= refused_status <= 499 or refused_status == 408:
            return ("The refusal is not definite, so the hold stays open at its maximum",)

        def change(data):
            record = data["holds"].get(hold.id)
            if record is None:
                return ("The ledger has no such hold",), False
            if record["status"] != "open":
                return (), False
            record["status"] = "released"
            return (), True
        try:
            return update(self.store, hold.month, _empty(hold.month), change,
                          lambda data: data["holds"][hold.id]["status"] != "open")
        except Exception as error:
            return (f"The hold stays open at its maximum: {error}",)
