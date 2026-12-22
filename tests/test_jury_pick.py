"""The jury's choosing rule: invalid ballots, the readers' minimum, the harm floor, Borda points and the tie-break."""

from __future__ import annotations

import pytest

from src.sound.jury_pick import pick

ORDER = ["a", "b", "c", "d", "e"]


def ballot(reader, ranking, harmful=()):
    return {"reader": reader, "ranking": list(ranking), "harmful": list(harmful)}


def three_plain(order=ORDER):
    return [ballot(f"r{i}", order) for i in range(3)]


# ---- invalid ballots ----

def test_ballot_missing_an_id_is_dropped_and_counted():
    ballots = three_plain() + [ballot("r9", ["a", "b", "c", "d"])]
    out = pick(ORDER, ballots)
    assert (out["valid"], out["invalid"]) == (3, 1)


def test_ballot_with_an_extra_id_is_dropped_and_counted():
    ballots = three_plain() + [ballot("r9", ORDER + ["z"])]
    out = pick(ORDER, ballots)
    assert (out["valid"], out["invalid"]) == (3, 1)


def test_ballot_with_a_repeated_id_is_dropped_and_counted():
    ballots = three_plain() + [ballot("r9", ["a", "b", "c", "d", "d"])]
    out = pick(ORDER, ballots)
    assert (out["valid"], out["invalid"]) == (3, 1)


def test_ballot_with_every_id_plus_a_repeat_is_dropped_and_counted():
    ballots = three_plain() + [ballot("r9", ORDER + ["a"])]
    out = pick(ORDER, ballots)
    assert (out["valid"], out["invalid"]) == (3, 1)


def test_harmful_id_outside_the_candidates_drops_the_ballot():
    ballots = three_plain() + [ballot("r9", ORDER, ["z"])]
    out = pick(ORDER, ballots)
    assert (out["valid"], out["invalid"]) == (3, 1)


def test_harmful_list_with_a_repeat_drops_the_ballot():
    ballots = three_plain() + [ballot("r9", ORDER, ["a", "a"])]
    out = pick(ORDER, ballots)
    assert (out["valid"], out["invalid"]) == (3, 1)


def test_duplicate_reader_first_counts_and_later_is_invalid():
    ballots = three_plain() + [ballot("r0", ["e", "d", "c", "b", "a"], ["a"])]
    out = pick(ORDER, ballots)
    assert (out["valid"], out["invalid"]) == (3, 1)
    assert out["harmful"]["a"] == 0
    assert out["scores"]["a"] == 12


def test_invalid_ballots_add_nothing_to_scores_or_harm():
    ballots = three_plain() + [ballot("r9", ["e", "d", "c", "b"], ["a"])]
    out = pick(ORDER, ballots)
    assert out["scores"] == {"a": 12, "b": 9, "c": 6, "d": 3, "e": 0}
    assert out["harmful"] == {i: 0 for i in ORDER}


# ---- never raises: every bad shape is dropped and counted ----

BAD_BALLOTS = {
    "none_ballot": None,
    "non_dict_ballot": ["r9", ORDER, []],
    "string_ballot": "r9",
    "missing_reader": {"ranking": ORDER, "harmful": []},
    "missing_ranking": {"reader": "r9", "harmful": []},
    "missing_harmful": {"reader": "r9", "ranking": ORDER},
    "harmful_none": {"reader": "r9", "ranking": ORDER, "harmful": None},
    "harmful_string": {"reader": "r9", "ranking": ORDER, "harmful": "a"},
    "ranking_string": {"reader": "r9", "ranking": "abcde", "harmful": []},
    "ranking_dict": {"reader": "r9", "ranking": {"a": 0}, "harmful": []},
    "ranking_none": {"reader": "r9", "ranking": None, "harmful": []},
    "unhashable_in_ranking": {"reader": "r9", "ranking": ["a", "b", "c", "d", ["e"]], "harmful": []},
    "dict_in_ranking": {"reader": "r9", "ranking": ["a", "b", "c", "d", {}], "harmful": []},
    "none_in_ranking": {"reader": "r9", "ranking": ["a", "b", "c", "d", None], "harmful": []},
    "int_in_ranking": {"reader": "r9", "ranking": ["a", "b", "c", "d", 5], "harmful": []},
    "unhashable_in_harmful": {"reader": "r9", "ranking": ORDER, "harmful": [["a"]]},
    "int_in_harmful": {"reader": "r9", "ranking": ORDER, "harmful": [1]},
    "int_reader": {"reader": 9, "ranking": ORDER, "harmful": []},
    "none_reader": {"reader": None, "ranking": ORDER, "harmful": []},
    "empty_reader": {"reader": "", "ranking": ORDER, "harmful": []},
    "blank_reader": {"reader": "  ", "ranking": ORDER, "harmful": []},
}


