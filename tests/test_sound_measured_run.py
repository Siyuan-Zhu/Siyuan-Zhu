"""A whole night by measure, and the proof that nothing changes while the switch is off. Fakes only."""
from __future__ import annotations

import dataclasses
import datetime
import json
import threading
from decimal import Decimal
from types import SimpleNamespace

import pytest

from scripts import choose_music as cm
from src.sound import candidates, catalogue, limits, measured, measured_night, parts, withdrawn
from src.state_store import InMemoryStateStore
from tests.test_choose_music import DAY, Bytes, LedgerGuard, Raw, Receipts, counted, deps_for, embed, good, reason, record, seed
from tests.test_sound_choice import POSTS
from tests.test_sound_measured import reader
from tests.test_sound_measured_night import track
from tests.test_sound_roles import Model

YESTERDAY = "2026-12-18"


@pytest.fixture(autouse=True)
def no_feed_of_the_real_days(monkeypatch, tmp_path):
    """The feed of these tests is their own: an earlier night in it, and this night as it stands there after the edition."""
    feed = tmp_path / "pulse_feed.json"
    monkeypatch.setattr(cm, "FEED", feed)
    write_feed(feed, (DAY, "Kiln", "A small light kept going"), ("2026-12-01", "Coin", "A market day"))
    return feed


def write_feed(path, *rows):
    path.write_text(json.dumps({"entries": [{"date": day, "word": word, "gloss": gloss} for day, word, gloss in rows]}))


def by(monkeypatch, way):
    monkeypatch.setenv(measured_night.CHOOSER, way)


def stored_list(day=DAY, tracks=None):
    """A stored list as the night reads it: every track tells its maker, its page, its play address and its loudness."""
    names = ["Quiet Harbour", "Long Road", "Salt Wind", "Paper Boats", "Second Snow"]
    rows = [{"title": name, "tracks": [track(n, title=name.upper()) if tracks is None else tracks(n)]} for n, name in enumerate(names, 1)]
    made = catalogue.Catalogue(rows, embed(names).astype("float16"), "m", "r")
    store = Bytes()
    catalogue.save(store, made, datetime.date.fromisoformat(day))
    return store


def measured_fakes(*, plays=lambda address: True, raw=None, guard=None, store=None, day=DAY):
    """No client, no guard and no Jamendo client at all, unless a test gives them."""
    made = SimpleNamespace(raw_client=raw, base_guard=guard, catalogue_store=store or stored_list(day), embed=embed, model="m",
                           revision="r", jamendo=None, plays=plays, reader=reader(embed),
                           clock=lambda: 0.0, candidate_store=Bytes())
    return made, lambda: made


def run(store=None, day=DAY, posts=POSTS, timing=None, **fakes):
    store = counted(store or InMemoryStateStore())
    seed(store, day, posts=posts)
    made, factory = measured_fakes(day=day, **fakes)
    return cm.run_night(day, store, factory, **(timing or {})), store, made


# the switch is off


@pytest.mark.parametrize("value", [None, "", "questions", "something else"])
def test_with_the_switch_off_the_night_is_the_one_with_the_three_questions(monkeypatch, value):
    monkeypatch.delenv(measured_night.CHOOSER, raising=False)
    if value is not None:
        monkeypatch.setenv(measured_night.CHOOSER, value)
    for place, name in ((measured, "rank"), (measured_night, "choose"), (cm, "by_measure"), (cm, "earlier_nights"), (cm, "measured_deps")):
        monkeypatch.setattr(place, name, lambda *a, **k: pytest.fail("the measured way was used"))
    store = counted(InMemoryStateStore())
    seed(store)
    made, factory = deps_for()
    line = cm.run_night(DAY, store, factory)
    assert reason(line) == "chosen" and " calls=3 held=0.09000 " in line and len(made.raw_client.prompts) == 3
    assert set(record(store)) == {
        "run_id", "record_schema", "kind", "date", "reason", "held_usd", "written_at", "catalogue", "variant", "unsaid", "living",
        "living_checked", "post_numbers", "titles_offered", "titles_shown", "titles_named", "refusals", "candidates", "track_id",
        "maker_id", "pick_why", "output_tokens", "thinking_tokens", "finish_reasons", "seconds", "piece", "recording", "calls",
        "seconds_total"}


