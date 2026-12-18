"""The grave-day question: its switch, its paragraph and the reading of the Director's answer. Synthetic data only."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from src.zeitgeist import grave_day

PROMPT = "Intro line.\nTop Candidate Clusters:\n- Cluster c_one: sample_titles=['a']\nReturn JSON with keys: word, gloss."


@pytest.mark.parametrize("value, expected", [(None, False), ("0", False), ("true", False), ("1", True)])
def test_the_switch_is_on_only_for_one(value, expected):
    environ = {} if value is None else {grave_day.SWITCH_ENV: value}
    assert grave_day.enabled(environ) is expected


def test_the_paragraph_goes_before_the_return_line_and_nothing_else_moves():
    changed = grave_day.add(PROMPT)
    head, tail = PROMPT.split("Return JSON with keys")
    assert changed == head + grave_day.PARAGRAPH + "Return JSON with keys" + tail
    assert changed.endswith(PROMPT.rsplit("\n", 1)[1])


def test_the_paragraph_asks_for_both_keys_and_does_not_avoid_the_subject():
    assert "about_deaths_or_attack" in grave_day.PARAGRAPH and "about_deaths_why" in grave_day.PARAGRAPH
    assert "Do not avoid such a candidate" in grave_day.PARAGRAPH


def test_the_last_return_line_is_the_one_used():
    prompt = "- Cluster c_one: sample_titles=['x']\nReturn JSON with keys: from a post\n" + PROMPT
    assert grave_day.add(prompt).count(grave_day.PARAGRAPH) == 1
    assert grave_day.add(prompt).index(grave_day.PARAGRAPH) > prompt.index("from a post")


def test_a_prompt_without_the_return_line_is_refused():
    with pytest.raises(ValueError):
        grave_day.add("no such line")


def _read(**answer):
    return grave_day.read_answer(json.dumps({"word": "w", **answer}))


@pytest.mark.parametrize("given, expected", [(True, True), (False, False), ("yes", True), ("No", False),
                                              ("TRUE", True), ("false", False)])
def test_an_answer_is_read_as_true_or_false(given, expected):
    block = _read(about_deaths_or_attack=given, about_deaths_why="Because.")
    assert block == {"status": "ok", "reason": None, "answer": expected, "why": "Because."}


def test_a_missing_answer_is_not_answered_with_a_reason():
    assert _read() == {"status": "not_answered", "reason": "no_answer", "answer": None, "why": None}


@pytest.mark.parametrize("given", [["yes"], {"a": 1}, 1, "maybe", ""])
def test_an_answer_of_another_kind_is_not_answered(given):
    block = _read(about_deaths_or_attack=given, about_deaths_why="Kept.")
    assert (block["status"], block["reason"], block["answer"]) == ("not_answered", "unreadable_answer", None)


def test_a_very_long_why_is_cut_and_a_list_why_is_dropped():
    assert len(_read(about_deaths_or_attack=True, about_deaths_why="x" * 5000)["why"]) == grave_day.MAX_WHY_CHARS
    assert _read(about_deaths_or_attack=True, about_deaths_why=["a"])["why"] is None


@pytest.mark.parametrize("raw", ["not json", "[1, 2]", None, 5])
def test_an_unreadable_reply_is_not_answered_and_never_raises(raw):
    block = grave_day.read_answer(raw)
    assert (block["status"], block["reason"]) == ("not_answered", "unreadable_reply")


def test_a_fenced_reply_and_a_reply_object_are_read():
    text = "```json\n" + json.dumps({"about_deaths_or_attack": True}) + "\n```"
    assert grave_day.read_answer(text)["answer"] is True
    assert grave_day.read_answer(SimpleNamespace(text=text))["answer"] is True
    assert grave_day.read_answer({"about_deaths_or_attack": False})["answer"] is False
