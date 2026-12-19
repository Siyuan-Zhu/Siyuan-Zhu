"""A refused copy of a source stands in no file of an offline night, read as text and as drawn. Synthetic data only.

Not covered: the private archive and the private run record, which keep refused answers on purpose and are held in
memory here. For a rewrite during photo recovery and for a live night, tests/test_source_check.py and
tests/test_source_check_rulings.py prove the refusal, and no test searches the files.
"""

from __future__ import annotations

import json
import tempfile
from datetime import datetime, timezone

import pytest

from src.zeitgeist import adk_pipeline as pipeline
from src.zeitgeist import evidence_archive
from src.zeitgeist import understanding as u
from src.zeitgeist.daily_outcomes import new_outcome, record_generation_failure, save_outcome
from src.zeitgeist.methodology import CachedItem
from tests.test_evidence_archive import _ArchiveStore
from tests.test_run_record_wiring import SLATE, _edition_setup
from tests.test_understanding_pipeline import ECHO_TEXT, _reply

# One word that stands in the refused answer only, beside the copied line, in each of its longer texts.
MARK = "quenchmark"
COPIED = f"{MARK} {ECHO_TEXT}"
CLEAN = _reply(selected_cluster_id="cluster_0", candidate_words=SLATE)
COPY = _reply(selected_cluster_id="cluster_0", candidate_words=SLATE, gloss=COPIED, commissioned_thesis=COPIED,
              visual_anchor=COPIED, unsplash_queries=[COPIED] * 3, imagen_commission_prompt=COPIED)
UNREADABLE = "not an answer"


def _night(root, monkeypatch, replies):
    """A whole offline night whose fake model gives `replies`, the last one again and again."""
    (root / "work").mkdir(parents=True)
    monkeypatch.setattr(tempfile, "tempdir", str(root / "work"))  # what a night leaves behind is searched as well
    client, events = _edition_setup(root, monkeypatch, switch="1")
    monkeypatch.setenv(evidence_archive.SWITCH_ENV, "1")
    client.replies = list(replies)
    real_score = pipeline.score_and_cluster_signals

    def score(rows, **kwargs):
        themes = real_score(rows, **kwargs)
        themes[0].items.append(CachedItem(url_hash="own", source_id="o3_ig_river.studio_7", bucket="ORBIT", title="Own post",
                                          summary=ECHO_TEXT, published_at="2026-11-20T10:00:00Z"))
        return themes

    monkeypatch.setattr(pipeline, "score_and_cluster_signals", score)
    pipeline.ZeitgeistADKOrchestrator(root, state_store=_ArchiveStore(root, events)).run(
        "2026-11-21", "blueprint", offline_demo=True)
    return client


def _files(root):
    return {str(path.relative_to(root)): path.read_bytes() for path in root.rglob("*") if path.is_file()}


def _holding_the_copy(files):
    return sorted(name for name, data in files.items() if MARK.encode() in data.lower() or ECHO_TEXT.encode() in data.lower())


def _pages(files):
    """The page and its pictures. Text in a picture is pixels, so these are compared with a night without the copy."""
    pages = {name: data for name, data in files.items() if name.endswith((".webp", ".svg", ".md"))}
    assert {"README.md", "assets/daily_pulse.svg"} < set(pages) and any(name.endswith(".webp") for name in pages)
    return pages


def _printed(capsys):
    shown = capsys.readouterr()
    return (shown.out + shown.err).lower()


def test_a_copy_refused_once_is_in_no_file_of_the_edition(tmp_path, monkeypatch, capsys):
    with monkeypatch.context() as patch:
        _night(tmp_path / "without", patch, [CLEAN])
    client = _night(tmp_path / "with", monkeypatch, [COPY, CLEAN])
    files = _files(tmp_path / "with")
    assert len(client.prompts) == 2
    assert {"data/zeitgeist_state.json", "data/pulse_feed.json"} <= set(files)
    assert _pages(files) == _pages(_files(tmp_path / "without"))
    assert json.loads(files["data/zeitgeist_state.json"])["analysis"]["word_of_the_day"] == "Selvedge"
    assert _holding_the_copy(files) == []
    assert MARK not in _printed(capsys)


def test_a_copy_refused_every_time_is_in_no_file(tmp_path, monkeypatch, capsys):
    """Offline a night without a usable answer goes out with the engine's own plain text."""
    with monkeypatch.context() as patch:
        _night(tmp_path / "without", patch, [UNREADABLE])
    client = _night(tmp_path / "with", monkeypatch, [COPY])
    files = _files(tmp_path / "with")
    assert len(client.prompts) >= 3 and "data/zeitgeist_state.json" in files
    assert _pages(files) == _pages(_files(tmp_path / "without"))
    assert _holding_the_copy(files) == []
    assert MARK not in _printed(capsys)


def test_an_edition_stopped_after_it_was_drawn_leaves_the_copy_in_no_file(tmp_path, monkeypatch, capsys):
    """The copy enters after the answer was accepted, so it is drawn; the last door then stops the edition."""
    real_render, drawn = pipeline.select_and_render_pulse_assets, []

    def render(*args, **kwargs):
        kwargs["commission"].gloss = kwargs["commission"].commissioned_thesis = COPIED
        out = real_render(*args, **kwargs)
        drawn.extend(_holding_the_copy(_files(tmp_path)))
        return out

    monkeypatch.setattr(pipeline, "select_and_render_pulse_assets", render)
    path = tmp_path / ".daily-outcomes/attempt.json"
    env = {"DAILY_OUTCOME_PATH": str(path), "GITHUB_RUN_ID": "123", "GITHUB_RUN_ATTEMPT": "1"}
    now = datetime(2026, 11, 21, 7, tzinfo=timezone.utc)
    save_outcome(path, {**new_outcome(env, now, now.date()), "stage": "generation"})
    with pytest.raises(u.SourceTextRefused) as stopped:
        _night(tmp_path, monkeypatch, [CLEAN])
    record_generation_failure(tmp_path, stopped.value, env)
    files = _files(tmp_path)
    assert drawn != []  # the copy did stand in files of the night while it ran
    assert json.loads(files[".daily-outcomes/attempt.json"])["failure_category"] == "source_copy"
    # Nothing else is left, so no picture with the drawn copy either.
    assert set(files) == {".daily-outcomes/attempt.json", "config/orbit_sources.json"}
    assert _holding_the_copy(files) == []
    assert MARK not in _printed(capsys) + str(stopped.value).lower()


def test_the_search_finds_a_copy_that_was_let_through(tmp_path, monkeypatch):
    """The tests above can fail: with the check blind, the same answer reaches the public files and the pictures."""
    with monkeypatch.context() as patch:
        _night(tmp_path / "without", patch, [CLEAN])
    monkeypatch.setattr(pipeline, "source_verdict", lambda *args, **kwargs: (u.CLEAN, None))
    client = _night(tmp_path / "with", monkeypatch, [COPY, CLEAN])
    files, without = _files(tmp_path / "with"), _pages(_files(tmp_path / "without"))
    assert len(client.prompts) == 1
    assert {"README.md", "assets/daily_pulse.svg", "data/zeitgeist_state.json", "data/pulse_feed.json"} <= set(
        _holding_the_copy(files))
    for name in ("assets/daily_pulse_light.webp", "assets/daily_pulse_dark.webp"):
        assert files[name] != without[name]
