"""How an answer of a model is read: JSON with exactly the asked keys, and sentences that keep to one line."""
from __future__ import annotations

import json
from typing import Any

from src.zeitgeist.photo_facts import _FENCE

LINE = 200           # the most letters of one sentence. Nobody counts them exactly, so a longer one loses its end and isn't asked again
MOST = 20000         # letters of an answer


class Broken(ValueError):
    """An answer that doesn't have the asked form."""


def cut(sentence: str) -> str:
    return sentence if len(sentence) <= LINE else sentence[:LINE].rsplit(" ", 1)[0]


def data(text: Any, keys: set[str]) -> dict[str, Any]:
    if not isinstance(text, str) or len(text) > MOST:
        raise Broken("no answer")
    fenced = _FENCE.match(text.strip())
    try:
        found = json.loads(fenced[1] if fenced else text)
    except (ValueError, RecursionError):
        raise Broken("not JSON") from None
    if type(found) is not dict or set(found) != keys:
        raise Broken(f"the answer needs exactly: {', '.join(sorted(keys))}")
    return found


def line(value: Any, name: str, empty: bool = False) -> str:
    value = cut(" ".join(value.split())) if type(value) is str else ""   # every kind of space, a new line too, is one plain space
    if not value.isprintable() or not (empty or value):
        raise Broken(f"{name} is one plain sentence")
    return value
