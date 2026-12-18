"""An edition without Instagram. Off by default."""

from __future__ import annotations

from pathlib import Path

import pytest

from scripts import private_run
from src.state_store import FirestoreStateStore, JsonFileStateStore
from src.zeitgeist import adk_pipeline as pipeline
from src.zeitgeist import intake, run_record, source_health
from src.zeitgeist.collectors import IngestionUnavailable
from src.zeitgeist.methodology import WeightedOrbitAnalysis
from src.zeitgeist.visual_router import render_isobaric_blueprint_svg
from tests import test_failed_night_archive as full_night
from tests.test_feeds_as_world import NOW, _accounts, _row
from tests.test_firestore_store import _RecordingFirestoreClient
from tests.test_intake import _collect, _store

SWITCH = "ZEITGEIST_WITHOUT_INSTAGRAM"
ROOT = Path(__file__).resolve().parents[1]
MARK = "feeds only, no Instagram this night"


@pytest.fixture(autouse=True)
def _switches(monkeypatch):
    for name in (*intake.SWITCHES, source_health.HEALTH):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv(SWITCH, "1")


def _never(*_, **__):
    pytest.fail("Instagram was asked")


def _sources(items):
    return {item.source_id for item in items}


def test_a_night_is_published_without_asking_instagram_and_without_its_key(monkeypatch, tmp_path):
    feeds = lambda *_, **__: monkeypatch.delenv("APIFY_TOKEN") or []
    items, health = _collect(monkeypatch, tmp_path, _never, fetch_feeds=feeds)
    assert health["publishable"] is True
    assert health["instagram"] == "not_requested" and health["apify_batch_succeeded"] is False
    assert items and not any("_ig_" in name for name in _sources(items))


@pytest.mark.parametrize("value", [None, "0", "true"])
def test_with_the_switch_off_a_night_without_an_instagram_post_is_refused(monkeypatch, tmp_path, value):
    monkeypatch.delenv(SWITCH) if value is None else monkeypatch.setenv(SWITCH, value)
    with pytest.raises(IngestionUnavailable, match="ORBIT, MACRO and Instagram coverage"):
        _collect(monkeypatch, tmp_path, lambda *_, **__: [], ig=None)


def test_stored_posts_are_left_out_and_come_back_when_the_switch_goes_off(monkeypatch, tmp_path):
    stored, loaded = _accounts(3), []
    real = pipeline.collect_96h_signals
    monkeypatch.setattr(pipeline, "collect_96h_signals", lambda *a, **k: real(*a, **k, loaded_rows_out=loaded))
    saved = {}
    items, health = _collect(monkeypatch, tmp_path, _never, saved=saved, **stored)
    assert health["instagram_item_count"] == 0
    assert not any("_ig_" in str(row["source_id"]) for row in [*loaded, *saved.values()])
    assert not any("_ig_" in name for name in _sources(items))
    monkeypatch.setenv(SWITCH, "0")
    (tmp_path / "off").mkdir()
    items, _ = _collect(monkeypatch, tmp_path / "off", None, **stored)
    assert {row["source_id"] for row in stored.values()} <= _sources(items)


@pytest.mark.parametrize("gone", [["o1_source_0"], ["m1_source_0"], ["o1_source_0", "o1_source_3"]],
                         ids=["too few feeds of the circle", "too few of the wider world", "a kind of feed missing"])
def test_a_night_with_too_few_feeds_is_still_refused_and_the_reason_does_not_name_instagram(monkeypatch, tmp_path, gone):
    with pytest.raises(IngestionUnavailable) as refused:
        _collect(monkeypatch, tmp_path, _never, **_accounts(9), **{name: None for name in gone})
    assert "Instagram" not in str(refused.value) and "ORBIT and MACRO coverage" in str(refused.value)
    assert refused.value.public_diagnostics["code"] == "required-source-coverage-unavailable"


