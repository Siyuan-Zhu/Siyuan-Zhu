"""What the nightly music choice may spend: one limit for each call, one for the night, one for the month.

The limits sit on the figure the spend guard itself reserves for a call, so a call that could cost more is never
sent. A call's hold is saved before the call goes out and is never lowered in the record. With settles, an answered
call counts with its true cost once the spend guard's ledger holds its receipt; without a receipt it counts in full.
"""

from __future__ import annotations

import threading
from decimal import Decimal, InvalidOperation
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence

from src.zeitgeist.automatic_guard import request_digest
from src.zeitgeist.spend_guard import SpendBlocked

NIGHT_USD = Decimal("0.75")
MONTH_USD = Decimal("7.75")
# The three calls read text only, each with an output cap of 4,500 tokens. Each limit is the call's expected hold plus
# the 10% the guard may add to a price, and the three together stay inside the night's limit.
CALL_USD = (Decimal("0.0504"), Decimal("0.0454"), Decimal("0.0504"))


class LimitRefused(SpendBlocked):
    """A call that would pass a limit of ours, or a record we cannot trust. reason is the fixed code for it."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def _usd(value: Any) -> Decimal:
    """A non-negative finite amount from text; anything else raises InvalidOperation."""
    if type(value) is not str and not isinstance(value, Decimal):
        raise InvalidOperation("not an amount")
    amount = Decimal(value)
    if not amount.is_finite() or amount < 0:
        raise InvalidOperation("not an amount")
    return amount


def counted(record: Mapping[str, Any]) -> Decimal:
    """What a record counts: the true cost of each call where the night's end kept them all, else every hold in full.

    Raises InvalidOperation when a hold cannot be read.
    """
    holds = [_usd(hold) for hold in record.get("held_usd") or ()]
    costs = record.get("cost_usd")
    if not isinstance(costs, list) or len(costs) != len(holds):
        return sum(holds, Decimal("0"))
    try:
        return sum((_usd(cost) for cost in costs), Decimal("0"))
    except (InvalidOperation, ValueError):
        return sum(holds, Decimal("0"))


def month_room(records: Sequence[Mapping[str, Any]], day: str, limit: Decimal = MONTH_USD) -> Decimal:
    """What is left of the month's limit once its night records are counted (never below 0).

    The month is the first seven characters of the date (the edition's date). A record of that month whose holds
    cannot be read stops the choice, because the room is then unknown.
    """
    spent = Decimal("0")
    for record in records:
        if str(record.get("date", ""))[:7] != day[:7]:
            continue
        holds = record.get("held_usd")
        if not isinstance(holds, list):
            raise LimitRefused("record_unreadable")
        try:
            spent += counted(record)
        except (InvalidOperation, ValueError):
            raise LimitRefused("record_unreadable") from None
    return max(limit - spent, Decimal("0"))


class NightGuard:
    """The spend guard with our limits checked on its reserved figure, and each hold saved before its call.

    save_hold gets the list of holds so far, as text, and must raise if it could not keep them. room is
    month_room, read before the first call. With settles, the calls before the next one count as costs() says.
    """

    def __init__(self, guard: Any, save_hold: Callable[[List[str]], None], room: Decimal, *,
                 call_usd: Sequence[Decimal] = CALL_USD, night_usd: Decimal = NIGHT_USD,
                 settles: bool = False) -> None:
        self._guard = guard
        self._save = save_hold
        self._room = room
        self._call_usd = tuple(call_usd)
        self._night_usd = night_usd
        self.held: List[Decimal] = []
        # Calls that go out side by side are admitted one after the other, so that each sees the holds of those before it.
        self._one = threading.RLock()
        # The identity of each admitted request, to find its hold in the ledger afterwards.
        self.digests: List[str] = []
        # The reservations that were there before this run's first call; they are not this run's to judge.
        listed = reservation_ids(guard)
        self.before = listed or frozenset()
        # Without that list a receipt of an earlier run could be taken for one of this run, so nothing is lowered.
        self._settles = settles and listed is not None

    def counted_genai_admission(self, operation: str, bounded: Any, count_tokens: Any, **allowed: Any) -> Dict[str, Any]:
        with self._one:
            return self._admit(operation, bounded, count_tokens, allowed)

    def _admit(self, operation: str, bounded: Any, count_tokens: Any, allowed: Dict[str, Any]) -> Dict[str, Any]:
        counted = self._guard.counted_genai_admission(operation, bounded, count_tokens, **allowed)
        # Before the hold is kept: a hold without its identity would shift the receipts of all later calls.
        digest = request_digest({"operation": operation, "request": bounded})
        spent = sum(self.costs(), Decimal("0"))
        hold = self._hold(counted.get("maximum"), spent)
        if hold > self._room - spent:
            raise LimitRefused("month_limit")
        holds = [*self.held, hold]
        try:
            self._save([str(item) for item in holds])
        except Exception:
            raise LimitRefused("error") from None
        self.held = holds
        self.digests.append(digest)
        return counted

    def _hold(self, maximum: Optional[Any], spent: Decimal) -> Decimal:
        """The guard's figure for this call, once it fits this call's limit and the night's."""
        call = len(self.held)
        try:
            hold = _usd(str(maximum) if maximum is not None else None)
        except (InvalidOperation, ValueError):
            raise LimitRefused("call_limit") from None
        if call >= len(self._call_usd) or hold > self._call_usd[call]:
            raise LimitRefused("call_limit")
        if spent + hold > self._night_usd:
            raise LimitRefused("call_limit")
        return hold

    def left(self) -> Decimal:
        """What the calls to come may still hold: the month's room or the night's limit, whichever is less, less the calls so far."""
        return max(min(self._room, self._night_usd) - sum(self.costs(), Decimal("0")), Decimal("0"))

    def costs(self) -> List[Decimal]:
        """What each call so far counts: its true cost where the ledger holds a receipt for it alone, else its whole hold."""
        with self._one:
            return true_costs(self._guard, self.digests, self.held, self.before) if self._settles and self.held else list(self.held)

    def clean(self) -> bool:
        """Whether this run's own holds settled cleanly. True when it made none."""
        return not self.digests or holds_clean(self._guard, self.digests, self.before)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._guard, name)


