"""Reserves that stand in for a broken feed. Off by default."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest

from src.state_store import InMemoryStateStore
from src.zeitgeist import adk_pipeline as pipeline
from src.zeitgeist import collectors, intake, source_health
from src.zeitgeist.understanding import source_realm_map
from tests import test_source_health as health_tests
from tests.test_source_health import FEEDS, ROOT, _night, _on, _rss, _web

ONE, TWO = ({"id": f"reserve_{name}", "url": f"https://{name}.test/feed", "category": "builder_creator"}
            for name in ("one", "two"))
CONFIG = {"feeds": FEEDS, "reserve_feeds": [{"for": ["writer", "paper"], "feeds": [ONE, TWO]}]}
WELL = {name: _rss(f"{name}_story") for name in ("writer", "paper", "one", "two")}
UNDATED = "<rss><channel><item><title>old</title><link>https://example.test/old</link></item></channel></rss>"


@pytest.fixture(autouse=True)
def _switches(monkeypatch):
    for name in (*intake.SWITCHES, source_health.HEALTH):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv(source_health.STAND_INS, "1")


def _read(monkeypatch, config=CONFIG, now=None, **answers):
    _web(monkeypatch, {**WELL, **answers})
    rows, log = source_health.read_feeds(config, now or datetime.now(timezone.utc), collectors.fetch_all_curated_feeds)
    return sorted(row["source_id"] for row in rows), log, rows


def test_with_the_switch_off_no_reserve_is_read(monkeypatch):
    monkeypatch.delenv(source_health.STAND_INS)
    for switch in (None, source_health.HEALTH):
        if switch:
            monkeypatch.setenv(switch, "1")
        names, log, _ = _read(monkeypatch, writer=403, one=RuntimeError("read"))
        assert names == ["paper"] and (log is None or log == {"feeds": {"writer": "refused 403"}})


def test_a_healthy_night_uses_no_reserve(monkeypatch):
    names, log, _ = _read(monkeypatch)
    assert names == ["paper", "writer"] and log == {"feeds": {}, "stand_ins": {}}


@pytest.mark.parametrize("down, labels", [("writer", ("O1", "O1", "ORBIT", "curated_O1_O3", 2.0, 2.0)),
                                          ("paper", ("M2", "MACRO", "MACRO", "curated_M1_M3", 1.0, 1.0))])
def test_a_reserve_takes_the_place_the_side_and_the_weight_of_a_broken_feed(monkeypatch, down, labels):
    names, log, rows = _read(monkeypatch, **{down: 403})
    assert "reserve_one" in names and down not in names and log["stand_ins"] == {"reserve_one": down}
    row = next(row for row in rows if row["source_id"] == "reserve_one")
    assert tuple(row[key] for key in ("tier", "source_tier", "bucket", "origin", "weight", "orbit_weight")) == labels


def test_one_reserve_for_each_feed_and_a_dead_reserve_is_passed_over(monkeypatch):
    assert _read(monkeypatch, writer=403, paper=500)[1]["stand_ins"] == {"reserve_one": "writer", "reserve_two": "paper"}
    names, log, _ = _read(monkeypatch, writer=403, paper=500, one=404)
    assert names == ["reserve_two"] and log["stand_ins"] == {"reserve_two": "writer"}
    assert log["feeds"]["reserve_one"] == "refused 404"


def test_a_reserve_stands_in_only_for_its_own_kind(monkeypatch):
    other = {**CONFIG, "reserve_feeds": [{"for": ["paper"], "feeds": [ONE]}]}
    assert _read(monkeypatch, other, writer=403)[0] == ["paper"]


def test_a_quiet_feed_and_one_without_dates_keep_their_place(monkeypatch):
    quiet = _rss("old", at=datetime.now(timezone.utc) - timedelta(days=60))
    names, log, _ = _read(monkeypatch, writer=quiet)
    assert names == ["paper", "writer"] and log["stand_ins"] == {} and log["feeds"]["writer"].startswith("quiet")
    names, log, _ = _read(monkeypatch, writer=UNDATED)
    assert names == ["paper", "writer"] and log["stand_ins"] == {} and log["feeds"]["writer"] == "no dates"


def test_a_fault_leaves_the_posts_as_they_came_and_keeps_the_health_record(monkeypatch, caplog):
    names, log, _ = _read(monkeypatch, {**CONFIG, "reserve_feeds": [{"for": ["writer"]}]}, writer=403)
    assert names == ["paper"] and log == {"feeds": {"writer": "refused 403"}} and "KeyError" in caplog.text


# In the edition


def _edition(monkeypatch, folder, answers, **stored):
    monkeypatch.setattr(health_tests, "load_orbit_config", lambda path: {**REAL_CONFIG(path), "reserve_feeds": CONFIG["reserve_feeds"]})
    return _night(monkeypatch, folder, answers, **stored)


REAL_CONFIG = health_tests.load_orbit_config


THEN = datetime(2026, 10, 29, 17, tzinfo=timezone.utc)
WEB = {name: _rss(f"{name}_story", at=THEN) for name in WELL}


def _stored(source_id, link, tier, **more):
    url = f"https://example.test/{link}"
    return {"source_id": source_id, "url": url, "url_hash": collectors.compute_url_hash(url), "title": link, "tier": tier,
            "bucket": "ORBIT" if tier.startswith("O") else "MACRO", "published_at": "2026-10-29T09:00:00Z", **more}


def test_a_stand_in_is_used_but_not_stored_and_is_gone_when_the_feed_is_back(monkeypatch, tmp_path):
    items, saved, _, _ = _edition(monkeypatch, tmp_path / "down", {**WEB, "writer": 403})
    assert "reserve_one" in items and "writer" not in items
    assert "paper" in {row["source_id"] for row in saved.values()}
    assert not any(row["source_id"].startswith("reserve") for row in saved.values())
    items, _, _, _ = _edition(monkeypatch, tmp_path / "back", WEB, **saved)
    assert "writer" in items and not any(name.startswith("reserve") for name in items)


def test_a_stand_in_and_the_stored_posts_of_its_feed_count_as_one_source(monkeypatch, tmp_path):
    """Otherwise a thin night could pass because a feed is broken."""
    old = _stored("writer", "before", "O1")
    _, _, well, _ = _edition(monkeypatch, tmp_path / "well", WEB, old=old)
    items, _, down, _ = _edition(monkeypatch, tmp_path / "down", {**WEB, "writer": 403}, old=old)
    assert {"writer", "reserve_one"} <= set(items)
    for count in ("nonsocial_orbit_source_count", "orbit_source_count", "macro_source_count"):
        assert down[count] == well[count]


@pytest.mark.parametrize("paper, stored, used", [
    (_rss("shared", at=THEN - timedelta(hours=3)), None, True),
    (_rss("shared", at=THEN - timedelta(days=6)), None, False),
    (_rss("other", at=THEN), "shared", True),
], ids=["tonight", "tonight, but too old to use", "on a night before"])
def test_a_reserve_never_takes_a_link_from_a_chosen_feed(monkeypatch, tmp_path, paper, stored, used):
    row = _stored("paper", "shared", "M2")
    cached = {row["url_hash"]: row} if stored else {}
    items, _, _, _ = _edition(monkeypatch, tmp_path / "night", {**WEB, "writer": 403, "paper": paper,
                                                                "one": _rss("shared", at=THEN)}, **cached)
    assert ("paper" in items) is used and "reserve_one" not in items


def test_a_reserve_brings_only_posts_from_the_last_four_days(monkeypatch):
    """A world feed's posts are stored that long. An older link could be one it brought, and nobody would know."""
    new, old = (_rss("link", at=datetime.now(timezone.utc) - timedelta(hours=hours)) for hours in (94, 96))
    assert _read(monkeypatch, writer=403, one=new)[0] == ["paper", "reserve_one"]
    names, log, _ = _read(monkeypatch, writer=403, one=old)
    assert names == ["paper", "reserve_two"] and log["stand_ins"] == {"reserve_two": "writer"}
    names, log, _ = _read(monkeypatch, writer=403, one=old, two=old)
    assert names == ["paper"] and log["stand_ins"] == {}


