"""Arm F's wiring: the night's feeling text, the pool of nearest tracks, the guard of its own, the coverage of the moods.

Fakes only; no model is asked and no store is touched. Nearness comes from a small word-count embedding.
"""
from __future__ import annotations

import ast
import importlib
import re
from decimal import Decimal

import numpy as np
import pytest

from src.sound import catalogue, feeling, limits, roles
from src.sound.limits import LimitRefused
from tests.test_catalogue_tags import tagged
from tests.test_sound_limits import FakeGuard

VOCAB = ["calm", "tender", "dark", "lonely", "heavy", "still", "warm", "ambient", "drone", "piano", "cello", "rock", "jazz", "folk",
         "noir", "harp", "flute", "organ"]
EXTRAS = ["ambient", "drone", "piano", "cello", "rock", "jazz", "folk", "noir", "harp", "flute", "organ"]
TITLES = ["Slow Tide", "Quiet Harbour", "Amber Field", "Cold Mirror", "Paper Lantern", "Winter Engine", "Long Meadow", "River Stone",
          "Glass Garden", "Iron Sky", "Soft Static", "Open Window"]
GOOD = {"version": 1, "weight": "heavy", "tension": "uneasy", "warmth": "cool", "pace": "still",
        "moods": ["tender", "lonely", "calm"], "rests_on": [1, 3], "sure": "mid"}
DAY, WORD = "2026-12-19", "Kiln"


@pytest.fixture(scope="module")
def ff():
    return importlib.import_module("src.sound.feeling_first")


def embed(texts):
    """One axis for each known word; a text counts the words it holds."""
    return np.array([[len(re.findall(rf"\b{word}\b", text.casefold())) for word in VOCAB] for text in texts], dtype="float32")


def fleet(count=12, **same):
    """Tracks 0..count-1, each with the mood calm and k extra genre words: the nearer to "calm" the lower the number."""
    return [tagged(TITLES[k], id=str(k + 1), moods=["calm"], genres=EXTRAS[:k], **same) for k in range(count)]


def build(tracks):
    return catalogue.build(tracks, embed, model="small-model", revision="r1")


def track_of(made, track_id):
    """The track in the built catalogue (the rows are in title order, not in the order made)."""
    return next(item for row in made.rows for item in row["tracks"] if item["id"] == track_id)


def plays_all(address):
    return True


def pooled(ff, made, text="moods: calm", *, plays=plays_all, **more):
    return ff.pool(text, made, embed, plays=plays, day=DAY, word=WORD, **more)


# feeling_text


def test_the_night_text_is_the_moods_strongest_first_then_the_four_fields(ff):
    assert ff.feeling_text(GOOD) == "moods: tender, lonely, calm; weight: heavy; tension: uneasy; warmth: cool; pace: still"


def test_the_night_text_is_the_same_each_time_and_for_any_key_order(ff):
    shuffled = dict(reversed(list(GOOD.items())))
    assert ff.feeling_text(GOOD) == ff.feeling_text(dict(GOOD)) == ff.feeling_text(shuffled)


def test_how_sure_the_reader_was_and_which_posts_it_rested_on_do_not_change_the_text(ff):
    other = {**GOOD, "sure": "high", "rests_on": [2], "version": 1}
    assert ff.feeling_text(other) == ff.feeling_text(GOOD)


def test_a_key_that_is_no_field_never_reaches_the_text(ff):
    assert "zzq1" not in ff.feeling_text({**GOOD, "post": "zzq1"})


def test_the_order_of_the_moods_changes_the_text(ff):
    assert ff.feeling_text({**GOOD, "moods": ["calm", "lonely", "tender"]}) != ff.feeling_text(GOOD)


@pytest.mark.parametrize("bad", [
    {"weight": "huge"}, {"pace": 3}, {"moods": ["tender", "zzq1", "calm"]}, {"moods": ["calm", "calm", "tender"]}, {"moods": []},
    {"moods": ["calm", "tender", "lonely", "dark"]}, {"moods": "calm"}, {"warmth": None},
    {"moods": [["calm"], "tender"]}, {"moods": [{}, "tender"]}, {"moods": [{"a": 1}, {"a": 1}]}, {"moods": [None, None]}, {"moods": [1, 2]}])
def test_a_value_outside_the_closed_lists_is_refused(ff, bad):
    with pytest.raises(ValueError):
        ff.feeling_text({**GOOD, **bad})


@pytest.mark.parametrize("missing", ["weight", "tension", "warmth", "pace", "moods"])
def test_a_reading_without_a_field_is_refused(ff, missing):
    with pytest.raises(ValueError):
        ff.feeling_text({key: value for key, value in GOOD.items() if key != missing})


def test_no_reading_is_refused(ff):
    with pytest.raises(ValueError):
        ff.feeling_text(None)


