"""What goes in and out of the guard: the call about to be made, its hold, the receipt, and a refusal."""
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Mapping

KINDS = ("edition", "test")


@dataclass(frozen=True)
class Call:
    operation: str
    kind: str  # "edition" or "test"; no default, so a forgotten word cannot let a test use the edition's reserve
    input_tokens: Mapping[str, int] = field(default_factory=dict)  # counted tokens by input type
    images: int = 0
    input_bytes: int = 0
    max_output_tokens: int = 0
    units: int = 0  # generated units, for operations billed per unit
    ceiling_usd: Decimal | None = None  # the charge limit the provider itself enforces, for operations with no rates
    thinking_level: str | None = None
    key: str | None = None  # the provider key this call will use; only a short hash of it is ever stored


@dataclass(frozen=True)
class Hold:
    id: str
    month: str  # the month document that holds it, which is where it settles even after the month has turned
    amount: Decimal
    alerts: tuple = ()  # things David should hear about; none of them stopped the call


@dataclass(frozen=True)
class Receipt:
    request_id: str | None = None  # the provider's id of the request this receipt is for
    cost: Decimal | None = None  # the provider's own figure, when it reports one
    input_tokens: Mapping[str, int] = field(default_factory=dict)  # otherwise the tokens it reports
    output_tokens: int | None = None


@dataclass(frozen=True)
class Settlement:
    cost: Decimal | None  # the cost now booked for the hold; None when the hold stays open at its maximum
    settled: bool
    alerts: tuple = ()


@dataclass(frozen=True)
class Refusal:
    reason: str
    detail: str = ""