def test_accounts_a_stand_in_mentions_are_not_kept(monkeypatch, tmp_path):
    seen = []
    monkeypatch.setattr(pipeline, "extract_one_hop_mentions", lambda rows, **_: seen.extend(rows) or {})
    _edition(monkeypatch, tmp_path / "night", {**WEB, "writer": 403})
    names = {row["source_id"] for row in seen}
    assert "paper" in names and "reserve_one" not in names


def test_the_night_the_embedding_model_changes_stores_no_stand_in(monkeypatch, tmp_path):
    def hold(run, rows, *_):
        run.pending_rows, run.pending_items = dict(rows), list(rows)
    run = pipeline.EmbeddingRun(mode="switch_over", calibration_state="none")
    monkeypatch.setattr(pipeline, "_hold_switch_over_rows", hold)
    collect = pipeline.collect_96h_signals
    monkeypatch.setattr(pipeline, "collect_96h_signals", lambda *a, **k: collect(*a, **k, embedding_run=run))
    _edition(monkeypatch, tmp_path / "night", {**WEB, "writer": 403})
    stored = {row["source_id"] for row in run.pending_rows.values()}
    assert "paper" in stored and "reserve_one" not in stored and len(run.pending_items) > len(run.pending_rows)


# Forty nights with nobody watching