# tag_text


def test_a_track_s_text_is_its_moods_genres_and_instruments_with_the_empty_lists_left_out(ff):
    assert ff.tag_text({"genres": ["ambient", "drone"], "moods": ["calm"], "instruments": ["piano"]}) == (
        "moods: calm; genres: ambient, drone; instruments: piano")
    assert ff.tag_text({"genres": ["ambient"], "moods": [], "instruments": []}) == "genres: ambient"
    assert ff.tag_text({"genres": [], "moods": [], "instruments": []}) == ""


# pool


def test_the_pool_holds_the_eight_nearest_tracks_nearest_first(ff):
    found = pooled(ff, build(fleet(12)))
    assert [item.id for item in found] == [str(n) for n in range(1, 9)]
    assert [item.title for item in found] == TITLES[:8]
    assert found[0].near == pytest.approx(1.0, abs=1e-3)
    assert [item.near for item in found] == sorted((item.near for item in found), reverse=True)


def test_the_size_of_the_pool_is_a_choice_and_eight_by_default(ff):
    made = build(fleet(12))
    assert len(pooled(ff, made)) == 8 and ff.POOL_SIZE == 8
    assert [item.id for item in pooled(ff, made, k=3)] == ["1", "2", "3"]
    assert len(pooled(ff, made, k=30)) == 12


def test_a_pool_has_each_track_s_id_title_own_tags_nearness_and_track(ff):
    (first, *_) = pooled(ff, build(fleet(3)))
    assert (first.id, first.title) == ("1", "Slow Tide")
    assert first.tags == {"genres": [], "moods": ["calm"], "instruments": []}
    assert first.track["stream_url"].startswith("https://") and first.track["id"] == "1"


def test_a_stream_that_does_not_answer_is_skipped_and_the_next_nearest_takes_its_place(ff):
    made = build(fleet(12))
    dead = {track["stream_url"] for row in made.rows for track in row["tracks"] if track["id"] in {"1", "3"}}
    found = pooled(ff, made, plays=lambda address: address not in dead)
    assert [item.id for item in found] == ["2", "4", "5", "6", "7", "8", "9", "10"]


def test_a_stream_check_that_raises_counts_as_not_answering(ff):
    made = build(fleet(12))
    first = next(track["stream_url"] for row in made.rows for track in row["tracks"] if track["id"] == "1")

    def plays(address):
        if address == first:
            raise OSError("down")
        return True

    assert [item.id for item in pooled(ff, made, plays=plays)][:2] == ["2", "3"]


def test_a_stream_check_that_does_not_say_yes_plainly_counts_as_not_answering(ff):
    made = build(fleet(12))
    assert pooled(ff, made, plays=lambda address: None) == [] and pooled(ff, made, plays=lambda address: "yes") == []


def test_the_streams_are_asked_only_as_far_down_the_list_as_the_pool_needs(ff):
    asked = []
    pooled(ff, build(fleet(12)), plays=lambda address: asked.append(address) or True)
    assert len(asked) == 8


def test_a_title_that_fails_the_public_checks_is_skipped_and_its_stream_is_never_asked(ff):
    made = build(fleet(12))
    track_of(made, "1")["title"] = "Night Remix"
    asked = []
    found = pooled(ff, made, plays=lambda address: asked.append(address) or True)
    assert "1" not in [item.id for item in found] and found[0].id == "2" and len(found) == 8
    assert not any("trackid=1&" in address for address in asked)


def test_a_track_whose_licence_the_public_files_refuse_is_skipped(ff):
    made = build(fleet(12))
    track_of(made, "2")["licence_url"] = "https://example.invalid/licence"
    assert "2" not in [item.id for item in pooled(ff, made)]


def test_a_track_without_any_tag_is_never_in_the_pool(ff):
    from tests.test_sound_catalogue import track
    made = build([*fleet(3), track("Silent Room", id="99")])
    found = pooled(ff, made, k=30)
    assert [item.id for item in found] == ["1", "2", "3"]


def test_the_pool_follows_the_tags_not_the_title_or_the_order_of_the_list(ff):
    near = tagged("Zeta Quiet", id="1", moods=["calm"])
    far = tagged("Alpha Quiet", id="2", moods=["dark"], genres=["rock", "jazz"])
    both = pooled(ff, build([near, far]), k=2)
    assert [item.id for item in both][0] == "1"
    swapped = pooled(ff, build([tagged("Zeta Quiet", id="1", moods=["dark"], genres=["rock", "jazz"]),
                                tagged("Alpha Quiet", id="2", moods=["calm"])]), k=2)
    assert [item.id for item in swapped][0] == "2"


