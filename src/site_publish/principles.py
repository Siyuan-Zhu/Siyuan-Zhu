"""The principles that a page answers to, and the fresh eyes that look for them, read from principles.toml.

loose() finds a principle that nothing carries out, and a check or a reviewer that serves none. question() puts a reviewer's question together, read_answer()
takes the answer apart, belongs() says whether what an eye has seen is tonight's, stops() says which fault keeps a page back, and weigh() which one is mended first.
"""
from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from importlib import import_module
import inspect
import json
from pathlib import Path
from random import Random
import re
from string import ascii_uppercase
import tomllib
from types import ModuleType
from typing import Any

from src.site_publish import answers

FILE = Path(__file__).with_name("principles.toml")
LOOKED = ("measure", "untouched", "composition")   # the modules whose checks have to serve a principle
FAULTS = ("list[str]", "str | None")               # what a check returns: its faults, in words
GROUPS = ("never", "first", "then")
APPLE = {"purpose", "agency", "responsibility", "familiarity", "flexibility", "simplicity", "craft", "delight"}
FENCE = re.compile(r"```(?:json)?\s*(.*?)\s*```\Z", re.DOTALL)   # an answer may stand in a fence
MOST = 3        # faults in one answer

Night = tuple[str, str]     # a word and its sentence


def load(file: Path = FILE) -> dict[str, Any]:
    return tomllib.loads(file.read_text("utf-8"))


def _module(name: str) -> ModuleType:
    return import_module(f"src.site_publish.{name}")


def checks(modules: Iterable[ModuleType]) -> set[str]:
    """Every function that returns faults in words, as module.function."""
    return {f"{module.__name__.rsplit('.', 1)[-1]}.{name}" for module in modules for name, one in inspect.getmembers(module, inspect.isfunction)
            if one.__module__ == module.__name__ and str(inspect.signature(one).return_annotation) in FAULTS}


def _stands(name: str) -> bool:
    module, _, thing = name.partition(".")
    try:
        return hasattr(_module(module), thing)
    except ModuleNotFoundError:
        return False


def loose(data: Mapping[str, Any], there: set[str]) -> list[str]:
    """What hangs in the air: principles that nothing carries out, and checks (there) and reviewers that serve no principle."""
    ids, reviewers = [one["id"] for one in data["principle"]], {one["id"]: one for one in data["reviewer"]}
    found, used = [f"{one} stands twice" for one in sorted({one for one in ids if ids.count(one) > 1})], set()
    for one in data["principle"]:
        if not one["carried_by"]:
            found.append(f"nothing carries out {one['id']}")
        for carrier in one["carried_by"]:
            kind, _, name = carrier.partition(" ")
            real = {"check": name in there, "reviewer": name in reviewers, "limit": _stands(name)}
            if not real.get(kind):
                found.append(f"{one['id']} is carried out by {carrier}, which doesn't exist")
            used.add(carrier)
    found += [f"the check {name} serves no principle" for name in sorted(there) if f"check {name}" not in used]
    for name, one in reviewers.items():
        serves = {principle["id"] for principle in data["principle"] if f"reviewer {name}" in principle["carried_by"]}
        if not serves:
            found.append(f"the reviewer {name} serves no principle")
        elif serves != set(one["about"].values()):
            found.append(f"the reviewer {name} speaks about {', '.join(sorted(one['about'].values()))}, and carries out {', '.join(sorted(serves))}")
    return found


def _json(text: str) -> Any:
    fenced = FENCE.match(text.strip())
    try:
        return json.loads(fenced[1] if fenced else text)
    except RecursionError:
        raise ValueError("not JSON") from None


def served(data: Mapping[str, Any], serves: Any, by: str) -> str | None:
    """What is wrong with the reasons of a page's parts, in a sentence, or None. Each part that is chosen names the one principle that it was chosen for tonight,
    and what does the act names the act."""
    if type(serves) is not dict or set(serves) != set(data["serves"]):
        return f"serves names one principle for each of these: {', '.join(data['serves'])}"
    for part, can in data["serves"].items():
        if serves[part] not in can:
            return f"{part} can serve {', '.join(can)}"
    if not any(serves[part] == "act" for part in data["does"][by]):
        return f"the {by} does the act, so {' or '.join(data['does'][by])} serves act"
    return None


def weighed(data: Mapping[str, Any], weight: Mapping[str, Any]) -> tuple[dict[str, Any], dict[str, str]]:
    """The principles in the order that they weigh just now, and a sentence for some of them. weight is a private file that is read anew every night: order holds
    ids, the heaviest first, and tell under an id is its sentence. The order counts inside a group only. Raises ValueError when it can't be read."""
    order, there = weight.get("order", []), {one["id"] for one in data["principle"]}
    given = {name: value for name, value in weight.items() if name != "order"}
    if type(order) is not list or not all(type(name) is str for name in order) or not set(order) | set(given) <= there or any(type(value) is not dict or type(value.get("tell", "")) is not str for value in given.values()):
        raise ValueError("the weight of the principles can't be read")
    rank = lambda one: (GROUPS.index(one["group"]), order.index(one["id"]) if one["id"] in order else len(order))
    return {**data, "principle": sorted(data["principle"], key=rank)}, {name: value["tell"] for name, value in given.items() if value.get("tell")}


