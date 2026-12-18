"""A theme that led within the last seven nights is taken out of what the Director sees unless it has a new post.

Red-step tests for the live returning-story rule. Names the build must give are listed in the interface note
of the private renovation folder. Points marked GUARD pass today and must keep passing.
"""

from __future__ import annotations

import copy
import dataclasses
import re
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from src.zeitgeist import adk_pipeline as pipeline
from src.zeitgeist import evidence_archive, reflector
from src.zeitgeist import returning_lead as rule
from src.zeitgeist.understanding import LinkCandidate
from tests.test_evidence_archive import META_ID, _ArchiveStore, _untimed
from tests.test_failed_night_archive import _platform_stable, _seed_exact
from tests.test_run_record_wiring import SLATE, _edition_setup
from tests.test_second_publisher import _theme as _bare_theme
from tests.test_understanding_pipeline import _reply

# The helpers of the other tests patch these; take the real ones once so that two editions in a test do not stack.
REAL = {name: getattr(pipeline, name) for name in (
    "commission_daily_zeitgeist", "score_and_cluster_signals", "select_and_render_pulse_assets",
    "collect_96h_signals", "apply_winning_cluster_bonus", "link_candidates", "_reflector_candidate")}
REAL_CLUSTER_FOR_RUN = pipeline.embedding_migration.cluster_for_run

LIVE = "ZEITGEIST_RETURNING_LEAD"  # the switch; the same name as rule.LIVE
NIGHT = "2026-11-21"
RECORD_KEY = "returning_live"  # the same as rule.LIVE_RECORD


# ---------------------------------------------------------------- the rule on its own (no store, no edition)

def _theme(name, *sources, **kept):
    """A theme from the other tests' maker, with enough to read in each post."""
    theme = _bare_theme(name, *sources, **kept)
    for item in theme.items:
        item.title = item.summary = f"text of {item.url_hash} " + "words " * 25
    return theme


OLD = _theme("old", "m1_one", "m1_two", score=9.0)
NEXT = _theme("next", "m1_three", score=8.0)
LAST = _theme("last", "m1_four", score=7.0)
DAY = "2026-11-20"
FOUND = {DAY: {"old0", "old1"}}


def _ids(themes):
    return [theme.cluster_id for theme in themes]


def test_p2_a_first_theme_with_nothing_new_is_taken_out():
    shown, block = rule.apply([OLD, NEXT, LAST], FOUND)
    assert _ids(shown) == ["next", "last"]
    assert block["status"] == "ok" and block["reason"] is None
    assert block["taken_out"] == [{"cluster_id": "old", "rank": 1, "commission_score": 9.0, "reason": "old"}]


def test_p14_the_block_names_each_theme_on_offer_with_its_rank_in_todays_order():
    _, block = rule.apply([OLD, NEXT, LAST], FOUND)
    assert block["shown"] == [{"cluster_id": "next", "rank": 2}, {"cluster_id": "last", "rank": 3}]


def test_p14_only_the_five_on_offer_are_named():
    themes = [OLD, *(_theme(f"t{n}", f"m1_s{n}") for n in range(7))]
    _, block = rule.apply(themes, FOUND)
    assert [row["rank"] for row in block["shown"]] == [2, 3, 4, 5, 6]


def test_p14_when_nothing_changes_the_ranks_are_todays():
    _, block = rule.apply([NEXT, LAST], FOUND)
    assert block["shown"] == [{"cluster_id": "next", "rank": 1}, {"cluster_id": "last", "rank": 2}]


def test_p2_one_new_post_keeps_a_theme():
    grown = _theme("old", "m1_one", "m1_two", "m1_five")
    shown, block = rule.apply([grown, NEXT], FOUND)
    assert _ids(shown) == ["old", "next"] and block["taken_out"] == []


def test_p3_only_new_themes_are_shown_also_when_fewer_than_five():
    shown, block = rule.apply([OLD, _theme("old2", "m1_x"), NEXT], {DAY: {"old0", "old1"}, "2026-11-19": {"old20"}})
    assert _ids(shown) == ["next"]
    assert [row["cluster_id"] for row in block["taken_out"]] == ["old", "old2"]


def test_p3_an_old_theme_does_not_fill_the_gap_after_the_new_ones():
    shown, _ = rule.apply([NEXT, OLD, LAST], FOUND)
    assert _ids(shown) == ["next", "last"]


def test_p3_the_others_move_up_in_todays_order():
    sixth = [_theme(f"t{n}", f"m1_s{n}") for n in range(6)]
    shown, _ = rule.apply([OLD, *sixth], FOUND)
    assert _ids(shown) == [f"t{n}" for n in range(6)]


def test_p4_no_new_theme_gives_todays_list_unchanged():
    shown, block = rule.apply([OLD, _theme("old2", "m1_x")], {DAY: {"old0", "old1"}, "2026-11-19": {"old20"}})
    assert _ids(shown) == ["old", "old2"]
    assert block["status"] == "no_new_theme" and block["taken_out"] == []


def test_p5_when_no_theme_lacks_something_new_the_list_is_the_same_list():
    themes = [NEXT, LAST]
    shown, block = rule.apply(themes, FOUND)
    assert shown == themes and block["status"] == "ok" and block["taken_out"] == []


def test_p8_posts_of_different_nights_add_up_and_unreadable_nights_are_named():
    both = _theme("both", "m1_one", "m1_two")
    shown, block = rule.apply([both, NEXT], {"2026-11-19": {"both0"}, DAY: {"both1"}, "2026-11-18": None})
    assert _ids(shown) == ["next"]
    assert block["earlier_nights"] == ["2026-11-19", DAY] and block["unresolved_nights"] == ["2026-11-18"]


