"""The way down the ranking: the fixed checks, what the votes change, and the record. Fakes only."""
from __future__ import annotations

import json
import re
from decimal import Decimal

import numpy as np
import pytest

from src.sound import measured, measured_night, roles
from src.sound.catalogue import Catalogue, CatalogueError, shown_title
from src.sound.checks import public_files
from src.sound.measured import Night
from tests.test_sound_measured import embed, reader
from src.sound.limits import LimitRefused
from src.zeitgeist.spend_guard import SpendBlocked
from tests.test_sound_choice import reply
from tests.test_sound_roles import FIRST, LINES1, LINES2, Model, says

DAY = "2026-12-19"
TONIGHT = Night("Kiln", "A small light kept going", ("The kiln stayed lit all night.", "Rain again."))
BY4 = "https://creativecommons.org/licenses/by/4.0/"


def track(n, **changes):
    return {"id": str(n), "maker_id": str(100 + n), "seconds": 200, "maker": f"Maker {n}", "licence_url": BY4,
            "url": f"https://www.jamendo.com/track/{n}", "loudness": [10] * 120,
            "stream_url": f"https://prod-1.storage.jamendo.com/?trackid={n}&format=mp32&from=Ab%2Bc-d", **changes}


def listed(*rows):
    """A list whose titles rank in the order given here. A row is a title, or a title with its tracks. A track that names no title
    of its own has the one of its row."""
    made = []
    for n, row in enumerate(rows, 1):
        title, tracks = row if isinstance(row, tuple) else (row, [track(n)])
        made.append({"title": title, "tracks": [{"title": title, **one} for one in tracks]})
    vectors = np.asarray(embed([row["title"] for row in made]) if made else np.zeros((0, 4)))
    return Catalogue(made, vectors.astype("float16"), "m", "r")


@pytest.fixture(autouse=True)
def ranked_as_given(monkeypatch):
    """The formula is not the matter here: the first title gets 0.9, the next 0.8, and so on."""
    def given(night, others, titles, reader):
        scores = np.array([0.9 - 0.1 * n for n in range(len(titles.rows))])
        return scores, {"near": scores}
    monkeypatch.setattr(measured, "score_titles", given)


def walk(made, *, plays=lambda address: True, used=(), marks=(set(), set()), others=(), **more):
    record = {}
    asked = []

    def probe(address):
        asked.append(address.split("trackid=")[1].split("&")[0])
        return plays(address)

    ended = measured_night.choose(TONIGHT, list(others), made, reader=reader(), plays=probe, used=set(used), marks=marks, day=DAY,
                                  write_record=record.update, **more)
    return ended, record, asked


THREE = ("Quiet Harbour", "Long Road", "Salt Wind")


def test_the_first_title_that_passes_is_taken_and_nothing_else_is_asked():
    ended, record, asked = walk(listed(*THREE))
    assert (ended.reason, ended.title, ended.track["id"]) == ("chosen", "Quiet Harbour", "1") and asked == ["1"]
    assert record["reason"] == "chosen" and record["track_id"] == "1" and record["maker_id"] == "101"


def test_the_record_tells_why_this_title_in_numbers():
    ended, record, _ = walk(listed("Old Kiln", *THREE), others=[Night("Coin", "A market day")])
    assert record["place"] == 1 and record["score"] == 0.8 and record["chosen_by"] == "arithmetic"
    assert record["score_parts"] == {"near": 0.8, "said_again": 0.0, "named_place": 1}
    assert record["said_again"] == 1 and record["other_nights"] == 1 and record["titles_ranked"] == 3 and record["passed_over"] == {}
    assert [row["n"] for row in record["ranking"]] == [1, 2, 3] and record["titles_named"] == list(THREE)


def test_the_stored_ranking_holds_numbers_only_so_that_a_take_down_has_nothing_to_find_there():
    _, record, _ = walk(listed(*THREE))
    text = json.dumps(record["ranking"])
    assert "Quiet" not in text and "track" not in text


@pytest.mark.parametrize("changes, code", [
    ({"licence_url": "https://creativecommons.org/licenses/by-nc/4.0/"}, "licence"), ({"seconds": 20}, "length"),
    ({"seconds": 2000}, "length"), ({"loudness": None}, "no_loudness"), ({"stream_url": "http://elsewhere.test/a"}, "not_public"),
    ({"maker": ""}, "not_public"), ({"url": None}, "not_public"), ({"seconds": None}, "check_failed"),
])
def test_a_track_that_fails_a_fixed_check_is_passed_over_and_the_next_title_is_taken(changes, code):
    ended, record, asked = walk(listed(("Quiet Harbour", [track(1, **changes)]), "Long Road"))
    assert ended.title == "Long Road" and record["passed_over"] == {code: 1} and asked == ["2"]
    assert record["refusals"] == [{"title": "Quiet Harbour", "why": code}]


