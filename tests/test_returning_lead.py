"""A lead that comes back with nothing new: what the rule would do is recorded, and the edition is the same."""

from __future__ import annotations

import copy
import re
import threading
import time
from pathlib import Path

import pytest

from src.state_store import InMemoryStateStore
from src.zeitgeist import adk_pipeline as pipeline
from src.zeitgeist import returning_lead as rule
from src.zeitgeist import run_record, second_publisher
from tests.test_evidence_archive import _ArchiveStore, _untimed
from tests.test_failed_night_archive import _platform_stable, _seed_exact
from tests.test_run_record_wiring import _edition_setup
from tests.test_second_publisher import _theme

TONIGHT = "2026-12-21"
RUN = "daily_run:2026-12-21:1:1"
# _theme names its posts after the theme: old0, old1 and new0, new1.
OLD = _theme("old", "o3_ig_one", "m1_two")
NEW = _theme("new", "o3_ig_three", "m1_four")


def _record(day, theme, *more, at="09:00", **other):
    """A stored night whose word came from this theme."""
    groups = [run_record._group(rank, each) for rank, each in enumerate((*more, theme), 1)]
    return {"kind": "daily_run", "date": day, "written_at": f"{day}T{at}:00+00:00", "groups": groups,
            "chosen_cluster_id": theme.cluster_id, "tests": {}, **other}


def _check(themes, *records, published=None, **other):
    store = InMemoryStateStore()
    for number, record in enumerate(records):
        store.save_run_record(f"daily_run:{record['date']}:{number}:0", record)
    store.save_run_record(RUN, _record(TONIGHT, published or themes[0], at="10:00", **other))
    return rule.check(themes, store, TONIGHT, RUN)


def test_a_theme_with_nothing_new_gives_way_to_the_next():
    block = _check([OLD, NEW], _record("2026-12-20", OLD))
    assert (block["status"], block["changed"], block["why"]) == ("ok", True, "nothing_new")
    assert (block["lead"]["cluster_id"], block["lead"]["rank"]) == ("new", 2)
    assert block["shares"] == {"2026-12-20": 2} and block["earlier_nights"] == ["2026-12-20"]
    assert block["records"] == 2 and block["read_seconds"] >= 0  # tonight's record and the one before


def test_one_new_post_is_enough_to_lead_again():
    grown = _theme("old", "o3_ig_one", "m1_two", "m2_five")
    block = _check([grown, NEW], _record("2026-12-20", OLD))
    assert (block["changed"], block["why"], block["lead"]["cluster_id"]) == (False, "same_theme", "old")
    assert block["shares"] == {"2026-12-20": 2}


def test_posts_of_different_nights_add_up_to_nothing_new():
    first, second = _theme("a", "m1_one"), _theme("b", "m1_two")
    both = _theme("both", "m1_one", "m1_two")
    both.items = [*first.items, *second.items]
    block = _check([both, NEW], _record("2026-12-19", first), _record("2026-12-20", second))
    assert block["lead"]["cluster_id"] == "new" and block["shares"] == {"2026-12-19": 1, "2026-12-20": 1}


@pytest.mark.parametrize("day, changed", [("2026-12-14", True), ("2026-12-13", False), (TONIGHT, False)])
def test_only_the_seven_nights_before_count(day, changed):
    assert _check([OLD, NEW], _record(day, OLD))["changed"] is changed


def test_only_the_theme_behind_the_word_was_a_lead():
    assert _check([OLD, NEW], _record("2026-12-20", NEW, OLD))["changed"] is False


def test_of_two_runs_on_one_night_the_last_one_counts():
    runs = [_record("2026-12-20", OLD, at="08:00"), _record("2026-12-20", NEW, at="09:30")]
    for order in (runs, runs[::-1]):
        block = _check([OLD, NEW], *order)
        assert (block["why"], block["shares"]) == ("same_theme", {})


LINK = {"links": [{"link_id": "link_1", "member_ids": ["old", "other"]}], "chosen_cluster_id": "link_1"}
OTHER = _theme("other", "m1_six")


def test_a_night_led_by_a_link_used_the_posts_of_all_its_themes():
    block = _check([OLD, NEW], _record("2026-12-20", OLD, OTHER, **LINK))
    assert (block["why"], block["shares"], block["lead"]["cluster_id"]) == ("nothing_new", {"2026-12-20": 2}, "new")