def test_tracks_as_near_as_each_other_keep_the_order_of_the_catalogue(ff):
    same = [tagged(TITLES[k], id=str(k + 1), moods=["calm"]) for k in range(5)]
    assert [item.id for item in pooled(ff, build(same))] == [row["tracks"][0]["id"] for row in build(same).rows]


def test_a_blank_night_text_is_refused(ff):
    for text in ("", "   "):
        with pytest.raises(ValueError):
            pooled(ff, build(fleet(3)), text=text)


def test_the_pool_ranks_by_the_embedding_it_is_given_and_by_nothing_else(ff):
    made = build(fleet(12))
    other = lambda texts: np.array([[1.0 if "organ" in text else 0.0, 1.0] for text in texts])
    changed = ff.pool("moods: calm", made, other, plays=plays_all, day=DAY, word=WORD)
    assert [item.id for item in changed] != [item.id for item in pooled(ff, made)]


def test_the_night_text_is_asked_as_the_search_question_and_the_tracks_as_they_are(ff):
    seen = []

    def spy(texts):
        seen.append(list(texts))
        return embed([text.replace(catalogue.QUERY_PREFIX, "") for text in texts])

    ff.pool("moods: calm", build(fleet(3)), spy, plays=plays_all, day=DAY, word=WORD)
    assert [catalogue.QUERY_PREFIX + "moods: calm"] in seen
    assert not any(text.startswith(catalogue.QUERY_PREFIX) for batch in seen if len(batch) > 1 for text in batch)


def test_a_text_shared_by_many_tracks_is_embedded_once(ff):
    seen = []

    def spy(texts):
        seen.extend(texts)
        return embed(texts)

    same = [tagged(TITLES[k], id=str(k + 1), moods=["calm"]) for k in range(5)]
    ff.pool("moods: calm", build(same), spy, plays=plays_all, day=DAY, word=WORD)
    assert seen.count("moods: calm") == 1


# no table from moods to tags


def test_the_module_holds_no_mood_to_tag_table_and_no_mood_or_field_word_of_its_own(ff):
    tree = ast.parse(open(ff.__file__, encoding="utf-8").read())
    words = {*feeling.MOODS, *(word for choices in feeling.CHOICES.values() for word in choices)}
    found = {word for node in ast.walk(tree) if isinstance(node, ast.Constant) and isinstance(node.value, str)
             for word in re.findall(r"[a-z]+", node.value.casefold()) if word in words}
    assert found == set()
    assert not [node for node in ast.walk(tree) if isinstance(node, ast.Dict)
                and any(isinstance(value, (ast.List, ast.Tuple, ast.Set)) for value in node.values)]


# the guard of its own


def test_a_caller_s_own_request_is_checked_before_the_guard_under_it_sees_it(ff):
    guard = guard_over(ff, FakeGuard("0.01"))
    good = {"model": "m", "contents": "x", "config": {"max_output_tokens": 1500}}
    assert guard.bounded_genai_request("op", good) == good
    for tokens in (1501, 3000, None, "1500", 1500.0, True, False, 0, -1):
        with pytest.raises(LimitRefused) as stopped:
            guard.bounded_genai_request("op", {"model": "m", "contents": "x", "config": {"max_output_tokens": tokens}})
        assert stopped.value.reason == "call_limit"
    for request_ in ({"model": "m"}, {"config": {}}, {"config": None}):
        with pytest.raises(LimitRefused):
            guard.bounded_genai_request("op", request_)


def test_the_guard_has_two_slots_of_the_roles_call_size_and_a_night_limit_of_its_own(ff):
    assert ff.SLOTS == feeling.CALLS_NEEDED == 2 and ff.TOKENS == roles.TOKENS == 1500
    assert ff.CALL_USD == (roles.CALL_USD[0],) * 2 and ff.NIGHT_USD == Decimal("0.05") != roles.NIGHT_USD


def guard_over(ff, base, saved=None):
    return ff.feeling_guard(base, (lambda holds: None) if saved is None else (lambda holds: saved.append(list(holds))), Decimal("7"))


def ask(guard, tokens=1500):
    return guard.counted_genai_admission("op", {"model": "m", "contents": "x", "config": {"max_output_tokens": tokens}}, None)


def test_the_factory_gives_the_repo_s_night_guard_over_the_guard_it_is_given(ff):
    base = FakeGuard("0.01")
    guard = guard_over(ff, base)
    assert isinstance(guard, limits.NightGuard) and guard.other == "kept"
    assert ask(guard)["maximum"] == "0.01" and guard.held == [Decimal("0.01")]


def test_a_third_call_is_refused_and_nothing_is_sent_or_held_for_it(ff):
    base = FakeGuard("0.01", "0.01", "0.01")
    guard = guard_over(ff, base)
    ask(guard)
    ask(guard)
    with pytest.raises(LimitRefused) as stopped:
        ask(guard)
    assert stopped.value.reason == "call_limit" and len(guard.held) == 2 and base.sent == []