class _Seen(SpendBlocked):
    """Carries what was read out of the ledger's own function before it writes."""

    def __init__(self, value: Any) -> None:
        super().__init__("read only")
        self.value = value


def _look(guard: Any, read: Callable[[Dict[str, Any]], Any], otherwise: Any) -> Any:
    """What read finds in the ledger, or otherwise when it cannot be read. Never raises.

    The ledger writes after every function that returns, and a write could disturb a call that is settling, so this one
    leaves by raising.
    """
    def stop(document: Dict[str, Any]) -> None:
        raise _Seen(read(document))

    try:
        guard.ledger.mutate(stop)
    except _Seen as seen:
        return seen.value
    except Exception:
        pass
    return otherwise


def reservation_ids(guard: Any) -> Optional[frozenset]:
    """The ids of the reservations in the ledger now; None when it cannot be read."""
    return _look(guard, lambda document: frozenset((document.get("reservations") or {}).keys()), None)


def true_costs(guard: Any, digests: Sequence[str], holds: Sequence[Decimal], before: frozenset) -> List[Decimal]:
    """The cost of each request by its receipt in the ledger, or its whole hold where there is any doubt. Never raises.

    The doubts: no receipt, an amount that cannot be read or is negative, a request that went out twice (its receipts
    cannot be told apart), a settlement that asks for a reconciliation. A cost above the hold counts as it is.
    """
    def read(document: Dict[str, Any]) -> List[Decimal]:
        made = [item for key, item in (document.get("reservations") or {}).items() if key not in before]
        return [cost(hold, [item for item in made if item.get("request_sha256") == digest]
                     if digests.count(digest) == 1 else [], bool(document.get("reconciliation_required")))
                for digest, hold in zip(digests, holds)]

    def cost(hold: Decimal, found: Sequence[Mapping[str, Any]], frozen: bool) -> Decimal:
        if len(found) != 1 or found[0].get("status") != "settled" or not found[0].get("billing_reference"):
            return hold
        try:
            actual = _usd(str(found[0].get("actual_gross_usd")))
        except (InvalidOperation, ValueError):
            return hold
        doubted = (frozen or found[0].get("reconciliation_required")
                   or (found[0].get("usage_receipt") or {}).get("prompt_tokens_over_admitted"))
        return max(actual, hold) if doubted else actual

    return _look(guard, read, list(holds))


def holds_clean(guard: Any, digests: Sequence[str], before: frozenset = frozenset()) -> bool:
    """False for a frozen ledger or a bad settlement of one of these requests; otherwise True. Never raises.

    Only reservations made after the ids in before were listed are judged: an earlier night may have sent the same
    request.

    A bad settlement is one that asks for a reconciliation, passed its hold, or used more prompt tokens than were
    admitted. A request that was refused, or that failed with no answer, is an ordinary end of the night: it has no
    reservation or an open one, and it is not a ledger fault.
    """
    def read(document: Dict[str, Any]) -> bool:
        if document.get("reconciliation_required"):
            return False
        reservations = [item for key, item in (document.get("reservations") or {}).items() if key not in before]
        for digest in digests:
            found = [item for item in reservations if item.get("request_sha256") == digest]
            if len(found) > 1:
                return False
            for item in found:
                if item.get("status") != "settled":
                    continue
                if ("actual_gross_usd" not in item or item.get("reconciliation_required")
                        or Decimal(str(item["actual_gross_usd"])) > Decimal(str(item["max_gross_usd"]))
                        or (item.get("usage_receipt") or {}).get("prompt_tokens_over_admitted")):
                    return False
        return True

    return _look(guard, read, False)