def test_tonights_lead_can_be_a_link():
    block = _check([OLD, NEW, OTHER], _record("2026-12-20", OTHER), **LINK)
    assert block["status"] == "ok" and block["shares"] == {"2026-12-20": 1}
    assert block["leads"]["published"] == "link_1" and block["published_posts"] == ["old0", "old1", "other0"]


def test_a_lead_outside_the_stored_groups_is_kept_for_later_nights():
    tonight = _check([OLD, NEW, OTHER], chosen_cluster_id="other")
    assert tonight["published_posts"] == ["other0"]
    earlier = _record("2026-12-20", OLD, chosen_cluster_id="other", tests={rule.RECORD: tonight})
    assert _check([OTHER, NEW], earlier)["shares"] == {"2026-12-20": 1}


def test_a_last_run_whose_lead_cannot_be_read_is_named_and_no_older_run_stands_in():
    runs = [_record("2026-12-20", OLD, at="08:00"), _record("2026-12-20", NEW, at="09:30", chosen_cluster_id="link_9")]
    block = _check([OLD, NEW], *runs)
    assert (block["why"], block["earlier_nights"], block["unresolved_nights"]) == ("same_theme", [], ["2026-12-20"])
    assert _check([OLD, NEW])["unresolved_nights"] == []


def test_when_every_theme_is_old_the_first_one_stays():
    block = _check([OLD, NEW], _record("2026-12-19", OLD), _record("2026-12-20", NEW))
    assert (block["changed"], block["why"], block["lead"]["cluster_id"]) == (False, "no_new_theme", "old")


def test_the_shared_posts_are_those_of_the_published_theme():
    block = _check([OLD, NEW], _record("2026-12-20", OLD), published=NEW)
    assert block["shares"] == {} and block["leads"]["published"] == "new"


def test_one_place_names_every_rules_lead():
    alone = _check([OLD, NEW])
    assert alone["leads"] == {"published": "old", "today": "old", "returning_lead": "old", "second_publisher": None,
                              "counts_once": None}
    trials = {"second_publisher": {"rule": {"cluster_id": "x"}}, "tests": {second_publisher.ONCE: {"lead": {"cluster_id": "y"}}}}
    leads = _check([OLD, NEW], _record("2026-12-20", OLD), **trials)["leads"]
    assert (leads["returning_lead"], leads["second_publisher"], leads["counts_once"]) == ("new", "x", "y")
    failed = {"second_publisher": {"rule": None}, "tests": {second_publisher.ONCE: {"lead": None}}}
    assert _check([OLD, NEW], **failed)["leads"]["second_publisher"] is None


def test_a_failure_is_recorded_by_its_type():
    assert rule.check([OLD], InMemoryStateStore(), TONIGHT, RUN)["status"] == "failed"
    lost = _check([OLD], chosen_cluster_id="gone")
    assert (lost["status"], lost["reason"], lost["lead"]) == ("failed", "LookupError", None)


@pytest.mark.parametrize("shares, text", [
    ({"2026-12-19": 2, "2026-12-20": 2, "2026-12-18": 1}, "This lead shares 2 posts with the lead of 2026-12-20."),
    ({"2026-12-18": 2, "2026-12-20": 1}, "This lead shares 2 posts with the lead of 2026-12-18."),
    ({"2026-12-18": 1}, "This lead shares 1 post with the lead of 2026-12-18."),
    ({}, "This lead shares no post with the leads of the last 7 nights (3 found)."),
])
def test_the_line_gives_a_number_and_a_date(shares, text):
    assert rule.line({"status": "ok", "shares": shares, "earlier_nights": ["a", "b", "c"]}) == text


def test_the_line_names_a_failure_by_its_type():
    assert rule.line({"status": "failed", "reason": "TimeoutError"}) == "returning_lead=failed error_class=TimeoutError"


def _night(tmp_path, monkeypatch, capsys, value, history=lambda **_: [], save=None):
    tmp_path.mkdir()
    _, events = _edition_setup(tmp_path, monkeypatch, switch="1")
    monkeypatch.setenv(rule.TRIAL, value)
    store = _ArchiveStore(tmp_path, events)
    _seed_exact(store)
    store.load_run_record = lambda run_id: copy.deepcopy(dict(store.records)[run_id])
    store.load_run_records = history
    if save is not None:
        monkeypatch.setattr(store, "save_run_record", save(store.save_run_record))
    pipeline.ZeitgeistADKOrchestrator(tmp_path, state_store=store).run("2026-11-21", "blueprint", offline_demo=True)
    edition = _platform_stable(_untimed(store.load_pulse_state()["published_pulse"]))
    return edition, store.records[-1][1], capsys.readouterr().out