def test_a_call_that_may_write_more_than_1500_tokens_is_refused_before_it_is_priced_or_held(ff):
    base = FakeGuard("0.01", "0.01")
    saved = []
    guard = guard_over(ff, base, saved)
    for tokens in (1501, 3000, 4500):
        with pytest.raises(LimitRefused) as stopped:
            ask(guard, tokens)
        assert stopped.value.reason == "call_limit"
    assert guard.held == [] and saved == [] and base.prices == ["0.01", "0.01"]
    assert ask(guard, 1500)["maximum"] == "0.01"


@pytest.mark.parametrize("request_", [{}, {"config": {}}, {"config": {"max_output_tokens": None}}, {"config": {"max_output_tokens": "1500"}},
                                      {"config": {"max_output_tokens": True}}, {"config": None}])
def test_a_call_without_a_plain_number_of_output_tokens_is_refused(ff, request_):
    base = FakeGuard("0.01")
    guard = guard_over(ff, base)
    with pytest.raises(LimitRefused):
        guard.counted_genai_admission("op", request_, None)
    assert guard.held == [] and base.prices == ["0.01"]


def test_a_call_priced_above_a_call_s_limit_is_refused_as_with_the_roles(ff):
    guard = guard_over(ff, FakeGuard("0.026"))
    with pytest.raises(LimitRefused) as stopped:
        ask(guard)
    assert stopped.value.reason == "call_limit"


def test_its_holds_are_its_own_and_the_roles_guard_over_the_same_base_keeps_all_its_slots(ff):
    base = FakeGuard(*["0.01"] * 12)
    ours = guard_over(ff, base)
    roles_guard = limits.NightGuard(base, lambda holds: None, Decimal("7"), call_usd=roles.CALL_USD, night_usd=roles.NIGHT_USD)
    ask(ours)
    ask(ours)
    for _ in range(10):
        ask(roles_guard)
    assert len(ours.held) == 2 and len(roles_guard.held) == 10


def test_each_hold_is_saved_through_the_function_it_is_given(ff):
    saved = []
    guard = guard_over(ff, FakeGuard("0.01", "0.02"), saved)
    ask(guard)
    ask(guard)
    assert saved == [["0.01"], ["0.01", "0.02"]]


def test_the_month_s_room_is_the_callers(ff):
    guard = ff.feeling_guard(FakeGuard("0.01"), lambda holds: None, Decimal("0.005"))
    with pytest.raises(LimitRefused) as stopped:
        ask(guard)
    assert stopped.value.reason == "month_limit"


# coverage of the moods


def test_the_coverage_has_one_entry_for_each_of_the_24_moods_in_their_order(ff):
    report = ff.coverage(build(fleet(3)), embed, 0.5)
    assert list(report) == list(feeling.MOODS) and len(report) == 24


def test_a_mood_counts_the_tracks_whose_tag_text_is_at_least_the_cut_near_it(ff):
    pure = [tagged(TITLES[k], id=str(k + 1), moods=["calm"]) for k in range(3)]
    mixed = [tagged(TITLES[3 + k], id=str(4 + k), moods=["calm"], genres=["ambient"]) for k in range(2)]
    other = [tagged(TITLES[5], id="6", moods=["dark"])]
    made = build([*pure, *mixed, *other])
    assert ff.coverage(made, embed, 0.99)["calm"]["within"] == 3
    assert ff.coverage(made, embed, 0.5)["calm"]["within"] == 5
    assert ff.coverage(made, embed, 0.99)["dark"]["within"] == 1
    assert ff.coverage(made, embed, 0.0)["calm"]["within"] == 6


def test_a_mood_the_embedding_knows_nothing_of_covers_nothing_and_untagged_tracks_cover_nothing(ff):
    from tests.test_sound_catalogue import track
    made = build([*fleet(3), track("Silent Room", id="99")])
    report = ff.coverage(made, embed, 0.1)
    assert report["angry"]["within"] == 0 and report["calm"]["within"] == 3


def test_the_report_gives_the_nearness_of_the_eighth_nearest_track_or_none_when_there_are_fewer(ff):
    assert ff.coverage(build(fleet(3)), embed, 0.1)["calm"]["eighth"] is None
    eighth = ff.coverage(build(fleet(12)), embed, 0.1)["calm"]["eighth"]
    assert eighth == pytest.approx(1 / np.sqrt(8), abs=1e-3)


def test_the_cut_is_required_and_the_moods_come_from_the_feeling_reader(ff):
    with pytest.raises(TypeError):
        ff.coverage(build(fleet(3)), embed)
    assert list(ff.coverage(build(fleet(3)), embed, 0.5, moods=("calm", "dark"))) == ["calm", "dark"]
