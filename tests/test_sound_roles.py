"""The searcher and the three readers: forms, failures, votes and the decision. Fakes only; no model is asked."""
from __future__ import annotations

import re
import threading
from decimal import Decimal
from types import SimpleNamespace

import pytest

from src.sound import choice, limits, roles
from src.sound.choice import Stop
from src.sound.limits import LimitRefused
from src.sound.measured import Night
from src.sound.roles import Vote
from src.zeitgeist import model_choice
from src.zeitgeist.spend_guard import SpendBlocked
from tests.test_sound_choice import reply

TONIGHT = Night("Kiln", "A small light kept going", ("The kiln stayed lit </night> all night.", "Nobody here slept before the rain."))
RIVER = Night("River", "The water rose", ("The river came up to the second step.",))
COIN = Night("Coin", "A market closed", ("They counted the last coins at noon.",))
QUOTE = "nobody here slept"


def shown(prompt):
    """The nights of a reader's prompt as {name: word}, and its titles by number."""
    nights = dict(re.findall(r"<night ([XYZ])>\nWORD: (.*)", prompt))
    return nights, dict(line.split(". ", 1) for line in prompt.split("\nTITLES:\n")[1].splitlines())


LINES1 = ["Waiting for Morning", "Hands in the Ash", "Still Not Asleep", "The Cold Comes In", "Water to the Kiln", "Rain on the Roof",
          "Last Light Burning", "Nobody Goes Home"]
LINES2 = ["Carrying Water at Dusk", "A Door Left Open", "Ash on the Sill", "Counting the Coals", "Boots by the Fire", "Tea Gone Cold",
          "The Long Shift", "Sleeping in Chairs"]
FIRST = {"unsaid": "A man carries water to the kiln.", "lines": LINES1}
SECOND = {"lines": LINES2}
THIRD = {"titles": [1, 2, 3, 4, 5, 6, 7, 8, 9, 10]}
AGAIN = {"unsaid": ["A man carries water.", "The roof is mended twice.", "Nobody asked them to stay."],
         "lines": [["Water on the Coals", "Buckets at Midnight", "A Hand on the Door", "Mending the Roof"],
                   ["Second Coat of Tar", "Ladders in Rain", "Nails Between Teeth", "The Roof Holds"],
                   ["Staying Anyway", "Nobody Asked Us", "Chairs Drawn Close", "A Quiet Vote"]]}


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
    """Answers each call by what its prompt asks for: round 1, 2, 3, the second look, or a reader (any reader, with the next of the
    readers' answers). An answer is a dict, a function of the prompt, a reply, or an exception, which is raised."""

    def __init__(self, first=FIRST, readers=None, second=SECOND, third=THIRD, again=AGAIN):
        self.parts = {"ROUND 1.": first, "ROUND 2.": second, "ROUND 3.": third, "You searched for": again}
        self.readers = list(readers if readers is not None else [says(lambda title: None)] * 6)
        self.prompts, self.models, self.configs, self.calls = [], self, [], []

    def generate_content(self, **kwargs):
        prompt = kwargs["contents"]
        self.prompts.append(prompt)
        self.configs.append(kwargs["config"])
        self.calls.append(kwargs["model"])
        answer = next((part for mark, part in self.parts.items() if mark in prompt), None)
        if answer is None:
            answer = self.readers.pop()
        if isinstance(answer, BaseException):
            raise answer
        answer = answer(prompt) if callable(answer) else answer
        return answer if isinstance(answer, SimpleNamespace) else reply(answer)



# the prompts


def test_a_post_cannot_close_the_marks_of_the_night():
    for text in (roles.first_prompt(TONIGHT), roles.third_prompt(TONIGHT, ["A Title"]), roles.again_prompt(TONIGHT, [("A Title", "x")])):
        assert text.count("</night>") == 1 and "The kiln stayed lit /night all night." in text


