"""The ranking of titles by measure: pure, the same answer for the same night. Invented nights and titles only."""
from __future__ import annotations

import re
import numpy as np
import pytest

from src.sound import measured
from src.sound.catalogue import Catalogue
from src.sound.measured import Night, Reader, Titles, rank

# Three plain directions stand in for meaning (fire, water, trade) and a fourth for what every text shares.
MEANING = {"kiln": 0, "ember": 0, "warmth": 0, "rain": 1, "river": 1, "harbour": 1, "market": 2, "ledger": 2, "coin": 2}


def embed(texts):
    out = []
    for text in texts:
        vector = np.array([0.0, 0.0, 0.0, 1.0])
        for word in text.casefold().replace(".", " ").split():
            if word in MEANING:
                vector[MEANING[word]] += 1
        out.append(vector)
    return np.array(out)


def words(text):
    """The words as a model's own list would cut them: little words have small numbers, and a long word is not known whole."""
    found = re.findall(r"\w+|[^\w\s]", text.casefold())
    return [(word, 2000 if word in ("the", "a", "of", "on", "through") else 3000, len(word) < 12) for word in found]


def reader(embed=embed):
    return Reader(embed, words, lambda word: word.rstrip("s"))


def listed(*titles):
    rows = [{"title": title, "tracks": [{"id": str(n), "maker_id": str(100 + n)}]} for n, title in enumerate(titles, 1)]
    vectors = embed(titles)
    return Catalogue(rows, (vectors / np.linalg.norm(vectors, axis=1, keepdims=True)).astype("float16"), "m", "r")


TONIGHT = Night("Kiln", "A fire kept through the night", ("The kiln stayed warm", "Nobody slept"))
TITLES = listed("Ember Song", "River Walk", "Coin Toss", "Old Harbour")


def names(ranking, short=False):
    return [item.title for item in ranking.titles[:ranking.short if short else None]]


def test_the_title_nearest_the_posts_comes_first_with_its_score_and_the_parts_that_add_up_to_it():
    first = rank(TONIGHT, [], TITLES, reader()).titles[0]
    assert first.title == "Ember Song" and first.tracks == [{"id": "1", "maker_id": "101"}]
    own = [first.parts[name] for name in ("line", "posts", "other_lines", "other_posts", "phrase") if name in first.parts]
    assert first.score == pytest.approx(sum(own), abs=1e-3) and first.parts["posts"] > 0


def test_the_same_night_gives_the_same_ranking_whatever_the_order_of_the_list():
    other, lines = Night("Coin", "A market day"), ("Warm Ember", "Rain at Noon")
    once = rank(TONIGHT, [other], TITLES, reader(), lines)
    assert rank(TONIGHT, [other], TITLES, reader(), lines) == once
    turned = Catalogue(TITLES.rows[::-1], TITLES.vectors[::-1], "m", "r")
    assert rank(TONIGHT, [other], turned, reader(), lines) == once


def test_each_text_is_embedded_alone_and_once():
    asked = []
    rank(TONIGHT, [Night("Coin", "A market day")], TITLES, reader(lambda texts: asked.append(tuple(texts)) or embed(texts)), ("Warm Ember",))
    assert asked and all(len(texts) == 1 for texts in asked) and len(set(asked)) == len(asked)


def given(*scores):
    return lambda night, others, titles, reader: (np.array(scores), {})


def test_equal_scores_are_ordered_by_the_title_key(monkeypatch):
    monkeypatch.setattr(measured, "score_titles", given(0.5, 0.5, 0.5))
    assert names(rank(TONIGHT, [], listed("Zinc Road", "Élan Road", "Bell Road"), reader())) == ["Bell Road", "Élan Road", "Zinc Road"]


def test_a_difference_too_small_to_mean_anything_does_not_decide(monkeypatch):
    monkeypatch.setattr(measured, "score_titles", given(0.5 + 1e-9, 0.5))
    assert names(rank(TONIGHT, [], listed("Zinc Road", "Bell Road"), reader())) == ["Bell Road", "Zinc Road"]


