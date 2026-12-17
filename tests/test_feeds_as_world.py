"""Feeds count as the wider world and David's own side is his Instagram accounts. Off by default."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from scripts import private_run
from src.zeitgeist import adk_pipeline as pipeline
from src.zeitgeist import intake
from src.zeitgeist.collectors import IngestionUnavailable, _normalize_feed_entries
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
    assert health["orbit_source_count"] == 6 and health["nonsocial_macro_source_count"] == 13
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


@pytest.mark.parametrize("accounts, gone", [(4, []), (5, ["o1_source_0"]), (5, ["m2_source_1", "m2_source_4"])],
                         ids=["too few accounts", "too few world sources", "a kind of world source missing"])
def test_a_night_that_is_too_thin_is_still_refused(monkeypatch, tmp_path, accounts, gone):
    monkeypatch.setenv(intake.FEEDS_AS_WORLD, "1")
    more = {f"w{n}": {**_row(f"m1_more_{n}", "M1"), "url_hash": f"w{n}"} for n in range(2 if len(gone) == 2 else 0)}
    with pytest.raises(IngestionUnavailable, match="diverse"):
        _collect(monkeypatch, tmp_path, None, **_accounts(accounts), **more, **{key: None for key in gone})


def test_stored_accounts_carry_a_night_when_instagram_fails(monkeypatch, tmp_path):
    monkeypatch.setenv(intake.FEEDS_AS_WORLD, "1")
    monkeypatch.setenv(intake.FALLBACK, "1")

    def down(*_, **__):
        raise IngestionUnavailable("down")
    _, health = _collect(monkeypatch, tmp_path, down, **_accounts(5))
    assert health["publishable"] is True


def test_accounts_alone_do_not_publish_with_the_switch_off(monkeypatch, tmp_path):
    with pytest.raises(IngestionUnavailable, match="diverse"):
        _collect(monkeypatch, tmp_path, None, **_accounts(9), **{f"o{n % 3 + 1}_source_{n}": None for n in range(6)})


def test_the_private_run_reads_the_rows_the_same_way(monkeypatch):
    rows = [_row("o1_feed"), _row("o3_ig_account", "O3")]
    assert [item.bucket for item in private_run._items(rows, NOW)] == ["ORBIT", "ORBIT"]
    monkeypatch.setenv(intake.FEEDS_AS_WORLD, "1")
    assert [item.bucket for item in private_run._items(rows, NOW)] == ["MACRO", "ORBIT"]
