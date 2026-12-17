"""Accounts of one publisher count as one source, for the groups in the private document. Off by default."""

from __future__ import annotations

import logging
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

PAIR = {"o3_ig_pub_a": "o3_ig_pub_a", "o3_ig_pub_b": "o3_ig_pub_a"}


class _StrictStore(InMemoryStateStore):
    """Refuses a list directly inside a list, as Firestore does and the in-memory store does not."""

    def save_calibration(self, name, document):
        def check(value, inside_list=False):
            if isinstance(value, list) and inside_list:
                raise ValueError("a list directly inside a list")
            for part in value.values() if isinstance(value, dict) else value if isinstance(value, list) else ():
                check(part, isinstance(value, list))
        check(document)
        super().save_calibration(name, document)


def _store(publishers, store=None):
    store = store or InMemoryStateStore()
    store.save_calibration("orbit_accounts", {"handles": ["pub_a", "pub_b", "other"], "publishers": publishers})
    return store


def test_each_account_of_a_group_counts_as_the_first(monkeypatch):
    monkeypatch.setenv(intake.ONE_VOICE, "1")
    found = {"o4_ig_pub_a": "o3_ig_pub_a", "o4_ig_pub_b": "o3_ig_pub_a"}
    assert intake.voices(_store({"one": ["@Pub_A", "pub_b"]}, _StrictStore())) == {**PAIR, **found}


def test_groups_as_a_list_of_lists_could_not_be_stored():
    with pytest.raises(ValueError, match="inside a list"):
        _store([["pub_a", "pub_b"]], _StrictStore())


@pytest.mark.parametrize("value", [None, "0", "true"])
def test_with_the_switch_off_nothing_is_read(monkeypatch, value):
    if value is not None:
        monkeypatch.setenv(intake.ONE_VOICE, value)
    assert intake.voices(SimpleNamespace(load_calibration=lambda name: pytest.fail("read with the switch off"))) == {}


@pytest.mark.parametrize("publishers", [
    "pub_a", 7, [["pub_a", "pub_b"]], {"one": "pub_a"}, {"one": ["pub_a", "not a name"]},
    {"one": ["pub_a", "pub_b"], "two": ["pub_b", "other"]}])
def test_groups_that_cannot_be_used_leave_every_account_by_itself(monkeypatch, caplog, publishers):
    monkeypatch.setenv(intake.ONE_VOICE, "1")
    with caplog.at_level(logging.WARNING):
        assert intake.voices(_store(publishers)) == {}
    assert "counts by itself" in caplog.text and "pub_" not in caplog.text


def test_a_list_without_groups_or_no_list_at_all_changes_nothing(monkeypatch, caplog):
    monkeypatch.setenv(intake.ONE_VOICE, "1")
    store = InMemoryStateStore()
    with caplog.at_level(logging.WARNING):
        assert intake.voices(store) == {}
        store.save_calibration("orbit_accounts", {"handles": ["pub_a"]})
        assert intake.voices(store) == {}
    assert caplog.text == ""


def _night():
    """Two accounts of one publisher that agree, and two unrelated accounts that agree a little less closely."""
    return [_item("pub_a", "o3_ig_pub_a", _member(_basis(1), 100, 0.97)),
            _item("pub_b", "o3_ig_pub_b", _member(_basis(1), 101, 0.97)),
            _item("one", "o3_ig_one", _member(_basis(2), 110, 0.95)),
            _item("two", "o3_ig_two", _member(_basis(2), 111, 0.95))]


def _leader(clusters):
    return {item.url_hash for item in clusters[0].items}


def test_a_publisher_agreeing_with_itself_no_longer_leads():
    today = score_and_cluster_signals(_night(), now_utc=NOW)
    once = score_and_cluster_signals(_night(), now_utc=NOW, voices=PAIR)
    assert _leader(today) == {"pub_a", "pub_b"} and _leader(once) == {"one", "two"}
    pair = next(c for c in once if {i.url_hash for i in c.items} == {"pub_a", "pub_b"})
    assert (pair.unique_sources_count, pair.breakout_surge, pair.orbit_resonance) == (1, 1.0, 0.65)


def test_the_rule_changes_the_score_and_not_how_posts_are_grouped():
    rows = [*_night(), _item("far_a", "o3_ig_far_a", _member(_basis(3), 120, 0.75)),
            _item("far_b", "o3_ig_far_b", _member(_basis(3), 121, 0.75))]
    today, once = (score_and_cluster_signals(rows, now_utc=NOW, voices=voices) for voices in (None, PAIR))
    groups = lambda clusters: {frozenset(item.url_hash for item in c.items) for c in clusters}
    assert groups(once) == groups(today) and {"far_a", "far_b"} not in groups(today)
    assert {c.threshold_used for c in once} == {c.threshold_used for c in today}


def test_one_publisher_beside_an_unrelated_account_is_two_voices():
    rows = [*_night()[:2], _item("other", "o3_ig_other", _member(_basis(1), 102, 0.97))]
    (theme,) = score_and_cluster_signals(rows, now_utc=NOW, voices=PAIR)
    assert theme.unique_sources == ("o3_ig_other", "o3_ig_pub_a") and theme.orbit_resonance == 1.35


def test_without_groups_the_ranking_is_the_same():
    today = _full(score_and_cluster_signals(_night(), now_utc=NOW))
    assert _full(score_and_cluster_signals(_night(), now_utc=NOW, voices={})) == today
    assert _full(score_and_cluster_signals(_night(), now_utc=NOW, voices={"o3_ig_absent": "o3_ig_x"})) == today


@pytest.mark.parametrize("groups", [{}, PAIR])
@pytest.mark.parametrize("model", [None, em.EMBED_2])
def test_the_edition_passes_the_groups_to_its_ranking(monkeypatch, tmp_path, groups, model):
    monkeypatch.setattr(intake, "voices", lambda store: groups)
    calls = _staged(tmp_path, monkeypatch, switch=None, model=model, document=_rejected() if model else None)
    (call,) = calls["run"] if model else calls["score"]
    assert call.get("voices", {}) == groups and ("voices" in call) is bool(groups)


@pytest.mark.parametrize("model, target", [(em.EMBED_2, (private_run.em, "cluster_for_run")),
                                           (em.EMBED_001, (pipeline, "score_and_cluster_signals"))])
def test_the_private_run_ranks_as_the_edition_does(monkeypatch, model, target):
    seen = []
    monkeypatch.setattr(intake, "voices", lambda store: PAIR)
    monkeypatch.setattr(*target, lambda *_, **options: seen.append(options) or [])
    store = SimpleNamespace(load_calibration=lambda name: _accepted())
    private_run._cluster_stored(store, [{"embedding_model": model}], [], NOW)
    assert seen[0]["voices"] == PAIR


@pytest.mark.parametrize("name", ["daily_zeitgeist.yml", "private_run.yml", "comparison_run.yml"])
def test_the_workflows_pass_the_switch_once_and_default_to_off(name):
    lines = [line.strip() for line in (Path(__file__).resolve().parents[1] / ".github/workflows" / name)
             .read_text().splitlines()]
    assert lines.count("ZEITGEIST_ONE_VOICE: " + chr(36) + "{{ vars.ZEITGEIST_ONE_VOICE || '0' }}") == 1
