"""The people question: its switch, its paragraph, the reading of the answer and the counts. Synthetic data only."""

from __future__ import annotations

import json
import re
from types import SimpleNamespace

import pytest

from src.zeitgeist import people

PROMPT = "Intro line.\nTop Candidate Clusters:\n- Cluster c_one: sample_titles=['a']\nReturn JSON with keys: word, gloss."
SHOWN = ("- Cluster c_one: commission_score=1.50, keywords=['x'], sample_titles=['Loom study', 'Weft study']\n"
         "- Cluster c_two: commission_score=0.75, keywords=['y'], sample_titles=['3.5 million lost at the loom']")
NUMBERED = SHOWN.replace("'Loom study', 'Weft study'", "'1.1 Loom study', '1.2 Weft study'").replace(
    "'3.5 million", "'2.1 3.5 million")


@pytest.mark.parametrize("value, expected", [(None, False), ("0", False), ("true", False), ("1", True)])
def test_the_switch_is_on_only_for_one(value, expected):
    environ = {} if value is None else {people.SWITCH_ENV: value}
    assert people.enabled(environ) is expected


def test_the_paragraph_goes_before_the_return_line_and_nothing_else_moves():
    head, tail = PROMPT.split("Return JSON with keys")
    assert people.add(PROMPT) == head + people.PARAGRAPH + "Return JSON with keys" + tail


def test_the_last_return_line_is_the_one_used_and_a_prompt_without_one_is_refused():
    prompt = "- Cluster c_one: sample_titles=['x']\nReturn JSON with keys: from a post\n" + PROMPT
    assert people.add(prompt).index(people.PARAGRAPH) > prompt.index("from a post")
    with pytest.raises(ValueError):
        people.add("no such line")


def test_the_paragraph_asks_for_the_two_keys_in_the_sentences_of_the_spec():
    for text in ("people (at most two sentences", "people_posts", "Do not avoid a difficult subject",
                 "say what the people in the chosen candidate's posts are going through"):
        assert text in people.PARAGRAPH


# No kind of event, group, faith, place, side, feeling or tone may be written into the paragraph.
FORBIDDEN = (
    "death|dead|die|died|kill|killed|murder|attack|war|bomb|shoot|shooting|victim|weapon|wreckage|violence|"
    "disaster|crash|accident|crime|terror|massacre|"
    "faith|church|mosque|synagogue|temple|god|prayer|muslim|christian|jewish|hindu|buddhist|atheist|"
    "israel|gaza|ukraine|russia|america|europe|africa|asia|"
    "left|right|liberal|conservative|party|"
    "grief|grieve|sad|sorrow|mourn|fear|anger|hope|joy|joyful|cheer|pun|irony|ironic|playful|"
    "sober|solemn|quiet|respectful|plain|serious|grave|tragic|tragedy|celebration"
)


def test_the_paragraph_holds_no_event_group_feeling_or_tone():
    words = set(re.findall(r"[a-z']+", people.PARAGRAPH.casefold()))
    assert len(words) > 50
    assert words & set(FORBIDDEN.split("|")) == set()


def _take(reply, shown=SHOWN):
    return people.take_answer(json.dumps({"word": "w", **reply}), shown)


def test_an_answer_is_taken_out_of_the_reply_and_read():
    reply, block = _take({"people": "They wait.", "people_posts": ["Loom study", "Weft"]})
    assert reply == {"word": "w"}
    assert (block["status"], block["reason"], block["says"], block["posts"], block["found"]) == (
        "ok", None, "They wait.", ["Loom study", "Weft"], 2)


def test_an_empty_answer_is_a_full_answer():
    reply, block = _take({"people": "", "people_posts": []})
    assert reply == {"word": "w"}
    assert (block["status"], block["reason"], block["says"], block["posts"], block["found"]) == ("ok", None, "", [], 0)


def test_a_missing_answer_is_not_answered_and_the_other_key_is_still_taken_out():
    reply, block = _take({"people_posts": ["Loom"]})
    assert reply == {"word": "w"}
    assert (block["status"], block["reason"], block["says"]) == ("not_answered", "no_answer", None)


@pytest.mark.parametrize("given", [["They wait."], {"a": 1}, 5, True])
def test_an_answer_of_another_kind_is_not_answered(given):
    block = _take({"people": given})[1]
    assert (block["status"], block["reason"], block["says"]) == ("not_answered", "unreadable_answer", None)


def test_a_very_long_answer_is_cut_and_a_posts_value_of_another_kind_is_dropped():
    block = _take({"people": "x" * 9000, "people_posts": "Loom"})[1]
    assert len(block["says"]) == people.MAX_SAYS_CHARS and block["posts"] == [] and block["found"] == 0


