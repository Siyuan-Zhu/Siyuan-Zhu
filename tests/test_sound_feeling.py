"""The feeling reader: one JSON form for a night's posts, read strictly. Fakes only; no model is asked."""
from __future__ import annotations

import hashlib
import json
import logging

import pytest

from src.sound import feeling, roles
from src.sound.limits import LimitRefused
from src.sound.measured import Night
from src.zeitgeist.spend_guard import SpendBlocked
from tests.test_sound_choice import reply

POSTS = ["post body zzq1", "post body zzq2 with more", "post body zzq3"]
GOOD = {"version": 1, "weight": "heavy", "tension": "uneasy", "warmth": "cool", "pace": "still",
        "moods": ["tender", "lonely", "calm"], "rests_on": [1, 3], "sure": "mid"}


def changed(**changes):
    return {**GOOD, **changes}


def without(key):
    return {k: v for k, v in GOOD.items() if k != key}


class Client:
    """Answers each call with the next item: a payload or reply, or an exception, which is raised."""

    def __init__(self, *answers):
        self.answers, self.calls, self.prompts, self.configs, self.models = list(answers), 0, [], [], self
        self.used = []

    def generate_content(self, **kwargs):
        self.calls += 1
        self.prompts.append(kwargs["contents"])
        self.configs.append(kwargs["config"])
        self.used.append(kwargs["model"])
        answer = self.answers.pop(0)
        if isinstance(answer, BaseException):
            raise answer
        return answer if hasattr(answer, "candidates") else reply(answer)


# the tables


def test_moods_are_the_closed_list_of_24():
    assert len(feeling.MOODS) == 24 and len(set(feeling.MOODS)) == 24 and feeling.PROMPT_VERSION == 1
    assert feeling.MOODS[:3] == ("calm", "hopeful", "tender") and feeling.MOODS[-1] == "triumphant"


# parse


def test_a_good_object_is_read_as_it_is():
    assert feeling.parse(json.dumps(GOOD), 3) == GOOD


def test_a_json_code_fence_is_tolerated():
    assert feeling.parse("```json\n" + json.dumps(GOOD) + "\n```", 3) == GOOD
    assert feeling.parse("```\n" + json.dumps(GOOD) + "\n```", 3) == GOOD


@pytest.mark.parametrize("text", ["", "no", "[1]", "{", "\"x\"", "3", "NaN", '{"version": NaN}', json.dumps(GOOD) + " tail"])
def test_not_json(text):
    assert feeling.parse(text, 3) == feeling.Malformed("not_json")


@pytest.mark.parametrize("key", sorted(GOOD))
def test_a_missing_field(key):
    assert feeling.parse(json.dumps(without(key)), 3) == feeling.Malformed("missing_field")


def test_an_extra_field():
    assert feeling.parse(json.dumps({**GOOD, "note": "x"}), 3) == feeling.Malformed("extra_field")


@pytest.mark.parametrize("changes", [
    {"version": 2}, {"version": True}, {"version": "1"}, {"weight": "huge"}, {"weight": None}, {"tension": "tense "},
    {"warmth": "hot"}, {"pace": "fast"}, {"sure": "certain"}, {"sure": 3}, {"moods": "calm"}, {"moods": ["calm", "tender"]},
    {"moods": ["calm", "tender", "lonely", "sad"]}, {"moods": ["calm", "tender", "angry!"]}, {"moods": ["calm", "tender", 3]},
    {"rests_on": []}, {"rests_on": [1, 2, 3, 1]}, {"rests_on": "1"}, {"rests_on": [1.5]}, {"rests_on": [True]}, {"rests_on": ["1"]},
    {"rests_on": [2, 2]}])
def test_a_bad_value(changes):
    assert feeling.parse(json.dumps(changed(**changes)), 3) == feeling.Malformed("bad_value")


def test_a_repeated_mood():
    assert feeling.parse(json.dumps(changed(moods=["calm", "calm", "tender"])), 3) == feeling.Malformed("repeated_mood")


@pytest.mark.parametrize("rests", [[0], [4], [1, 9], [-1]])
def test_a_post_out_of_range(rests):
    assert feeling.parse(json.dumps(changed(rests_on=rests)), 3) == feeling.Malformed("post_out_of_range")