def test_with_the_switch_off_a_month_without_room_still_ends_the_night(monkeypatch):
    monkeypatch.delenv(measured_night.CHOOSER, raising=False)
    store = counted(InMemoryStateStore())
    store.save_run_record("soundtrack:2026-12-02", {"kind": "soundtrack", "date": "2026-12-02", "held_usd": ["7.7"]})
    seed(store)
    assert reason(cm.run_night(DAY, store, deps_for()[1])) == "month_limit"


# a night by measure


def test_a_night_by_measure_has_a_piece_without_a_model_a_guard_or_a_question_to_jamendo(monkeypatch):
    by(monkeypatch, "measured")
    line, store, made = run()
    stored = record(store)
    assert reason(line) == "chosen" and " calls=0 held=0.00000 " in line
    assert stored["chooser"] == "measured" and stored["held_usd"] == [] and stored["other_nights"] == 1
    assert stored["piece"]["word"] == "Kiln" and stored["piece"]["url"].endswith("/" + stored["track_id"])
    assert stored["piece"]["title"].isupper() and stored["piece"]["maker"] == f"Maker {stored['track_id']}" and len(stored["recording"]["loudness"]) == 120


def test_the_same_night_gives_the_same_piece_and_a_second_start_leaves_the_record(monkeypatch):
    by(monkeypatch, "measured")
    _, store, _ = run()
    before = record(store)
    again = cm.run_night(DAY, store, measured_fakes()[1])
    assert reason(again) == "already_tried" and record(store) == before
    fresh = record(run()[1])
    assert {**fresh, "written_at": 0, "seconds_total": 0} == {**before, "written_at": 0, "seconds_total": 0}


def test_the_next_night_does_not_get_the_same_track(monkeypatch):
    by(monkeypatch, "measured")
    _, store, _ = run(day=YESTERDAY)
    first = store.load_run_record(cm.run_id(YESTERDAY))["track_id"]
    run(store)
    assert record(store)["track_id"] != first and record(store)["tracks_used_lately"] == 1


@pytest.mark.parametrize("holds", [["7.75"], "not a list"])
def test_no_room_for_money_and_a_hold_that_cannot_be_read_do_not_end_a_night_by_measure(monkeypatch, holds):
    by(monkeypatch, "measured")
    store = InMemoryStateStore()
    store.save_run_record("soundtrack:2026-12-02", {"kind": "soundtrack", "date": "2026-12-02", "held_usd": holds})
    assert reason(run(store)[0]) == "chosen"


def test_a_list_from_before_is_said_to_be_missing_and_does_not_crash(monkeypatch):
    by(monkeypatch, "measured")
    old = stored_list(tracks=lambda n: {"id": str(n), "maker_id": "9", "seconds": 200})
    store = counted(InMemoryStateStore())
    seed(store)
    assert reason(cm.run_night(DAY, store, measured_fakes(store=old)[1])) == "catalogue_missing"


def test_a_silent_night_tells_its_reason_with_the_number(monkeypatch):
    by(monkeypatch, "measured")
    line, store, _ = run(plays=lambda address: False)
    assert reason(line) == "nothing_left" and record(store)["silent_because"] == {"titles": 5, "passed_over": 5}
    assert record(store)["passed_over"] == {"no_stream": 5} and "piece" not in record(store)


