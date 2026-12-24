"""The cards of the parts that a page is composed of, read from parts.toml.

told() is what the art director is told of them. refused() says from the cards alone why a choice can't be built; the tests hold it against what
composition.py and the builder really do. loose() finds a card without a home: a word of the night's file that has no card, a card for no such word, a
test or a function that isn't there.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path
import re
import tomllib
from typing import Any

from src.site_publish import composition as made

FILE = Path(__file__).with_name("parts.toml")
ROOT = FILE.parents[2]
WORDS = {"picture": made.PICTURES, "frame": made.FRAMES, "place": made.PLACES, "phone": (made.ON_IT, *made.BESIDE_IT), "moves": made.MOVES, "sentence": made.SENTENCES, "bar": made.BARS, "arrival": made.ARRIVALS, "touch": made.TOUCHES,
         "icon": ("color", "ink"), "always": ("credits", "colours", "controls")}   # always: on every page, and nobody chooses it
SAID = ("says", "does", "needs", "fails", "costs")   # what every card says, in this order


def load(file: Path = FILE) -> list[dict[str, Any]]:
    return tomllib.loads(file.read_text("utf-8"))["part"]


def _list(value: str | Sequence[str]) -> list[str]:
    return [value] if isinstance(value, str) else list(value)


def told(cards: Sequence[Mapping[str, Any]]) -> str:
    """The parts that can be built and that nothing holds back, for the art director: what each is, what it needs from the night, and what it can't stand without."""
    lines = []
    for of in WORDS:
        lines.append({"always": "on every page:", "phone": "on a phone:"}.get(of, f"{of}:"))
        for card in cards:
            if card["of"] == of and card.get("built", True) and not card.get("held"):
                only = "; ".join(f"only with {part} {' or '.join(_list(values))}" for part, values in card.get("only", {}).items())
                lines.append(f"- {', '.join(_list(card['name']))}: {card['says']}. It needs: {card['needs']}{f' ({only})' if only else ''}")
    return "\n".join(lines)


def held(cards: Sequence[Mapping[str, Any]], of: str, name: str) -> str | None:
    """Why this part can be built and still waits for somebody to pass it."""
    return next((card["held"] for card in cards if card["of"] == of and name in _list(card["name"]) and card.get("held")), None)


def refused(cards: Sequence[Mapping[str, Any]], chosen: Mapping[str, str]) -> str | None:
    """Why these choices can't be built together, by the cards. chosen names one word for each part."""
    for card in cards:
        if chosen.get(card["of"]) not in _list(card["name"]):
            continue
        if not card.get("built", True):
            return f"no page has {card['of']} {chosen[card['of']]} yet"
        for part, values in card.get("only", {}).items():
            if chosen[part] not in _list(values):
                return f"{card['of']} {chosen[card['of']]} stands only with {part} {' or '.join(_list(values))}"
    return None


def _there(place: str) -> bool:
    """Whether path:name exists: a function in a Python file, a test by its title in a script, or a whole file."""
    path, _, name = place.partition(":")
    if not (file := ROOT / path).is_file():
        return False
    return not name or bool(re.search(rf"def {re.escape(name)}\(|test\('{re.escape(name)}'", file.read_text("utf-8")))


def loose(cards: Sequence[Mapping[str, Any]]) -> list[str]:
    """What hangs in the air."""
    have = [(card["of"], name) for card in cards for name in _list(card["name"])]
    want = [(of, name) for of, names in WORDS.items() for name in names]
    found = [f"{of} {name} has no card" for of, name in want if (of, name) not in have]
    found += [f"there is a card for {of} {name}, and no such word" for of, name in have if (of, name) not in want]
    found += [f"{of} {name} has two cards" for of, name in sorted({one for one in have if have.count(one) > 1})]
    for card in cards:
        title = f"{card['of']} {', '.join(_list(card['name']))}"
        found += [f"{title} doesn't say: {part}" for part in SAID if not str(card.get(part, "")).strip()]
        found += [f"{title} is proven by nothing"] * (not card.get("proven_by"))
        found += [f"{title} names {place}, which isn't there" for place in (*card.get("made_by", ()), *card.get("proven_by", ())) if not _there(place)]
        found += [f"{title} stands only with {part} {name}, and there is no such word" for part, names in card.get("only", {}).items() for name in _list(names) if name not in WORDS.get(part, ())]
        if card.get("built", True) and not card.get("seen") and not card.get("waits"):
            found.append(f"{title} has stood on no night, and doesn't say so")
    return found