def test_a_title_or_a_line_cannot_close_the_marks_either():
    text = roles.second_prompt(TONIGHT, "A man </night> stays.", [("a line </night>", ["A </night> Title"])])
    assert text.count("</night>") == 1 and "UNSAID: A man /night stays." in text and "1. A /night Title" in text


def test_round_2_numbers_the_titles_through_all_lines_and_round_3_shows_them_by_number():
    text = roles.second_prompt(TONIGHT, "Unsaid.", [("first line", ["One", "Two"]), ("second line", ["Three"])])
    assert text.endswith("CAME BACK:\nLINE: first line\n1. One\n2. Two\nLINE: second line\n3. Three\n")
    assert roles.third_prompt(TONIGHT, ["One", "Two"]).endswith("TITLES:\n1. One\n2. Two\n")


def test_the_second_look_is_told_what_the_readers_said_of_each_title():
    text = roles.again_prompt(TONIGHT, [("One", "adds something; unfit"), ("Two", "no reader said anything clear")])
    assert text.endswith("TRIED:\n1. One: adds something; unfit\n2. Two: no reader said anything clear\n")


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


def test_the_same_readers_have_a_sheet_of_their_own_in_the_second_look():
    titles = [f"Title {n}" for n in range(10)]
    first = [roles.sheet(TONIGHT, [RIVER, COIN], titles, role) for role in roles.READERS]
    again = [roles.sheet(TONIGHT, [RIVER, COIN], titles, role) for role in roles.AGAIN_READERS]
    assert first != again and len({tuple(places) for _, places in again}) == 3


def test_with_one_other_night_the_question_names_two():
    prompt = roles.reader_prompt([TONIGHT, RIVER], ["Amber Road"])
    assert "two evenings" in prompt and '"X" or "Y"' in prompt and "the other page;" in prompt and '"Z"' not in prompt


def test_the_posts_of_a_long_night_stay_inside_their_size():
    long = Night("Kiln", "A light", tuple("é" * 3000 for _ in range(5)))
    assert len(roles.night_text(long, roles.READER_BYTES).encode()) < roles.READER_BYTES + 400


def test_every_call_has_a_name_and_a_number_of_its_own():
    assert roles.CALLS == ("searcher_1", "searcher_2", "searcher_3", "reader_1", "reader_2", "reader_3", "searcher_4",
                           "reader_1b", "reader_2b", "reader_3b") and len(set(roles.CALLS)) == len(roles.CALL_USD) == 10


# the searcher


def test_lines_keep_their_form_and_the_same_line_stands_once():
    given = {"lines": ["One", "Two words", " Two  WORDS ", "a b c d e f g h i", 7, "Three more words", "Four here", "Five here", "Six here",
                       "Seven here", "Eight here", "Nine here"]}
    assert roles.read_lines(reply(given)) == ["Two words", "Three more words", "Four here", "Five here", "Six here", "Seven here",
                                              "Eight here", "Nine here"][:8]


def test_round_1_gives_the_unsaid_sentence_with_the_lines():
    assert roles.read_first(reply(FIRST)) == ("A man carries water to the kiln.", LINES1)
    assert roles.read_first(reply({"lines": LINES1}))[0] == ""
    assert roles.read_first(reply({"unsaid": "x " * 400, "lines": LINES1}))[0] == ("x " * 150).strip()


def test_the_second_look_gives_three_sentences_and_four_lines_for_each_without_one_line_twice():
    found = roles.read_again(reply({"unsaid": ["One.", " Two  here. ", "Three.", "Four."],
                                    "lines": [["A b", "C d", "E f", "G h", "I j"], ["A B", "K l"], "M n", ["O p"]]}))
    assert found == (["One.", "Two here.", "Three."], ["A b", "C d", "E f", "G h", "K l", "M n"])


@pytest.mark.parametrize("answer, code", [
    (reply({}), "no_lines"), (reply({"lines": ["One"]}), "no_lines"), (reply("nonsense"), "reply_unreadable"),
    (reply("[]"), "reply_unreadable"), (reply("{", finish="MAX_TOKENS"), "reply_cut"), (None, "reply_unreadable")])