def test_the_feeds_keep_their_place_also_when_they_are_set_to_count_as_the_world(monkeypatch, tmp_path, caplog):
    plain, _ = _collect(monkeypatch, tmp_path, _never)
    monkeypatch.setenv(intake.FEEDS_AS_WORLD, "1")
    (tmp_path / "both").mkdir()
    both, health = _collect(monkeypatch, tmp_path / "both", _never)
    sides = lambda items: {item.source_id: (item.bucket, item.tier, item.weight) for item in items}
    assert sides(both) == sides(plain) and {bucket for bucket, *_ in sides(both).values()} == {"ORBIT", "MACRO"}
    assert health["publishable"] is True
    assert sum("FEEDS_AS_WORLD" in record.getMessage() for record in caplog.records) == 1


def test_the_found_accounts_and_the_turn_stay_as_they_are(monkeypatch, tmp_path):
    monkeypatch.setenv(intake.PRIVATE_ORBIT, "1")
    store, kept = _store(handles=["chosen_a", "chosen_b"], found=["found_1"]), []
    before = store.load_orbit_roster()
    monkeypatch.setattr(store, "save_orbit_roster", kept.append)
    _collect(monkeypatch, tmp_path, _never, store)
    (after,) = kept
    assert after["curated_o3_cursor"] == before["curated_o3_cursor"]
    assert after["handles"]["found_1"]["vitality_score"] == before["handles"]["found_1"]["vitality_score"]


def test_the_private_log_marks_the_night_and_counts_it_for_nobodys_silence(monkeypatch, tmp_path):
    for name in (intake.PRIVATE_ORBIT, intake.LOG, source_health.HEALTH):
        monkeypatch.setenv(name, "1")
    sent = []
    monkeypatch.setattr(source_health.owner_alert, "notify", lambda **_: sent.append(1) or True)
    store = _store(handles=["chosen_a"])
    nights = {f"2026-10-{day:02d}": {"instagram": "not_requested", "accounts": {"chosen_a": "not-read"}} for day in range(1, 29)}
    store.save_calibration(intake.LOG_DOCUMENT, {"nights": nights})
    _collect(monkeypatch, tmp_path, _never, store)
    newest = lambda: store.load_calibration(intake.LOG_DOCUMENT)["nights"]["2026-10-29"]
    assert newest()["instagram"] == "not_requested" and newest()["reason"] == MARK
    assert newest()["accounts"] == {"chosen_a": "not-read"} and newest()["silent"] == [] and sent == []
    monkeypatch.setenv(SWITCH, "0")
    (tmp_path / "back").mkdir()
    _collect(monkeypatch, tmp_path / "back", None, store)
    assert newest()["accounts"] == {"chosen_a": "empty"} and newest()["silent"] == []


def _logged(store, nights, told=()):
    store.save_calibration(intake.LOG_DOCUMENT, {"nights": nights, "told": list(told)})


def test_after_a_pause_an_account_is_silent_only_once_it_was_read_for_two_weeks_again(monkeypatch, tmp_path):
    for name in (intake.PRIVATE_ORBIT, intake.LOG):
        monkeypatch.setenv(name, "1")
    read = lambda first, last: {f"2026-{first[:2]}-{day:02d}": {"instagram": "read", "accounts": {"chosen_a": "empty"}}
                                for day in range(int(first[3:]), last + 1)}
    paused = {f"2026-10-{day:02d}": {"instagram": "not_requested", "accounts": {"chosen_a": "not-read"}} for day in (13, 14)}
    store, silent = _store(handles=["chosen_a"]), []
    for number, (switch, nights) in enumerate([("1", read("10-01", 28)), ("0", {**read("10-01", 28), **paused}),
                                               ("0", read("10-01", 28))]):
        monkeypatch.setenv(SWITCH, switch)
        _logged(store, nights)
        (tmp_path / str(number)).mkdir()
        _collect(monkeypatch, tmp_path / str(number), _never if switch == "1" else None, store)
        silent.append(store.load_calibration(intake.LOG_DOCUMENT)["nights"]["2026-10-29"]["silent"])
    assert silent == [[], ["chosen_a"], ["chosen_a"]]
    _logged(store, {**read("10-01", 28), **{f"2026-10-{day}": paused["2026-10-13"] for day in (20, 21)}})
    (tmp_path / "short").mkdir()
    _collect(monkeypatch, tmp_path / "short", None, store)
    assert store.load_calibration(intake.LOG_DOCUMENT)["nights"]["2026-10-29"]["silent"] == []


