"""The three numbers David sets in SPEND_LIMITS, read against the maxima held in code."""
from dataclasses import dataclass
from decimal import Decimal
import json


class LimitsError(ValueError):
    """SPEND_LIMITS cannot be trusted. The message is the reason every paid call is refused."""


@dataclass(frozen=True)
class Limits:
    month: Decimal
    day: Decimal
    tests_month: Decimal


CODE_MAXIMUM = Limits(month=Decimal(30), day=Decimal(5), tests_month=Decimal(10))
KEYS = tuple(CODE_MAXIMUM.__dataclass_fields__)


def _object(pairs):
    keys = [key for key, _ in pairs]
    if len(set(keys)) != len(keys):
        raise LimitsError("SPEND_LIMITS repeats a key")
    return dict(pairs)


def _refuse_constant(name):
    raise LimitsError("SPEND_LIMITS holds " + name)


def read_limits(raw):
    """(limits, alerts) from the SPEND_LIMITS text, or LimitsError.

    A value above its code maximum is lowered to it, and a key it does not know is ignored; both are alerts.
    """
    if not isinstance(raw, str) or not raw.strip():
        raise LimitsError("SPEND_LIMITS is missing")
    try:
        data = json.loads(raw, parse_float=Decimal, parse_int=Decimal, parse_constant=_refuse_constant,
                          object_pairs_hook=_object)
    except LimitsError:
        raise
    except ValueError:
        raise LimitsError("SPEND_LIMITS is not valid JSON") from None
    if not isinstance(data, dict) or any(key not in data for key in KEYS):
        raise LimitsError("SPEND_LIMITS needs the keys month, day and tests_month")
    alerts = [f"SPEND_LIMITS has an unknown key {key!r}, which is ignored" for key in data if key not in KEYS]
    values = {}
    for key in KEYS:
        value = data[key]
        if not isinstance(value, Decimal) or not value.is_finite() or value < 0 or (value == 0 and key != "tests_month"):
            raise LimitsError(f"SPEND_LIMITS {key} must be a positive number" + (" or 0" if key == "tests_month" else ""))
        maximum = getattr(CODE_MAXIMUM, key)
        if value > maximum:
            alerts.append(f"SPEND_LIMITS {key} {value} is above the maximum, lowered to {maximum}")
        values[key] = min(value, maximum)
    if values["day"] > values["month"]:
        alerts.append(f"SPEND_LIMITS day {values['day']} is above month, lowered to {values['month']}")
        values["day"] = values["month"]
    return Limits(**values), tuple(alerts)