def test_the_edition_is_the_same_and_only_the_record_and_one_line_are_new(tmp_path, monkeypatch, capsys):
    off, off_record, off_out = _night(tmp_path / "off", monkeypatch, capsys, "0")
    before = [{**off_record, "date": "2026-11-20"}]
    on, on_record, on_out = _night(tmp_path / "on", monkeypatch, capsys, "1", lambda **_: before)
    assert on == off and off_record["tests"] == {}
    block = on_record["tests"][rule.RECORD]
    count = len(block["published_posts"])
    assert block["status"] == "ok" and block["shares"] == {"2026-11-20": count}
    new = [line for line in on_out.splitlines() if line not in off_out.splitlines()]
    assert new[0] == rule.line(block) and len(new) == 2
    assert re.fullmatch(r"returning_read seconds=\d+\.\d records=1", new[1])  # numbers only: the one earlier record
    changed = {key for key in on_record if on_record[key] != off_record.get(key)}
    assert changed - {"written_at"} == {"switches", "tests"}


def test_a_stalled_read_holds_up_nothing_and_is_named(tmp_path, monkeypatch, capsys):
    released = threading.Event()
    monkeypatch.setattr(pipeline.own_group, "BUDGET_SECONDS", 0.3)
    saves, off = [], _night(tmp_path / "off", monkeypatch, capsys, "0")[0]
    late = threading.Event()

    def watched(real):
        return lambda *given: (saves.append(given[0]), real(*given))

    def slow(**_):
        released.wait(30)
        late.set()
        return []

    started = time.monotonic()
    edition, record, out = _night(tmp_path / "night", monkeypatch, capsys, "1", slow, watched)
    assert time.monotonic() - started < 20 and edition == off
    released.set()
    assert late.wait(5)
    for thread in threading.enumerate():
        if thread.name == "own-group-check":
            thread.join(5)
    assert len(saves) == 1 and record["tests"] == {}
    assert "returning_lead=failed error_class=TimeoutError" in out.splitlines()
    [read_line] = [line for line in out.splitlines() if line.startswith("returning_read")]
    assert re.fullmatch(r"returning_read seconds=0\.[0-3] records=none", read_line)  # the time the read had run, not the budget


def test_the_line_does_not_report_what_was_not_stored(tmp_path, monkeypatch, capsys):
    def only_once(real):
        saves = []

        def save(*given):
            saves.append(given)
            if len(saves) > 1:
                raise ConnectionError("synthetic")
            return real(*given)
        return save

    _, record, out = _night(tmp_path / "night", monkeypatch, capsys, "1", save=only_once)
    assert record["tests"] == {} and "returning_lead=failed error_class=NotStored" in out.splitlines()
    # The read itself happened and is told as it was: its seconds and its one record.
    assert any(re.fullmatch(r"returning_read seconds=\d+\.\d records=0", line) for line in out.splitlines())  # the history was empty


def test_no_read_line_is_printed_when_the_read_never_started(tmp_path, monkeypatch, capsys):
    released = threading.Event()
    monkeypatch.setattr(pipeline.own_group, "BUDGET_SECONDS", 0.3)
    monkeypatch.setenv("ZEITGEIST_OWN_GROUP", "1")
    monkeypatch.setattr(pipeline, "_daily_own_group_check", lambda *a, **k: released.wait(30))
    before = [{"kind": "daily_run", "date": "2026-11-20", "groups": []}]
    try:
        _, record, out = _night(tmp_path / "night", monkeypatch, capsys, "1", lambda **_: before)
    finally:
        released.set()
    assert "returning_lead=failed error_class=TimeoutError" in out.splitlines()
    assert not [line for line in out.splitlines() if line.startswith("returning_read")]


@pytest.mark.parametrize("name", ["daily_zeitgeist.yml", "private_run.yml", "comparison_run.yml"])
def test_the_workflows_pass_the_switch_once_and_default_to_off(name):
    lines = [line.strip() for line in (Path(__file__).resolve().parents[1] / ".github/workflows" / name)
             .read_text().splitlines()]
    assert lines.count(f"{rule.TRIAL}: " + chr(36) + "{{ vars." + rule.TRIAL + " || '0' }}") == 1