def test_the_private_part_of_the_night_holds_the_titles_and_a_take_down_takes_them_out(monkeypatch):
    by(monkeypatch, "measured")
    _, store, made = run()
    chosen = record(store)["track_id"]
    part = candidates.load(made.candidate_store, cm.run_id(DAY))
    assert len(part["rows"]) == 5 and [row["track"] for row in part["rows"] if row["got"] == "chosen"] == [chosen]
    title = record(store)["piece"]["title"]
    taken = withdrawn.TakeDowns(makers={withdrawn.folded(f"Maker {chosen}")})
    parts.clean(made.candidate_store, store, taken, datetime.date.fromisoformat(DAY))
    left = json.dumps([record(store), candidates.load(made.candidate_store, cm.run_id(DAY))])
    assert title not in left and f"Maker {chosen}" not in left and f"track/{chosen}" not in left


# the model in a whole night


@pytest.fixture
def with_a_night_beside(monkeypatch, no_feed_of_the_real_days):
    """A store with the posts of the night before. Without another night whose posts can be read, no reader is asked."""
    write_feed(no_feed_of_the_real_days, (YESTERDAY, "Ember", "Warmth"))
    store = InMemoryStateStore()
    seed(store, YESTERDAY, posts=["They counted the last coins at noon."], word="Ember")
    read = cm.read_edition  # seed() gives the posts of every day the same fixed names
    monkeypatch.setattr(cm, "read_edition", lambda kept, day: dataclasses.replace(read(kept, day), post_ids=(day,)))
    return store


def test_the_calls_are_held_and_counted(monkeypatch, with_a_night_beside):
    by(monkeypatch, "measured")
    store = with_a_night_beside
    raw = Model()
    raw.count_tokens = None
    line, store, _ = run(store, raw=raw, guard=LedgerGuard("0.010", "0.011", "0.012", "0.020", "0.020", "0.020", "0.015"))
    # three rounds, three readers, and the second look, since no title won two votes of "adds"
    assert reason(line) == "chosen" and " calls=7 held=0.10800 " in line and len(raw.prompts) == 7
    assert record(store)["held_usd"] == ["0.010", "0.011", "0.012", "0.020", "0.020", "0.020", "0.015"] and record(store)["nights_beside"] == [YESTERDAY]
    assert record(store)["looks"] == 1 and record(store)["roles"]["searcher_4"] == "answered"


def test_a_night_keeps_the_true_cost_of_each_answered_call_beside_its_hold_and_the_month_counts_the_cost(monkeypatch, with_a_night_beside):
    by(monkeypatch, "measured")
    raw = Model()
    raw.count_tokens = None
    line, store, _ = run(with_a_night_beside, raw=raw, guard=Receipts(*["0.02"] * 10))
    kept = record(store)
    assert reason(line) == "chosen" and len(kept["held_usd"]) >= 6 and set(kept["held_usd"]) == {"0.02"}
    assert [Decimal(cost) for cost in kept["cost_usd"]] == [Decimal("0.002")] * len(kept["held_usd"])
    assert limits.month_room([kept], DAY) == limits.MONTH_USD - Decimal("0.002") * len(kept["held_usd"])


def test_a_night_that_is_cut_off_by_time_keeps_its_holds_only_and_they_count_in_full(monkeypatch):
    by(monkeypatch, "measured")
    release = threading.Event()

    def hangs(prompt):
        release.wait(10)
        raise RuntimeError("late")

    # By its own clock the night has time for every call; the limit of three real seconds then ends it in the second one.
    ticks = iter([1000.0])
    raw = Model(second=hangs)
    raw.count_tokens = None
    line, store, _ = run(raw=raw, guard=Receipts(*["0.02"] * 10), timing={"clock": lambda: next(ticks, 0.0), "total_seconds": 3})
    release.set()
    kept = record(store)
    assert reason(line) == "timeout" and kept["held_usd"] == ["0.02"] * 2 and "cost_usd" not in kept
    assert limits.month_room([kept], DAY) == limits.MONTH_USD - Decimal("0.04")