def test_a_track_or_a_maker_that_was_taken_down_is_passed_over():
    ended, record, asked = walk(listed(*THREE), marks=({"1"}, {"maker 2"}))
    assert ended.title == "Salt Wind" and record["passed_over"] == {"withdrawn": 2} and asked == ["3"]


def test_the_piece_has_the_spelling_of_its_own_maker_and_not_the_one_of_the_row():
    row = ("Quiet Harbour", [track(1, title="QUIET HARBOUR", seconds=1), track(2, title="02. quiet harbour")])
    ended, record, _ = walk(listed(row, "Long Road"))
    assert ended.track["id"] == "2" and ended.track["title"] == "02. quiet harbour" and ended.title == "quiet harbour"
    piece, _ = public_files(DAY, "Kiln", ended.track)
    assert piece["title"] == "quiet harbour" and piece["maker"] == "Maker 2"
    assert record["titles_named"] == ["Quiet Harbour", "Long Road"]


def test_a_title_that_cleaning_twice_would_spoil_is_cleaned_once():
    raw = "01. 4.5 billion years"
    shown = shown_title(track(1, title=raw))
    assert shown == "4.5 billion years" != shown_title(track(1, title=shown))
    ended, _, _ = walk(listed((shown, [track(1, title=raw)])))
    assert ended.reason == "chosen" and ended.title == shown and public_files(DAY, "Kiln", ended.track)[0]["title"] == shown


def test_a_track_whose_own_title_could_not_be_shown_is_passed_over():
    ended, record, _ = walk(listed(("Quiet Harbour", [track(1, title="?"), track(2)]), "Long Road"))
    assert ended.track["id"] == "2" and record["passed_over"] == {"not_public": 1}


def test_another_track_of_the_same_title_is_tried_before_the_next_title():
    ended, record, asked = walk(listed(("Quiet Harbour", [track(1), track(9)]), "Long Road"), plays=lambda a: "trackid=1&" not in a)
    assert ended.track["id"] == "9" and asked == ["1", "9"] and record["passed_over"] == {"no_stream": 1}


def broken(address):
    raise OSError("down")


@pytest.mark.parametrize("silent", [lambda address: False, broken])
def test_a_dead_stream_moves_on_and_never_ends_the_night(silent):
    ended, _, asked = walk(listed(*THREE), plays=lambda a: True if "trackid=3&" in a else silent(a))
    assert ended.title == "Salt Wind" and asked == ["1", "2", "3"]


def test_when_no_address_answers_the_tries_are_bounded_and_the_reason_has_its_number():
    many = listed(*(f"{name} Road" for name in "Amber Birch Cedar Dune Elm Fern Gale Hazel Iris Jade Kelp Larch Moss Nettle Oak".split()))
    ended, record, asked = walk(many, plays=lambda a: False)
    assert ended.reason == "no_stream_answers" and len(asked) == measured_night.TRIES == record["silent_because"]["tries"]


def test_when_nothing_is_left_the_reason_has_its_number():
    ended, record, _ = walk(listed(("Old Harbour", [track(1, seconds=1)]), ("Long Road", [track(2, seconds=1)])))
    assert ended.reason == record["reason"] == "nothing_left"
    assert record["silent_because"] == {"titles": 2, "passed_over": 2} and "track_id" not in record


def test_an_empty_list_is_nothing_left():
    ended, record, _ = walk(listed())
    assert ended.reason == "nothing_left" and record["silent_because"] == {"titles": 0, "passed_over": 0}


def test_a_best_score_under_the_floor_is_silence_with_both_numbers(monkeypatch):
    monkeypatch.setattr(measured, "FLOOR", 0.95)
    ended, record, asked = walk(listed(*THREE))
    assert ended.reason == "under_floor" and record["silent_because"] == {"best_score": 0.9, "floor": 0.95} and asked == []


def test_a_title_under_the_floor_is_not_taken_when_those_above_it_fail(monkeypatch):
    monkeypatch.setattr(measured, "FLOOR", 0.85)
    ended, record, asked = walk(listed(*THREE), plays=lambda a: False)
    assert ended.reason == "nothing_left" and asked == ["1"] and record["passed_over"] == {"no_stream": 1, "under_floor": 2}


