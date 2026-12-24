"""No principle without something that carries it out, and no check or reviewer without a principle. See src/site_publish/principles.toml."""
from __future__ import annotations

from copy import deepcopy
import json

import pytest

from src.site_publish import composition, principles as book
from src.site_publish.principles import APPLE, GROUPS, LOOKED, after, checks, first, read_after, read_first, load, loose, question, match, carried, read_answer, read_match, stops, weigh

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


TONIGHT = ("Ingathering", "The seasonal harvest of gratitude and assembly.")


SAID = ["On a computer: it ends at the lamp", "The bar runs along the table."]


def test_what_holds_a_page_together_is_asked_in_the_sentences_as_they_were_said() -> None:
    kinds = [{"about": "place", "says": SAID[0]}, {"about": "parts", "says": SAID[1]}]
    for asked, sentences in ((first(DATA, [("place", SAID[0]), ("parts", SAID[1])]), kinds), (after(DATA, SAID), SAID)):
        assert json.loads(asked.splitlines()[-1]) == sentences and "said.json" not in asked
    assert set(DATA["held"]["pictures"]) <= {name for one in DATA["reviewer"] for name in one["pictures"]}


def test_both_answers_come_whole() -> None:
    told = [{"so": True, "hangs_on": "the lamp"}, {"so": True, "hangs_on": None}, {"so": False, "hangs_on": "the lamp"}, {"so": True, "hangs_on": ""}]
    assert read_first(json.dumps({"said": told}), 4) == told
    after_it = [{"still": True, "now": None}, {"still": False, "now": "it ends at the door"}]
    assert read_after(json.dumps({"held": after_it}), 2) == after_it


@pytest.mark.parametrize("wrong", [{"held": []}, {"said": [{"so": True, "hangs_on": None}]}, {"said": [{"so": "yes", "hangs_on": None}] * 2}, {"said": [{"so": True}] * 2}, {"said": [{"so": True, "hangs_on": 1}] * 2}, []])
def test_an_answer_about_other_sentences_is_refused(wrong) -> None:
    with pytest.raises(ValueError):
        read_first(json.dumps(wrong), 2)


def test_the_second_eye_gets_the_words_and_no_picture() -> None:
    asked = match(DATA, "gave", "Strokes are tied into bundles.", TONIGHT)
    assert json.loads(asked.rsplit("As JSON:\n", 1)[1]) == {"description": "Strokes are tied into bundles.", "night": "Ingathering: The seasonal harvest of gratitude and assembly."}
    assert "WHAT" not in asked and DATA["match"]["what"]["gave"] in asked


@pytest.mark.parametrize("done, says, lost, told", [("Strokes are tied.", "harvest of gratitude and assembly", None, ("harvest of gratitude and assembly", "")), ("Strokes are counted.", "Harvest …", "assembly", ("Harvest …", "assembly")),
                                                    ("Color comes.", None, "assembly", ("", "assembly")), (None, None, None, ("", ""))])
def test_what_is_done_of_tonight_and_what_isnt(done: str | None, says: str | None, lost: str | None, told: tuple[str, str]) -> None:
    assert read_match(json.dumps({"done": done, "says": says, "lost": lost}), TONIGHT) == told


@pytest.mark.parametrize("wrong", [{"says": "warmth"}, {"says": ""}, {"lost": "warmth"}, {"lost": " "}, {"done": None, "says": "harvest"}, {"done": 1}, {"more": None}])
def test_a_match_that_cant_be_used_is_refused(wrong: dict) -> None:
    with pytest.raises(ValueError):
        read_match(json.dumps({"done": "It glows.", "says": None, "lost": None, **wrong}), TONIGHT)
    with pytest.raises(ValueError):
        read_match('["a", "b"]', TONIGHT)


NOTHING, PART = ("", "assembly"), ("harvest", "assembly")


@pytest.mark.parametrize("answers, told", [([PART], PART), ([NOTHING, PART], PART), ([NOTHING, NOTHING], NOTHING), ([None], None), ([NOTHING, None], None)])
def test_nothing_is_asked_once_more(answers: list, told: tuple[str, str] | None) -> None:
    left = list(answers)
    assert carried(DATA, "happens", "It rains.", TONIGHT, lambda text, read: left.pop(0)) == told
    assert left == []
