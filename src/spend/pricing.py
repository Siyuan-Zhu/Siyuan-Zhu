"""What a call can cost, from the catalogue. Pure: no clock, no store.

Pricing never refuses a call that is in the catalogue. Whatever does not fit is booked at its cost and reported.
"""
from dataclasses import dataclass
from decimal import Decimal
from typing import Mapping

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
    rates = dict(op.input_rates)  # every rate of the operation goes on the hold, so a receipt is priced at all of them
    if op.output_rate:
        rates["output"] = op.output_rate
    if op.unit_rate:
        rates["unit"] = op.unit_rate

    def highest(reason, *alerts):
        return Plan(op.provider, op.max_cost, rates, (*alerts, f"{reason}, so {op.name} is booked at its highest cost"))

    if not isinstance(call.input_tokens, Mapping):
        return highest("The call's input tokens are not a mapping")
    tokens = dict(call.input_tokens)
    if not _whole(*tokens.values(), call.images, call.input_bytes, call.max_output_tokens, call.units):
        return highest("The call's counts are not whole numbers")
    if call.images and not tokens.get("image"):
        tokens["image"] = call.images * op.image_tokens_per_image
    if op.input_rates and not any(tokens.values()):
        return highest("The call has no input tokens to price")
    if op.output_rate and not call.max_output_tokens:
        return highest("The call has no output allowance")
    if op.unit_rate and not call.units:
        return highest("The call has no unit count")
    alerts = []
    over = [name for name, value, limit in (
        ("input tokens", sum(tokens.values()), op.max_input_tokens), ("images", call.images, op.max_input_images),
        ("bytes", call.input_bytes, op.max_input_bytes), ("output tokens", call.max_output_tokens, op.max_output_tokens))
        if value > limit]
    if over:
        alerts.append(f"The call is above the catalogue's {', '.join(over)} for {op.name}")
    if call.thinking_level is not None and call.thinking_level not in op.thinking_levels:
        alerts.append(f"Thinking level {call.thinking_level!r} is not in the catalogue for {op.name}")
    if not rates:  # no rates at all: the provider's own charge limit is the price
        if not _money(call.ceiling_usd):
            return highest("The call names no charge limit")
        amount = call.ceiling_usd
    else:
        dearest = max((rate for _, rate in op.input_rates), default=None)
        for kind in (kind for kind, n in tokens.items() if n and kind not in rates):
            if dearest is None:
                return highest(f"{op.name} has no input rates", *alerts)
            rates[kind] = dearest
            alerts.append(f"No {kind} rate for {op.name}; booked at its dearest input rate")
        amount = cost_of(rates, tokens, call.max_output_tokens, call.units)
    if amount > op.max_cost:
        alerts.append(f"The call's highest cost {amount} is above the catalogue's {op.max_cost} for {op.name}")
    return Plan(op.provider, amount, rates, tuple(alerts))


def settle_cost(rates, receipt):
    """The real cost from a receipt, or None when it cannot be worked out: never an exception."""
    try:
        if receipt.cost is not None:
            return receipt.cost if isinstance(receipt.cost, Decimal) and receipt.cost.is_finite() and receipt.cost >= 0 \
                else None
        if "unit" in rates or not rates:
            return None  # a receipt carries no unit count, so a per-unit hold or one with no rates needs the cost itself
        inputs = {kind: Decimal(rate) for kind, rate in rates.items() if kind not in ("output", "unit")}
        tokens = dict(receipt.input_tokens)
        if (inputs and not tokens) or ("output" in rates and receipt.output_tokens is None):
            return None  # a figure the hold was priced on is missing, so what it cost is not known
        if not _whole(*tokens.values(), receipt.output_tokens or 0) or (tokens and not inputs):
            return None
        dearest = max(inputs.values(), default=None)  # a type the hold did not expect is priced at the dearest input rate
        priced = {kind: inputs.get(kind, dearest) for kind in tokens}
        priced["output"] = Decimal(rates.get("output", 0))
        return cost_of(priced, tokens, receipt.output_tokens or 0, 0)
    except (ArithmeticError, TypeError, ValueError, AttributeError):
        return None