def test_p6_p6c_a_group_with_a_new_post_is_new_and_one_without_is_not():
    assert rule.is_new(OLD, FOUND) is False
    assert rule.is_new(NEXT, FOUND) is True
    joined = SimpleNamespace(items=[*OLD.items, *NEXT.items])
    assert rule.is_new(joined, FOUND) is True


def test_p10_a_failure_is_named_by_its_type_and_shows_nothing_taken_out():
    block = rule.failed(TimeoutError("synthetic"))
    assert (block["status"], block["reason"], block["taken_out"]) == ("failed", "TimeoutError", [])


def test_p12_the_line_gives_numbers_only():
    shown, block = rule.apply([OLD, NEXT], FOUND)
    assert rule.live_line(block) == "returning_live taken_out=1"
    assert rule.live_line(rule.failed(OSError())) == "returning_live=failed error_class=OSError"


def _voiced(name, *posts, score=1.0):
    """A theme whose posts say these texts (title and summary the same, as a caption is stored)."""
    items = [SimpleNamespace(url_hash=f"{name}{n}", source_id="m1_x", title=text, summary=text) for n, text in enumerate(posts)]
    return SimpleNamespace(cluster_id=name, items=items, commission_score=score)


THICK = "a thick text " * 10  # 129 characters once stripped
THIN = "a thin text " * 4  # 47 characters once stripped
USED = {DAY: {"old0"}}


def test_p4b_a_caption_stored_as_title_and_as_summary_counts_once():
    assert rule.characters(_voiced("t", "x" * 50)) == 50


def test_p4b_one_caption_posted_twice_counts_once():
    assert rule.characters(_voiced("t", "x" * 50, "x" * 50)) == 50  # counted twice it would read as 100 or 102


def test_p4b_a_title_that_the_summary_repeats_counts_once():
    item = SimpleNamespace(url_hash="a", source_id="m1_x", title="A short title.", summary="A short title. And then the rest.")
    assert rule.characters(SimpleNamespace(items=[item])) == len("A short title. And then the rest.")


def test_p4b_links_account_names_and_hashtags_do_not_count():
    text = "read this https://example.invalid/a/b and www.example.invalid/c by @someone.name #tag1 #tag2 now"
    assert rule.characters(_voiced("t", text)) == len("read this and by now")


def test_p4b_different_texts_add_up():
    assert rule.characters(_voiced("t", "a" * 30, "b" * 40)) == 70


@pytest.mark.parametrize("order", [("Sunday", "LONG"), ("LONG", "Sunday")])
def test_p4b_a_short_text_that_a_longer_one_holds_counts_once_in_either_order(order):
    long = "Sunday " + "market stalls in the square " * 11
    texts = [long if name == "LONG" else name for name in order]
    assert rule.characters(_voiced("t", *texts)) == len(long.strip())


def test_p4b_a_link_followed_by_text_in_another_script_takes_only_the_link():
    other = "".join(chr(code) for code in (0x3053, 0x3093, 0x306B, 0x3061, 0x306F))
    assert rule.characters(_voiced("t", "read https://example.invalid/a/b" + other + " end")) == len("read " + other + " end")


def test_p4b_a_hashtag_still_goes_with_its_word():
    assert rule.characters(_voiced("t", "plain #tag" + chr(0xE9) + " text")) == len("plain text")


def test_p4b_the_threshold_is_a_hundred_characters():
    assert rule.THIN_CHARACTERS == 100
    assert rule.apply([_voiced("old", "o"), _voiced("n99", "x" * 99), _voiced("n100", "y" * 100)], {DAY: {"old0"}})[0][0].cluster_id == "n100"


def test_p4b_a_thin_theme_the_rule_brought_to_the_front_is_left_out_as_well():
    old, thin, thick, later = _voiced("old", "o"), _voiced("thin", THIN), _voiced("thick", THICK), _voiced("later", THIN)
    shown, block = rule.apply([old, thin, thick, later], USED)
    assert _ids(shown) == ["thick", "later"]  # a thin theme further down stays
    assert [(row["cluster_id"], row["reason"]) for row in block["taken_out"]] == [("old", "old"), ("thin", "thin")]
    assert block["taken_out"][1]["characters"] == len(THIN.strip()) and block["status"] == "ok"


def test_p4b_thin_themes_are_left_out_one_after_the_other_until_the_first_has_enough():
    themes = [_voiced("old", "o"), _voiced("a", THIN), _voiced("b", "z" * 60), _voiced("c", THICK)]
    shown, block = rule.apply(themes, USED)
    assert _ids(shown) == ["c"] and [row["reason"] for row in block["taken_out"]] == ["old", "thin", "thin"]


def test_p4b_a_night_whose_own_first_theme_is_thin_stays_as_today():
    themes = [_voiced("first", THIN), _voiced("second", THICK)]
    shown, block = rule.apply(themes, {DAY: {"other"}})
    assert shown == themes and block["taken_out"] == [] and block["status"] == "ok"


def test_p4b_when_every_new_theme_is_thin_todays_list_stays_with_a_status_of_its_own():
    themes = [_voiced("old", "o"), _voiced("a", THIN), _voiced("b", "z" * 60)]
    shown, block = rule.apply(themes, USED)
    assert shown == themes and block["status"] == "all_thin" and block["taken_out"] == []
    assert [(row["cluster_id"], row["characters"]) for row in block["thin"]] == [("a", len(THIN.strip())), ("b", 60)]


def test_p4b_a_theme_with_enough_to_read_that_the_rule_brings_up_is_not_touched():
    shown, block = rule.apply([_voiced("old", "o"), _voiced("thick", THICK)], USED)
    assert _ids(shown) == ["thick"] and [row["reason"] for row in block["taken_out"]] == ["old"]


