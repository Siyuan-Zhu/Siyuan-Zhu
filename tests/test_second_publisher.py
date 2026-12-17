"""The second-publisher rule and its quiet trial: what it would lead with is recorded, and the edition is the same."""

from __future__ import annotations

import copy
import json
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

from src.state_store import InMemoryStateStore
from src.zeitgeist import adk_pipeline as pipeline
from src.zeitgeist import second_publisher as rule
from tests.test_evidence_archive import _ArchiveStore, _untimed
from tests.test_failed_night_archive import _platform_stable, _seed_exact
from tests.test_run_record_wiring import _edition_setup

GROUPS = {"one": ["@pub_a", "@pub_b", "o2_pub_feed"]}


def _store(groups):
    store = InMemoryStateStore()
    store.save_calibration("orbit_accounts", {"handles": ["pub_a"], rule.GROUPS: groups})
    return store


def _theme(name, *sources, recent=None, cohesion=0.9, score=1.0):
    items = [SimpleNamespace(url_hash=f"{name}{n}", source_id=source, weight=1.0) for n, source in enumerate(sources)]
    return SimpleNamespace(cluster_id=name, items=items, w_recent=len(items) if recent is None else recent,
                           s_intra=cohesion, commission_score=score, velocity=1.0, orbit_resonance=1.0,
                           unique_sources_count=len(set(sources)))


ALONE = _theme("alone", "o3_ig_pub_a", "o3_ig_pub_b")
PAIR = _theme("pair", "o3_ig_one", "m1_two")


def _names(themes, groups=GROUPS):
    return [theme.cluster_id for theme in rule.order(themes, rule.shared_publishers(_store(groups)))]


def test_a_theme_with_one_publisher_stands_below_one_with_two():
    assert _names([ALONE, PAIR]) == ["pair", "alone"]


def test_accounts_that_share_no_publisher_are_two():
    assert _names([ALONE, PAIR], {"one": ["@pub_c", "@pub_d"]}) == ["alone", "pair"]


def test_a_feed_and_an_account_of_one_publisher_are_one():
    assert _names([_theme("feed", "o2_pub_feed", "o4_ig_pub_a"), PAIR]) == ["pair", "feed"]


def test_one_account_read_in_two_tiers_is_one_publisher():
    assert rule.measure(_theme("x", "o3_ig_other", "o4_ig_other"), {})["publishers"] == 1


def test_the_score_counts_publishers_recency_and_cohesion():
    three = _theme("three", "o3_ig_one", "m1_two", "m2_three", "o3_ig_one", recent=2, cohesion=0.8)
    assert rule.measure(three, {}) == {"publishers": 3, "recent_share": 0.5, "rule_score": pytest.approx(0.8)}
    assert _names([PAIR, three, _theme("old", "m1_x", "m1_y", recent=0)]) == ["pair", "three", "old"]


def test_equal_scores_and_a_night_without_two_publishers_keep_the_order():
    other = _theme("other", "o3_ig_three", "m1_four")
    assert _names([PAIR, other]) == ["pair", "other"] and _names([other, PAIR]) == ["other", "pair"]
    single = _theme("single", "m1_x")
    assert _names([single, ALONE]) == ["single", "alone"]


def test_a_theme_whose_cohesion_is_not_a_number_scores_nothing():
    broken = _theme("broken", "m1_x", "m1_y", cohesion=float("nan"))
    best = _theme("best", "m1_v", "m1_w", cohesion=0.95)
    assert _names([PAIR, broken, best]) == ["best", "pair", "broken"]


def test_capital_letters_do_not_split_a_publisher():
    assert _names([_theme("feed", "O2_Pub_Feed", "o4_ig_Pub_A"), PAIR]) == ["pair", "feed"]


def test_the_trial_names_both_themes_their_publishers_and_the_reason():
    block = rule.trial([ALONE, PAIR], _store(GROUPS))
    assert (block["status"], block["changed"], block["why"]) == ("ok", True, "today_has_one_publisher")
    assert {key: block["today"][key] for key in ("cluster_id", "rank", "publishers", "rule_score")} == {
        "cluster_id": "alone", "rank": 1, "publishers": 1, "rule_score": 0.0}
    assert {key: block["rule"][key] for key in ("cluster_id", "rank", "publishers", "recent_share")} == {
        "cluster_id": "pair", "rank": 2, "publishers": 2, "recent_share": 1.0}
    assert block["rule"]["item_hashes"] == ["pair1"] and block["rule"]["instagram_item_hashes"] == ["pair0"]


@pytest.mark.parametrize("themes, why", [
    ([PAIR, ALONE], "same_theme"),
    ([ALONE, _theme("single", "m1_x")], "no_second_publisher"),
    ([_theme("stale", "m1_x", "m1_y", recent=1), PAIR], "higher_score")])
def test_the_trial_says_why(themes, why):
    block = rule.trial(themes, _store(GROUPS))
    assert block["why"] == why and block["changed"] is (why == "higher_score")


