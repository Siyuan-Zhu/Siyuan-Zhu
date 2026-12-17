"""A newly added account is read, grouped and counted, but gives no boost for 14 days. Off by default."""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from scripts import private_run
from src.state_store import InMemoryStateStore
from src.zeitgeist import adk_pipeline as pipeline
from src.zeitgeist import embedding_migration as em
from src.zeitgeist import intake
from src.zeitgeist.methodology import score_and_cluster_signals
from tests.test_embedding_migration_run import NOW
from tests.test_interim_grouping import _accepted, _basis, _full, _item, _member, _rejected, _staged
from tests.test_intake import _collect, _recorder, _store

CONFIG = {"curated_o3_instagram_handles": ["@Old_One"]}


def _log(**first_nights):
    store = InMemoryStateStore()
    nights = {}
    for name, date in first_nights.items():
        nights.setdefault(date, {"accounts": {}})["accounts"][name] = "read"
    nights["2026-12-17"] = {"accounts": {name: "read" for name in first_nights}}
    store.save_calibration("intake_log", {"schema_version": 1, "nights": nights})
    return store


def _new(store, day):
    """The new accounts' names; each must come with the prefixes of a chosen and a found account."""
    ids = intake.new_sources(store, _at(day), CONFIG)
    names = {source.partition("_ig_")[2] for source in ids}
    assert ids == {f"{tier}_ig_{name}" for name in names for tier in ("o3", "o4")}
    return names


def _found(*names):
    """Stands in for new_sources, and checks that the night's own clock reaches it."""
    def new_sources(store, now, config):
        assert now == NOW
        return set(names)
    return new_sources


def _at(day):
    return datetime(2026, 12, day, 9, tzinfo=timezone.utc)


def test_an_account_is_new_for_fourteen_days_from_its_first_logged_night(monkeypatch):
    monkeypatch.setenv(intake.NEW_ACCOUNTS_WAIT, "1")
    store = _log(old_one="2026-12-17", early="2026-12-04", late="2026-12-17")
    assert _new(store, 17) == {"early", "late"}
    assert _new(store, 18) == _new(store, 30) == {"late"}
    assert _new(store, 31) == set()


def test_an_account_added_again_starts_anew_and_a_night_on_the_public_list_changes_nothing(monkeypatch):
    monkeypatch.setenv(intake.NEW_ACCOUNTS_WAIT, "1")
    store = InMemoryStateStore()
    night = lambda source, *names: {"list": source, "accounts": {name: "read" for name in names}}
    store.save_calibration("intake_log", {"nights": {
        "2026-11-01": night("private", "stays", "returns"), "2026-11-20": night("private", "stays"),
        "2026-12-10": night("public-after-failure", "old_one"), "2026-12-16": night("private", "stays", "returns")}})
    assert _new(store, 17) == {"returns"}


@pytest.mark.parametrize("value", [None, "0", "true"])
def test_with_the_switch_off_nothing_is_read_and_no_account_is_new(monkeypatch, value):
    if value is not None:
        monkeypatch.setenv(intake.NEW_ACCOUNTS_WAIT, value)
    store = SimpleNamespace(load_calibration=lambda name: pytest.fail("read with the switch off"))
    assert intake.new_sources(store, _at(17), CONFIG) == set()


@pytest.mark.parametrize("document", [[], {"nights": ["x"]}, {"nights": {"no date": {"accounts": {"late": "read"}}}}])
def test_a_damaged_log_makes_no_account_new_and_names_none(monkeypatch, caplog, document):
    monkeypatch.setenv(intake.NEW_ACCOUNTS_WAIT, "1")
    store = SimpleNamespace(load_calibration=lambda name: document)
    with caplog.at_level(logging.WARNING):
        assert intake.new_sources(store, _at(17), CONFIG) == set()
    assert "late" not in caplog.text


def test_the_accounts_are_logged_for_this_switch_alone(monkeypatch, tmp_path):
    monkeypatch.setenv(intake.PRIVATE_ORBIT, "1")
    monkeypatch.setenv(intake.NEW_ACCOUNTS_WAIT, "1")
    store = _store(handles=["asked_a"])
    _collect(monkeypatch, tmp_path, _recorder([]), store)
    now = datetime(2026, 10, 29, 18, tzinfo=timezone.utc)
    assert intake.new_sources(store, now, CONFIG) == {"o3_ig_asked_a", "o4_ig_asked_a"}