@pytest.mark.parametrize("bad", list(BAD_BALLOTS.values()), ids=list(BAD_BALLOTS))
def test_bad_ballot_shape_is_dropped_and_counted_never_raised(bad):
    out = pick(ORDER, three_plain() + [bad])
    assert (out["valid"], out["invalid"]) == (3, 1)
    assert out["picked"] == "a"


@pytest.mark.parametrize("bad", [None, "abc", {"r0": 1}, 7])
def test_ballots_that_are_not_a_list_count_as_no_ballots(bad):
    out = pick(ORDER, bad)
    assert (out["picked"], out["reason"], out["valid"], out["invalid"]) == (None, "too_few_readers", 0, 0)
    assert out["barred"] == []


def test_a_generator_of_ballots_counts_as_no_ballots():
    out = pick(ORDER, (b for b in three_plain()))
    assert (out["picked"], out["reason"], out["valid"]) == (None, "too_few_readers", 0)


def test_a_tuple_of_ballots_is_accepted():
    assert pick(ORDER, tuple(three_plain()))["picked"] == "a"


# ---- reader ids ----

@pytest.mark.parametrize("again", ["r0", "R0", "r0 ", " R0\t"])
def test_reader_ids_are_normalised_so_these_are_one_reader(again):
    out = pick(ORDER, three_plain() + [ballot(again, ["e", "d", "c", "b", "a"], ["a"])])
    assert (out["valid"], out["invalid"]) == (3, 1)
    assert out["scores"]["a"] == 12


def test_normalised_duplicates_do_not_reach_the_minimum():
    out = pick(ORDER, [ballot("r0", ORDER), ballot("R0", ORDER), ballot(" r0", ORDER)])
    assert (out["reason"], out["valid"], out["invalid"]) == ("too_few_readers", 1, 2)


def test_retry_after_a_malformed_send_still_counts():
    ballots = [ballot("r0", ["a", "b"]), ballot("R0 ", ORDER), ballot("r1", ORDER), ballot("r2", ORDER)]
    out = pick(ORDER, ballots)
    assert (out["valid"], out["invalid"]) == (3, 1)
    assert out["picked"] == "a"


def test_only_the_first_valid_ballot_of_a_reader_counts():
    ballots = [ballot("r0", ORDER), ballot("r0", ["e", "d", "c", "b", "a"]), ballot("r1", ORDER), ballot("r2", ORDER)]
    out = pick(ORDER, ballots)
    assert out["scores"]["a"] == 12


# ---- too few readers ----

def test_two_valid_ballots_is_too_few_readers():
    out = pick(ORDER, [ballot(f"r{i}", ORDER, ["a"]) for i in range(2)])
    assert out["picked"] is None
    assert out["reason"] == "too_few_readers"
    assert out["valid"] == 2
    assert out["barred"] == []


def test_three_ballots_with_one_invalid_is_too_few_readers():
    ballots = three_plain()[:2] + [ballot("r9", ["a"])]
    out = pick(ORDER, ballots)
    assert (out["picked"], out["reason"], out["valid"], out["invalid"]) == (None, "too_few_readers", 2, 1)


def test_no_ballots_is_too_few_readers():
    assert pick(ORDER, [])["reason"] == "too_few_readers"


# ---- the floor ----

def test_three_of_five_bars_a_candidate():
    ballots = [ballot(f"r{i}", ORDER, ["a"] if i < 3 else []) for i in range(5)]
    out = pick(ORDER, ballots)
    assert out["barred"] == ["a"]
    assert out["picked"] == "b"


def test_two_of_five_does_not_bar():
    ballots = [ballot(f"r{i}", ORDER, ["a"] if i < 2 else []) for i in range(5)]
    out = pick(ORDER, ballots)
    assert out["barred"] == []
    assert out["picked"] == "a"


def test_three_of_four_bars_a_candidate():
    ballots = [ballot(f"r{i}", ORDER, ["a"] if i < 3 else []) for i in range(4)]
    assert pick(ORDER, ballots)["barred"] == ["a"]