def _lead(day, *posts, at="09:00"):
    return {"kind": "daily_run", "date": day, "written_at": f"{day}T{at}:00+00:00", "run_id": f"daily_run:{day}:local:1",
            "groups": [{"cluster_id": "led", "rank": 1, "item_hashes": list(posts), "instagram_item_hashes": []}],
            "chosen_cluster_id": "led", "tests": {}}


def test_p10_the_read_gives_the_posts_of_the_last_seven_nights_only():
    records = [_lead("2026-11-20", "a"), _lead("2026-11-14", "b"), _lead("2026-11-13", "c")]
    store = SimpleNamespace(load_run_records=lambda **_: records)
    assert rule.read(store, NIGHT) == {"2026-11-20": {"a"}, "2026-11-14": {"b"}}


def test_p10_a_record_whose_date_is_a_list_is_skipped_and_the_others_are_read():
    odd = {**_lead("2026-11-20", "x"), "date": ["2026-11-20"]}
    store = SimpleNamespace(load_run_records=lambda **_: [odd, _lead("2026-11-19", "a")])
    assert rule.read(store, NIGHT) == {"2026-11-19": {"a"}}


def test_p10_the_read_says_how_long_it_took_and_how_many_records_it_found():
    stats = {}
    store = SimpleNamespace(load_run_records=lambda **_: [_lead("2026-11-20", "a"), _lead("2026-11-14", "b"), _lead("2026-11-13", "c")])
    rule.read(store, NIGHT, stats=stats)
    assert stats["records"] == 3 and 0 <= stats["seconds"] < 5


def test_p10_a_read_that_failed_or_ran_out_of_time_has_no_record_count():
    released = threading.Event()

    def broken(**_):
        raise ConnectionError("synthetic")

    def stalled(**_):
        released.wait(30)
        return []

    failed, late = {}, {}
    try:
        with pytest.raises(ConnectionError):
            rule.read(SimpleNamespace(load_run_records=broken), NIGHT, stats=failed)
        with pytest.raises(TimeoutError):
            rule.read(SimpleNamespace(load_run_records=stalled), NIGHT, seconds=0.2, stats=late)
    finally:
        released.set()
    assert failed["records"] is None and late["records"] is None and 0.2 <= late["seconds"] < 5


def _read(*records):
    return rule.read(SimpleNamespace(load_run_records=lambda **_: list(records)), NIGHT)


def test_p13_an_old_record_without_its_instagram_hashes_still_counts():
    odd = _lead("2026-11-20", "a")
    del odd["groups"][0]["instagram_item_hashes"]
    assert _read(odd) == {"2026-11-20": {"a"}}


def test_p13_one_odd_record_leaves_only_its_own_night_unresolved():
    nulled = _lead("2026-11-19", "b")
    nulled["groups"][0]["item_hashes"] = None
    listed = {**_lead("2026-11-18", "c"), "tests": ["not", "a", "mapping"]}
    broken = {**_lead("2026-11-17", "d"), "groups": 5}
    found = _read(_lead("2026-11-20", "a"), nulled, listed, broken)
    assert found["2026-11-20"] == {"a"} and found["2026-11-18"] == {"c"}
    assert not found["2026-11-19"] and found["2026-11-17"] is None


def test_p13_the_stored_posts_are_read_trial_block_first_then_the_live_block_then_the_groups():
    both = {**_lead("2026-11-20", "groups"), "tests": {"returning_lead": {"published_posts": ["trial"]},
                                                     "returning_live": {"published_posts": ["live"]}}}
    live = {**_lead("2026-11-19", "groups"), "tests": {"returning_live": {"published_posts": ["live"]}}}
    plain = _lead("2026-11-18", "groups")
    assert _read(both, live, plain) == {"2026-11-20": {"trial"}, "2026-11-19": {"live"}, "2026-11-18": {"groups"}}


def test_p13_a_stored_block_of_the_wrong_shape_falls_through_to_the_groups():
    odd = {**_lead("2026-11-20", "groups"), "tests": {"returning_lead": "x", "returning_live": {"published_posts": 5}}}
    assert _read(odd) == {"2026-11-20": {"groups"}}


def test_p10_a_failing_read_raises_what_the_store_raised():
    def broken(**_):
        raise ConnectionError("synthetic")

    with pytest.raises(ConnectionError):
        rule.read(SimpleNamespace(load_run_records=broken), NIGHT)


def test_p10_a_stalled_read_raises_a_timeout_when_its_time_is_up():
    released = threading.Event()

    def stalled(**_):
        released.wait(30)
        return []

    started = time.monotonic()
    try:
        with pytest.raises(TimeoutError):
            rule.read(SimpleNamespace(load_run_records=stalled), NIGHT, seconds=0.2)
        assert time.monotonic() - started < 5
    finally:
        released.set()


def test_p10_the_read_is_held_to_ten_seconds():
    assert rule.READ_SECONDS == 10


# ---------------------------------------------------------------- whole editions through the existing fakes