def test_a_reply_without_lines_has_its_code(answer, code):
    for read in (roles.read_lines, roles.read_first, roles.read_again):
        with pytest.raises(Stop) as stopped:
            read(answer)
        assert stopped.value.reason == code


def test_the_titles_that_round_3_chose_are_the_numbers_that_exist_once_ten_at_most():
    assert roles.read_picks(reply({"titles": [3, 9, 3, 0, 2, "4", True, 1.5, 11, 1]}), 10) == [3, 9, 2, 1]
    assert roles.read_picks(reply({"titles": list(range(1, 15))}), 20) == list(range(1, 11))
    for bad in ({"titles": [0, 99]}, {"titles": "1"}, {}):
        with pytest.raises(Stop) as stopped:
            roles.read_picks(reply(bad), 10)
        assert stopped.value.reason == "no_titles"


def test_the_rounds_ask_the_model_of_the_edition_with_its_smallest_output_and_nothing_twice():
    model = Model()
    asked = roles.Asked(model)
    unsaid, lines = asked.first(TONIGHT)
    assert asked.second(TONIGHT, unsaid, [(lines[0], ["One", "Two"])]) == LINES2
    assert asked.third(TONIGHT, ["One", "Two", "Three"]) == [1, 2, 3]
    assert model.calls == ["gemini-3.8-flash"] * 3 == [model_choice.FLASH] * 3
    assert {tuple(sorted(config)) for config in model.configs} == {("max_output_tokens", "response_mime_type")}
    assert {config["max_output_tokens"] for config in model.configs} == {1500}
    assert asked.said == {"searcher_1": "answered", "searcher_2": "answered", "searcher_3": "answered"}
    assert set(asked.used["output_tokens"]) == {"1", "2", "3"}


def test_the_readers_ask_the_model_of_the_edition_unless_a_voter_model_is_named():
    model = Model(readers=[says(lambda title: None)] * 6)
    asked = roles.Asked(model)
    asked.first(TONIGHT)
    asked.votes(TONIGHT, [RIVER], ["One", "Two"])
    asked.again(TONIGHT, [])
    asked.votes(TONIGHT, [RIVER], ["Three"], again=True, first=3)
    assert model.calls == [model_choice.FLASH] * 8


def test_a_voter_model_is_used_by_the_three_readers_and_the_three_of_the_second_look_and_by_nobody_else():
    model = Model(readers=[says(lambda title: None)] * 6)
    asked = roles.Asked(model, voter=model_choice.HYDROGEN)
    unsaid, lines = asked.first(TONIGHT)
    asked.second(TONIGHT, unsaid, [(lines[0], ["One", "Two"])])
    asked.third(TONIGHT, ["One", "Two"])
    asked.votes(TONIGHT, [RIVER], ["One", "Two"])
    asked.again(TONIGHT, [])
    asked.votes(TONIGHT, [RIVER], ["Three"], again=True, first=3)
    searchers = [call for call, prompt in zip(model.calls, model.prompts) if "You help to place music" not in prompt]
    readers = [call for call, prompt in zip(model.calls, model.prompts) if "You help to place music" in prompt]
    assert searchers == [model_choice.FLASH] * 4 and readers == [model_choice.HYDROGEN] * 6


def test_the_readers_may_be_given_more_room_for_their_reply_than_the_searcher_and_by_default_they_have_the_same():
    model = Model(readers=[says(lambda title: None)] * 6)
    asked = roles.Asked(model, voter=model_choice.HYDROGEN, voter_tokens=4000)
    asked.first(TONIGHT)
    asked.votes(TONIGHT, [RIVER], ["One", "Two"])
    by_kind = {("reader" if "You help to place music" in prompt else "searcher"): config["max_output_tokens"] for prompt, config in zip(model.prompts, model.configs)}
    assert by_kind == {"searcher": 1500, "reader": 4000}
    plain = Model(readers=[says(lambda title: None)] * 6)
    roles.Asked(plain).votes(TONIGHT, [RIVER], ["One", "Two"])
    assert {config["max_output_tokens"] for config in plain.configs} == {1500}


