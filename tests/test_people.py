"""The people question: its switch, its paragraph, the reading of the answer and the counts. Synthetic data only."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from src.zeitgeist import adk_pipeline as pipeline
from src.zeitgeist import people
from src.zeitgeist.methodology import CachedItem

NOW = "2026-11-21T12:00:00Z"
PROMPT = "Intro line.\nTop Candidate Clusters:\n- Cluster c_one: sample_titles=['a']\nReturn JSON with keys: word, gloss."
SHOWN = ("- Cluster c_one: commission_score=1.50, keywords=['x'], sample_titles=['Loom study', 'Weft study']\n"
         "- Cluster c_two: commission_score=0.75, keywords=['y'], sample_titles=['3.5 million lost at the loom']")
NUMBERED = SHOWN.replace("'Loom study', 'Weft study'", "'1.1 Loom study', '1.2 Weft study'").replace(
    "'3.5 million", "'2.1 3.5 million")


@pytest.mark.parametrize("value, expected", [(None, False), ("0", False), ("true", False), ("1", True)])
def test_the_switch_is_on_only_for_one(value, expected):
    environ = {} if value is None else {people.SWITCH_ENV: value}
    assert people.enabled(environ) is expected


def test_the_paragraph_goes_before_the_return_line_its_keys_before_the_word_and_nothing_else_moves():
    head, tail = PROMPT.split("Return JSON with keys: word")
    assert people.add(PROMPT) == (
        head + people.PARAGRAPH + "Return JSON with keys: people, people_posts, word" + tail)


def test_a_key_list_without_the_word_is_refused():
    with pytest.raises(ValueError):
        people.add("word, gloss in a post\nReturn JSON with keys: other.")


def test_the_last_return_line_is_the_one_used_and_a_prompt_without_one_is_refused():
    prompt = "- Cluster c_one: sample_titles=['x']\nReturn JSON with keys: from a post\n" + PROMPT
    assert people.add(prompt).index(people.PARAGRAPH) > prompt.index("from a post")
    with pytest.raises(ValueError):
        people.add("no such line")


def test_the_paragraph_is_the_approved_text_to_the_character():
    # Approved word for word. A change of this text is a decision, never an edit.
    assert people.PARAGRAPH == (
        "Before you choose the word, say what the people in the chosen candidate's posts are going through. Use "
        "your own words and only what those posts tell. Return it as people (at most two sentences; an empty "
        "string when the posts tell of no one's experience) and people_posts (the first words of each sample "
        "title it rests on, at most five). These two keys are private: put post words in no other key, and do not "
        "repeat the people sentence in any other key. Do not make it heavier or lighter than the posts do, and "
        "treat everyone in them with the same care. Neither avoid nor prefer a difficult subject. When the posts "
        "tell of people's experience, let the word, the gloss, visual_anchor, unsplash_queries and "
        "imagen_commission_prompt be true to your answer.\n"
    )


def _take(reply, shown=SHOWN):
    return people.take_answer(json.dumps({"word": "w", **reply}), shown)


def test_an_answer_is_taken_out_of_the_reply_and_read():
    reply, block = _take({"people": "They wait.", "people_posts": ["Loom study", "Weft study"]})
    assert reply == {"word": "w"}
    assert (block["status"], block["reason"], block["says"], block["posts"], block["found"]) == (
        "ok", None, "They wait.", ["Loom study", "Weft study"], 2)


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
    assert len(block["posts"]) == 5  # As many as the paragraph asks for.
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
        "status": "ok", "reason": None, "says": "They wait.", "posts": [], "found": 0, "kinds": None})


@pytest.mark.parametrize("openings, expected", [
    (["Loom study"], 1),
    ([" loom   STUDY…"], 1),
    (["Loom study...", "Weft study"], 2),
    (["Weft", "Loom stud"], 0),
    (["Loom study", "loom study", "Loom study..."], 1),
    (["3.5 million", "3.5 million lost"], 1),
    (["Loom study", "Invented opening"], 1),
    (["", "   ", "…"], 0),
    (["3.5 million lost"], 1),
])
def test_found_counts_the_openings_that_begin_a_shown_title(openings, expected):
    assert _take({"people": "a", "people_posts": openings})[1]["found"] == expected


@pytest.mark.parametrize("openings, expected", [
    (["Loom study"], 1),
    (["1.1 Loom study"], 1),
    (["1.2 weft study"], 1),
    (["weft"], 0),
    (["1.1 Loom study", "Loom study"], 1),
    (["2.1 3.5 million"], 1),
    (["3.5 million lost"], 1),
    (["1.1 Invented"], 0),
])
def test_found_with_numbered_titles_works_with_or_without_the_number(openings, expected):
    assert _take({"people": "a", "people_posts": openings}, NUMBERED)[1]["found"] == expected


def test_found_counts_a_title_shown_by_two_candidates_once_and_two_titles_with_one_beginning_twice():
    twice = SHOWN + "\n- Link link_1: sample_titles=['Loom study', '3.5 million lost at the loom']"
    assert _take({"people": "a", "people_posts": ["Loom study", "LOOM STUDY"]}, twice)[1]["found"] == 1
    alike = "- Cluster c_one: sample_titles=['Loom study, part one', 'Loom study, part two']"
    assert _take({"people": "a", "people_posts": ["Loom study", "Loom study, part one"]}, alike)[1]["found"] == 2


@pytest.mark.parametrize("codes", [
    (0x7E54, 0x673A, 0x65C1, 0x7684, 0x4EBA, 0x4EEC, 0x7B49, 0x5F85),  # Eight Chinese characters.
    (0xC9C1, 0xC870, 0xD558, 0xB294, 0xC0AC, 0xB78C, 0xB4E4, 0xC758)])  # Eight Korean ones.
def test_an_opening_of_eight_characters_in_a_script_with_short_words_is_found(codes):
    opening = "".join(map(chr, codes))
    cluster = SimpleNamespace(cluster_id="c_one", cluster_keywords=[], commission_score=1.5, velocity=1.0,
                              orbit_resonance=0.5, breakout_surge=0.5, silhouette_score=0.5, w_recent=1.0,
                              items=[CachedItem(url_hash="a", source_id="m1_feed", bucket="MACRO", summary="s",
                                                title=opening + chr(0x3001) + opening, published_at=NOW)])
    for packet in (True, False):
        shown = pipeline._director_prompt_and_block([cluster], [], evidence_packet=packet, now_utc=NOW)[1]
        assert opening in shown
        assert _take({"people": "a", "people_posts": [opening]}, shown)[1]["found"] == 1
        assert _take({"people": "a", "people_posts": [opening[:3]]}, shown)[1]["found"] == 0  # Nine bytes.


def _item(source, bucket, url="u"):
    return SimpleNamespace(source_id=source, bucket=bucket, url_hash=url)


MIXED = [_item("o1_ig_demo", "ORBIT", "a"), _item("o2_feed", "ORBIT", "b"), _item("m1_feed", "MACRO", "c"),
         _item("m2_feed", "MACRO", "d")]


def _kinds(chosen, *offered):
    return people.take_answer({"people": "a", "selected_cluster_id": chosen}, SHOWN, *offered)[1]["kinds"]


def test_kinds_count_the_chosen_themes_posts_by_kind_of_source():
    clusters = [SimpleNamespace(cluster_id="c_one", items=MIXED), SimpleNamespace(cluster_id="c_two", items=[MIXED[2]])]
    assert _kinds("c_one", clusters) == {"instagram": 1, "feeds": 1, "world": 2}
    assert _kinds(" c_two ", clusters) == {"instagram": 0, "feeds": 0, "world": 1}


def test_kinds_of_a_chosen_link_count_its_member_themes_once():
    one = SimpleNamespace(cluster_id="c_one", items=MIXED[:2])
    two = SimpleNamespace(cluster_id="c_two", items=MIXED[1:])
    link = SimpleNamespace(link_id="link_1", members=(one, two))
    assert _kinds("link_1", [one, two], [link]) == {"instagram": 1, "feeds": 1, "world": 2}


def test_the_extra_group_can_be_the_chosen_one():
    extra = SimpleNamespace(cluster_id="c_extra", items=[MIXED[3]])
    assert _kinds("c_extra", [], None, extra) == {"instagram": 0, "feeds": 0, "world": 1}


def test_a_choice_that_cannot_be_found_leaves_kinds_empty_and_nothing_raises():
    assert _kinds("c_none", []) is None
    assert _kinds("c_one", None) is None
    assert _kinds(["c_one"], [SimpleNamespace(cluster_id="c_one", items=None)]) is None


def test_not_answered_names_its_reason():
    assert people.not_answered("x") == {"status": "not_answered", "reason": "x", "says": None, "posts": [],
                                        "found": 0, "kinds": None}