def test_tracks_used_lately_go_out_before_the_ranking():
    ended, record, asked = walk(listed(("Quiet Harbour", [track(1)]), "Long Road"), used={"1"})
    assert ended.title == "Long Road" and asked == ["2"] and record["place"] == 1 and record["titles_ranked"] == 1
    assert record["tracks_used_lately"] == 1 and record["passed_over"] == {}


def test_when_the_time_is_short_no_further_address_is_asked():
    left = iter([100.0, 5.0])
    ended, record, asked = walk(listed(*THREE), plays=lambda a: False, left=lambda: next(left))
    assert ended.reason == "no_stream_answers" and asked == ["1"] and record["silent_because"]["seconds_left"] == 5


def test_a_fault_of_the_formula_is_an_error_with_its_class(monkeypatch):
    monkeypatch.setattr(measured, "score_titles", lambda *a: (np.array([np.nan] * 3), {}))
    ended, record, _ = walk(listed(*THREE))
    assert (ended.reason, ended.detail) == ("error", "ValueError") and record["reason"] == "error"


def test_the_same_night_gives_the_same_piece_and_the_same_record():
    assert walk(listed(*THREE)) == walk(listed(*THREE))


# used lately


def chosen(day, number):
    return {"date": day, "reason": "chosen", "track_id": str(number)}


def test_used_lately_is_the_engines_own_way_with_photographs():
    from src.zeitgeist.visual_router import _photo_history_ids

    days = [f"2026-{month:02d}-{day:02d}" for month in (10, 11) for day in range(1, 21)]
    entries = [{"date": day, "unsplash_photo_id": str(n)} for n, day in enumerate(days)]
    records = [chosen(day, n) for n, day in enumerate(days)]
    assert measured_night.used_lately(records, DAY) == _photo_history_ids(sorted(entries, key=lambda e: e["date"], reverse=True))


def test_used_lately_counts_nights_before_this_one_and_silent_nights_fill_a_place():
    silent = [{"date": f"2026-11-{day:02d}", "reason": "nothing_left"} for day in range(1, 31)]
    assert measured_night.used_lately([chosen("2026-10-31", 1), *silent], DAY) == set()
    assert measured_night.used_lately([chosen("2026-10-31", 1), *silent[1:]], DAY) == {"1"}
    assert measured_night.used_lately([chosen(DAY, 1), chosen("2026-12-20", 2), {"reason": "chosen", "track_id": "3"}], DAY) == set()


@pytest.mark.parametrize("panel, played", [
    ({}, {"1"}),                                                                # a night from before the panel
    ({"picked_by": "m11:tie", "picked_track_id": None}, {"1"}),
    ({"picked_by": "panel-gemini", "picked_track_id": "2"}, {"2"}),             # the measured pick was not heard, so it stays free
    ({"picked_by": "none:all_barred", "picked_track_id": None}, set()),
])
def test_used_lately_remembers_the_track_that_played(panel, played):
    assert measured_night.used_lately([chosen("2026-11-01", 1) | panel], DAY) == played


# the model


LINES_FAIL = RuntimeError("no lines, so that the short list is the order given above")
RIVALS = [Night("River", "The water rose", ("The river came up to the second step.",), day="2026-12-17"),
          Night("Coin", "A market closed", ("They counted the last coins at noon.",), day="2026-12-16")]
CUT = reply("{", finish="MAX_TOKENS")
NAMES = "Amber Birch Cedar Dune Elm Fern Gale Hazel Iris Jade Kelp Larch Moss Nettle".split()
MANY = tuple(f"{name} Road" for name in NAMES)


def voter(**titles):
    """A reader that says this of these titles (with _ for a space), with a quote that stands in the first post."""
    told = {name.replace("_", " "): said for name, said in titles.items()}

    def answer(prompt):
        found = says(lambda title: told.get(title))(prompt)
        return {n: {**one, **({"quote": "stayed lit all night"} if "quote" in one else {})} for n, one in found.items()}
    return answer


def number_of(title):
    """A round 3 that puts this title first: the number that it has in the prompt."""
    return lambda prompt: {"titles": [int(re.search(rf"^(\d+)\. {title}\n", prompt + "\n", re.M).group(1))]}


def adding(prompt):
    return voter(**{name + "_Road": "adds" for name in NAMES})(prompt)