def test_a_cut_reply_is_not_asked_again():
    model = Model(first=reply("{", finish="MAX_TOKENS"))
    asked = roles.Asked(model)
    assert asked.first(TONIGHT) is None and asked.said == {"searcher_1": "reply_cut"} and len(model.prompts) == 1
    assert asked.used["finish_reasons"] == {"1": "MAX_TOKENS"}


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
    *[({"night": "Y", "quote": QUOTE, "does": "adds", "unfit": said}, Vote(adds=True, belongs=True))
      for said in ("unbroken", "not broken", "hurts nobody", ["not side"], {"side": False, "hurts": False}, False, 3)],
    ({"night": "Y", "quote": QUOTE, "does": "adds", "unfit": {"side": False, "hurts": True}}, Vote(unfit="hurts")),
    ({"night": "Y", "quote": QUOTE, "does": "adds", "unfit": ["side"]}, Vote(unfit="side")),
    ({"night": "Y", "quote": QUOTE, "does": "adds", "unfit": "Preaches, side"}, Vote(unfit="preaches"))])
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
    assert found == {role: [Vote(adds=True, belongs=True), Vote(), Vote(belongs=True), Vote(), Vote()] for role in roles.READERS}
    assert asked.said == {role: "answered" for role in roles.READERS}
    first = asked.answers["reader_1"][0]
    assert first == {"title_number": 1, "night": "tonight", "does": "adds", "quote": QUOTE, "unfit": None, "counts": "adds"}


def test_the_second_look_has_its_own_calls_answers_and_numbers():
    model = Model(readers=[says({"Zinc Road": "adds"}.get)] * 3)
    asked = roles.Asked(model)
    found = asked.votes(TONIGHT, [RIVER, COIN], TITLES, again=True, first=11)
    assert list(found) == list(roles.AGAIN_READERS) and set(asked.said) == set(roles.AGAIN_READERS)
    assert asked.answers["reader_1b"][0]["title_number"] == 11 and set(asked.used["output_tokens"]) == {"8", "9", "10"}


def test_a_reader_that_took_another_night_for_tonight_gives_no_vote():
    asked = roles.Asked(Model(readers=[says(lambda title: "adds", word="River")] * 3))
    assert asked.votes(TONIGHT, [RIVER, COIN], TITLES) == {role: [Vote()] * 5 for role in roles.READERS}


def test_a_reader_that_leaves_out_more_than_a_fifth_is_left_out_whole():
    def leaves(count):
        return lambda prompt: dict(list(says(lambda title: "adds")(prompt).items())[count:])

    asked = roles.Asked(Model(readers=[leaves(2), leaves(1), leaves(0)]))
    assert len(asked.votes(TONIGHT, [RIVER], TITLES)) == 2
    assert sorted(asked.said.values()) == ["answered", "answered", "titles_left_out"]


@pytest.mark.parametrize("trouble, code", [(RuntimeError("down"), "call_failed"), (SpendBlocked("no"), "spend_refused"),
                                           (LimitRefused("month_limit"), "month_limit")])
def test_trouble_with_a_call_is_told_and_never_raised(trouble, code):
    asked = roles.Asked(Model(trouble, [trouble] * 3, trouble, trouble, trouble))
    assert asked.first(TONIGHT) is None and asked.second(TONIGHT, "", []) == [] and asked.third(TONIGHT, ["A"]) == []
    assert asked.again(TONIGHT, []) is None and asked.votes(TONIGHT, [RIVER], TITLES) == {}
    assert asked.said == {role: code for role in (*roles.ROUNDS, roles.AGAIN, *roles.READERS)}