def _night():
    """Two new accounts that agree today, and two followed ones that agreed last week and again today."""
    pair = [_item("new_a", "o3_ig_new_a", _member(_basis(1), 100, 0.95)),
            _item("new_b", "o3_ig_new_b", _member(_basis(1), 101, 0.95))]
    old = [_item(f"old_{n}", f"o3_ig_old_{n % 2}", _member(_basis(2), 110 + n, 0.95), hours=hours)
           for n, hours in enumerate((2.0, 3.0, 200.0))]
    return pair + old


def _leader(clusters):
    return {item.url_hash for item in clusters[0].items}


def test_two_new_accounts_lead_today_and_do_not_once_they_wait():
    today = score_and_cluster_signals(_night(), now_utc=NOW)
    waits = score_and_cluster_signals(_night(), now_utc=NOW, new_sources={"o3_ig_new_a", "o3_ig_new_b"})
    assert _leader(today) == {"new_a", "new_b"} and _leader(waits) == {"old_0", "old_1", "old_2"}
    pair = next(c for c in waits if {i.url_hash for i in c.items} == {"new_a", "new_b"})
    assert pair.unique_sources_count == 2 and pair.orbit_resonance == 1.35
    assert (pair.velocity, pair.breakout_surge, pair.w_recent, pair.w_base_daily) == (1.0, 1.0, 0.0, 0.0)


def test_a_new_account_still_counts_as_a_source_beside_a_followed_one():
    items = [_item("new_a", "o3_ig_new_a", _member(_basis(1), 100, 0.95)),
             _item("old", "o3_ig_old", _member(_basis(1), 101, 0.95))]
    (alone,), (both,) = (score_and_cluster_signals(rows, now_utc=NOW, new_sources={"o3_ig_new_a"})
                         for rows in (items[1:], items))
    assert both.unique_sources_count == 2 and both.velocity == alone.velocity
    assert both.commission_score > alone.commission_score


def test_without_new_accounts_the_ranking_is_the_same():
    assert _full(score_and_cluster_signals(_night(), now_utc=NOW)) == _full(
        score_and_cluster_signals(_night(), now_utc=NOW, new_sources=()))


@pytest.mark.parametrize("new", [set(), {"o3_ig_new_a"}])
@pytest.mark.parametrize("model", [None, em.EMBED_2])
def test_the_edition_passes_the_new_accounts_to_its_ranking(monkeypatch, tmp_path, new, model):
    monkeypatch.setattr(intake, "new_sources", _found(*new))
    calls = _staged(tmp_path, monkeypatch, switch=None, model=model, document=_rejected() if model else None)
    (call,) = calls["run"] if model else calls["score"]
    assert call.get("new_sources", set()) == new and ("new_sources" in call) is bool(new)


@pytest.mark.parametrize("model, target", [(em.EMBED_2, (private_run.em, "cluster_for_run")),
                                           (em.EMBED_001, (pipeline, "score_and_cluster_signals"))])
def test_the_private_run_ranks_as_the_edition_does(monkeypatch, model, target):
    seen = []
    monkeypatch.setattr(intake, "new_sources", _found("o3_ig_new_a"))
    monkeypatch.setattr(*target, lambda *_, **options: seen.append(options) or [])
    store = SimpleNamespace(load_calibration=lambda name: _accepted())
    private_run._cluster_stored(store, [{"embedding_model": model}], [], NOW)
    assert seen[0]["new_sources"] == {"o3_ig_new_a"}


@pytest.mark.parametrize("name", ["daily_zeitgeist.yml", "private_run.yml", "comparison_run.yml"])
def test_the_workflows_pass_the_switch_once_and_default_to_off(name):
    lines = [line.strip() for line in (Path(__file__).resolve().parents[1] / ".github/workflows" / name)
             .read_text().splitlines()]
    expected = "ZEITGEIST_NEW_ACCOUNTS_WAIT: " + chr(36) + "{{ vars.ZEITGEIST_NEW_ACCOUNTS_WAIT || '0' }}"
    assert lines.count(expected) == 1