def test_the_votes_put_a_title_first_and_the_record_says_that_they_chose():
    client = Model(LINES_FAIL, [voter(Salt_Wind="adds"), voter(Salt_Wind="adds", Long_Road="names"), voter(Long_Road="names")])
    ended, record, asked = walk(listed(*THREE), client=client, others=RIVALS)
    assert ended.title == "Salt Wind" and asked == ["3"] and record["chosen_by"] == "votes" and record["place"] == 1
    assert {name: record["score_parts"][name] for name in ("named_place", "votes_adds", "votes_belongs", "refused")} == {
        "named_place": 3, "votes_adds": 2, "votes_belongs": 2, "refused": 0}
    assert record["nights_beside"] == ["2026-12-17", "2026-12-16"] or record["nights_beside"] == ["2026-12-16", "2026-12-17"]
    assert set(record["reader_answers"]) == set(roles.READERS) and len(client.prompts) == 4 and record["looks"] == 1
    assert record["roles"] == {"searcher_1": "call_failed", "searcher_2": "no_titles", "searcher_3": "no_titles",
                               **{role: "answered" for role in roles.READERS}}


def test_the_titles_that_round_3_names_go_to_the_readers_and_the_title_with_most_votes_is_taken():
    client = Model(readers=[voter(Salt_Wind="adds", Long_Road="names")] * 3, third=number_of("Salt Wind"))
    ended, record, asked = walk(listed(*THREE), client=client, others=RIVALS)
    assert record["titles_named"][0] == "Salt Wind" and sorted(record["titles_named"]) == sorted(THREE)
    assert ended.title == "Salt Wind" and record["chosen_by"] == "votes" and record["score_parts"]["votes_adds"] == 3
    assert record["looks"] == 1 and len(client.prompts) == 6 and "searcher_4" not in record["roles"]


def test_what_round_3_names_stands_when_the_readers_say_nothing_and_the_rest_of_the_ten_comes_from_the_ranking():
    client = Model(third=number_of("Salt Wind"))
    ended, record, _ = walk(listed(*THREE), client=client, others=RIVALS)
    assert ended.title == "Salt Wind" and record["chosen_by"] == "arithmetic" and record["titles_named"][0] == "Salt Wind" and sorted(record["titles_named"]) == sorted(THREE)
    ended, record, _ = walk(listed(*MANY), client=Model(third={"titles": [99, 0]}), others=RIVALS)
    assert len(record["reader_answers"]["reader_1"]) == roles.TITLES and record["roles"]["searcher_3"] == "no_titles"


def test_the_lines_by_round_the_unsaid_sentences_and_the_numbers_of_the_calls_are_kept():
    _, record, _ = walk(listed(*THREE), client=Model(), others=RIVALS)
    assert {name: record["search_lines"][name] for name in ("searcher_1", "searcher_2")} == {"searcher_1": LINES1, "searcher_2": LINES2}
    assert record["unsaid"]["searcher_1"] == "A man carries water to the kiln."
    assert set(record["output_tokens"]) == set(record["finish_reasons"]) == set(record["thinking_tokens"]) == {"1", "2", "3", "4", "5", "6", "7"}
    assert any("search" in row["parts"] for row in record["ranking"])


def test_round_2_sees_what_the_lines_of_round_1_brought_and_round_3_sees_all_of_it():
    client = Model()
    walk(listed(*THREE), client=client, others=RIVALS)
    second, third = client.prompts[1], client.prompts[2]
    assert "UNSAID: A man carries water to the kiln." in second and f"LINE: {LINES1[0]}\n1. " in second
    assert all(title in second and title in third for title in THREE) and "TITLES:\n1. " in third


def test_without_two_votes_of_adds_the_searcher_looks_again_and_the_winner_of_both_lists_is_taken():
    client = Model(readers=[adding] * 3 + [voter()] * 3)
    ended, record, asked = walk(listed(*MANY), client=client, others=RIVALS)
    first, again = record["titles_named"][:roles.TITLES], record["titles_named"][roles.TITLES:]
    assert len(first) == 10 and len(again) == 4 and not set(first) & set(again)
    assert ended.title == again[0] and record["looks"] == 2 and record["chosen_by"] == "votes" and record["place"] == 1
    assert record["score_parts"]["look"] == 2 and record["score_parts"]["named_place"] == 11 and record["score_parts"]["votes_adds"] == 3
    assert len(client.prompts) == 10 and record["roles"] == {role: "answered" for role in roles.CALLS}
    assert set(record["output_tokens"]) == {str(n) for n in range(1, 11)}
    assert set(record["reader_answers"]) == {*roles.READERS, *roles.AGAIN_READERS}
    assert record["reader_answers"]["reader_1b"][0]["title_number"] == 11
    assert len(record["search_lines"]["searcher_4"]) == 12 and len(record["unsaid"]["searcher_4"]) == 3