def test_why_the_guard_refused_a_call_is_kept_in_its_fixed_words_and_its_text_is_not():
    known = SpendBlocked("Shared spend ledger write outcome unknown; reconciliation required", provider_status=503, provider_error_type="ServiceUnavailable")
    asked = roles.Asked(Model(known, readers=[SpendBlocked("private text"), LimitRefused("month_limit"), RuntimeError("down")]))
    asked.first(TONIGHT), asked.votes(TONIGHT, [RIVER], TITLES)
    assert asked.refused.pop("1") == {"code": "shared-ledger-write-outcome-unknown", "provider": "firestore", "status": 503,
                                      "error_type": "ServiceUnavailable"}
    assert list(asked.refused.values()) == [{"code": "budget-admission-rejected"}]


def test_what_a_reader_refused_stays_refused_though_its_votes_do_not_count():
    def short(prompt):
        answers = says({"Zinc Road": "adds", "Moss Road": {"night": "none", "unfit": "hurts"}}.get)(prompt)
        _, titles = shown(prompt)
        return {n: answers[n] for n, title in titles.items() if title in ("Zinc Road", "Moss Road")}

    asked = roles.Asked(Model(readers=[short] * 3))
    assert asked.votes(TONIGHT, [RIVER], TITLES, first=11) == {} and set(asked.said.values()) == {"titles_left_out"}
    assert asked.vetoed == {12}  # the third of these titles, counted from 0 over both looks
    kept = asked.answers["reader_1"]
    assert kept[0] == {"title_number": 11, "night": "unanswered"} and kept[2]["unfit"] == "hurts"


def test_the_readers_are_asked_side_by_side():
    together = threading.Barrier(3, timeout=5)

    def wait(prompt):
        together.wait()
        return says(lambda title: "adds")(prompt)

    assert len(roles.Asked(Model(readers=[wait] * 3)).votes(TONIGHT, [RIVER], TITLES)) == 3


def test_what_each_call_used_is_kept_by_its_number_and_each_call_has_its_own_key():
    asked = roles.Asked(Model())
    unsaid, lines = asked.first(TONIGHT)
    asked.second(TONIGHT, unsaid, [(lines[0], ["A"])]), asked.third(TONIGHT, ["A"]), asked.votes(TONIGHT, [RIVER], TITLES)
    asked.again(TONIGHT, []), asked.votes(TONIGHT, [RIVER], TITLES, again=True)
    numbers = {str(n) for n in range(1, 11)}
    assert set(asked.used["output_tokens"]) == set(asked.used["finish_reasons"]) == set(asked.used["thinking_tokens"]) == numbers
    assert set(asked.said) == set(asked.answers) | set(roles.ROUNDS) | {roles.AGAIN} and len(asked.said) == 10


def test_what_the_readers_said_of_a_title_goes_to_the_second_look_in_words():
    answers = {"reader_1": [{"night": "tonight", "does": "adds", "counts": "adds"}, {"night": "tonight", "does": "names", "counts": "belongs"},
                            {"night": "several", "counts": None}, {"night": "none", "counts": None}, {"night": "tonight", "unfit": "hurts"}],
               "reader_2": [{"night": "tonight", "does": "names", "counts": "belongs"}, {"night": "unanswered"},
                            {"night": "another"}, {"night": "none"}, {"night": "unclear"}]}
    asked = roles.Asked(None)
    asked.answers = answers
    assert asked.told_of(["A", "B", "C", "D", "E"]) == [
        ("A", "adds something; only names it"), ("B", "only names it"), ("C", "not only here; not only here"),
        ("D", "no reader said anything clear"), ("E", "unfit")]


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


def test_a_refusal_without_a_vote_keeps_the_title_out_too():
    assert roles.decide(votes("aaa", "aa-"), 3, vetoed={0})[:2] == ([1, 2], [0]) and roles.decide([], 2, vetoed={1})[:2] == ([0], [1])


def test_the_second_look_is_told_why_it_is_asked():
    plain, few = roles.again_prompt(TONIGHT, []), roles.again_prompt(TONIGHT, [], roles.FEW_LEFT)
    assert roles.NOBODY in plain and roles.FEW_LEFT not in plain and roles.FEW_LEFT in few and roles.NOBODY not in few
    asked = roles.Asked(None)
    asked.vetoed, asked.answers = {2}, {"reader_1": [{}, {}, {"unfit": "side"}]}
    assert asked.told_of(["A", "B", "C"], {1, 2}) == [("A", "no reader said anything clear"), ("B", "only names it"), ("C", "unfit")]