def test_the_openings_are_capped_in_number_and_length_and_must_be_text():
    block = _take({"people": "a", "people_posts": ["Loom study"] + [7, None, "y" * 999] + ["z"] * 30})[1]
    assert len(block["posts"]) == people.MAX_OPENINGS
    assert all(isinstance(p, str) and len(p) <= people.MAX_OPENING_CHARS for p in block["posts"])


def test_json_that_is_not_an_object_is_handed_back_parsed_so_the_loop_refuses_it():
    reply, block = people.take_answer("[1, 2]", SHOWN)
    assert reply == [1, 2] and (block["status"], block["reason"]) == ("not_answered", "unreadable_reply")


@pytest.mark.parametrize("raw", ["not json", None, 5])
def test_an_unreadable_reply_is_handed_back_untouched_and_never_raises(raw):
    reply, block = people.take_answer(raw, SHOWN)
    assert reply is raw and (block["status"], block["reason"]) == ("not_answered", "unreadable_reply")


def test_a_fenced_reply_and_a_reply_object_are_read():
    text = "```json\n" + json.dumps({"people": "They wait."}) + "\n```"
    assert people.take_answer(text, SHOWN)[1]["says"] == "They wait."
    assert people.take_answer(SimpleNamespace(text=text), SHOWN)[1]["says"] == "They wait."
    assert people.take_answer({"people": "They wait.", "word": "w"}, SHOWN) == ({"word": "w"}, {
        "status": "ok", "reason": None, "says": "They wait.", "posts": [], "found": 0, "kinds": None, "dropped_at": None})


@pytest.mark.parametrize("openings, expected", [
    (["Loom study"], 1),
    ([" loom   STUDY…"], 1),
    (["Loom study...", "Weft"], 2),
    (["Loom study", "Invented opening"], 1),
    (["", "   ", "…"], 0),
    (["3.5 million lost"], 1),
])
def test_found_counts_the_openings_that_begin_a_shown_title(openings, expected):
    assert _take({"people": "a", "people_posts": openings})[1]["found"] == expected


@pytest.mark.parametrize("openings, expected", [
    (["Loom study"], 1),
    (["1.1 Loom study"], 1),
    (["1.2 weft"], 1),
    (["2.1 3.5 million"], 1),
    (["3.5 million lost"], 1),
    (["1.1 Invented"], 0),
])
def test_found_with_numbered_titles_works_with_or_without_the_number(openings, expected):
    assert _take({"people": "a", "people_posts": openings}, NUMBERED)[1]["found"] == expected


def _item(source, bucket, url="u"):
    return SimpleNamespace(source_id=source, bucket=bucket, url_hash=url)


MIXED = [_item("o1_ig_demo", "ORBIT", "a"), _item("o2_feed", "ORBIT", "b"), _item("m1_feed", "MACRO", "c"),
         _item("m2_feed", "MACRO", "d")]
BLOCK = {"status": "ok", "reason": None, "says": "a", "posts": [], "found": 0, "kinds": None}


def test_kinds_count_the_chosen_themes_posts_by_kind_of_source():
    clusters = [SimpleNamespace(cluster_id="c_one", items=MIXED), SimpleNamespace(cluster_id="c_two", items=[MIXED[2]])]
    assert people.finish(BLOCK, "c_one", clusters)["kinds"] == {"instagram": 1, "feeds": 1, "world": 2}
    assert people.finish(BLOCK, " c_two ", clusters)["kinds"] == {"instagram": 0, "feeds": 0, "world": 1}


def test_kinds_of_a_chosen_link_count_its_member_themes_once():
    one = SimpleNamespace(cluster_id="c_one", items=MIXED[:2])
    two = SimpleNamespace(cluster_id="c_two", items=MIXED[1:])
    link = SimpleNamespace(link_id="link_1", members=(one, two))
    assert people.finish(BLOCK, "link_1", [one, two], [link])["kinds"] == {"instagram": 1, "feeds": 1, "world": 2}


def test_the_extra_group_can_be_the_chosen_one():
    extra = SimpleNamespace(cluster_id="c_extra", items=[MIXED[3]])
    assert people.finish(BLOCK, "c_extra", [], None, extra)["kinds"] == {"instagram": 0, "feeds": 0, "world": 1}


def test_a_choice_that_cannot_be_found_leaves_kinds_empty_and_nothing_raises():
    assert people.finish(BLOCK, "c_none", [])["kinds"] is None
    assert people.finish(BLOCK, "c_one", None)["kinds"] is None


def test_not_answered_names_its_reason():
    assert people.not_answered("x") == {"status": "not_answered", "reason": "x", "says": None, "posts": [],
                                        "found": 0, "kinds": None, "dropped_at": None}