def _tagged(monkeypatch, legacy_best=None, texts=None):
    """Every theme gets its own score, velocity, orbit figure and keyword, so the request shows which one led."""
    seen = {}

    def wrap(real):
        def run(*given, **kept):
            out = real(*given, **kept)
            for rank, cluster in enumerate(out):
                cluster.commission_score = 9.0 - rank
                cluster.velocity = 20.0 + rank
                cluster.orbit_resonance = 0.5 + rank / 10
                cluster.cluster_keywords = [f"kw{rank}"]
                # Enough to read unless the test says otherwise; the title stays what the request prints.
                said = (texts or {}).get(rank, f"Synthetic text of theme {rank}. " + "More words to read. " * 8)
                cluster.items = [dataclasses.replace(item, summary=said) if (texts or {}).get(rank) is None
                                 else dataclasses.replace(item, title=said, summary=said) for item in cluster.items]
                if legacy_best is not None:  # the older score, which the source bonus reads
                    cluster.legacy_commission_score = 5.0 + (2.0 if rank == legacy_best else 0.0)
            seen["all"] = list(out)
            return out
        return run

    monkeypatch.setattr(pipeline, "score_and_cluster_signals", wrap(REAL["score_and_cluster_signals"]))
    monkeypatch.setattr(pipeline.embedding_migration, "cluster_for_run", wrap(REAL_CLUSTER_FOR_RUN))
    return seen


def _edition(tmp_path, monkeypatch, capsys, *, live, history=(), read=None, director_fails=False, env=None,
             bonus=False, trial=False, archive=False, links=False, legacy_best=None, second=False, texts=None):
    tmp_path.mkdir(parents=True, exist_ok=True)
    for name in (LIVE, "ZEITGEIST_RETURNING_LEAD_TRIAL", "ZEITGEIST_SECOND_PUBLISHER_TRIAL"):
        monkeypatch.delenv(name, raising=False)
    if live is not None:
        monkeypatch.setenv(LIVE, live)
    if trial:
        monkeypatch.setenv("ZEITGEIST_RETURNING_LEAD_TRIAL", "1")
    if archive:
        monkeypatch.setenv("ZEITGEIST_EVIDENCE_ARCHIVE", "1")
    for name, value in (env or {}).items():
        monkeypatch.setenv(name, value)
    for name, real in REAL.items():
        monkeypatch.setattr(pipeline, name, real)
    client, events = _edition_setup(tmp_path, monkeypatch, switch="1")
    seen = _tagged(monkeypatch, legacy_best, texts)
    spy = {"reads": 0, "render": [], "bonus": []}

    def generate(*, model, contents, config):
        client.prompts.append(contents)
        if director_fails:
            return SimpleNamespace(text="not a reply")  # every attempt fails: the deterministic fallback commissions
        first = re.search(r"Cluster (cluster_\d+)", contents).group(1)  # the Director takes the first one shown
        return SimpleNamespace(text=_reply(selected_cluster_id=first, candidate_words=SLATE))

    client.generate_content = generate
    real_render = REAL["select_and_render_pulse_assets"]

    def render(*given, **kept):
        spy["render"].append(kept)
        return real_render(*given, **kept)

    if links:
        monkeypatch.setenv("ZEITGEIST_LINKS", "1")
        monkeypatch.setattr(pipeline, "link_candidates", _fake_link_candidates)

    monkeypatch.setattr(pipeline, "select_and_render_pulse_assets", render)
    store = _ArchiveStore(tmp_path, events)
    _seed_exact(store)
    store.load_run_record = lambda run_id: copy.deepcopy(dict(store.records)[run_id])
    if second:
        monkeypatch.setenv("ZEITGEIST_SECOND_PUBLISHER_TRIAL", "1")
        store.load_calibration = lambda name: {"shared_publishers": {"one": ["@pub_a", "@pub_b"]}}

    def load(**kept):
        spy["reads"] += 1
        if read is not None:
            return read()
        return list(history)

    store.load_run_records = load
    if bonus:
        real_collect = REAL["collect_96h_signals"]

        def collect(*given, health=None, **kept):
            out = real_collect(*given, health=health, **kept)
            if health is not None:
                health["apify_batch_succeeded"] = True
            return out

        monkeypatch.setattr(pipeline, "collect_96h_signals", collect)
        monkeypatch.setattr(pipeline, "apply_winning_cluster_bonus", lambda roster, items, *a, **kw: spy["bonus"].append(list(items)) or roster)
        store.load_orbit_roster = lambda: {}
        store.save_orbit_roster = lambda roster: None
    started = time.monotonic()
    pipeline.ZeitgeistADKOrchestrator(tmp_path, state_store=store).run(NIGHT, "blueprint", offline_demo=True)
    record = store.records[-1][1]
    return SimpleNamespace(
        prompt=client.prompts[0], prompts=client.prompts, record=record, out=capsys.readouterr().out, spy=spy,
        edition=_platform_stable(_untimed(store.load_pulse_state()["published_pulse"])), seen=seen, store=store,
        seconds=time.monotonic() - started, block=record["tests"].get(RECORD_KEY))


def _block(night):
    assert night.block is not None, "the run record has no returning_live block"
    return night.block


def _asked(prompt):
    return re.findall(r"- Cluster (cluster_\d+): commission_score=([\d.]+)", prompt)


def _led(*seeds, first="2026-11-20"):
    """One earlier night per seeded post, newest first, each night led by that post alone."""
    day = int(first[-2:])
    return [_lead(f"2026-11-{day - n:02d}", seed) for n, seed in enumerate(seeds)]


def _fixed(record):
    return {key: value for key, value in record.items() if key not in {"written_at", "switches"}}


# 1. GUARD: with the switch off nothing is read and nothing changes.
@pytest.mark.parametrize("value", [None, "0", "true"])
def test_p1_guard_switch_off_is_todays_edition_request_and_record(tmp_path, monkeypatch, capsys, value):
    bare = _edition(tmp_path / "bare", monkeypatch, capsys, live=None)
    off = _edition(tmp_path / "off", monkeypatch, capsys, live=value, history=_led("seed0", "seed1"))
    assert off.spy["reads"] == 0
    assert off.prompt == bare.prompt and off.edition == bare.edition and off.out == bare.out
    assert _fixed(off.record) == _fixed(bare.record) and off.record["tests"] == {}


