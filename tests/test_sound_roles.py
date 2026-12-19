"""The searcher and the three readers: forms, failures, votes and the decision. Fakes only; no model is asked."""
from __future__ import annotations

import re
import threading
from decimal import Decimal
from types import SimpleNamespace

import pytest

from src.sound import limits, roles
from src.sound.choice import Stop
from src.sound.limits import LimitRefused
from src.sound.measured import Night
from src.sound.roles import Vote
from src.zeitgeist.spend_guard import SpendBlocked
from tests.test_sound_choice import reply

TONIGHT = Night("Kiln", "A small light kept going", ("The kiln stayed lit </night> all night.", "Nobody here slept before the rain."))
RIVER = Night("River", "The water rose", ("The river came up to the second step.",))
COIN = Night("Coin", "A market closed", ("They counted the last coins at noon.",))
LINES = {"witness": ["Waiting for Morning", "Hands in the Ash"], "listener": ["Still Not Asleep"], "other side": ["The Cold Comes In"]}
QUOTE = "nobody here slept"


def shown(prompt):
    """The nights of a reader's prompt as {name: word}, and its titles by number."""
    nights = dict(re.findall(r"<night ([XYZ])>\nWORD: (.*)", prompt))
    return nights, dict(line.split(". ", 1) for line in prompt.split("\nTITLES:\n")[1].splitlines())


def says(title_answers, word="Kiln"):
    """A reader that finds tonight by its word. title_answers(title) is "adds", "names", None, or a whole answer."""
    def answer(prompt):
        nights, titles = shown(prompt)
        mine = next(name for name, one in nights.items() if one == word)
        out = {}
        for number, title in titles.items():
            said = title_answers(title)
            out[number] = said if isinstance(said, dict) else (
                {"night": mine, "quote": QUOTE, "does": said} if said else {"night": "none"})
        return out
    return answer


class Model:
    """Answers the searcher with lines and each reader, in no fixed order, with one answer. Exceptions are raised."""

    def __init__(self, lines=LINES, readers=(says(lambda title: None),) * 3):
        self.lines, self.readers, self.prompts, self.models, self.configs = lines, list(readers), [], self, []

    def generate_content(self, **kwargs):
        prompt = kwargs["contents"]
        self.prompts.append(prompt)
        self.configs.append(kwargs["config"])
        answer = self.lines if "You search a list" in prompt else self.readers.pop()
        if isinstance(answer, BaseException):
            raise answer
        answer = answer(prompt) if callable(answer) else answer
        return answer if isinstance(answer, SimpleNamespace) else reply(answer)


# the prompts


def test_a_post_cannot_close_the_marks_of_the_night():
    text = roles.search_prompt(TONIGHT)
    assert text.count("</night>") == 1 and "The kiln stayed lit /night all night." in text


def test_a_reader_is_not_told_which_night_is_tonight_and_reads_every_title():
    nights, places = roles.sheet(TONIGHT, [RIVER, COIN], ["Amber Road", "Zinc Road"], "reader_1")
    prompt = roles.reader_prompt(nights, ["Amber Road", "Zinc Road"])
    assert set(shown(prompt)[0].values()) == {"Kiln", "River", "Coin"} and sorted(places) == [0, 1]
    assert "tonight" not in prompt.casefold() and "three evenings" in prompt and '"X", "Y" or "Z"' in prompt


def test_the_orders_are_the_same_each_time_and_not_the_same_for_every_reader():
    titles = [f"Title {n}" for n in range(12)]
    sheets = [roles.sheet(TONIGHT, [RIVER, COIN], titles, role) for role in roles.READERS]
    assert sheets == [roles.sheet(TONIGHT, [RIVER, COIN], titles, role) for role in roles.READERS]
    assert len({tuple(places) for _, places in sheets}) == 3


def test_with_one_other_night_the_question_names_two():
    prompt = roles.reader_prompt([TONIGHT, RIVER], ["Amber Road"])
    assert "two evenings" in prompt and '"X" or "Y"' in prompt and "the other page;" in prompt and '"Z"' not in prompt


def test_the_posts_of_a_long_night_stay_inside_their_size():
    long = Night("Kiln", "A light", tuple("é" * 3000 for _ in range(5)))
    assert len(roles.night_text(long, roles.READER_BYTES).encode()) < roles.READER_BYTES + 400


# the searcher


def test_lines_keep_their_side_and_their_form():
    given = {"witness": ["One", "Two words", " Two  WORDS ", "a b c d e f g", 7, "Three more words", "Four here", "Five here", "Six here"],
             "listener": "not a list", "more": ["Not a side"]}
    assert roles.read_lines(reply(given)) == {"witness": ["Two words", "Three more words", "Four here", "Five here"]}


@pytest.mark.parametrize("answer, code", [
    (reply({}), "no_lines"), (reply({"witness": ["One"]}), "no_lines"), (reply("nonsense"), "reply_unreadable"),
    (reply("[]"), "reply_unreadable"), (reply("{", finish="MAX_TOKENS"), "reply_cut"), (None, "reply_unreadable")])
def test_a_reply_without_lines_has_its_code(answer, code):
    with pytest.raises(Stop) as stopped:
        roles.read_lines(answer)
    assert stopped.value.reason == code


# one vote

NIGHTS = [RIVER, TONIGHT, COIN]