def test_a_title_that_only_repeats_the_night_comes_first_only_when_no_other_passes():
    assert roles.decide(votes("aa-", "aab", "ab-"), 3, {0})[0] == [1, 0, 2]  # three votes of "adds" against two
    assert roles.decide(votes("aa-", "a-b", "ab-"), 3, {0})[0] == [0, 1, 2]  # one vote does not pass
    assert roles.decide(votes("ar-", "aa-", "aa-"), 3, {0})[:2] == ([0, 2], [1])  # a refused one does not pass either


def test_without_readers_the_order_stands():
    assert roles.decide([], 3) == ([0, 1, 2], [], [{}, {}, {}])


# money


def test_ten_calls_hold_the_night_limit_at_most_and_each_holds_a_fortieth_of_a_dollar_at_most():
    assert len(roles.CALL_USD) == 10 and set(roles.CALL_USD) == {Decimal("0.025")}
    assert sum(roles.CALL_USD) == roles.NIGHT_USD == Decimal("0.25") <= limits.NIGHT_USD
    assert roles.AGAIN_USD == Decimal("0.100")


def full_night(posts=7):
    return Night("W" * 60, "S " * 150, tuple(("p" * 20 + " ") * 71 for _ in range(posts)))


@pytest.fixture(scope="module")
def holds():
    """The hold of each kind of call for a night of full size, by the guard's own arithmetic, with countTokens at bytes divided by 4.

    The edition's policy prices this model at the 2026 tariff, and from 2027 at twice that (1.50 and 7.50 for a million tokens)."""
    from tests.test_hydrogen_admission_allowance import successor_guard
    from src.zeitgeist.spend_successor import FLASH_OPERATION

    def hold(prompt):
        guard = successor_guard()
        config = {**choice.CONFIG, "max_output_tokens": roles.TOKENS}
        bounded = guard.bounded_genai_request(FLASH_OPERATION, {"model": roles.MODEL, "contents": prompt, "config": config})
        counted = guard.counted_genai_admission(
            FLASH_OPERATION, bounded, lambda **kw: SimpleNamespace(total_tokens=len(kw["contents"].encode()) // 4))
        later = (Decimal(counted["admitted_input_tokens"]) * Decimal("1.50") + roles.TOKENS * Decimal("7.50")) / 1000000
        return Decimal(counted["maximum"]), later * Decimal("1.1")

    night = full_night()
    titles = ["T " + "y" * 60] * 128
    nights = [night, full_night(5), full_night(3)]
    return {"searcher_1": hold(roles.first_prompt(night)),
            "searcher_2": hold(roles.second_prompt(night, "u" * 300, [("line " * 3, titles[:8])] * 8)),
            "searcher_3": hold(roles.third_prompt(night, titles)),
            "searcher_4": hold(roles.again_prompt(night, [("T " + "y" * 60, "adds something; only names it; not only here")] * 10)),
            "reader": hold(roles.reader_prompt(nights, titles[:10]))}


def test_a_call_with_a_full_size_night_holds_less_than_its_limit_now_and_with_next_year_s_tariff_and_10_percent(holds):
    for name, (now, later) in holds.items():
        assert now < roles.CALL_USD[0] and later < roles.CALL_USD[0], name
    assert holds["reader"][0] < Decimal("0.0100")


def test_a_call_the_guard_prices_above_its_limit_is_refused_by_ours():
    guard = limits.NightGuard(SimpleNamespace(counted_genai_admission=lambda *a, **k: {"maximum": "0.026"}), lambda held: None, Decimal("7"),
                              call_usd=roles.CALL_USD, night_usd=roles.NIGHT_USD)
    with pytest.raises(LimitRefused):
        guard.counted_genai_admission("op", {}, None)