def test_the_second_look_is_told_in_words_what_the_readers_said_of_each_title():
    client = Model(readers=[voter(Salt_Wind="adds"), voter(), voter()])
    walk(listed(*THREE), client=client, others=RIVALS)
    asked = next(prompt for prompt in client.prompts if "You searched for" in prompt)
    assert "Salt Wind: adds something\n" in asked and "Long Road: no reader said anything clear\n" in asked


def test_a_title_of_the_first_look_goes_before_one_of_the_second_when_the_votes_are_equal():
    client = Model(readers=[adding] * 6)
    ended, record, _ = walk(listed(*MANY), client=client, others=RIVALS)
    assert ended.title == record["titles_named"][0] and record["score_parts"]["named_place"] == 1 and record["looks"] == 1
    assert len(client.prompts) == 6


def test_two_votes_of_adds_for_one_title_end_the_search_without_a_second_look():
    client = Model(readers=[voter(Amber_Road="adds"), voter(Amber_Road="adds"), voter()])
    _, record, _ = walk(listed(*MANY), client=client, others=RIVALS)
    assert record["looks"] == 1 and len(client.prompts) == 6 and "searcher_4" not in record["roles"]


def test_two_votes_of_adds_for_a_title_that_a_reader_refused_do_not_stop_the_second_look():
    refusing = voter(Amber_Road={"night": "none", "unfit": "preaches"})
    client = Model(readers=[adding] * 3 + [refusing, voter(Amber_Road="adds"), voter(Amber_Road="adds")])  # asked from the last one
    ended, record, _ = walk(listed(*MANY), client=client, others=RIVALS)
    assert record["looks"] == 2 and record["chosen_by"] == "votes" and ended.title == record["titles_named"][roles.TITLES]


def test_the_second_look_never_follows_readers_that_were_cut_that_failed_or_that_were_refused():
    for trouble in (CUT, RuntimeError("down"), SpendBlocked("no"), LimitRefused("month_limit")):
        client = Model(readers=[trouble, trouble, voter()])  # one reader answered: no title can have two votes
        _, record, _ = walk(listed(*MANY), client=client, others=RIVALS)
        assert record["looks"] == 1 and len(client.prompts) == 6 and not {"searcher_4", "reader_1b"} & set(record["roles"])


def test_every_call_cut_leaves_the_arithmetic_and_nothing_is_asked_twice():
    client = Model(CUT, [CUT] * 6, CUT, CUT, CUT)
    ended, record, _ = walk(listed(*THREE), client=client, others=RIVALS)
    assert ended.title == "Quiet Harbour" and record["chosen_by"] == "arithmetic" and len(client.prompts) == 4
    assert record["roles"] == {"searcher_1": "reply_cut", "searcher_2": "no_titles", "searcher_3": "no_titles",
                               **{role: "reply_cut" for role in roles.READERS}}
    assert set(record["finish_reasons"].values()) == {"MAX_TOKENS"} and record["looks"] == 1


class Short(Model):
    """A model whose night has money for this many calls only: from the next one our own limit refuses."""

    def __init__(self, calls, **more):
        super().__init__(**more)
        self.calls_left = calls

    def generate_content(self, **kwargs):
        if len(self.prompts) >= self.calls_left:
            raise LimitRefused("month_limit")
        return super().generate_content(**kwargs)


def test_money_for_five_calls_only_gives_the_best_of_what_there_is_and_no_error():
    client = Short(5)
    ended, record, _ = walk(listed(*MANY), client=client, others=RIVALS,
                            money=lambda: Decimal("0.025") * max(5 - len(client.prompts), 0))
    assert ended.reason == "chosen" and len(client.prompts) == 5 and record["looks"] == 1
    assert record["roles"]["searcher_4"] == "no_money" and "month_limit" in record["roles"].values()
    assert [role for role, said in record["roles"].items() if said == "answered"].count("reader_1") <= 1


def test_the_four_calls_of_the_second_look_must_fit_in_the_money_that_is_left_as_one():
    for left, looks in ((Decimal("0.099"), 1), (Decimal("0.100"), 2)):
        client = Model()
        _, record, _ = walk(listed(*MANY), client=client, others=RIVALS, money=lambda: left)
        assert record["looks"] == looks and (record["roles"].get("searcher_4") == "no_money") == (looks == 1)