def test_a_title_that_is_no_phrase_comes_only_behind_all_that_are(monkeypatch):
    monkeypatch.setattr(measured, "score_titles", given(0.9, 0.8, 0.1))
    assert names(rank(TONIGHT, [], listed("Bell", "Zinc", "Salt Wind"), reader()))[0] == "Salt Wind"


def test_an_ending_that_stands_on_many_titles_is_a_stamp_and_no_phrase():
    stamped = [f"{name} Walk by Someone" for name in "abcdefghijklmnopqrstuvw"]
    titles = Titles(listed(*stamped, "Salt Wind at Noon"), reader())
    assert not titles.phrase[:-1].any() and titles.phrase[-1]


# the searches


MANY = listed("Ember Song", "Ember Road", "Warmth Again", "River Walk", "Rain Again", "Old Harbour", "Coin Toss", "Market Day",
              "Ledger Lines", "Salt Wind", "Long Road", "Paper Boats", "Second Snow", "Far Bell")


def test_every_search_line_brings_its_own_title_to_the_short_list():
    found = rank(TONIGHT, [], MANY, reader(), ("A coin in the market", "Rain on the river"))
    short = set(names(found, short=True))
    assert short & {"Coin Toss", "Market Day", "Ledger Lines"} and short & {"River Walk", "Rain Again", "Old Harbour"}
    assert rank(TONIGHT, [], MANY, reader()).short == measured.FORMULA_ALONE


def test_the_best_of_the_steady_formula_stand_beside_the_searches(monkeypatch):
    monkeypatch.setattr(measured, "FROM_SEARCHES", 2)
    found = rank(TONIGHT, [], MANY, reader(), ("A coin in the market",))
    steady = names(rank(TONIGHT, [], MANY, reader()))[:measured.FROM_FORMULA]
    assert set(steady) <= set(names(found, short=True)) and found.short <= 2 + measured.FROM_FORMULA


def test_every_other_title_follows_the_short_list_once():
    found = rank(TONIGHT, [], MANY, reader(), ("A coin in the market",))
    assert sorted(names(found)) == sorted(row["title"] for row in MANY.rows)


# the other nights


@pytest.mark.parametrize("title, said", [
    ("Stayed Warm", True), ("The Kilns", True), ("A Fire Through the Night", True), ("Nobody Slept Through the Night", True),
    ("Nobody Came", False), ("Warm Ledger", False), ("Through the", False), ("", False), ("Kiln 1961", False), ("City of the Kiln", False),
    ("Counterpoint of a Kiln", False), ("The Kiln We’ve Kept", True),
    ("When Will the Kiln's Night", True), ("No Kiln", False)])
def test_a_title_whose_words_all_stand_in_the_night_repeats_it(title, said):
    assert measured.repeats(title, TONIGHT, reader()) is said


def test_a_night_that_shares_a_post_is_never_one_of_the_others():
    same_text = Night("Ember", "Warmth", ("nobody  SLEPT",))
    same_id = Night("Ember", "Warmth", ("Edited since",), ("h1",))
    tonight = Night(TONIGHT.word, TONIGHT.sentence, TONIGHT.posts, ("h1", "h2"))
    other = Night("Coin", "A market day", ("Something else",), ("h9",))
    assert measured.apart(tonight, [same_text, same_id, other]) == [other]


def test_the_nearest_other_night_comes_first_and_the_order_given_does_not_matter():
    fire, sea = Night("Ember", "Warmth of an ember", day="2026-11-02"), Night("Harbour", "Rain in the harbour", day="2026-11-01")
    for others in ([fire, sea], [sea, fire]):
        assert measured.nearest(TONIGHT, others, TITLES, reader()) == [fire, sea]


def test_two_tellings_of_one_event_are_one_story_and_another_night_is_not():
    again = Night("Warmth", "An ember that stayed", ("kiln ember warmth",))
    other = Night("Coin", "A market day", ("The ledger of the market",))
    assert measured.same_story(TONIGHT, again, TITLES, reader()) and not measured.same_story(TONIGHT, other, TITLES, reader())
    assert measured.same_story(TONIGHT, TONIGHT, TITLES, reader()) and not measured.same_story(Night("Coin", "A market"), TONIGHT, TITLES, reader())


