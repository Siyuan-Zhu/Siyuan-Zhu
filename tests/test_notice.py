"""The notice instructions: numbered posts, the added question, and what is read back from the reply."""

from __future__ import annotations

import json

import pytest

from src.zeitgeist import adk_pipeline as pipeline
from src.zeitgeist import notice

PACKET = "\n".join([
    "- Cluster c_rail: commission_score=3.10, velocity=2.00, orbit_resonance=1.50, keywords=['rail', 'strike'], "
    "sample_titles=['Trains stop for a third week', \"The station's clock keeps time\"]",
    "- Cluster c_bread: commission_score=2.10, velocity=1.00, orbit_resonance=1.00, keywords=['bread'], "
    "sample_titles=['A bakery gives away its last loaves']",
    "- Link link_1: groups=['c_rail', 'c_bread'], realms=['a', 'b'], sources=2, similarity=0.71, keywords=['rail'], "
    "sample_titles=['Trains stop for a third week']",
])
PROMPT = "Candidates:\n" + PACKET + "\nReturn JSON.\n" + pipeline._SLATE_LINE


def _reply(**extra):
    words = [{"word": f"Synth{i}", "fit": "fits", "angle": "said", "posts": ["1.1"]} for i in range(7)]
    words.append({"word": "Vigil", "fit": "waiting together", "angle": "unsaid", "posts": ["1.1", "1.2"]})
    return {"candidate_words": words, "word": "Vigil", "says_beyond": "The wait became the event.",
            "objection": "It sounds solemn.", "runner_up": "Synth0", **extra}


@pytest.mark.parametrize("value, on", [(None, False), ("0", False), ("true", False), ("1", True)])
def test_each_switch_is_on_only_for_one(value, on):
    for name, enabled in ((notice.SWITCH_ENV, notice.notice_enabled), (notice.PHOTOS_ENV, notice.photos_enabled)):
        assert enabled({} if value is None else {name: value}) is on


def test_titles_are_numbered_and_everything_else_stays():
    numbered, shown = notice.number_posts(PACKET)
    assert shown == {"c_rail": ["1.1", "1.2"], "c_bread": ["2.1"], "link_1": ["1.1"]}
    assert "1.1 Trains stop for a third week" in numbered
    assert "1.2 The station's clock keeps time" in numbered
    assert numbered.replace("1.1 ", "").replace("1.2 ", "").replace("2.1 ", "") == PACKET


def test_a_packet_that_cannot_be_read_is_refused():
    with pytest.raises(ValueError):
        notice.number_posts("- Cluster c_rail: keywords=[], sample_titles=[broken")
    with pytest.raises(ValueError):
        notice.number_posts("- No clusters provided")


def test_the_prompt_gains_the_question_and_the_new_list_line():
    prompt, shown = notice.apply(PROMPT, pipeline._SLATE_LINE)
    assert "does this say something about the day, or only name it?" in prompt
    assert pipeline._SLATE_LINE not in prompt
    assert prompt.startswith("Candidates:\n- Cluster c_rail")
    assert shown["c_rail"] == ["1.1", "1.2"]
    assert notice.PHOTO_TEXT not in prompt
    assert notice.PHOTO_TEXT in notice.apply(PROMPT, pipeline._SLATE_LINE, photos=True)[0]


def test_a_prompt_without_the_list_line_is_refused():
    with pytest.raises(ValueError):
        notice.apply("Candidates:\n" + PACKET, pipeline._SLATE_LINE)


def test_the_reply_gives_up_its_reasons_and_keeps_the_rest():
    _, shown = notice.number_posts(PACKET)
    rest, reasons = notice.take_reasons(_reply(gloss="A city waits"), shown)
    assert set(rest) == {"candidate_words", "word", "gloss"}
    assert reasons["status"] == "ok"
    assert reasons["says_beyond"] == "The wait became the event."
    assert reasons["objection"] == "It sounds solemn."
    assert reasons["runner_up"] == "Synth0"
    assert reasons["words"][-1] == {"word": "Vigil", "fit": "waiting together", "angle": "unsaid", "posts": ["1.1", "1.2"]}


def test_a_post_that_was_not_shown_and_an_unknown_angle_are_dropped():
    _, shown = notice.number_posts(PACKET)
    reply = _reply(candidate_words=[{"word": "Vigil", "fit": "f", "angle": "loud", "posts": ["9.9", 4, "1.2"]}])
    entry = notice.take_reasons(reply, shown)[1]["words"][0]
    assert entry["angle"] is None
    assert entry["posts"] == ["1.2"]