@pytest.mark.parametrize("fakes, said", [
    ({}, "no_client"), ({"raw": Raw(RuntimeError("down")), "guard": LedgerGuard("0.02")}, "call_failed"),
    ({"raw": Raw(), "guard": LedgerGuard("9")}, "call_limit"),
])
def test_a_model_that_fails_leaves_the_piece_of_the_arithmetic(monkeypatch, fakes, said):
    by(monkeypatch, "measured")
    line, store, _ = run(**fakes)
    assert reason(line) == "chosen" and record(store)["roles"]["searcher_1"] == said and record(store)["chosen_by"] == "arithmetic"


def test_money_for_five_calls_only_gives_the_best_of_what_there_is_without_an_error(monkeypatch, no_feed_of_the_real_days):
    by(monkeypatch, "measured")
    write_feed(no_feed_of_the_real_days, (YESTERDAY, "Ember", "Warmth"))
    store = InMemoryStateStore()
    store.save_run_record("soundtrack:2026-12-02", {"kind": "soundtrack", "date": "2026-12-02", "held_usd": ["7.65"]})  # 0.10 of the month is left
    seed(store, YESTERDAY, posts=["They counted the last coins at noon."], word="Ember")
    read = cm.read_edition
    monkeypatch.setattr(cm, "read_edition", lambda kept, day: dataclasses.replace(read(kept, day), post_ids=(day,)))
    raw = Model()
    raw.count_tokens = None
    line, store, _ = run(store, raw=raw, guard=LedgerGuard(*["0.02"] * 10))
    said = record(store)["roles"]
    assert reason(line) == "chosen" and " calls=5 held=0.10000 " in line and record(store)["chosen_by"] == "arithmetic"
    assert list(said.values()).count("month_limit") == 1 and said["searcher_4"] == "no_money" and record(store)["looks"] == 1
    assert said["searcher_1"] == said["searcher_2"] == said["searcher_3"] == "answered"


def test_without_money_the_model_is_not_paid_and_the_piece_stands(monkeypatch):
    by(monkeypatch, "measured")
    store = InMemoryStateStore()
    store.save_run_record("soundtrack:2026-12-02", {"kind": "soundtrack", "date": "2026-12-02", "held_usd": ["7.75"]})
    raw = Raw()
    line, store, _ = run(store, raw=raw, guard=LedgerGuard("0.02"))
    assert reason(line) == "chosen" and record(store)["roles"]["searcher_1"] == "month_limit" and raw.prompts == []


def test_a_ledger_that_did_not_settle_tells_the_owner_and_keeps_the_piece(monkeypatch):
    by(monkeypatch, "measured")
    raw = Model()
    raw.count_tokens = None
    line, store, _ = run(raw=raw, guard=LedgerGuard(*["0.02"] * 10, clean=False))
    assert reason(line) == "chosen" and record(store)["tell_owner"] is True and record(store)["piece"]


# the earlier nights


def test_the_earlier_nights_come_from_the_feed_and_never_this_night_or_a_later_one(no_feed_of_the_real_days):
    write_feed(no_feed_of_the_real_days, ("2026-12-20", "Later", "x"), (DAY, "Kiln", "y"), *(
        (f"2026-11-{30 - n:02d}", f"Word {n}", f"Sentence {n}") for n in range(10)))
    nights, note, _ = cm.earlier_nights(InMemoryStateStore(), DAY)
    assert [night.word for night in nights] == [f"Word {n}" for n in range(10)] and note == {"nights_unread": 0}
    assert nights[0].sentence == "Sentence 0" and nights[0].posts == ()


def test_no_more_than_thirty_earlier_nights_are_read_the_newest_first(no_feed_of_the_real_days):
    days = [str(datetime.date(2026, 12, 1) - datetime.timedelta(n)) for n in range(40)]
    write_feed(no_feed_of_the_real_days, *((day, day, "x") for day in reversed(days)))
    assert [night.word for night in cm.earlier_nights(InMemoryStateStore(), DAY)[0]] == days[:30]