def test_a_night_asks_ten_calls_at_most():
    client = Model(readers=[adding] * 3 + [voter()] * 3)
    walk(listed(*MANY), client=client, others=RIVALS)
    assert len(client.prompts) <= len(roles.CALL_USD) == 10


def test_a_title_that_a_reader_refuses_is_never_taken_even_when_none_is_left_and_the_record_keeps_it():
    def client():
        return Model(LINES_FAIL, [voter(Quiet_Harbour="adds"), voter(Quiet_Harbour="adds"), voter(Quiet_Harbour={"night": "none", "unfit": "side"})])

    ended, record, _ = walk(listed(*THREE), client=client(), others=RIVALS)
    assert ended.title == "Long Road" and record["chosen_by"] == "arithmetic"
    assert record["ranking"][-1]["parts"]["refused"] == 1 and record["ranking"][-1]["parts"]["named_place"] == 1
    ended, record, asked = walk(listed(*THREE), client=client(), others=RIVALS, plays=lambda a: "trackid=1&" in a)
    assert ended.reason == "nothing_left" and asked == ["2", "3"] and record["titles_refused"] == 1 and record["titles_ranked"] == 3


def test_a_night_whose_every_title_is_refused_is_silent():
    refuses = voter(**{title.replace(" ", "_"): {"night": "none", "unfit": "preaches"} for title in THREE})
    ended, record, asked = walk(listed(*THREE), client=Model(LINES_FAIL, [refuses] * 3), others=RIVALS)
    assert ended.reason == "nothing_left" and asked == [] and record["titles_refused"] == 3 and record["silent_because"]["titles"] == 0


@pytest.mark.parametrize("refused, looks", [(7, 1), (8, 2)])
def test_fewer_than_three_titles_that_nobody_refused_bring_the_second_look_though_one_has_its_votes(refused, looks):
    first = [f"{name} Road" for name in NAMES[:roles.TITLES]]
    told = {title.replace(" ", "_"): {"night": "none", "unfit": "side"} for title in first[-refused:]}
    client = Model(LINES_FAIL, [voter(Amber_Road="adds", **told)] * 3)
    ended, record, _ = walk(listed(*MANY), client=client, others=RIVALS)
    assert record["titles_named"][:roles.TITLES] == first and record["looks"] == looks and ended.title == "Amber Road"


def refusing(*titles, adds=()):
    """A reader that refuses these titles and votes for those."""
    return voter(**{title.replace(" ", "_"): {"night": "none", "unfit": "side"} for title in titles}, **{title.replace(" ", "_"): "adds" for title in adds})


def test_one_reader_that_refuses_nearly_all_brings_the_second_look_and_the_searcher_hears_why():
    client = Model(LINES_FAIL, [RuntimeError("down"), RuntimeError("down"), refusing(*MANY[1:roles.TITLES])])
    _, record, _ = walk(listed(*MANY), client=client, others=RIVALS)
    asked = next(prompt for prompt in client.prompts if "You searched for" in prompt)
    assert record["looks"] == 2 and roles.FEW_LEFT in asked and roles.NOBODY not in asked


def test_trouble_in_the_second_look_leaves_the_winner_of_the_first(monkeypatch):
    votes = roles.Asked.votes

    def breaks(self, *a, again=False, **k):
        if again:
            raise RuntimeError("down")
        return votes(self, *a, **k)

    monkeypatch.setattr(roles.Asked, "votes", breaks)
    ended, record, _ = walk(listed(*MANY), client=Model(LINES_FAIL, [refusing(*MANY[1:roles.TITLES], adds=["Amber Road"])] * 3), others=RIVALS)
    assert (ended.reason, ended.title) == ("chosen", "Amber Road") and record["roles"]["reader_1b"] == "error"


def test_what_the_second_look_refused_stays_refused_when_it_breaks_off(monkeypatch):
    votes = roles.Asked.votes

    def breaks(self, *a, again=False, **k):
        found = votes(self, *a, again=again, **k)
        if again:
            raise RuntimeError("down")
        return found

    monkeypatch.setattr(roles.Asked, "votes", breaks)
    _, whole, _ = walk(listed(*MANY), client=Model(LINES_FAIL, [voter()] * 3), others=RIVALS)
    second = whole["titles_named"][roles.TITLES:]
    ended, record, _ = walk(listed(*MANY), client=Model(LINES_FAIL, [refusing(*second)] * 6), others=RIVALS)
    assert second and record["titles_refused"] == len(second) and ended.title not in second