@pytest.mark.parametrize("raw", ["not json", "[1, 2]", None, 7])
def test_an_unreadable_reply_is_handed_back_untouched(raw):
    rest, reasons = notice.take_reasons(raw, {})
    assert rest is raw
    assert reasons["status"] == "failed" and reasons["reason"]


@pytest.mark.parametrize("word, chosen, supported, reason", [
    ("vigil", "c_rail", True, None),
    ("Vigil", "c_bread", False, "posts_from_another_candidate"),
    ("Lantern", "c_rail", False, "word_not_listed"),
])
def test_support_needs_the_listed_word_and_a_post_of_the_chosen_candidate(word, chosen, supported, reason):
    _, shown = notice.number_posts(PACKET)
    judged = notice.judge_support(notice.take_reasons(_reply(), shown)[1], word, chosen, shown)
    assert judged["supported"] is supported
    assert judged["support_reason"] == reason


def test_a_word_without_posts_is_not_supported():
    _, shown = notice.number_posts(PACKET)
    reply = _reply(candidate_words=[{"word": "Vigil", "fit": "f", "angle": "unsaid", "posts": []}])
    judged = notice.judge_support(notice.take_reasons(reply, shown)[1], "Vigil", "c_rail", shown)
    assert (judged["supported"], judged["support_reason"]) == (False, "no_posts_cited")


def test_the_instructions_ask_for_five_words_and_one_reason():
    text = notice.QUESTION_TEXT + notice.LIST_LINE
    assert "list 5 candidate words" in text and "says_beyond" in text and '"posts": ["1.2"]' in text
    for dropped in ("angle", "tension", "unsaid", "objection", "runner_up", "8 to 12"):
        assert dropped not in text


def test_a_reply_without_the_reasons_no_longer_asked_for_is_read():
    _, shown = notice.number_posts(PACKET)
    words = [{"word": "Vigil", "fit": "waiting together", "posts": ["1.1"]}]
    reply = {"candidate_words": words, "word": "Vigil", "says_beyond": "The wait became the event."}
    reasons = notice.take_reasons(reply, shown)[1]
    assert reasons["status"] == "ok" and reasons["says_beyond"] == "The wait became the event."
    assert (reasons["objection"], reasons["runner_up"], reasons["words"][0]["angle"]) == (None, None, None)
    assert notice.judge_support(reasons, "Vigil", "c_rail", shown)["supported"] is True


def test_the_instructions_name_no_kind_of_source():
    text = (notice.QUESTION_TEXT + notice.PHOTO_TEXT + notice.LIST_LINE).lower()
    for kind in ("faith", "film", "software", "newspaper", "podcast"):
        assert kind not in text
    json.dumps(text)


def test_a_word_chosen_for_a_link_may_cite_the_group_the_post_came_from():
    _, shown = notice.number_posts(PACKET)
    _, reasons = notice.take_reasons(_reply(), shown)
    assert notice.judge_support(reasons, "Vigil", "link_1", shown)["supported"] is True


def test_an_id_that_was_not_shown_is_named_as_the_reason():
    _, shown = notice.number_posts(PACKET)
    _, reasons = notice.take_reasons(_reply(), shown)
    assert notice.judge_support(reasons, "Vigil", "", shown)["support_reason"] == "chosen_id_not_shown"


def test_post_numbers_written_as_numbers_are_read():
    _, shown = notice.number_posts(PACKET)
    words = [{"word": "Vigil", "posts": [1.1, 7, True, "1.2"]}]
    assert notice.take_reasons(_reply(candidate_words=words), shown)[1]["words"][0]["posts"] == ["1.1", "1.2"]


def test_bracketed_post_numbers_never_reach_the_public_text():
    _, shown = notice.number_posts(PACKET)
    rest, _ = notice.take_reasons(_reply(commissioned_thesis="They waited (1.1, 1.2) all night [2.1].",
                                         gloss="a watch kept (3.5) times"), shown)
    assert rest["commissioned_thesis"] == "They waited all night."
    assert rest["gloss"] == "a watch kept (3.5) times"


def test_a_runaway_reason_is_cut():
    _, shown = notice.number_posts(PACKET)
    _, reasons = notice.take_reasons(_reply(objection="x" * 50000), shown)
    assert len(reasons["objection"]) == notice.MAX_REASON_CHARS