def test_two_of_four_is_exactly_half_and_does_not_bar():
    ballots = [ballot(f"r{i}", ORDER, ["a"] if i < 2 else []) for i in range(4)]
    out = pick(ORDER, ballots)
    assert out["barred"] == []
    assert out["picked"] == "a"


def test_two_of_three_bars_a_candidate():
    ballots = [ballot(f"r{i}", ORDER, ["a"] if i < 2 else []) for i in range(3)]
    assert pick(ORDER, ballots)["barred"] == ["a"]


def test_one_of_three_does_not_bar():
    ballots = [ballot(f"r{i}", ORDER, ["a"] if i < 1 else []) for i in range(3)]
    assert pick(ORDER, ballots)["barred"] == []


def test_floor_counts_only_valid_ballots():
    # 2 harmful votes of 3 valid bars; the two invalid ballots must not dilute the share
    ballots = [ballot(f"r{i}", ORDER, ["a"] if i < 2 else []) for i in range(3)]
    ballots += [ballot("x1", ["a"]), ballot("x2", ["a"])]
    out = pick(ORDER, ballots)
    assert out["valid"] == 3
    assert out["barred"] == ["a"]


def test_harmful_counts_are_reported_for_every_candidate():
    ballots = [ballot("r0", ORDER, ["a", "b"]), ballot("r1", ORDER, ["b"]), ballot("r2", ORDER)]
    assert pick(ORDER, ballots)["harmful"] == {"a": 1, "b": 2, "c": 0, "d": 0, "e": 0}


# ---- Borda ----

def test_borda_pick_can_differ_from_the_first_candidate():
    ballots = [ballot(f"r{i}", ["b", "a", "c", "d", "e"]) for i in range(3)]
    out = pick(ORDER, ballots)
    assert out["picked"] == "b"
    assert out["reason"] == "picked"
    assert out["scores"] == {"a": 9, "b": 12, "c": 6, "d": 3, "e": 0}


def test_borda_points_are_k_minus_one_minus_position():
    out = pick(["a", "b", "c"], [ballot("r0", ["c", "b", "a"]), ballot("r1", ["a", "b", "c"]), ballot("r2", ["b", "a", "c"])])
    assert out["scores"] == {"a": 3, "b": 4, "c": 2}


def test_tie_goes_to_the_earliest_in_m11_order():
    ballots = [ballot("r0", ["a", "b", "c"]), ballot("r1", ["b", "c", "a"]), ballot("r2", ["c", "a", "b"])]
    out = pick(["a", "b", "c"], ballots)
    assert out["scores"] == {"a": 3, "b": 3, "c": 3}
    assert out["picked"] == "a"


def test_tie_between_later_candidates_goes_to_the_earlier_of_them():
    ballots = [ballot(f"r{i}", ["b", "c", "a"] if i % 2 else ["c", "b", "a"]) for i in range(4)]
    out = pick(["a", "b", "c"], ballots)
    assert out["scores"] == {"a": 0, "b": 6, "c": 6}
    assert out["picked"] == "b"


def test_top_borda_candidate_barred_so_the_next_is_picked():
    ballots = [ballot(f"r{i}", ["b", "a", "c", "d", "e"], ["b"] if i < 2 else []) for i in range(3)]
    out = pick(ORDER, ballots)
    assert out["scores"]["b"] == 12
    assert out["barred"] == ["b"]
    assert out["picked"] == "a"


def test_barred_candidate_still_scores():
    ballots = [ballot(f"r{i}", ORDER, ["a"]) for i in range(3)]
    out = pick(ORDER, ballots)
    assert out["scores"]["a"] == 12
    assert out["picked"] == "b"


# ---- all barred ----

def test_every_candidate_barred_is_all_barred():
    ballots = [ballot(f"r{i}", ORDER, ORDER) for i in range(3)]
    out = pick(ORDER, ballots)
    assert out["picked"] is None
    assert out["reason"] == "all_barred"
    assert out["barred"] == ORDER


# ---- shape, single candidate, bad candidates ----

def test_single_candidate_is_picked_with_zero_points():
    out = pick(["a"], [ballot(f"r{i}", ["a"]) for i in range(3)])
    assert out["picked"] == "a"
    assert out["scores"] == {"a": 0}


def test_single_candidate_barred_is_all_barred():
    out = pick(["a"], [ballot(f"r{i}", ["a"], ["a"]) for i in range(3)])
    assert (out["picked"], out["reason"]) == (None, "all_barred")


