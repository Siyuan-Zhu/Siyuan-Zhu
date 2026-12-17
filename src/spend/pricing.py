"""What a call can cost, from the catalogue. Pure: no clock, no store.

Pricing never refuses a call that is in the catalogue. Whatever does not fit is booked at its cost and reported.
"""
from dataclasses import dataclass
from decimal import Decimal

from .calls import Call, Refusal


@dataclass(frozen=True)
class Plan:
    provider: str
    amount: Decimal  # the highest cost of the call
    rates: dict  # rate name -> rate, kept on the hold so the receipt is priced at the same rates
    alerts: tuple


def cost_of(rates, tokens, output_tokens, units):
    """USD for tokens by input type, output tokens and generated units at rates per million tokens (units: per unit)."""
    total = sum((Decimal(n) * rates[kind] for kind, n in tokens.items() if n), Decimal(0))
    total += Decimal(output_tokens) * rates.get("output", Decimal(0))
    return total.scaleb(-6) + Decimal(units) * rates.get("unit", Decimal(0))


def _whole(*numbers):
    return all(type(n) is int and n >= 0 for n in numbers)


def _money(value):
    return isinstance(value, Decimal) and value.is_finite() and value > 0


def plan_call(catalogue, call: Call) -> Plan | Refusal:
    try:
        op = catalogue.operation(call.operation)
    except KeyError:
        return Refusal("unknown_operation", str(call.operation))
    tokens = dict(call.input_tokens) if isinstance(call.input_tokens, dict) else {}
    alerts = []
    if not _whole(*tokens.values(), call.images, call.input_bytes, call.max_output_tokens, call.units):
        alerts.append("The call's counts are not whole numbers, so it is booked at the operation's highest cost")
        return Plan(op.provider, op.max_cost, {}, tuple(alerts))
    over = [name for name, value, limit in (
        ("input tokens", sum(tokens.values()), op.max_input_tokens), ("images", call.images, op.max_input_images),
        ("bytes", call.input_bytes, op.max_input_bytes), ("output tokens", call.max_output_tokens, op.max_output_tokens))
        if value > limit]
    if over:
        alerts.append(f"The call is above the catalogue's {', '.join(over)} for {op.name}")
    if call.thinking_level is not None and call.thinking_level not in op.thinking_levels:
        alerts.append(f"Thinking level {call.thinking_level!r} is not in the catalogue for {op.name}")
    dearest = max((rate for _, rate in op.input_rates), default=None)
    rates = {}
    for kind in (kind for kind, n in tokens.items() if n):
        rates[kind] = op.input_rate(kind)
        if rates[kind] is None:
            rates[kind] = dearest
            alerts.append(f"No {kind} rate for {op.name}; booked at its dearest input rate")
    if call.max_output_tokens:
        rates["output"] = op.output_rate
    if call.units:
        rates["unit"] = op.unit_rate
    priced = any(rates.values())
    by_ceiling = _money(call.ceiling_usd) and not op.input_rates and not op.unit_rate
    if None in rates.values() or not (priced or by_ceiling):
        alerts.append(f"{op.name} cannot be priced from this call, so it is booked at its highest cost")
        return Plan(op.provider, op.max_cost, {}, tuple(alerts))
    amount = cost_of(rates, tokens, call.max_output_tokens, call.units) if priced else call.ceiling_usd
    if amount > op.max_cost:
        alerts.append(f"The call's highest cost {amount} is above the catalogue's {op.max_cost} for {op.name}")
    return Plan(op.provider, amount, rates if priced else {}, tuple(alerts))


def settle_cost(rates, receipt):
    """The real cost from a receipt, or None when it cannot be worked out: never an exception."""
    try:
        if receipt.cost is not None:
            return receipt.cost if isinstance(receipt.cost, Decimal) and receipt.cost.is_finite() and receipt.cost >= 0 \
                else None
        tokens = dict(receipt.input_tokens)
        if not rates or (not tokens and receipt.output_tokens is None):
            return None
        if ("output" in rates and receipt.output_tokens is None) or (
                any(kind not in ("output", "unit") for kind in rates) and not tokens):
            return None  # a figure the hold was priced on is missing, so what it cost is not known
        if not _whole(*tokens.values(), receipt.output_tokens or 0):
            return None
        known = {kind: Decimal(rate) for kind, rate in rates.items()}
        highest = max(known.values())  # a type the hold did not expect is priced at the dearest rate it did
        priced = {kind: known.get(kind, highest) for kind in tokens}
        priced["output"] = known.get("output", highest)
        return cost_of(priced, tokens, receipt.output_tokens or 0, 0)
    except (ArithmeticError, TypeError, ValueError, AttributeError):
        return None
