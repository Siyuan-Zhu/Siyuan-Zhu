"""One whole offline night with the why switch off and on: the edition is the same, the record gains its block."""

from __future__ import annotations

import pytest

from src.zeitgeist import adk_pipeline as pipeline
from tests.test_evidence_archive import _ArchiveStore, _untimed
from tests.test_failed_night_archive import _platform_stable, _seed_exact
from tests.test_run_record_wiring import _edition_setup


def _night(tmp_path, monkeypatch, capsys, value, medium="blueprint"):
    tmp_path.mkdir()
    _, events = _edition_setup(tmp_path, monkeypatch, switch="1")
    for name in ("ZEITGEIST_NOTICE", "ZEITGEIST_NOTICE_PHOTOS"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("ZEITGEIST_WHY", value)
    store = _ArchiveStore(tmp_path, events)
    _seed_exact(store)
    pipeline.ZeitgeistADKOrchestrator(tmp_path, state_store=store).run("2026-11-21", medium, offline_demo=True)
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
    assert record["why"] == {"status": "failed", "reason": "KeyError", "word": None, "photos": [],
                             "visual_medium": None}


def test_a_photo_night_marks_the_photo_that_was_published(tmp_path, monkeypatch, capsys):
    """The real router picks one of three photos; the block names that one, with the pipeline's own arguments."""
    from src.zeitgeist import visual_router as vr
    from tests.test_private_run import _jpeg, _photo, _photo_world

    _photo_world(monkeypatch)
    monkeypatch.setattr(vr, "_ping_unsplash_download_location", lambda *a, **k: True)
    monkeypatch.setenv("ZEITGEIST_LIVE_UNSPLASH", "1")
    monkeypatch.setenv("UNSPLASH_ACCESS_KEY", "synthetic-key")
    candidates = []
    for photo_id, score in {"q0": 0.80, "q1": 0.95, "q2": 0.85}.items():
        row = vr._candidate_from_unsplash(_photo(photo_id), _jpeg((8, 8)))
        row.update(semantic_alignment=score, compositional_clarity=score, editorial_memorability=score,
                   safety_pass=True, _vision_verified=True)
        candidates.append(row)
    real_render = pipeline.select_and_render_pulse_assets
    monkeypatch.setattr(pipeline, "select_and_render_pulse_assets", lambda *args, **kwargs: real_render(
        *args, **{**kwargs, "candidates": candidates, "offline_demo": False}))
    _, record, _ = _night(tmp_path / "photo", monkeypatch, capsys, "1", medium=None)
    assert [(p["photo_id"], p["published"]) for p in record["why"]["photos"]] == [
        ("q1", True), ("q2", False), ("q0", False)]
    assert record["why"]["visual_medium"] == "PHOTOGRAPHY"


def test_the_failed_night_archive_gains_nothing_from_the_why_switch(tmp_path, monkeypatch, capsys):
    reached = {}
    monkeypatch.setattr(pipeline, "_reach", lambda capture, stage=None, **values: reached.setdefault(stage, values))
    monkeypatch.delenv("ZEITGEIST_EVIDENCE_ARCHIVE", raising=False)
    _night(tmp_path / "night", monkeypatch, capsys, "1")
    assert reached["photo"]["photo_phases"] is None