# 2. The first theme has nothing new: the request holds neither it nor its score.
def test_p2_the_request_holds_neither_the_old_theme_nor_its_score(tmp_path, monkeypatch, capsys):
    night = _edition(tmp_path, monkeypatch, capsys, live="1", history=_led("seed0"))
    assert "cluster_0" not in night.prompt and "commission_score=9.00" not in night.prompt
    assert _asked(night.prompt)[0] == ("cluster_1", "8.00")


# 3. Only new themes are shown, also when fewer than five.
def test_p3_only_new_themes_are_in_the_request_also_when_fewer_than_five(tmp_path, monkeypatch, capsys):
    night = _edition(tmp_path, monkeypatch, capsys, live="1", history=_led("seed0", "seed1", "seed2", "seed3"))
    assert _asked(night.prompt) == [("cluster_4", "5.00"), ("cluster_5", "4.00")]


def test_p3_the_sixth_theme_moves_up(tmp_path, monkeypatch, capsys):
    night = _edition(tmp_path, monkeypatch, capsys, live="1", history=_led("seed0"))
    assert [name for name, _ in _asked(night.prompt)] == [f"cluster_{n}" for n in range(1, 6)]


# 4. No theme is new: today's five, recorded as no_new_theme.
def test_p4_no_new_theme_leaves_todays_five_and_says_so(tmp_path, monkeypatch, capsys):
    today = _edition(tmp_path / "today", monkeypatch, capsys, live=None)
    night = _edition(tmp_path / "night", monkeypatch, capsys, live="1",
                     history=_led("seed0", "seed1", "seed2", "seed3", "seed4", "seed5"))
    assert night.prompt == today.prompt and night.edition == today.edition
    assert _block(night)["status"] == "no_new_theme"


# 4b. The stopgap for thin themes.
def test_p4b_a_thin_theme_the_rule_made_first_is_passed_over_and_the_record_says_so(tmp_path, monkeypatch, capsys):
    night = _edition(tmp_path, monkeypatch, capsys, live="1", history=_led("seed0"), texts={1: "x" * 50})
    assert [name for name, _ in _asked(night.prompt)][0] == "cluster_2" and "cluster_1" not in night.prompt
    assert [(row["cluster_id"], row["reason"]) for row in _block(night)["taken_out"]] == [
        ("cluster_0", "old"), ("cluster_1", "thin")]
    assert _block(night)["taken_out"][1]["characters"] == 50


def test_p4b_a_thin_theme_further_down_stays(tmp_path, monkeypatch, capsys):
    night = _edition(tmp_path, monkeypatch, capsys, live="1", history=_led("seed0"), texts={3: "x" * 50})
    assert "cluster_3" in night.prompt and _block(night)["status"] == "ok"


def test_p4b_a_night_whose_own_first_theme_is_thin_is_as_today(tmp_path, monkeypatch, capsys):
    today = _edition(tmp_path / "today", monkeypatch, capsys, live=None, texts={0: "x" * 50})
    night = _edition(tmp_path / "night", monkeypatch, capsys, live="1", history=_led("elsewhere"), texts={0: "x" * 50})
    assert night.prompt == today.prompt and _block(night)["taken_out"] == []


def test_p4b_when_every_new_theme_is_thin_todays_five_stay(tmp_path, monkeypatch, capsys):
    thin = {rank: "x" * 50 for rank in range(1, 8)}
    today = _edition(tmp_path / "today", monkeypatch, capsys, live=None, texts=thin)
    night = _edition(tmp_path / "night", monkeypatch, capsys, live="1", history=_led("seed0"), texts=thin)
    assert night.prompt == today.prompt and _block(night)["status"] == "all_thin"
    assert [row["characters"] for row in _block(night)["thin"]][:2] == [50, 50]


# 5. No theme lacks something new: the request is today's.
def test_p5_guard_when_every_theme_has_something_new_the_request_is_todays(tmp_path, monkeypatch, capsys):
    today = _edition(tmp_path / "today", monkeypatch, capsys, live=None)
    night = _edition(tmp_path / "night", monkeypatch, capsys, live="1", history=_led("elsewhere"))
    assert night.prompt == today.prompt and night.edition == today.edition


def test_p5_the_record_says_nothing_was_taken_out(tmp_path, monkeypatch, capsys):
    night = _edition(tmp_path, monkeypatch, capsys, live="1", history=_led("elsewhere"))
    assert (_block(night)["status"], _block(night)["taken_out"]) == ("ok", [])
    assert _block(night)["earlier_nights"] == ["2026-11-20"]


# 6. A link is shown only when all its themes are shown; a theme that was taken out is no pointed group either.
def _fake_link_candidates(clusters, realm_map):
    """One link between the first and the third theme of the list it is given (it needs both)."""
    by_id = {cluster.cluster_id: cluster for cluster in clusters}
    wanted = ("cluster_0", "cluster_2")
    if not all(name in by_id for name in wanted):
        return []
    return [LinkCandidate(link_id="link_1", member_ids=wanted, realms=("one", "two"), source_count=2,
                          mean_link_similarity=0.5, members=tuple(by_id[name] for name in wanted))]


def test_p6_a_link_with_a_taken_out_theme_is_left_out_also_when_it_holds_a_new_post(tmp_path, monkeypatch, capsys):
    night = _edition(tmp_path, monkeypatch, capsys, live="1", history=_led("seed0"), links=True)
    assert "link_1" not in night.prompt and "cluster_0" not in night.prompt