def test_a_feed_breaks_is_replaced_tells_the_owner_once_and_comes_back(monkeypatch):
    _on(monkeypatch)
    start, store, told = datetime.now(timezone.utc), InMemoryStateStore(), []
    for night in range(1, 41):
        now = start + timedelta(days=night)
        well = {name: _rss(f"{name}_{night}", at=now) for name in WELL}
        names, log, rows = _read(monkeypatch, now=now, **{**well, **({"writer": 403} if 3 <= night < 20 else {})})
        for _ in range(2):  # a night can run twice
            intake.log_night(store, now.date().isoformat(), chosen=[], asked=[], posts=[], failed=set(), rows=rows,
                             health={}, reason=None, source="private", feeds=log)
            source_health.tell_owner(store, notify=lambda **_: told.append(night) or True)
        assert names == (["paper", "reserve_one"] if 3 <= night < 20 else ["paper", "writer"])
    assert told == [9]


# The configuration


def test_the_configured_reserves_are_complete_and_every_feed_has_at_most_one_kind():
    config = json.loads((ROOT / "config/orbit_sources.json").read_text())
    feeds, reserves = {feed["id"]: feed for feed in config["feeds"]}, source_health.reserve_feeds(config)
    covered = [name for group in config["reserve_feeds"] for name in group["for"]]
    assert len(covered) == len(set(covered)) and set(covered) <= set(feeds)
    assert all(feeds[name].keys() >= {"tier", "bucket", "origin"} for name in covered)
    ids = [feed["id"] for feed in reserves]
    assert len(ids) == len(set(ids)) and not set(ids) & set(feeds)
    assert all(feed["url"].startswith("https://") and feed["type"] == "rss" for feed in reserves)
    assert not {feed["url"] for feed in reserves} & {feed["url"] for feed in config["feeds"]}


@pytest.mark.parametrize("down, stand_ins", [
    (("m2_noahpinion",), {"reserve_voxeu": "m2_noahpinion"}),
    (("m2_noahpinion", "reserve_voxeu"), {"reserve_conversable_economist": "m2_noahpinion"}),
    (("m2_noahpinion", "m2_fred_macro"), {"reserve_voxeu": "m2_fred_macro", "reserve_conversable_economist": "m2_noahpinion"}),
])
def test_with_the_real_configuration_the_second_economics_reserve_comes_after_the_first(monkeypatch, down, stand_ins):
    config = json.loads((ROOT / "config/orbit_sources.json").read_text())
    feeds = [*config["feeds"], *source_health.reserve_feeds(config)]
    hosts = {feed["id"]: feed["url"].split("/")[2] for feed in feeds}
    answers = {host: _rss(host) for host in hosts.values()}
    _, log, _ = _read(monkeypatch, config, **{**answers, **{hosts[name]: 500 for name in down}})
    assert log["stand_ins"] == stand_ins


def test_links_know_the_realm_of_a_reserve(monkeypatch):
    seen = []
    monkeypatch.setattr(pipeline, "source_realm_map", lambda feeds, *rest: seen.append(source_realm_map(feeds, *rest)) or seen[0])
    pipeline._night_links(InMemoryStateStore(), CONFIG, [])
    assert "reserve_one" in seen[0]
    links, realms = pipeline._night_links(InMemoryStateStore(), {"feeds": FEEDS, "reserve_feeds": [{"for": ["writer"]}]}, [])
    assert realms is not None