def test_the_readers_of_the_second_look_leave_a_winner_its_time():
    def left():
        return 120 if any("You searched for" in prompt for prompt in client.prompts) else 300  # the second look's searcher was slow

    client = Model(LINES_FAIL, [refusing(*MANY[1:roles.TITLES], adds=["Amber Road"])] * 3)
    ended, record, _ = walk(listed(*MANY), client=client, others=RIVALS, left=left)
    assert ended.title == "Amber Road" and record["roles"]["reader_1b"] == "no_time"


@pytest.mark.parametrize("seconds, looks", [(199, 1), (201, 2)])
def test_a_night_that_has_a_winner_looks_again_only_with_time_to_spare(seconds, looks):
    client = Model(LINES_FAIL, [refusing(*MANY[1:roles.TITLES], adds=["Amber Road"])] * 3)
    ended, record, _ = walk(listed(*MANY), client=client, others=RIVALS, left=lambda: seconds)
    assert ended.title == "Amber Road" and record["looks"] == looks


def test_a_title_that_only_repeats_the_night_does_not_end_the_search():
    client = Model(LINES_FAIL, [voter(Stayed_Lit="adds")] * 3)
    ended, record, _ = walk(listed("Stayed Lit", *MANY), client=client, others=RIVALS)
    assert record["looks"] == 2 and "Stayed Lit: only names it\n" in next(prompt for prompt in client.prompts if "You searched for" in prompt)
    assert ended.title == "Stayed Lit" and record["score_parts"]["repeats"] == 1


def test_a_title_that_only_repeats_the_night_gives_way_to_one_that_passes_and_the_record_says_why():
    rows = ("Stayed Lit", "Long Road", "Salt Wind")
    ended, record, _ = walk(listed(*rows), client=Model(LINES_FAIL, [voter(Stayed_Lit="adds", Long_Road="adds"),
                            voter(Stayed_Lit="adds", Long_Road="adds"), voter(Stayed_Lit="adds")]), others=RIVALS)
    assert ended.title == "Long Road"
    assert {row["parts"]["named_place"]: row["parts"].get("repeats") for row in record["ranking"]} == {1: 1, 2: None, 3: None}
    ended, _, _ = walk(listed(*rows), client=Model(LINES_FAIL, [voter(Stayed_Lit="adds")] * 3), others=RIVALS)
    assert ended.title == "Stayed Lit"


def test_a_refused_title_is_in_the_record_however_long_the_list_is(monkeypatch):
    monkeypatch.setattr(measured_night, "KEEP", 2)
    client = Model(LINES_FAIL, [voter(Quiet_Harbour={"night": "none", "unfit": "hurts"})] * 3)
    _, record, _ = walk(listed(*THREE, "Fourth Road", "Fifth Road"), client=client, others=RIVALS)
    assert [row["n"] for row in record["ranking"]][-1] == 5 and len(record["titles_named"]) == 5


def test_the_lines_of_the_searcher_bring_titles():
    _, record, _ = walk(listed(*THREE), client=Model({"unsaid": "x", "lines": ["Rain on the River"]}), others=RIVALS)
    assert record["search_lines"]["searcher_1"] == ["Rain on the River"] and any("search" in row["parts"] for row in record["ranking"])


def test_when_every_call_fails_the_arithmetic_stands_and_the_record_says_so():
    ended, record, _ = walk(listed(*THREE), client=Model(LINES_FAIL, [RuntimeError("down")] * 3), others=RIVALS)
    assert ended.title == "Quiet Harbour" and record["chosen_by"] == "arithmetic"
    assert set(record["roles"].values()) == {"call_failed", "no_titles"} and len(record["roles"]) == 6


def test_the_posts_of_an_earlier_night_are_looked_up_and_one_that_cannot_be_read_is_passed_by(monkeypatch):
    monkeypatch.setattr(measured, "same_story", lambda *a: False)
    bare = [Night("River", "The water rose", day="2026-11-03"), Night("Coin", "A market closed", day="2026-11-02"),
            Night("Harbour", "Rain in the harbour", day="2026-11-01")]

    def posts_of(night):
        if night.word == "Coin":
            raise OSError("no archive")
        return Night(night.word, night.sentence, (f"All about the {night.word} tonight.",), day=night.day)

    client = Model(LINES_FAIL)
    _, record, _ = walk(listed(*THREE), client=client, others=bare, posts_of=posts_of)
    assert sorted(record["nights_beside"]) == ["2026-11-01", "2026-11-03"] and any("All about the River tonight." in p for p in client.prompts)