def test_p6_guard_a_link_whose_themes_are_all_shown_stays(tmp_path, monkeypatch, capsys):
    night = _edition(tmp_path, monkeypatch, capsys, live="1", history=_led("seed5"), links=True)
    assert "link_1" in night.prompt and "cluster_5" not in night.prompt


def test_p6_guard_a_link_stays_on_a_night_on_which_no_theme_is_new(tmp_path, monkeypatch, capsys):
    old = _led("seed0", "seed1", "seed2", "seed3", "seed4", "seed5")
    night = _edition(tmp_path, monkeypatch, capsys, live="1", history=old, links=True)
    assert "link_1" in night.prompt and _block(night)["status"] == "no_new_theme"


def test_p6_a_link_without_a_new_post_is_left_out(tmp_path, monkeypatch, capsys):
    night = _edition(tmp_path, monkeypatch, capsys, live="1", history=_led("seed0", "seed2"), links=True)
    assert "link_1" not in night.prompt


def test_p6_the_reflectors_pointed_group_is_not_offered_when_it_was_taken_out(tmp_path, monkeypatch, capsys):
    """The real lookup gets the shown themes, so a theme that was taken out cannot be matched: no filter of its own."""
    pointed = {**_lead("2026-11-20", "seed5"), "written_at": datetime.now(timezone.utc).isoformat(),
               "tests": {"reflector": {"status": "pointer", "same_model": False, "pointer_item_hashes": ["seed5"]}}}
    env = {"ZEITGEIST_REFLECTOR_CANDIDATE": "1", "ZEITGEIST_CHOSEN_GROUP_FIELDS": "1"}
    today = _edition(tmp_path / "today", monkeypatch, capsys, live=None, history=[pointed], env=env)
    assert "cluster_5" in today.prompt  # control: today the pointed theme is offered as one more
    night = _edition(tmp_path / "night", monkeypatch, capsys, live="1", history=[pointed], env=env)
    assert "cluster_5" not in night.prompt and night.record["reflector_candidate"]["shown"] is False


# 7. Everything that takes "the first theme" takes the first theme shown.
def test_p7_the_fallback_word_is_about_the_first_theme_shown(tmp_path, monkeypatch, capsys):
    night = _edition(tmp_path, monkeypatch, capsys, live="1", history=_led("seed0"), director_fails=True)
    assert night.record["chosen_cluster_id"] == "cluster_1"


def test_p7_the_figures_for_the_picture_are_the_first_theme_shown(tmp_path, monkeypatch, capsys):
    night = _edition(tmp_path, monkeypatch, capsys, live="1", history=_led("seed0"))
    [asked] = night.spy["render"][:1]
    assert (asked["velocity_score"], asked["orbit_resonance_score"], asked["cluster_keywords"]) == (21.0, 0.6, ["kw1"])


def test_p7_the_source_bonus_goes_to_the_first_theme_shown(tmp_path, monkeypatch, capsys):
    night = _edition(tmp_path, monkeypatch, capsys, live="1", history=_led("seed0"), bonus=True)
    assert [[str(item.url_hash) for item in items] for items in night.spy["bonus"]] == [["seed1"]]


def test_p7_guard_the_source_bonus_keeps_its_own_choice_among_the_themes_shown(tmp_path, monkeypatch, capsys):
    night = _edition(tmp_path, monkeypatch, capsys, live="1", history=_led("seed0"), bonus=True, legacy_best=2)
    assert [[str(item.url_hash) for item in items] for items in night.spy["bonus"]] == [["seed2"]]


# 7b. Which list the other readers of "the themes" take: the shown one.
SHOWN_IDS = [f"cluster_{n}" for n in range(1, 6)]


def test_p7_guard_the_own_group_check_the_reflectors_inputs_and_the_diagnostic_line_take_the_shown_themes(
        tmp_path, monkeypatch, capsys):
    seen = {}
    monkeypatch.setattr(pipeline, "_daily_own_group_check",
                        lambda store, **kept: seen.__setitem__("own", [c.cluster_id for c in kept["clusters"]]))
    monkeypatch.setattr(pipeline, "_daily_reflector_inputs",
                        lambda store, **kept: seen.__setitem__("reflector", [c.cluster_id for c in kept["clusters"]]))
    real_line = pipeline._print_understanding_line
    monkeypatch.setattr(pipeline, "_print_understanding_line",
                        lambda clusters, *given, **kept: (seen.__setitem__("line", [c.cluster_id for c in clusters][:5]),
                                                          real_line(clusters, *given, **kept)))
    env = {"ZEITGEIST_OWN_GROUP": "1", "ZEITGEIST_REFLECTOR": "1"}
    _edition(tmp_path, monkeypatch, capsys, live="1", history=_led("seed0"), env=env)
    assert seen["own"][:5] == SHOWN_IDS and seen["reflector"][:5] == SHOWN_IDS and seen["line"] == SHOWN_IDS


def test_p7_guard_the_realm_counts_take_the_shown_themes_and_only_the_links_that_remain(tmp_path, monkeypatch, capsys):
    night = _edition(tmp_path, monkeypatch, capsys, live="1", history=_led("seed0"), links=True)
    assert list(night.record["realm_counts"]["candidates"]) == SHOWN_IDS


# 8. The record holds the shown themes and the block; the archive holds every theme in today's order.
def test_p8_the_record_holds_the_themes_shown_and_the_published_one_is_among_them(tmp_path, monkeypatch, capsys):
    night = _edition(tmp_path, monkeypatch, capsys, live="1", history=_led("seed0"))
    names = [group["cluster_id"] for group in night.record["groups"]]
    assert names == [f"cluster_{n}" for n in range(1, 6)] and night.record["chosen_cluster_id"] in names
    assert _block(night)["taken_out"] == [{"cluster_id": "cluster_0", "rank": 1, "commission_score": 9.0, "reason": "old"}]
    assert _block(night)["status"] == "ok" and _block(night)["reason"] is None
    assert _block(night)["earlier_nights"] == ["2026-11-20"] and _block(night)["unresolved_nights"] == []