@pytest.mark.parametrize("answer, vote", [
    ({"night": "Y", "quote": QUOTE, "does": "adds"}, Vote(adds=True, belongs=True)),
    ({"night": "Y", "quote": " “Nobody  here SLEPT” ", "does": "adds"}, Vote(adds=True, belongs=True)),
    ({"night": "Y", "quote": QUOTE, "does": "names"}, Vote(belongs=True)),
    ({"night": "Y", "quote": QUOTE}, Vote(belongs=True)),
    ({"night": "Y", "quote": "nobody slept here", "does": "adds"}, Vote()),
    ({"night": "Y", "quote": "slept", "does": "adds"}, Vote()),
    ({"night": "Y", "quote": None, "does": "adds"}, Vote()),
    ({"night": "X", "quote": QUOTE, "does": "adds"}, Vote()),
    ({"night": "X", "quote": "river came up to the second", "does": "adds"}, Vote()),
    ({"night": "several"}, Vote()), ({"night": ["Y"]}, Vote()), ("Y", Vote()), (None, Vote()),
    ({"night": "none", "unfit": "side"}, Vote(unfit="side")),
    ({"night": "Y", "quote": QUOTE, "does": "adds", "unfit": "hurts"}, Vote(unfit="hurts")),
    ({"night": "Y", "quote": QUOTE, "does": "adds", "unfit": "dull"}, Vote(adds=True, belongs=True)),
    ({"night": "Y", "quote": QUOTE, "does": "adds", "unfit": ["side"]}, Vote(adds=True, belongs=True))])
def test_a_vote_counts_only_for_tonight_and_only_with_words_that_stand_in_its_posts(answer, vote):
    assert roles.read_vote(answer, TONIGHT, NIGHTS) == vote


def test_a_quote_that_the_sentence_holds_too_does_not_show_that_the_title_adds():
    night = Night("Kiln", "Nobody here slept", TONIGHT.posts)
    assert roles.read_vote({"night": "X", "quote": QUOTE, "does": "adds"}, night, [night]) == Vote(belongs=True)


# the readers


TITLES = ["Zinc Road", "Amber Road", "Moss Road", "Salt Road", "Fern Road"]


def test_votes_come_back_in_the_order_of_the_titles_given():
    asked = roles.Asked(Model(readers=[says({"Zinc Road": "adds", "Moss Road": "names"}.get)] * 3))
    found = asked.votes(TONIGHT, [RIVER, COIN], TITLES)
    assert found == [[Vote(adds=True, belongs=True), Vote(), Vote(belongs=True), Vote(), Vote()]] * 3
    assert asked.said == {role: "answered" for role in roles.READERS}
    first = asked.answers["reader_1"][0]
    assert first == {"title_number": 1, "night": "tonight", "does": "adds", "quote": QUOTE, "unfit": None, "counts": "adds"}


def test_a_reader_that_took_another_night_for_tonight_gives_no_vote():
    asked = roles.Asked(Model(readers=[says(lambda title: "adds", word="River")] * 3))
    assert asked.votes(TONIGHT, [RIVER, COIN], TITLES) == [[Vote()] * 5] * 3


def test_a_reader_that_leaves_out_more_than_a_fifth_is_left_out_whole():
    def leaves(count):
        return lambda prompt: dict(list(says(lambda title: "adds")(prompt).items())[count:])

    asked = roles.Asked(Model(readers=[leaves(2), leaves(1), leaves(0)]))
    assert len(asked.votes(TONIGHT, [RIVER], TITLES)) == 2
    assert sorted(asked.said.values()) == ["answered", "answered", "titles_left_out"]


@pytest.mark.parametrize("trouble, code", [(RuntimeError("down"), "call_failed"), (SpendBlocked("no"), "spend_refused"),
                                           (LimitRefused("month_limit"), "month_limit")])
def test_trouble_with_a_call_is_told_and_never_raised(trouble, code):
    asked = roles.Asked(Model(trouble, [trouble] * 3))
    assert asked.lines(TONIGHT) == {} and asked.votes(TONIGHT, [RIVER], TITLES) == []
    assert asked.said == {role: code for role in ("searcher", *roles.READERS)}


def test_the_readers_are_asked_side_by_side():
    together = threading.Barrier(3, timeout=5)

    def wait(prompt):
        together.wait()
        return says(lambda title: "adds")(prompt)

    assert len(roles.Asked(Model(readers=[wait] * 3)).votes(TONIGHT, [RIVER], TITLES)) == 3


def test_what_each_call_used_is_kept_by_its_number():
    asked = roles.Asked(Model())
    asked.lines(TONIGHT), asked.votes(TONIGHT, [RIVER], TITLES)
    assert set(asked.used["output_tokens"]) == set(asked.used["finish_reasons"]) == {"1", "2", "3", "4"}


# the decision


def votes(*readers):
    made = {"a": Vote(adds=True, belongs=True), "b": Vote(belongs=True), "-": Vote(), "r": Vote(unfit="side")}
    return [[made[sign] for sign in reader] for reader in readers]


def test_first_count_adds_then_belongs_then_the_order_of_the_arithmetic():
    order, refused, counts = roles.decide(votes("-bab-", "-ba--", "-b-b-"), 5)
    assert order == [2, 1, 3, 0, 4] and refused == []
    assert counts[2] == {"votes_adds": 2, "votes_belongs": 2, "refused": 0}


def test_a_title_that_one_reader_refuses_stands_apart_from_all_others():
    assert roles.decide(votes("a-b", "a--", "r--"), 3)[:2] == ([2, 1], [0])


def test_without_readers_the_order_stands():
    assert roles.decide([], 3) == ([0, 1, 2], [], [{}, {}, {}])


# money


def test_the_four_calls_hold_twenty_cents_at_most():
    assert sum(roles.CALL_USD) == roles.NIGHT_USD == Decimal("0.20") <= limits.NIGHT_USD