@pytest.mark.parametrize("groups", [
    None, {}, [["@pub_a", "@pub_b"]], {"one": "@pub_a"}, {"one": ["@pub_a"]}, {"one": ["@pub_a", "pub_b"]},
    {"one": ["@pub_a", "o3_ig_pub_b"]}, {"one": ["@pub_a", "@not a name"]}, {"one": ["@pub_a", 7]},
    {"one": ["@pub_a", "@pub_b"], "two": ["@Pub_B", "@other"]}])
def test_a_list_that_cannot_be_used_is_a_recorded_failure(groups):
    block = rule.trial([ALONE, PAIR], _store(groups))
    assert block["status"] == "failed" and block["reason"] and block["rule"] is None


def test_a_missing_document_and_a_failing_store_are_recorded_too():
    def down(name):
        raise TimeoutError("synthetic")
    assert rule.trial([PAIR], InMemoryStateStore())["reason"] == "KeyError"
    assert rule.trial([PAIR], SimpleNamespace(load_calibration=down))["reason"] == "TimeoutError"


def test_a_theme_counts_its_publishers_without_link_sites():
    passed_on = _theme("interview", "m1_techmeme", "o2_maker")
    block = rule.trial([passed_on, ALONE], _store(GROUPS))
    assert (block["rule"]["publishers"], block["rule"]["publishers_without_link_sites"]) == (2, 1)
    assert block["why"] == "same_theme"


def test_the_link_sites_are_sources_the_engine_reads():
    root = Path(__file__).resolve().parents[1]
    feeds = {feed["id"] for feed in json.loads((root / "config/orbit_sources.json").read_text())["feeds"]}
    scouts = (root / "src/zeitgeist/collectors.py").read_text()
    assert all(site in feeds or f'"{site}"' in scouts for site in rule.LINK_SITES)


def _record(date, *hashes, **other):
    lead = {"item_hashes": list(hashes[:1]), "instagram_item_hashes": list(hashes[1:])}
    return {"kind": "daily_run", "date": date, "written_at": f"{date}T09:00:00+00:00",
            "tests": {rule.ONCE: {"status": "ok", "lead": lead}}, **other}


def _with_records(*records):
    store = _store(GROUPS)
    for number, record in enumerate(records):
        store.save_run_record(f"daily_run:{record['date']}:{number}:1", record)
    return store


OTHER = _theme("other", "o3_ig_three", "m1_four", recent=1)


def test_a_used_post_is_no_longer_a_voice():
    used = frozenset({"pair0"})
    assert rule.measure(PAIR, {}, used)["publishers"] == 1
    assert [theme.cluster_id for theme in rule.order([PAIR, OTHER], {}, used)] == ["other", "pair"]


def test_when_every_post_is_used_the_rule_still_decides():
    assert [t.cluster_id for t in rule.order([ALONE, PAIR], {"@pub_b": "@pub_a"}, frozenset({"pair0", "pair1"}))] == [
        "pair", "alone"]


def test_a_theme_comes_back_when_two_publishers_bring_new_posts():
    back = _theme("back", "o3_ig_one", "m1_two", "o3_ig_five", "m1_six")
    assert rule.measure(back, {}, frozenset({"back0", "back1"}))["publishers"] == 2


def test_the_second_line_passes_over_last_nights_lead():
    block = rule.once([PAIR, OTHER], _with_records(_record("2026-12-20", "pair0", "pair1")), "2026-12-21")
    assert (block["status"], block["changed"], block["why"]) == ("ok", True, "used_before")
    assert block["lead"]["cluster_id"] == "other" and block["earlier_nights"] == 1


def test_posts_from_both_lists_of_an_earlier_lead_are_used():
    theme = _theme("theme", "o3_ig_one", "m1_two", "m2_three", "o3_ig_four")
    store = _with_records(_record("2026-12-07", "theme1", "theme0"))
    assert rule.once([theme], store, "2026-12-21")["lead"]["publishers"] == 2


def test_many_runs_on_one_night_do_not_hide_an_earlier_lead():
    records = [_record("2026-12-20", "else0")] * 70 + [_record("2026-12-19", "pair0", "pair1")]
    assert rule.once([PAIR, OTHER], _with_records(*records), "2026-12-21")["lead"]["cluster_id"] == "other"


@pytest.mark.parametrize("record", [
    _record("2026-12-06", "pair0", "pair1"),
    _record("2026-12-21", "pair0", "pair1"),
    _record("2026-12-20", "pair0", "pair1", kind="private_run"),
    {"kind": "daily_run", "date": "2026-12-20", "written_at": "2026-12-20T09:00:00+00:00", "tests": {}}],
    ids=["older than 14 days", "the same day", "a private run", "a night without this line"])
