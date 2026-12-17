"""Feeds count as the wider world and David's own side is his Instagram accounts. Off by default."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from scripts import private_run
from src.zeitgeist import adk_pipeline as pipeline
from src.zeitgeist import intake
from src.zeitgeist.collectors import IngestionUnavailable, _normalize_feed_entries
from src.zeitgeist.model_choice import resolve_run_models
from src.zeitgeist.methodology import _is_personal_orbit_item, load_asymmetric_window, resolve_orbit_tier_weight
from tests.test_intake import _collect, _store

NOW = datetime(2026, 10, 29, 17, 30, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def _switches_unset(monkeypatch):
    for name in intake.SWITCHES:
        monkeypatch.delenv(name, raising=False)


def _row(source_id, tier="O1", hours=2, bucket=None):
    """A row as the collector makes it and the store returns it."""
    feed = {"id": source_id, "tier": tier, "bucket": bucket or ("ORBIT" if tier.startswith("O") else "MACRO")}
    entry = {"url": f"https://example.test/{source_id}/{hours}", "title": source_id, "dt": NOW - timedelta(hours=hours)}
    return _normalize_feed_entries([entry], feed, NOW)[0]


def test_a_stored_feed_post_becomes_a_world_post_everywhere_the_engine_looks(monkeypatch):
    monkeypatch.setenv(intake.FEEDS_AS_WORLD, "1")
    stored = [_row("o1_feed", "O1"), _row("o3_ig_account", "O3"), _row("o4_ig_found", "O4_SCOUT"), _row("m2_news", "M2")]
    before = [dict(row) for row in stored]
    feed, chosen, found, news = intake.as_world(stored)
    assert stored == before
    item = pipeline._row_to_cached_item(feed, 0, NOW.isoformat())
    assert not _is_personal_orbit_item(feed) and not _is_personal_orbit_item(item)
    assert resolve_orbit_tier_weight(feed) == item.weight == 1.0
    assert [chosen, found, news] == before[1:]


@pytest.mark.parametrize("value", [None, "0", "true"])
def test_with_the_switch_off_the_same_rows_come_back(monkeypatch, value):
    if value is not None:
        monkeypatch.setenv(intake.FEEDS_AS_WORLD, value)
    rows = [_row("o1_feed")]
    assert intake.as_world(rows) is rows


def test_a_moved_feed_is_kept_four_days_like_any_world_source(monkeypatch):
    rows = [_row("o1_feed", hours=90), _row("o2_feed", "O2", hours=120), _row("o3_ig_account", "O3", hours=300)]
    items = lambda: [pipeline._row_to_cached_item(row, i, NOW.isoformat()) for i, row in enumerate(intake.as_world(rows))]
    kept = lambda: {item.source_id for item in load_asymmetric_window(items(), now_utc=NOW)}
    assert kept() == {"o1_feed", "o2_feed", "o3_ig_account"}
    monkeypatch.setenv(intake.FEEDS_AS_WORLD, "1")
    assert kept() == {"o1_feed", "o3_ig_account"}


# The fixture night has 6 orbit feeds, 6 world feeds and 1 account. Its configuration asks for 6 and 6.


def _accounts(count):
    return {f"a{n}": {**_row(f"o3_ig_account_{n}", "O3"), "url_hash": f"a{n}"} for n in range(count)}


def test_a_night_with_enough_accounts_is_published_and_stored_with_its_own_labels(monkeypatch, tmp_path):
    monkeypatch.setenv(intake.FEEDS_AS_WORLD, "1")
    saved = {}
    monkeypatch.setattr(pipeline, "embed_missing_items", lambda rows, **_: [{**row, "embedding_f16": "new"} for row in rows])
    new = {**_row("o2_new"), "url_hash": "o_new"}
    items, health = _collect(monkeypatch, tmp_path, None, saved=saved, feeds=[new], **_accounts(5))
    assert health["publishable"] is True
    assert health["nonsocial_orbit_source_count"] == 7 and health["nonsocial_macro_source_count"] == 6
    assert {item.bucket for item in items if "_ig_" not in item.source_id} == {"MACRO"}
    assert {item.bucket for item in items if "_ig_" in item.source_id} == {"ORBIT"}
    stored = {key: row["bucket"] for key, row in saved.items() if key.startswith("o")}
    assert "o_new" in stored and set(stored.values()) == {"ORBIT"}


def test_the_private_log_counts_the_sides_the_engine_used(monkeypatch, tmp_path):
    monkeypatch.setenv(intake.FEEDS_AS_WORLD, "1")
    monkeypatch.setenv(intake.LOG, "1")
    store = _store(handles=["demo"])
    _collect(monkeypatch, tmp_path, None, store, **_accounts(5))
    (night,) = store.load_calibration(intake.LOG_DOCUMENT)["nights"].values()
    assert (night["orbit"], night["world"]) == (6, 12)


@pytest.mark.parametrize("accounts, gone, more", [
    (4, [], []),
    (4, [], [("o3_ig_account_0", "O3", 3), ("o3_ig_account_1", "O3", 3)]),
    (5, ["o1_source_0"], []),
    (5, ["o1_source_0"], [("o1_old", "O1", 120)]),
    (5, ["m2_source_1"], [(f"o1_more_{n}", "O1", 2) for n in range(6)]),
    (5, ["m1_source_0", "m1_source_3"], [("m2_more_1", "M2", 2), ("m2_more_2", "M2", 2)]),
], ids=["too few accounts", "too few accounts with many posts", "too few feeds", "a feed older than the four days it now has",
        "too few real world sources, with feeds to spare", "a kind of world source missing"])
def test_a_night_that_is_too_thin_is_still_refused(monkeypatch, tmp_path, accounts, gone, more):
    monkeypatch.setenv(intake.FEEDS_AS_WORLD, "1")
    rows = {name: {**_row(name, tier, hours), "url_hash": name} for name, tier, hours in more}
    with pytest.raises(IngestionUnavailable, match="diverse"):
        _collect(monkeypatch, tmp_path, None, **_accounts(accounts), **rows, **{key: None for key in gone})


def _down(*_, **__):
    raise IngestionUnavailable("down")


def test_stored_accounts_carry_a_night_when_instagram_fails(monkeypatch, tmp_path):
    monkeypatch.setenv(intake.FEEDS_AS_WORLD, "1")
    monkeypatch.setenv(intake.FALLBACK, "1")
    _, health = _collect(monkeypatch, tmp_path, _down, **_accounts(5))
    assert health["publishable"] is True
    (tmp_path / "thin").mkdir()
    with pytest.raises(IngestionUnavailable, match="diverse"):
        _collect(monkeypatch, tmp_path / "thin", _down, **_accounts(4))


def test_the_night_the_embedding_model_changes_groups_the_moved_feeds_too(monkeypatch):
    monkeypatch.setattr(pipeline, "_embed_rows", lambda rows, *_: list(rows.values()))
    monkeypatch.setattr(pipeline.embedding_migration, "MIN_CALIBRATION_ITEMS", 2)
    monkeypatch.setenv(intake.FEEDS_AS_WORLD, "1")
    run = SimpleNamespace(pending_rows=None, pending_items=None)
    rows = {"f": {**_row("o1_feed"), "url_hash": "f"}, "a": {**_row("o3_ig_account", "O3"), "url_hash": "a"}}
    pipeline._hold_switch_over_rows(run, rows, None, NOW.isoformat())
    assert [item.bucket for item in run.pending_items] == ["MACRO", "ORBIT"]
    assert run.pending_rows["f"]["bucket"] == "ORBIT"


def test_accounts_alone_do_not_publish_with_the_switch_off(monkeypatch, tmp_path):
    with pytest.raises(IngestionUnavailable, match="diverse"):
        _collect(monkeypatch, tmp_path, None, **_accounts(9), **{f"o{n % 3 + 1}_source_{n}": None for n in range(6)})


def test_the_private_run_reads_the_rows_the_same_way(monkeypatch):
    rows = [_row("o1_feed"), _row("o3_ig_account", "O3")]
    grouped = []
    monkeypatch.setattr(private_run, "_cluster_stored", lambda store, rows, items, now: grouped.append(items) or 1 / 0)
    store = SimpleNamespace(load_ingestion_cache=lambda now: rows)
    run = lambda: private_run.run_private(store, genai_client=None, now=NOW, run_models=resolve_run_models({}))
    run()
    monkeypatch.setenv(intake.FEEDS_AS_WORLD, "1")
    run()
    assert [[item.bucket for item in items] for items in grouped] == [["ORBIT", "ORBIT"], ["MACRO", "ORBIT"]]
