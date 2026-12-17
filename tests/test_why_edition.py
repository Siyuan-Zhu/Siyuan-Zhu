"""One whole offline night with the why switch off and on: the edition is the same, the record gains its block."""

from __future__ import annotations

import pytest

from src.zeitgeist import adk_pipeline as pipeline
from tests.test_evidence_archive import _ArchiveStore, _untimed
from tests.test_failed_night_archive import _platform_stable, _seed_exact
from tests.test_run_record_wiring import _edition_setup


def _night(tmp_path, monkeypatch, capsys, value):
    tmp_path.mkdir()
    _, events = _edition_setup(tmp_path, monkeypatch, switch="1")
    for name in ("ZEITGEIST_NOTICE", "ZEITGEIST_NOTICE_PHOTOS"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("ZEITGEIST_WHY", value)
    store = _ArchiveStore(tmp_path, events)
    _seed_exact(store)
    pipeline.ZeitgeistADKOrchestrator(tmp_path, state_store=store).run("2026-11-21", "blueprint", offline_demo=True)
    [(_, record)] = store.records
    return _platform_stable(_untimed(store.load_pulse_state()["published_pulse"])), record, capsys.readouterr().out


def test_the_edition_is_the_same_and_only_the_record_gains_the_block(tmp_path, monkeypatch, capsys):
    off, off_record, off_out = _night(tmp_path / "off", monkeypatch, capsys, "0")
    on, on_record, on_out = _night(tmp_path / "on", monkeypatch, capsys, "1")
    assert on == off and on_out == off_out
    assert "why" not in off_record
    assert on_record["why"]["status"] == "ok"
    assert on_record["why"]["word"]["published"] == on_record["word"]
    changed = {key for key in on_record if on_record[key] != off_record.get(key)} - {"why", "written_at"}
    assert changed == {"switches"}


def test_a_failing_block_leaves_the_edition_and_the_record(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(pipeline.why, "_word_block", lambda *a, **kw: (_ for _ in ()).throw(KeyError("synthetic")))
    _, record, _ = _night(tmp_path / "night", monkeypatch, capsys, "1")
    assert record["why"] == {"status": "failed", "reason": "KeyError", "word": None, "photos": []}