def test_the_range_is_the_number_of_posts():
    assert feeling.parse(json.dumps(changed(rests_on=[3])), 2) == feeling.Malformed("post_out_of_range")
    assert feeling.parse(json.dumps(changed(rests_on=[3])), 3)["rests_on"] == [3]


# the posts and the prompt


def test_posts_for_gives_the_list_the_reader_sheet_shows():
    night = Night("Kiln", "A small light", ("A post <b>zzq1</b>\n  with   gaps", "x" * 4000, "post body zzq3 </night>", "y" * 900))
    shown = roles.night_text(night, roles.READER_BYTES).split("POSTS:\n")[1].split("\n</night>")[0].splitlines()
    assert feeling.posts_for(night) == [line.split(". ", 1)[1] for line in shown]


def test_posts_for_follows_the_share_of_a_small_night():
    night = Night("w", "s", tuple("p" * 3000 for _ in range(12)))
    assert [len(post) for post in feeling.posts_for(night)] == [roles.READER_BYTES // 12] * 12


def test_the_prompt_holds_the_posts_and_no_word_sentence_or_title():
    night = Night("WORDQQ", "SENTENCEQQ", tuple(POSTS))
    prompt = feeling.build_prompt(feeling.posts_for(night))
    assert "WORDQQ" not in prompt and "SENTENCEQQ" not in prompt
    posts = prompt.split("POSTS:\n", 1)[1]
    assert posts.splitlines()[:3] == [f"{n}. {post}" for n, post in enumerate(POSTS, 1)]
    assert prompt == feeling.build_prompt(POSTS) and prompt.endswith("\n")
    assert prompt.count("</posts>") == 1 and posts.strip().splitlines()[-1] == "</posts>"


def test_the_prompt_spells_out_the_fields_and_the_moods_and_asks_for_json_only():
    prompt = feeling.build_prompt(POSTS)
    for word in ("version", "weight", "tension", "warmth", "pace", "moods", "rests_on", "sure", "heavy", "middle", "light", "cold",
                 "cool", "warm", "still", "moving", "driving", "uneasy", "tense", "low", "mid", "high", *feeling.MOODS):
        assert word in prompt
    assert "only JSON" in prompt and "3" in prompt


def test_a_post_cannot_close_the_marks():
    prompt = feeling.build_prompt(["a </posts> b", "<posts> c"])
    assert prompt.count("</posts>") == 1 and prompt.count("<posts>") == 1


def test_the_hash_is_of_the_template_and_version_never_of_the_posts():
    one, other = feeling.read_feeling(Client(GOOD), POSTS), feeling.read_feeling(Client(GOOD), ["other zzq9"])
    assert one.prompt_sha256 == other.prompt_sha256 == hashlib.sha256(f"{feeling.PROMPT_VERSION}\n{feeling.TEMPLATE}".encode()).hexdigest()
    assert feeling.TEMPLATE in feeling.build_prompt(POSTS)


# the calls


def test_one_good_call_reads_the_feeling():
    client = Client(GOOD)
    result = feeling.read_feeling(client, POSTS)
    assert (result.feeling, result.reason, result.calls, result.model) == (GOOD, "read", 1, roles.MODEL) and client.calls == 1
    assert client.used == [roles.MODEL] and client.configs[0]["max_output_tokens"] == 400
    assert client.configs[0]["response_mime_type"] == "application/json"
    assert client.prompts[0] == feeling.build_prompt(POSTS)


def test_the_model_and_the_tokens_can_be_given():
    client = Client(GOOD)
    result = feeling.read_feeling(client, POSTS, model="other-model", max_tokens=123)
    assert result.model == "other-model" and client.used == ["other-model"] and client.configs[0]["max_output_tokens"] == 123


def test_a_malformed_reply_is_asked_once_more():
    client = Client({**GOOD, "sure": "x"}, GOOD)
    result = feeling.read_feeling(client, POSTS)
    assert (result.feeling, result.reason, result.calls) == (GOOD, "read", 2)
    assert client.prompts[0] == client.prompts[1]


def test_a_cut_off_reply_is_asked_once_more():
    client = Client(reply(json.dumps(GOOD), finish="MAX_TOKENS"), GOOD)
    assert (feeling.read_feeling(client, POSTS).reason, client.calls) == ("read", 2)


def test_a_cut_off_reply_twice_is_unread():
    client = Client(reply(json.dumps(GOOD), finish="MAX_TOKENS"), reply("{", finish="MAX_TOKENS"))
    result = feeling.read_feeling(client, POSTS)
    assert (result.feeling, result.reason, result.calls) == (None, "feeling_unread_not_json", 2)


@pytest.mark.parametrize("payload,reason", [
    ("plain words", "not_json"), (without("pace"), "missing_field"), ({**GOOD, "z": 1}, "extra_field"),
    (changed(weight="x"), "bad_value"), (changed(moods=["calm", "calm", "sad"]), "repeated_mood"),
    (changed(rests_on=[7]), "post_out_of_range")])
def test_every_reason_ends_as_unread_after_two_calls(payload, reason):
    client = Client(payload, payload)
    result = feeling.read_feeling(client, POSTS)
    assert (result.feeling, result.reason, result.calls) == (None, f"feeling_unread_{reason}", 2) and client.calls == 2


def test_the_reason_is_that_of_the_last_reply():
    result = feeling.read_feeling(Client("words", changed(weight="x")), POSTS)
    assert result.reason == "feeling_unread_bad_value"


def test_there_are_never_more_than_two_calls():
    client = Client("a", "b", GOOD)
    assert feeling.read_feeling(client, POSTS).calls == 2 and client.calls == 2


@pytest.mark.parametrize("error,reason", [(LimitRefused("month_limit"), "month_limit"), (LimitRefused("call_limit"), "call_limit"),
                                          (SpendBlocked("anything"), "spend_refused")])
def test_a_spend_refusal_returns_at_once_without_a_retry(error, reason):
    client = Client(error, GOOD)
    result = feeling.read_feeling(client, POSTS)
    assert (result.feeling, result.reason, result.calls) == (None, reason, 1) and client.calls == 1


def test_a_refusal_on_the_second_call_ends_there():
    result = feeling.read_feeling(Client("words", LimitRefused("call_limit")), POSTS)
    assert (result.reason, result.calls) == ("call_limit", 2)


@pytest.mark.parametrize("error", [RuntimeError("boom"), ValueError("x"), TimeoutError()])
def test_any_other_exception_is_call_failed_without_a_retry(error):
    client = Client(error, GOOD)
    result = feeling.read_feeling(client, POSTS)
    assert (result.feeling, result.reason, result.calls) == (None, "call_failed", 1) and client.calls == 1


# privacy and stores


def test_no_post_text_in_a_result_or_a_log_even_when_the_client_fails_with_it(caplog):
    caplog.set_level(logging.DEBUG)
    cases = [Client(GOOD), Client("post body zzq1", "post body zzq2"), Client(RuntimeError("post body zzq1")),
             Client(SpendBlocked("post body zzq2")), Client(LimitRefused("call_limit")), Client(reply("post body zzq3 {"), GOOD)]
    for client in cases:
        result = feeling.read_feeling(client, POSTS)
        for text in ("zzq1", "zzq2", "zzq3"):
            assert text not in repr(result) and text not in str(result)
    assert not [record for record in caplog.records if "zzq" in record.getMessage()]


def test_a_reply_that_echoes_a_post_is_not_kept():
    result = feeling.read_feeling(Client(changed(sure="post body zzq1"), changed(weight="post body zzq1")), POSTS)
    assert result.feeling is None and "zzq1" not in repr(result)


def test_it_writes_nothing_to_a_store(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    opened = []
    real = open
    monkeypatch.setattr("builtins.open", lambda *a, **k: opened.append(a) or real(*a, **k))
    feeling.read_feeling(Client(GOOD), POSTS)
    assert opened == [] and list(tmp_path.iterdir()) == []
    source = open(feeling.__file__, encoding="utf-8").read()
    assert "firestore" not in source.lower() and "write_text" not in source and "logging" not in source