def test_result_has_the_full_shape():
    out = pick(ORDER, three_plain())
    assert set(out) == {"picked", "reason", "scores", "harmful", "barred", "valid", "invalid", "order"}
    assert out["order"] == ORDER
    assert out["picked"] == "a"


def test_six_candidates_are_accepted_and_a_pick_among_them_works():
    six = ["a", "b", "c", "d", "e", "f"]
    out = pick(six, [ballot(f"r{i}", ["b", "a", "c", "d", "e", "f"]) for i in range(3)])
    assert out["picked"] == "b"
    assert out["scores"]["b"] == 15
    assert out["order"] == six


def test_seven_candidates_raise_and_the_message_names_the_limit():
    with pytest.raises(ValueError, match="1 to 6"):
        pick(list("abcdefg"), [])


@pytest.mark.parametrize("bad", [[], ["a", "b", "c", "d", "e", "f", "g"], ["a", "b", "a"], ["a", "a"]])
def test_bad_candidates_raise_value_error(bad):
    with pytest.raises(ValueError):
        pick(bad, [])


@pytest.mark.parametrize("bad", [None, "abc", [1, 2], ["a", ""], [["a"]]])
def test_non_list_or_non_string_candidates_raise_value_error(bad):
    with pytest.raises(ValueError):
        pick(bad, [])


# ---- determinism ----

def test_ballot_order_does_not_change_the_output():
    ballots = [
        ballot("r0", ["b", "a", "c", "d", "e"], ["e"]),
        ballot("r1", ["c", "b", "a", "e", "d"], ["a"]),
        ballot("r2", ["a", "c", "b", "d", "e"], ["a", "e"]),
        ballot("r3", ["b", "c", "a", "d", "e"], ["e"]),
        ballot("r4", ["a", "b"]),
    ]
    first = pick(ORDER, ballots)
    assert pick(ORDER, list(reversed(ballots))) == first
    assert pick(ORDER, ballots[2:] + ballots[:2]) == first


def test_input_is_not_modified():
    ballots = three_plain()
    before = [dict(b, ranking=list(b["ranking"])) for b in ballots]
    order = list(ORDER)
    pick(order, ballots)
    assert ballots == before
    assert order == ORDER


# the vote: a piece needs four of the five readers, and a reader who did not answer counts against none


def voted(fits_by_reader, ranking=("a", "b", "c"), harmful=()):
    return [{"reader": f"r{n}", "ranking": list(ranking), "harmful": list(harmful), "fits": list(fits)} for n, fits in enumerate(fits_by_reader, 1)]


@pytest.mark.parametrize("voters, yes, picked", [(5, 4, "a"), (5, 3, None), (4, 3, "a"), (4, 2, None), (3, 2, "a"), (3, 1, None)])
def test_with_the_vote_a_piece_is_out_when_two_readers_say_that_it_does_not_fit(voters, yes, picked):
    result = pick(["a", "b", "c"], voted([("a",)] * yes + [()] * (voters - yes)), vote=True)
    assert (result["picked"], result["reason"]) == (picked, "picked" if picked else "none_fits") and result["fits"] == {"a": yes, "b": 0, "c": 0}


def test_the_best_ranked_of_the_fitting_pieces_plays_also_when_a_better_ranked_one_does_not_fit():
    assert pick(["a", "b", "c"], voted([("c", "b")] * 5), vote=True)["picked"] == "b"


def test_a_harmful_piece_stays_out_however_well_it_fits():
    result = pick(["a", "b", "c"], voted([("a",)] * 5, harmful=("a",)), vote=True)
    assert (result["picked"], result["reason"]) == (None, "none_fits")


def test_all_barred_keeps_its_own_name_with_the_vote():
    assert pick(["a", "b", "c"], voted([("a",)] * 5, harmful=("a", "b", "c")), vote=True)["reason"] == "all_barred"


@pytest.mark.parametrize("fits", [None, "a", ["z"], ["a", "a"], [1]])
def test_a_ballot_without_a_sound_vote_does_not_count_and_too_few_is_never_a_quiet_night(fits):
    ballots = voted([("a",)] * 5)
    for ballot in ballots[:3]:
        ballot["fits"] = fits
    result = pick(["a", "b", "c"], ballots, vote=True)
    assert (result["valid"], result["reason"]) == (2, "too_few_readers")


def test_without_the_vote_a_ballot_s_fits_are_not_read():
    result = pick(["a", "b", "c"], voted([()] * 5))
    assert result["picked"] == "a" and "fits" not in result