def test_the_nights_just_before_bring_their_posts_and_one_that_shares_a_post_is_left_out(monkeypatch, no_feed_of_the_real_days):
    by(monkeypatch, "measured")
    write_feed(no_feed_of_the_real_days, (YESTERDAY, "Ember", "Warmth"), ("2026-12-17", "Coin", "A market day"))
    store = InMemoryStateStore()
    seed(store, YESTERDAY, posts=["The kiln stayed lit all night.\nNobody went to bed."])
    nights, note, _ = cm.earlier_nights(store, DAY)
    assert note == {"nights_unread": 1} and [night.word for night in nights] == ["Ember"]
    assert nights[0].posts == ("The kiln stayed lit all night.\nNobody went to bed.",) and nights[0].post_ids == ("h0",)
    run(store)
    assert record(store)["nights_that_share_a_post"] == 1 and record(store)["other_nights"] == 0


def test_the_run_records_are_listed_once_for_all_the_earlier_nights(no_feed_of_the_real_days):
    write_feed(no_feed_of_the_real_days, *((f"2026-12-{day:02d}", "Word", "x") for day in range(18, 8, -1)))
    store = InMemoryStateStore()
    listings = []
    real = store.load_run_records
    store.load_run_records = lambda **asked: listings.append(asked) or real(**asked)
    cm.earlier_nights(store, DAY)
    assert len(listings) == 1


@pytest.mark.parametrize("text", [None, "{", '{"entries": 3}', "[]"])
def test_a_feed_that_cannot_be_read_is_told_and_the_night_goes_on(monkeypatch, no_feed_of_the_real_days, text):
    by(monkeypatch, "measured")
    no_feed_of_the_real_days.unlink() if text is None else no_feed_of_the_real_days.write_text(text)
    line, store, _ = run()
    assert reason(line) == "chosen" and record(store)["feed_unread"] is True and record(store)["other_nights"] == 0


# what the night needs from outside


@pytest.fixture
def no_outside(monkeypatch):
    from scripts import build_music_catalogue as build

    monkeypatch.setattr(build, "model_folder", lambda: None)
    monkeypatch.setattr(cm, "title_reader", lambda embed, folder: reader(embed))
    monkeypatch.setattr(build, "fastembed_function", lambda: (embed, "r"))
    monkeypatch.setattr(build, "FirestoreStore", lambda store, name: name)
    monkeypatch.setattr(cm, "candidate_store", lambda store: Bytes())
    for name in ("GEMINI_API_KEY", "ZEITGEIST_LIVE_LLM", "JAMENDO_CLIENT_ID"):
        monkeypatch.delenv(name, raising=False)


def test_a_night_by_measure_needs_no_key_and_no_id(monkeypatch, no_outside):
    by(monkeypatch, "measured")
    made = cm.deps_of_the_way(None)
    assert made.raw_client is None and made.base_guard is None and made.jamendo is None and made.embed is embed


def test_a_guard_that_cannot_be_made_takes_the_model_away_and_not_the_night(monkeypatch, no_outside):
    by(monkeypatch, "measured")
    monkeypatch.setenv("GEMINI_API_KEY", "k")
    monkeypatch.setenv("ZEITGEIST_LIVE_LLM", "1")
    monkeypatch.setattr("src.zeitgeist.spend_guard.get_spend_guard", lambda **_: (_ for _ in ()).throw(RuntimeError("frozen")))
    assert cm.deps_of_the_way(None).raw_client is None


def test_the_way_with_questions_still_needs_its_key(monkeypatch, no_outside):
    monkeypatch.delenv(measured_night.CHOOSER, raising=False)
    with pytest.raises(RuntimeError):
        cm.deps_of_the_way(None)


def test_a_night_by_measure_asks_the_play_address_and_nothing_else_of_jamendo(monkeypatch, no_outside):
    by(monkeypatch, "measured")
    assert cm.deps_of_the_way(None).plays is cm.jamendo_api.stream_answers
