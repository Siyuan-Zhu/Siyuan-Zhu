"""The principles that a page answers to, and the fresh eyes that look for them, read from principles.toml.

loose() finds a principle that nothing carries out, and a check or a reviewer that serves none. question() puts a reviewer's question together, read_answer()
takes the answer apart, carried() says what of tonight's sentence that does, first() and after() ask what holds a page together and whether it still does, stops() says which fault keeps a page back, and weigh() which one is mended first.
"""
from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from importlib import import_module
import inspect
import json
from pathlib import Path
import re
import tomllib
from types import ModuleType
from typing import Any

from src.site_publish import answers

FILE = Path(__file__).with_name("principles.toml")
LOOKED = ("measure", "untouched", "composition", "in_view")   # the modules whose checks have to serve a principle
FAULTS = ("list[str]", "list[Reason]", "str | None")   # what a check returns: its faults, in words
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


def match(data: Mapping[str, Any], field: str, said: str, tonight: Night) -> str:
    """The question that holds what an eye has said against tonight's sentence."""
    form = data["match"]
    return f"{form['question'].replace('WHAT', form['what'][field])}\nAs JSON:\n{json.dumps({'description': said, 'night': ': '.join(tonight)}, ensure_ascii=False)}"


def read_match(text: str, tonight: Night) -> tuple[str, str]:
    """The words of tonight that are done, and the words that carry its point and aren't. Either may be empty. Raises ValueError when the answer can't be used, and
    that is also when it quotes words that don't stand there, or names words for nothing done."""
    answer = _json(text)
    if type(answer) is not dict or set(answer) != {"done", "says", "lost"} or any(one is not None and type(one) is not str for one in answer.values()):
        raise ValueError("done, says and lost are each a sentence or words, or null")
    if answer["done"] is None and answer["says"] is not None:
        raise ValueError("says is null when nothing is done")
    there = set(re.findall(r"\w+", " ".join(tonight).casefold()))
    for name in ("says", "lost"):
        words = set(re.findall(r"\w+", (answer[name] or "").casefold()))
        if not words <= there or answer[name] is not None and not words:
            raise ValueError(f"{name} is copied from tonight's word or sentence, word for word")
    return answer["says"] or "", answer["lost"] or ""


def carried(data: Mapping[str, Any], field: str, said: str, tonight: Night, ask: Callable[[str, Callable[[str], tuple[str, str]]], tuple[str, str] | None]) -> tuple[str, str] | None:
    """What of tonight's sentence is done by what happens on a page, or answers a touch, and what isn't (read_match). When nothing is done it's asked once more, and
    counts only when it comes again. ask puts a question and reads its answer with the function that it's given; None is no answer, and then nobody knows."""
    for _ in range(2):
        told = ask(match(data, field, said, tonight), lambda text: read_match(text, tonight))
        if told is None or told[0]:
            return told
    return told


def _about_the_page(data: Mapping[str, Any], which: str, said: Sequence[Any]) -> str:
    return f"{data['held'][which]}\nAs JSON:\n{json.dumps(list(said), ensure_ascii=False)}"


def first(data: Mapping[str, Any], said: Sequence[tuple[str, str]]) -> str:
    """The question whether what was said of a page is so, and what in the picture it hangs on. Each sentence comes after its kind: "place", the word's, or "parts", two that answer each other."""
    return _about_the_page(data, "first", [{"about": about, "says": says} for about, says in said])


def read_first(text: str, many: int) -> list[dict[str, Any]]:
    """For each sentence whether it is so, and what it hangs on. It can hold a page together only with both. Raises ValueError when the answer can't be used."""
    return _each(text, "said", many, "so", "hangs_on")


def after(data: Mapping[str, Any], said: Sequence[str]) -> str:
    """The question whether what was so of a page before a change still is."""
    return _about_the_page(data, "after", said)


def read_after(text: str, many: int) -> list[dict[str, Any]]:
    return _each(text, "held", many, "still", "now")


def _each(text: str, name: str, many: int, yes: str, words: str) -> list[dict[str, Any]]:
    """An answer with one entry for each sentence: a yes or no, and words or null."""
    answer = _json(text)
    if type(answer) is not dict or set(answer) != {name} or type(answer[name]) is not list or len(answer[name]) != many:
        raise ValueError(f"{name} holds one entry for each sentence, in their order: {many}")
    for one in answer[name]:
        if type(one) is not dict or set(one) != {yes, words} or type(one[yes]) is not bool or one[words] is not None and type(one[words]) is not str:
            raise ValueError(f"each entry needs exactly: {yes}, true or false, and {words}, words or null")
    return answer[name]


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
