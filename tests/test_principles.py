"""No principle without something that carries it out, and no check or reviewer without a principle. See src/site_publish/principles.toml."""
from __future__ import annotations

from copy import deepcopy
import json
from random import Random

import pytest

from src.site_publish import composition, principles as book
from src.site_publish.principles import APPLE, GROUPS, LOOKED, checks, load, loose, question, match, belongs, read_answer, read_match, stops, weigh

DATA = load()
THERE = checks(map(book._module, LOOKED))
REVIEWERS = [one["id"] for one in DATA["reviewer"]]
FAULT = {"what": "It is cut.", "about": "act", "picture": 1, "box": [1, 2, 3, 4]}


def answer(reviewer: str, **given) -> str:
    one = next(one for one in DATA["reviewer"] if one["id"] == reviewer)
    return json.dumps({**json.loads(f"{{{one['answer']}}}"), "faults": [], "weaker": None, **given})


def test_nothing_hangs_in_the_air() -> None:
    assert loose(DATA, THERE) == []


def test_the_checks_are_found_by_themselves() -> None:
    assert {"measure._light", "untouched.altered", "composition.repeats"} <= THERE and len(THERE) >= 14


@pytest.mark.parametrize("spoil, said", [
    (lambda data: data["principle"][0].update(carried_by=[]), "nothing carries out photograph"),
    (lambda data: data["principle"][0]["carried_by"].append("check untouched.gone"), "check untouched.gone, which doesn't exist"),
    (lambda data: data["principle"][0]["carried_by"].append("limit nowhere.AT_ALL"), "limit nowhere.AT_ALL, which doesn't exist"),
    (lambda data: data["principle"][0]["carried_by"].append("check composition.MOVES"), "check composition.MOVES, which doesn't exist"),
    (lambda data: data["principle"][0]["carried_by"].append("hope best"), "hope best, which doesn't exist"),
    (lambda data: data["principle"][0]["carried_by"].append("reviewer nobody"), "reviewer nobody, which doesn't exist"),
    (lambda data: data["principle"][0]["carried_by"].remove("check untouched.altered"), "the check untouched.altered serves no principle"),
    (lambda data: data["reviewer"].append({**data["reviewer"][0], "id": "taste"}), "the reviewer taste serves no principle"),
    (lambda data: data["reviewer"][0].update(about={"act": "less"}), "the reviewer meaning speaks about less"),
    (lambda data: data["principle"].append(data["principle"][0]), "photograph stands twice"),
])
def test_what_hangs_in_the_air_is_named(spoil, said: str) -> None:
    data = deepcopy(DATA)
    spoil(data)
    assert any(said in one for one in loose(data, THERE))


def test_a_new_check_has_to_be_filed() -> None:
    assert loose(DATA, THERE | {"measure._new"}) == ["the check measure._new serves no principle"]


def test_a_principle_gives_its_own_reason() -> None:
    for one in DATA["principle"]:
        assert one["group"] in GROUPS and all(one[name].strip() for name in ("name", "why", "here", "ask")) and set(one["apple"]) <= APPLE
    groups = [GROUPS.index(one["group"]) for one in DATA["principle"]]
    assert groups == sorted(groups) and {name for one in DATA["principle"] for name in one["apple"]} == APPLE


def test_every_part_of_a_page_is_looked_at_again_when_it_changes() -> None:
    parts, code_only = {"picture", "frame", "word", "sentence", "moves", "bar", "arrival", "touch", "colours"}, {"icon"}   # the icon is measured, and no eye is asked
    composition._keys({name: 0 for name in ("act", "keep", *parts, *code_only)}, "the file", "act", "picture", "frame", "word", "sentence", "moves", "bar", "arrival", "touch", "keep", "colours", "icon")
    assert {name for one in DATA["reviewer"] for name in one["again_after"]} == parts


@pytest.mark.parametrize("reviewer", REVIEWERS)
def test_a_reviewer_asks_one_side_and_never_says_what_is_meant(reviewer: str) -> None:
    one = next(one for one in DATA["reviewer"] if one["id"] == reviewer)
    asked = question(DATA, reviewer)
    assert 1 <= len(one["about"]) <= (3 if reviewer == "whole" else 2) and len(one["plant"]) >= 2 and one["question"] in asked
    assert not any(name in asked.lower() for name in ("director", "version", "apple", "principle", "reviewer"))
    assert one.get("matched") is None or one["matched"] in json.loads(f"{{{one['answer']}}}") and one["matched"] in DATA["match"]["what"]
    assert read_answer(DATA, reviewer, answer(reviewer), 2)["faults"] == []
    for about, principle in one["about"].items():
        assert [fault["principle"] for fault in read_answer(DATA, reviewer, answer(reviewer, faults=[{**FAULT, "about": about}]), 2)["faults"]] == [principle]