def test_only_this_lines_own_leads_of_the_last_14_days_are_used(record):
    block = rule.once([PAIR, OTHER], _with_records(record), "2026-12-21")
    assert (block["why"], block["lead"]["cluster_id"], block["earlier_nights"]) == ("same_theme", "pair", 0)


def test_of_two_runs_on_one_night_the_last_one_counts():
    first = _record("2026-12-20", "pair0", "pair1", written_at="2026-12-20T08:00:00+00:00")
    block = rule.once([PAIR, OTHER], _with_records(first, _record("2026-12-20", "else0", "else1")), "2026-12-21")
    assert block["lead"]["cluster_id"] == "pair" and block["earlier_nights"] == 1


def test_when_no_theme_qualifies_the_second_publisher_rule_decides():
    block = rule.once([ALONE, PAIR], _with_records(_record("2026-12-20", "pair0", "pair1")), "2026-12-21")
    assert (block["why"], block["lead"]["cluster_id"]) == ("no_new_second_publisher", "pair")


def test_a_failure_of_the_second_line_is_recorded():
    store = _store(GROUPS)
    store.load_run_records = lambda **_: (_ for _ in ()).throw(TimeoutError("synthetic"))
    block = rule.once([PAIR], store, "2026-12-21")
    assert (block["status"], block["reason"], block["lead"]) == ("failed", "TimeoutError", None)


def _night(tmp_path, monkeypatch, capsys, value, groups=GROUPS, history=None):
    tmp_path.mkdir()
    _, events = _edition_setup(tmp_path, monkeypatch, switch="1")
    monkeypatch.setenv(rule.TRIAL, value)
    store = _ArchiveStore(tmp_path, events)
    store.save_calibration("orbit_accounts", {"handles": ["pub_a"], rule.GROUPS: groups})
    _seed_exact(store)
    store.load_run_record = lambda run_id: copy.deepcopy(dict(store.records)[run_id])
    loaded, real = [], store.load_calibration
    if history is not None:
        store.load_run_records = history
    store.load_calibration = lambda name: loaded.append((name, list(events))) or real(name)
    pipeline.ZeitgeistADKOrchestrator(tmp_path, state_store=store).run("2026-11-21", "blueprint", offline_demo=True)
    assert len(store.records) == 1 or value == "1"
    record = store.records[-1][1]
    edition = _platform_stable(_untimed(store.load_pulse_state()["published_pulse"]))
    return edition, record, capsys.readouterr().out, [seen for name, seen in loaded if name == "orbit_accounts"]


@pytest.mark.parametrize("groups", [GROUPS, {}], ids=["a good list", "a list that cannot be used"])
def test_the_edition_is_the_same_and_only_the_record_gains_the_trial(tmp_path, monkeypatch, capsys, groups):
    off, off_record, off_out, off_reads = _night(tmp_path / "off", monkeypatch, capsys, "0", groups)
    on, on_record, on_out, on_reads = _night(tmp_path / "on", monkeypatch, capsys, "1", groups)
    assert on == off and on_out == off_out
    assert "second_publisher" not in off_record
    assert on_record["second_publisher"]["status"] == ("ok" if groups else "failed")
    changed = {key for key in on_record if on_record[key] != off_record.get(key)}
    assert changed - {"written_at"} == {"second_publisher", "switches", "tests"}
    assert off_record["tests"] == {} and set(on_record["tests"]) == {rule.ONCE}
    assert on_record["tests"][rule.ONCE]["status"] == ("ok" if groups else "failed")
    assert off_reads == [] and len(on_reads) == 2 and all("publish_bundle:returned" in seen for seen in on_reads)
    assert "save_run_record" not in on_reads[0] and "save_run_record" in on_reads[1]


def test_a_stalled_read_of_earlier_records_holds_up_nothing(tmp_path, monkeypatch, capsys):
    released = threading.Event()
    monkeypatch.setattr(pipeline.own_group, "BUDGET_SECONDS", 0.3)
    _, record, _, _ = _night(tmp_path / "night", monkeypatch, capsys, "1", history=lambda **_: released.wait(30) and [])
    released.set()
    assert record["second_publisher"]["status"] == "ok" and record["tests"] == {}


def test_the_trial_starts_from_the_first_theme_of_the_edition(tmp_path, monkeypatch, capsys):
    _, record, _, _ = _night(tmp_path / "night", monkeypatch, capsys, "1")
    assert record["second_publisher"]["today"]["cluster_id"] == record["groups"][0]["cluster_id"]


@pytest.mark.parametrize("name", ["daily_zeitgeist.yml", "private_run.yml", "comparison_run.yml"])
def test_the_workflows_pass_the_switch_once_and_default_to_off(name):
    lines = [line.strip() for line in (Path(__file__).resolve().parents[1] / ".github/workflows" / name)
             .read_text().splitlines()]
    assert lines.count(f"{rule.TRIAL}: " + chr(36) + "{{ vars." + rule.TRIAL + " || '0' }}") == 1