def test_p13_the_record_keeps_the_posts_behind_the_published_lead(tmp_path, monkeypatch, capsys):
    night = _edition(tmp_path, monkeypatch, capsys, live="1", history=_led("seed0"))
    assert _block(night)["published_posts"] == ["seed1"] and night.record["chosen_cluster_id"] == "cluster_1"


def test_p13_the_next_night_reads_them_without_the_trial(tmp_path, monkeypatch, capsys):
    first = _edition(tmp_path / "first", monkeypatch, capsys, live="1", history=_led("seed0"))
    again = {**first.record, "date": "2026-11-20"}
    found = rule.read(SimpleNamespace(load_run_records=lambda **_: [again]), NIGHT)
    assert found == {"2026-11-20": {"seed1"}}


def test_p14_the_record_shows_each_theme_on_offer_with_its_rank_in_todays_order(tmp_path, monkeypatch, capsys):
    night = _edition(tmp_path, monkeypatch, capsys, live="1", history=_led("seed0"))
    assert [(row["cluster_id"], row["rank"]) for row in _block(night)["shown"]] == [
        (f"cluster_{n}", n + 1) for n in range(1, 6)]


def test_p8_a_night_that_could_not_be_told_is_named(tmp_path, monkeypatch, capsys):
    unreadable = {**_lead("2026-11-19", "seed1"), "chosen_cluster_id": "gone"}
    night = _edition(tmp_path, monkeypatch, capsys, live="1", history=[_lead("2026-11-20", "seed0"), unreadable])
    assert _block(night)["earlier_nights"] == ["2026-11-20"] and _block(night)["unresolved_nights"] == ["2026-11-19"]


def test_p8_guard_the_archive_holds_every_theme_in_todays_order(tmp_path, monkeypatch, capsys):
    night = _edition(tmp_path, monkeypatch, capsys, live="1", history=_led("seed0"), archive=True)
    groups = evidence_archive.assemble(night.store.archive, META_ID)["groups"]
    assert [group["cluster_id"] for group in groups] == [f"cluster_{n}" for n in range(6)]


def test_p8_the_archive_meta_names_the_ranks_that_were_shown(tmp_path, monkeypatch, capsys):
    night = _edition(tmp_path, monkeypatch, capsys, live="1", history=_led("seed0"), archive=True)
    assert night.store.archive[META_ID]["shown_ranks"] == [2, 3, 4, 5, 6]


def test_p8_guard_with_the_switch_off_the_archive_meta_has_no_such_key(tmp_path, monkeypatch, capsys):
    night = _edition(tmp_path, monkeypatch, capsys, live=None, history=_led("seed0"), archive=True)
    assert "shown_ranks" not in night.store.archive[META_ID]


def test_p8_the_archive_still_holds_the_old_theme_while_it_is_taken_out(tmp_path, monkeypatch, capsys):
    night = _edition(tmp_path, monkeypatch, capsys, live="1", history=_led("seed0"), archive=True)
    groups = evidence_archive.assemble(night.store.archive, META_ID)["groups"]
    assert [group["cluster_id"] for group in groups][0] == "cluster_0" and _block(night)["taken_out"]


# 9. The trial goes on against today's order.
def test_p9_the_trial_record_is_made_against_todays_order(tmp_path, monkeypatch, capsys):
    night = _edition(tmp_path, monkeypatch, capsys, live="1", history=_led("seed0"), trial=True)
    trial = night.record["tests"]["returning_lead"]
    assert trial["status"] == "ok"
    assert (trial["leads"]["published"], trial["leads"]["today"]) == ("cluster_1", "cluster_0")


def test_p9_the_two_publisher_records_are_made_against_todays_order(tmp_path, monkeypatch, capsys):
    night = _edition(tmp_path, monkeypatch, capsys, live="1", history=_led("seed0"), second=True)
    assert night.record["chosen_cluster_id"] == "cluster_1"
    assert night.record["second_publisher"]["today"]["cluster_id"] == "cluster_0"
    assert night.record["tests"]["counts_once"]["lead"]["cluster_id"] == "cluster_0"


# 10. Earlier nights cannot be read, or take too long: today's five, the error type, one log line.
def test_p10_a_failing_read_leaves_todays_edition_and_names_the_error(tmp_path, monkeypatch, capsys):
    def broken():
        raise ConnectionError("synthetic")

    today = _edition(tmp_path / "today", monkeypatch, capsys, live=None)
    night = _edition(tmp_path / "night", monkeypatch, capsys, live="1", read=broken)
    assert night.prompt == today.prompt and night.edition == today.edition
    assert (_block(night)["status"], _block(night)["reason"]) == ("failed", "ConnectionError")
    assert "returning_live=failed error_class=ConnectionError" in night.out.splitlines()
    assert any(re.fullmatch(r"returning_read seconds=\d+\.\d records=none", line) for line in night.out.splitlines())