def test_a_night_without_instagram_sends_no_email_about_accounts_and_forgets_nothing(monkeypatch):
    monkeypatch.setenv(source_health.HEALTH, "1")
    sent, store = [], _store()
    notify = lambda **kind: sent.append(kind["code"]) or True
    failed = {f"2026-10-{day:02d}": {"instagram": "read", "list": "private", "accounts": {"a": "failed", "b": "failed"},
                                     "feeds": {"writer": "refused 403"}} for day in range(1, 8)}
    dark = {"instagram": "not_requested", "list": "private", "accounts": {"a": "not-read", "b": "not-read"}, "feeds": {"writer": "ok"}}
    told = lambda: store.load_calibration(intake.LOG_DOCUMENT)["told"]
    _logged(store, {**failed, "2026-10-08": dark}, ["accounts:b"])
    assert source_health.tell_owner(store, notify) is False and sent == [] and told() == ["accounts:b"]
    _logged(store, {**failed, "2026-10-08": {**dark, "feeds": {"writer": "refused 403"}}})
    assert source_health.tell_owner(store, notify) is True and told() == ["feeds:writer"]
    _logged(store, {**failed, "2026-10-08": dark, "2026-10-09": failed["2026-10-07"]}, ["accounts:b", "feeds:writer"])
    assert source_health.tell_owner(store, notify) is True and "accounts:a" in told()
    _logged(store, {"2026-10-08": {**dark, "accounts": {}}}, ["accounts:b", "feeds:gone"])
    assert source_health.tell_owner(store, notify) is False and told() == ["accounts:b"]


def test_a_second_run_on_the_same_date_keeps_the_stored_instagram_posts(tmp_path):
    store = FirestoreStateStore(client=_RecordingFirestoreClient(), project_id="t",
                                fallback_store=JsonFileStateStore(repo_root=tmp_path))
    rows = {"a": {**_row("o3_ig_account", "O3"), "url_hash": "a"}, "f": {**_row("o1_feed"), "url_hash": "f"}}
    store.save_ingestion_cache_day("2026-10-29", rows)
    store.save_ingestion_cache_day("2026-10-29", {"f": rows["f"]})
    assert set(store.load_ingestion_cache(NOW)) == {"a", "f"}


# Every step that can make an edition or group stored posts
STEPS = {"daily_zeitgeist.yml": ["refresh_daily_digest.py"], "mobile_interject.yml": ["scripts/orbit.py"],
         "community_game_move.yml": ["process_visitor_event.py", "recover_visitor_issue.py"],
         "staging_zeitgeist_dryrun.yml": ["run_daily_zeitgeist.py"],
         "private_run.yml": ["scripts/private_run.py"], "comparison_run.yml": ["scripts/private_run.py"]}


@pytest.mark.parametrize("name, script", [(name, script) for name, scripts in STEPS.items() for script in scripts])
def test_every_step_that_makes_an_edition_gets_the_switch(name, script):
    text = (ROOT / ".github/workflows" / name).read_text(encoding="utf-8")
    steps = [step for step in text.split("\n      - ") if script in step and "env:" in step]
    assert steps
    for step in steps:
        assert f"{SWITCH}: " + chr(36) + "{{ vars." + SWITCH + " || '0' }}" in step


def test_the_comparison_run_reads_the_same_rows_as_the_night(monkeypatch):
    from types import SimpleNamespace
    read = []
    monkeypatch.setattr(private_run, "intake_hash", lambda rows: read.append([row["source_id"] for row in rows]) or 1 / 0)
    stored = [{**_row("o1_feed"), "url_hash": "f"}, {**_row("o3_ig_account", "O3"), "url_hash": "a"}]
    store = SimpleNamespace(load_ingestion_cache=lambda now: stored)
    private_run.run_arms(store, genai_client=None, now=NOW, names=[], repeats=1)
    assert read == [["o1_feed"]]