def test_an_earlier_night_whose_posts_turn_out_to_be_tonights_never_stands_beside_it():
    def posts_of(night):
        return Night(night.word, night.sentence, TONIGHT.posts, day=night.day)

    client = Model(LINES_FAIL)
    _, record, _ = walk(listed(*THREE), client=client, others=[Night("River", "The water rose", day="2026-11-03")], posts_of=posts_of)
    assert record["nights_beside"] == [] and len(client.prompts) == 1
    assert {record["roles"][role] for role in roles.READERS} == {"no_other_nights"}


def test_a_night_that_tells_the_same_story_never_stands_beside_it(monkeypatch):
    monkeypatch.setattr(measured, "same_story", lambda night, other, made, reader: other.word == "River")
    _, record, _ = walk(listed(*THREE), client=Model(LINES_FAIL), others=RIVALS)
    assert record["nights_beside"] == ["2026-12-16"]


@pytest.mark.parametrize("seconds, said", [
    (99.0, {"searcher_1": "no_time", "searcher_2": "no_titles", "reader_1": "no_time"}),
    (100.0, {"searcher_1": "answered", "searcher_2": "answered", "searcher_3": "answered", "reader_1": "answered", "searcher_4": "no_time"})])
def test_a_call_is_asked_only_when_the_time_for_it_and_for_the_walk_is_there(seconds, said):
    ended, record, _ = walk(listed(*MANY), client=Model(), others=RIVALS, left=lambda: seconds)
    assert ended.reason == "chosen" and {role: record["roles"][role] for role in said} == said


def test_the_limit_of_the_searcher_holds_before_each_of_its_calls_and_the_second_look_is_left_out_first():
    class Slow(Model):
        def __init__(self, clock):
            super().__init__()
            self.clock = clock

        def generate_content(self, **kwargs):
            self.clock[0] -= 40
            return super().generate_content(**kwargs)

    clock = [300.0]
    _, record, _ = walk(listed(*MANY), client=(client := Slow(clock)), others=RIVALS, left=lambda: clock[0])
    # 300, 260 and 220 seconds for the rounds, 180 for the readers, and 60 left when the second look would need 160
    assert record["roles"]["searcher_4"] == "no_time" and len(client.prompts) == 6 and record["looks"] == 1
    clock[:] = [130.0]
    _, record, _ = walk(listed(*MANY), client=Slow(clock), others=RIVALS, left=lambda: clock[0])
    assert {role: record["roles"][role] for role in ("searcher_1", "searcher_2", "searcher_3", "reader_1")} == {
        "searcher_1": "answered", "searcher_2": "no_time", "searcher_3": "no_time", "reader_1": "no_time"}


def test_a_fault_around_the_readers_costs_the_votes_and_never_the_night(monkeypatch):
    monkeypatch.setattr(measured, "same_story", lambda *a: 1 / 0)
    ended, record, _ = walk(listed(*THREE), client=Model(LINES_FAIL), others=RIVALS)
    assert ended.title == "Quiet Harbour" and record["chosen_by"] == "arithmetic" and record["nights_beside"] == []
    assert {record["roles"][role] for role in roles.READERS} == {"error"}


def test_without_a_client_the_record_says_so():
    ended, record, _ = walk(listed(*THREE))
    assert set(record["roles"].values()) == {"no_client"} and len(record["roles"]) == 6 and record["looks"] == 1


def test_a_record_that_cannot_be_kept_ends_the_night_before_the_next_call_is_paid():
    def write(fields):
        raise OSError("full")

    client = Model()
    ended = measured_night.choose(TONIGHT, RIVALS, listed(*THREE), reader=reader(), plays=lambda a: True, used=set(), marks=(set(), set()),
                                  day=DAY, write_record=write, client=client)
    assert ended.reason == "error" and len(client.prompts) == 1


def test_a_list_from_before_is_none():
    whole = listed(*THREE)
    assert measured_night.whole(whole) is whole
    with pytest.raises(CatalogueError) as missing:
        measured_night.whole(Catalogue([{"title": "Quiet Harbour", "tracks": [track(1)]}], np.zeros((1, 4)), "m", "r"))  # no title of its own
    assert missing.value.reason == "catalogue_missing"


# the switch


@pytest.mark.parametrize("value, way", [(None, "questions"), ("", "questions"), ("questions", "questions"), ("Measured?", "questions"),
                                        ("measured", "measured"), ("measured_judge", "questions")])
def test_the_switch_is_off_unless_it_names_the_measured_way(value, way):
    assert measured_night.way({} if value is None else {measured_night.CHOOSER: value}) == way
