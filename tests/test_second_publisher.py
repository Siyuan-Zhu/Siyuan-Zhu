"""The second-publisher rule and its quiet trial: what it would lead with is recorded, and the edition is the same."""

from __future__ import annotations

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


def _night(tmp_path, monkeypatch, capsys, value, groups=GROUPS):
    tmp_path.mkdir()
    _, events = _edition_setup(tmp_path, monkeypatch, switch="1")
    monkeypatch.setenv(rule.TRIAL, value)
    store = _ArchiveStore(tmp_path, events)
    store.save_calibration("orbit_accounts", {"handles": ["pub_a"], rule.GROUPS: groups})
    _seed_exact(store)
    loaded, real = [], store.load_calibration
    store.load_calibration = lambda name: loaded.append((name, list(events))) or real(name)
    pipeline.ZeitgeistADKOrchestrator(tmp_path, state_store=store).run("2026-11-21", "blueprint", offline_demo=True)
    [(_, record)] = store.records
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
    assert changed - {"written_at"} == {"second_publisher", "switches"}
    assert off_reads == [] and len(on_reads) == 1 and "publish_bundle:returned" in on_reads[0]


def test_the_trial_starts_from_the_first_theme_of_the_edition(tmp_path, monkeypatch, capsys):
    _, record, _, _ = _night(tmp_path / "night", monkeypatch, capsys, "1")
    assert record["second_publisher"]["today"]["cluster_id"] == record["groups"][0]["cluster_id"]


@pytest.mark.parametrize("name", ["daily_zeitgeist.yml", "private_run.yml", "comparison_run.yml"])
def test_the_workflows_pass_the_switch_once_and_default_to_off(name):
    lines = [line.strip() for line in (Path(__file__).resolve().parents[1] / ".github/workflows" / name)
             .read_text().splitlines()]
    assert lines.count(f"{rule.TRIAL}: " + chr(36) + "{{ vars." + rule.TRIAL + " || '0' }}") == 1