@pytest.mark.parametrize("wrong", [
    {"what": ""}, {"what": None}, {"what": "a\x07b"}, {"about": "place"}, {"about": ["act"]}, {"picture": 0}, {"picture": 3}, {"picture": True}, {"box": [3, 2, 1, 4]},
    {"box": [1, 2, 3, 1001]}, {"box": None}, {"mistake": True}, {"mend": "Move it."},
])
def test_a_fault_that_cant_be_used_is_refused(wrong: dict) -> None:
    with pytest.raises(ValueError):
        read_answer(DATA, "meaning", answer("meaning", faults=[{**FAULT, **wrong}]), 2)
    with pytest.raises(ValueError):
        read_answer(DATA, "meaning", answer("meaning", weaker={**FAULT, **wrong}), 2)


def test_a_fault_in_too_many_words_still_counts() -> None:
    """A good look isn't paid twice because of a line too many."""
    long = "The word lies\non the lamp, " * 12
    found = read_answer(DATA, "meaning", answer("meaning", faults=[{**FAULT, "what": long}]), 2)["faults"]
    assert len(found) == 1 and found[0]["what"].startswith("The word lies on the lamp, The") and len(found[0]["what"]) <= 200


@pytest.mark.parametrize("given", [{"faults": None}, {"faults": [FAULT] * 4}, {"faults": ["It is cut."]}, {"weaker": [FAULT]}, {"more": 1}])
def test_an_answer_that_cant_be_used_is_refused(given: dict) -> None:
    with pytest.raises(ValueError):
        read_answer(DATA, "meaning", answer("meaning", **given), 2)


def test_an_answer_may_stand_in_a_fence_and_nesting_does_not_break_the_night():
    assert read_answer(DATA, "meaning", f"```json\n{answer('meaning')}\n```", 2) == read_answer(DATA, "meaning", answer("meaning"), 2)
    with pytest.raises(ValueError):
        read_answer(DATA, "meaning", "[" * 100_000, 2)


def test_what_is_only_weaker_comes_last_and_never_stops_a_page() -> None:
    said = read_answer(DATA, "meaning", answer("meaning", faults=[FAULT], weaker=FAULT), 2)["faults"]
    assert [(one["mistake"], stops(DATA, one)) for one in said] == [(True, True), (False, False)]


def test_what_stops_a_page_and_what_is_mended_first() -> None:
    said = [{"principle": one, "mistake": mistake} for one, mistake in (("less", False), ("act", False), ("act", True), ("ground", True), ("together", False))]
    assert [stops(DATA, one) for one in said] == [False, False, True, False, False]
    assert [(one["principle"], one["mistake"]) for one in weigh(DATA, said)] == [("act", True), ("ground", True), ("act", False), ("together", False), ("less", False)]


TONIGHT, OTHERS = ("Gaudete", "A pause."), [(f"Word {number}", f"Sentence {number}.") for number in range(10)]


def test_a_match_never_says_which_night_is_tonight_s() -> None:
    places = set()
    for seed in range(60):
        asked, letter = match(DATA, "happens", "The sky takes on color.", TONIGHT, OTHERS[:5], Random(seed))
        told = json.loads(asked.rsplit("As JSON:\n", 1)[1])
        assert told["description"] == "The sky takes on color." and list(told["nights"]) == list("ABCDEF") and len(set(told["nights"].values())) == 6
        assert told["nights"][letter] == "Gaudete: A pause." and "tonight" not in asked.lower() and "WHAT" not in asked
        places.add(letter)
    assert places == set("ABCDEF")
    with pytest.raises(ValueError):
        match(DATA, "happens", "It rains.", TONIGHT, [TONIGHT, *OTHERS[:4]], Random(1))
    with pytest.raises(ValueError):
        belongs(DATA, "happens", "It rains.", TONIGHT, [TONIGHT, *OTHERS[:9]], Random(1), lambda text, read: False)


@pytest.mark.parametrize("first, second, said", [("C", None, True), ("C", "A", True), ("A", "C", False), (None, "C", False), (None, None, False), ("A", "B", False)])
def test_what_belongs_to_tonight(first: str | None, second: str | None, said: bool) -> None:
    assert read_match(DATA, json.dumps({"first": first, "second": second}), "C") is said


@pytest.mark.parametrize("wrong", ['{"first": "G", "second": null}', '{"first": "AB", "second": null}', '{"first": "", "second": null}', '{"first": 1, "second": null}', '{"first": "A"}', '["A", "B"]', "A"])
def test_a_match_that_cant_be_used_is_refused(wrong: str) -> None:
    with pytest.raises(ValueError):
        read_match(DATA, wrong, "C")


@pytest.mark.parametrize("answers, said", [([True], True), ([False, True], True), ([False, False], False), ([None], None), ([False, None], None)])
def test_a_no_is_asked_again_with_other_nights(answers: list, said: bool | None) -> None:
    asked, left = [], list(answers)
    assert belongs(DATA, "happens", "It rains.", TONIGHT, OTHERS, Random(3), lambda text, read: asked.append(text) or left.pop(0)) is said
    nights = [night for text in asked for night in json.loads(text.rsplit("As JSON:\n", 1)[1])["nights"].values()]
    assert left == [] and nights.count("Gaudete: A pause.") == len(answers) and len(set(nights)) == 1 + 5 * len(answers)   # no other night comes twice