def question(data: Mapping[str, Any], reviewer: str) -> str:
    """What one fresh eye is asked, whole. It is told nothing of tonight, not even the word."""
    one, shared = next(one for one in data["reviewer"] if one["id"] == reviewer), data["review"]
    return "\n".join((shared["opening"], one["question"], shared["closing"], f"{{{one['answer']}, {shared['answer']}}}"))


def match(data: Mapping[str, Any], field: str, said: str, tonight: Night, others: Sequence[Night], lot: Random) -> tuple[str, str]:
    """The question that sorts what an eye has said to one of six nights, and the letter that is tonight's. others holds five past nights."""
    form = data["match"]
    if len(others) != form["nights"] - 1 or tonight in others:
        raise ValueError(f"a match needs {form['nights'] - 1} nights beside tonight")
    nights = [tonight, *others]
    lot.shuffle(nights)
    told = {"description": said, "nights": {letter: f"{word}: {sentence}" for letter, (word, sentence) in zip(ascii_uppercase, nights)}}
    return f"{form['question'].replace('WHAT', form['what'][field])}\nAs JSON:\n{json.dumps(told, ensure_ascii=False)}", ascii_uppercase[nights.index(tonight)]


def read_match(data: Mapping[str, Any], text: str, tonight: str) -> bool:
    """Whether what the eye has said belongs to tonight: only when it names tonight first. Raises ValueError when the answer can't be used."""
    answer, letters = _json(text), ascii_uppercase[:data["match"]["nights"]]
    if type(answer) is not dict or set(answer) != {"first", "second"} or any(one is not None and (type(one) is not str or len(one) != 1 or one not in letters) for one in answer.values()):
        raise ValueError(f"first and second are each a letter from A to {letters[-1]}, or null")
    return answer["first"] == tonight


def belongs(data: Mapping[str, Any], field: str, said: str, tonight: Night, others: Sequence[Night], lot: Random, ask: Callable[[str, Callable[[str], bool]], bool | None]) -> bool | None:
    """Whether what happens on a page, or answers a touch, belongs to tonight's sentence. A no is asked once more with five other nights, and counts only when it
    comes again. others are past nights, ten at least. ask puts a question and reads its answer with the function that it's given; None is no answer, and then nobody knows."""
    many, past = data["match"]["nights"] - 1, [night for night in dict.fromkeys(others) if night != tonight]
    if len(past) < 2 * many:
        raise ValueError(f"whether something belongs to a night can't be asked with fewer than {2 * many} others")
    drawn = lot.sample(past, 2 * many)
    for five in (drawn[:many], drawn[many:]):
        asked, letter = match(data, field, said, tonight, five, lot)
        if (told := ask(asked, lambda text: read_match(data, text, letter))) is not False:
            return told
    return False


def _named(one: Any, about: Mapping[str, str], pictures: int, wrong: bool) -> dict[str, Any]:
    if type(one) is not dict or set(one) != {"what", "about", "picture", "box"}:
        raise ValueError("each fault, and what is weaker, needs exactly: what, about, picture, box")
    one = {**one, "what": answers.line(one["what"], "what")}
    if type(one["about"]) is not str or one["about"] not in about:
        raise ValueError(f"about is one of: {', '.join(about)}")
    if type(one["picture"]) is not int or not 1 <= one["picture"] <= pictures:
        raise ValueError(f"picture is a number from 1 to {pictures}")
    box = one["box"]
    if type(box) is not list or len(box) != 4 or any(type(side) is not int or not 0 <= side <= 1000 for side in box) or not (box[0] < box[2] and box[1] < box[3]):
        raise ValueError("box is [ymin, xmin, ymax, xmax] in thousandths of the picture")
    return {**one, "mistake": wrong, "principle": about[one["about"]]}


def read_answer(data: Mapping[str, Any], reviewer: str, text: str, pictures: int) -> dict[str, Any]:
    """A reviewer's answer. faults holds what is wrong (mistake is true) and after it what is only weaker (mistake is false), each with its principle.
    Raises ValueError when the answer can't be used."""
    one, answer = next(one for one in data["reviewer"] if one["id"] == reviewer), _json(text)
    wanted = {"faults", "weaker"} | set(json.loads(f"{{{one['answer']}}}"))
    if type(answer) is not dict or set(answer) != wanted:
        raise ValueError(f"the answer needs exactly: {', '.join(sorted(wanted))}")
    for name, example in json.loads(f"{{{one['answer']}}}").items():
        given = answer[name]
        if type(given) is not type(example) and not (type(example) in (str, type(None)) and (given is None or type(given) is str)):
            raise ValueError(f"{name} has the wrong form")
    if type(answer["faults"]) is not list or len(answer["faults"]) > MOST:
        raise ValueError(f"faults is a list of at most {MOST}, and empty when nothing is wrong")
    named = [(fault, True) for fault in answer["faults"]] + ([] if answer["weaker"] is None else [(answer["weaker"], False)])
    return {**answer, "faults": [_named(each, one["about"], pictures, wrong) for each, wrong in named]}


def stops(data: Mapping[str, Any], fault: Mapping[str, Any]) -> bool:
    """Whether a page with this fault can't go up. A second fresh eye has to see it too, and that is for whoever asks."""
    return fault["mistake"] and next(one["group"] for one in data["principle"] if one["id"] == fault["principle"]) != "then"


def weigh(data: Mapping[str, Any], faults: Iterable[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    """The one to mend first at the front: mistakes before weaker choices, then in the order of the principles."""
    order = [one["id"] for one in data["principle"]]
    return sorted(faults, key=lambda one: (not one["mistake"], order.index(one["principle"])))