# the guard against a title that says the night again


def left_out(title, night=TONIGHT):
    found = rank(night, [], listed(title, "The Walk", "The Coin", "The Sea", "The Rest"), reader())
    assert found.said_again == 5 - len(found.titles)
    return title not in names(found)


@pytest.mark.parametrize("title", ["Kiln", "The Old Kiln", "Kilns", "KILN Song"])
def test_a_title_that_says_the_word_again_is_left_out(title):
    assert left_out(title)


@pytest.mark.parametrize("title", ["The Ember", "1984", "海"])
def test_a_title_that_shares_only_a_common_word_stays(title):
    assert not left_out(title, Night("Kiln", "The fire kept through the night"))


def test_a_title_that_says_mostly_the_sentence_again_is_left_out():
    assert left_out("Fire Through The Night", Night("Kiln", "The fire kept through the night"))


def test_accents_and_capitals_do_not_hide_a_repeat():
    assert left_out("Élan Vital", Night("elan", "Moving on"))


def test_a_title_that_says_the_night_again_is_not_brought_by_a_search_either():
    found = rank(TONIGHT, [], listed("The Old Kiln", "Ember Song", "River Walk"), reader(), ("An old kiln",))
    assert "The Old Kiln" not in names(found) and found.said_again == 1


# what is not normal


def test_a_formula_that_gives_no_number_is_an_error_and_not_a_ranking(monkeypatch):
    monkeypatch.setattr(measured, "score_titles", given(*[np.nan] * 4))
    with pytest.raises(ValueError):
        rank(TONIGHT, [], TITLES, reader())


def test_a_night_without_posts_and_a_list_without_phrases_still_give_a_ranking():
    assert len(rank(Night("Kiln", "A fire"), [], TITLES, reader()).titles) == 4
    assert len(rank(TONIGHT, [], listed("Bell", "Zinc"), reader()).titles) == 2


def test_an_empty_list_gives_an_empty_ranking():
    assert rank(TONIGHT, [], Catalogue([], np.zeros((0, 4)), "m", "r"), reader()).titles == []


# the lines of the searcher, looked up

MORE = listed("Ember Song", "River Walk", "Coin Toss", "Old Harbour", "Rain Song", "Ledger Dust", "Market Day", "Slow Tide", "Grey Field",
              "Open Door", "Paper Boat", "Kiln Song")


def test_a_line_brings_its_nearest_titles_eight_at_most_and_a_title_is_shown_once_under_the_first_line_that_found_it():
    search = measured.Search(TONIGHT, [], MORE, reader())
    found = search.look(["river rain harbour", "river rain", "coin market ledger"])
    flat = [title for group in found for title in group]
    assert len(found) == 3 and all(len(group) <= measured.LOOK_BRINGS for group in found) and len(flat) == len(set(flat))
    assert found[0][:3] == ["River Walk", "Old Harbour", "Rain Song"] and len(found[0]) == 8 and len(flat) == 11
    assert search.look(["river rain harbour"]) == [[]]  # every title that may be shown was shown


def test_a_title_that_says_the_night_again_is_never_brought_and_the_same_lines_bring_the_same_titles():
    first = measured.Search(TONIGHT, [], MORE, reader()).look(["kiln song", "river rain"])
    assert "Kiln Song" not in [title for group in first for title in group]
    assert first == measured.Search(TONIGHT, [], MORE, reader()).look(["kiln song", "river rain"])


def test_nothing_is_brought_from_an_empty_list_or_for_no_lines():
    empty = Catalogue([], np.zeros((0, 4)), "m", "r")
    assert measured.Search(TONIGHT, [], empty, reader()).look(["river"]) == [[]]
    assert measured.Search(TONIGHT, [], MORE, reader()).look([]) == []
    assert measured.Search(TONIGHT, [], empty, reader()).rank(["river"]).titles == []


def test_rank_is_the_search_ranked_once_over_the_same_list_and_lines():
    lines = ["river rain harbour", "coin market"]
    assert measured.rank(TONIGHT, [], MORE, reader(), lines) == measured.Search(TONIGHT, [], MORE, reader()).rank(lines)