def test_the_record_says_that_only_feeds_were_read(monkeypatch):
    def record(environ):
        return run_record.build_run_record(
            kind="daily_run", date_iso="2026-12-18", now_utc=NOW, environ=environ, run_models=None, embedding_model=None,
            clusters=[], evidence_text=None, commission=None, candidate_words=None, chosen_cluster_id=None)
    assert record({SWITCH: "1"})["orbit_reading"] == MARK
    assert "orbit_reading" not in record({}) and "orbit_reading" not in record({SWITCH: "0"})
    assert SWITCH in run_record.SWITCH_NAMES


def test_the_private_run_reads_the_same_rows_as_the_night(monkeypatch):
    from types import SimpleNamespace
    from src.zeitgeist.model_choice import resolve_run_models
    grouped = []
    monkeypatch.setattr(private_run, "_cluster_stored", lambda store, rows, items, now: grouped.append((rows, items)) or 1 / 0)
    stored = {"f": {**_row("o1_feed"), "url_hash": "f"}, "a": {**_row("o3_ig_account", "O3"), "url_hash": "a"}}
    for cached in (stored, list(stored.values())):
        store = SimpleNamespace(load_ingestion_cache=lambda now: cached)
        private_run.run_private(store, genai_client=None, now=NOW, run_models=resolve_run_models({}))
    assert [([row["source_id"] for row in rows], [item.source_id for item in items]) for rows, items in grouped] == [
        (["o1_feed"], ["o1_feed"])] * 2


@pytest.mark.parametrize("switch, claims", [("1", False), ("0", True)])
def test_no_public_text_claims_that_the_circle_was_read(monkeypatch, tmp_path, switch, claims):
    monkeypatch.setenv(SWITCH, switch)
    first = pipeline._deterministic_fallback_commission([], [], 1)
    used = [word for word, *_ in pipeline.FALLBACK_EDITORIAL_VOCABULARY]
    group = type("Group", (), {"cluster_id": "cluster_0", "cluster_keywords": ["quiet harbor"]})
    second = pipeline._deterministic_fallback_commission([group], used, 1)
    analysis = WeightedOrbitAnalysis.__new__(WeightedOrbitAnalysis)
    object.__setattr__(analysis, "word_of_the_day", "Harbor")
    render_isobaric_blueprint_svg(analysis, tmp_path / "plate.svg")
    client = _RecordingFirestoreClient()
    FirestoreStateStore(client=client, project_id="t", fallback_store=JsonFileStateStore(repo_root=tmp_path)).save_pulse_state(
        {"date": "2026-10-28", "word": "Harbor", "analysis": {"date_iso": "2026-10-28", "word_of_the_day": "Harbor"}})
    stored = client.docs["pulse_history/2026-10-28"]
    for text in (first.commissioned_thesis, second.commissioned_thesis, (tmp_path / "plate.svg").read_text(),
                 stored["commissioned_thesis"], stored["summary"]):
        assert ("personal orbit" in text.lower()) is claims
        assert "  " not in text.splitlines()[0]


@pytest.mark.parametrize("switch, claims", [("1", False), ("0", True)])
def test_a_whole_edition_makes_no_such_claim_in_any_file_it_writes(tmp_path, monkeypatch, capsys, switch, claims):
    monkeypatch.setenv(SWITCH, switch)
    store, _ = full_night._published(tmp_path, monkeypatch, archive="0", replies=["not json"] * 9)
    written = [path for path in tmp_path.rglob("*") if path.suffix in {".svg", ".md", ".json", ".html", ".xml"}
               and "config" not in path.parts]
    assert written
    texts = [*(path.read_text() for path in written), repr(store.load_pulse_state()["published_pulse"])]
    assert any("personal orbit" in text.lower() for text in texts) is claims
    assert not any("instagram" in text.lower() for text in texts)