def test_p10_a_stalled_read_holds_up_nothing_and_is_named(tmp_path, monkeypatch, capsys):
    released = threading.Event()
    monkeypatch.setattr(rule, "READ_SECONDS", 0.3, raising=False)
    today = _edition(tmp_path / "today", monkeypatch, capsys, live=None)

    def stalled():
        released.wait(30)
        return []

    try:
        night = _edition(tmp_path / "night", monkeypatch, capsys, live="1", read=stalled)
        assert night.seconds < 20 and night.prompt == today.prompt and night.edition == today.edition
        assert (_block(night)["status"], _block(night)["reason"]) == ("failed", "TimeoutError")
        assert "returning_live=failed error_class=TimeoutError" in night.out.splitlines()
        assert "returning_read seconds=0.3 records=none" in night.out.splitlines()
    finally:
        released.set()
        for thread in threading.enumerate():
            if thread.name.startswith("returning-live"):
                thread.join(5)


# 11. A photo revision stays with the story that was chosen.
def test_p11_a_photo_revision_asks_about_the_chosen_story_only(tmp_path, monkeypatch):
    import sys
    import types

    from src.zeitgeist import photo_recovery, spend_guard
    from src.zeitgeist.adk_pipeline import DirectorCommission
    from tests.test_understanding_pipeline import _EDITION_NOON, _FakeStore

    monkeypatch.setenv("GEMINI_API_KEY", "synthetic-key")
    monkeypatch.setenv("ZEITGEIST_LIVE_LLM", "1")
    fake = types.ModuleType("google.genai")
    fake.Client = lambda **kw: object()
    monkeypatch.setitem(sys.modules, "google.genai", fake)
    google = sys.modules.get("google") or types.ModuleType("google")
    monkeypatch.setitem(sys.modules, "google", google)
    monkeypatch.setattr(google, "genai", fake, raising=False)
    monkeypatch.setattr(spend_guard, "guard_genai_client", lambda client, **kw: client)
    real_render, real_collect, real_score = (REAL[name] for name in (
        "select_and_render_pulse_assets", "collect_96h_signals", "score_and_cluster_signals"))
    monkeypatch.setattr(pipeline, "select_and_render_pulse_assets",
                        lambda *a, **kw: real_render(*a, **{**kw, "offline_demo": True, "strict_photo_errors": False}))
    monkeypatch.setattr(pipeline, "collect_96h_signals", lambda *a, **kw: real_collect(*a, **{**kw, "offline_demo": True}))

    def night(directory, history):
        directory.mkdir()
        (directory / "config").mkdir()
        (directory / "config/orbit_sources.json").write_text("{}")
        store = _FakeStore(directory, SimpleNamespace(load_orbit_roster=lambda: {}, save_orbit_roster=lambda r: None))
        monkeypatch.setattr(type(store._inner), "load_run_records", lambda self, **kw: history, raising=False)
        seen = {"asked": [], "themes": []}

        def score(*given, **kept):
            seen["themes"] = list(real_score(*given, **kept))
            for rank, theme in enumerate(seen["themes"]):  # the offline demo gives every theme the same post
                theme.items = [dataclasses.replace(item, url_hash=f"post{rank}", summary="Something to read. " * 8)
                               for item in theme.items]
            return seen["themes"]

        def commission(clusters, **kw):
            seen["asked"].append([cluster.cluster_id for cluster in clusters])
            return DirectorCommission(word="Loom", gloss="steady weaving", commissioned_thesis="Looms keep time.",
                                      selected_cluster_id=clusters[0].cluster_id)

        def recover(first, *, render, revise, history, photo_required):
            revised = revise(first, change_word=True)
            return revised, render(revised), {"recovered": True}

        monkeypatch.setattr(pipeline, "score_and_cluster_signals", score)
        monkeypatch.setattr(pipeline, "commission_daily_zeitgeist", commission)
        monkeypatch.setattr(photo_recovery, "recover_visual", recover)
        pipeline.ZeitgeistADKOrchestrator(directory, state_store=store)._run_staged(
            NIGHT, None, offline_demo=False, now_epoch=_EDITION_NOON)
        return seen

    monkeypatch.delenv(LIVE, raising=False)
    today = night(tmp_path / "today", [])
    first = today["themes"][0]
    assert len(today["themes"]) > 1 and today["asked"][1] == [first.cluster_id]
    monkeypatch.setenv(LIVE, "1")
    led = night(tmp_path / "live", [_lead("2026-11-20", "post0")])
    assert led["asked"][0][0] != first.cluster_id and first.cluster_id not in led["asked"][0]
    assert led["asked"][1] == [led["asked"][0][0]]


# 12. The log line gives numbers only.
def test_p12_the_log_has_one_new_line_with_how_many_themes_were_taken_out(tmp_path, monkeypatch, capsys):
    off = _edition(tmp_path / "off", monkeypatch, capsys, live=None)
    on = _edition(tmp_path / "on", monkeypatch, capsys, live="1", history=_led("seed0"))
    new = [line for line in on.out.splitlines() if line not in off.out.splitlines()]
    assert new[0] == "returning_live taken_out=1" and len(new) == 2
    assert re.fullmatch(r"returning_read seconds=\d+\.\d records=1", new[1])  # numbers only, no text, name or id


# 1 and 10, the workflows: the switch is passed once, default off. The daily workflow is left to the main session.
def test_the_comparison_workflow_does_not_pass_the_live_switch():
    text = (Path(__file__).resolve().parents[1] / ".github/workflows/comparison_run.yml").read_text()
    assert "ZEITGEIST_RETURNING_LEAD:" not in text  # its arms reorder through candidate_order and do not use the rule


@pytest.mark.parametrize("name", ["private_run.yml", "daily_zeitgeist.yml"])
def test_the_workflows_pass_the_live_switch_once_and_default_to_off(name):
    lines = [line.strip() for line in (Path(__file__).resolve().parents[1] / ".github/workflows" / name)
             .read_text().splitlines()]
    assert lines.count(LIVE + ": " + chr(36) + "{{ vars." + LIVE + " || '0' }}") == 1
