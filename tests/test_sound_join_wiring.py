"""The chooser hands its result to the listening page's join: real files, real join, fakes for everything outside."""
from __future__ import annotations

import json

from scripts import choose_music as cm
from src.sound import handover
from src.state_store import InMemoryStateStore
from src.zeitgeist import run_record
from tests import listen_records
from tests.test_choose_music import DAY, Pushed, deps_for, live, reason, record, seed
from tests.listen_records import feed_entry, half_of
from tests.test_listen_handover import DARK, LIGHT, PUBLICATION, bind_plates


def listening_root(tmp_path, store, saved=True):
    """A checkout with the edition's plates and feed, and the edition's saved half in the store unless it is left out."""
    (tmp_path / "assets").mkdir()
    (tmp_path / "assets/daily_pulse_light.webp").write_bytes(LIGHT)
    (tmp_path / "assets/daily_pulse_dark.webp").write_bytes(DARK)
    (tmp_path / "data").mkdir()
    (tmp_path / "data/pulse_feed.json").write_text(
        json.dumps({"entries": [feed_entry(listen_records.night("S1_PLATE", DAY))]}), encoding="utf-8")
    bind_plates(tmp_path, date=DAY)
    if not saved:
        return tmp_path
    run_record.write_run_record(store, f"listen:{DAY}", {
        "kind": "listen_half", "date": DAY, "publication_id": PUBLICATION, "half": half_of(), "reason": None,
        "written_at": "2026-12-19T12:00:00+00:00"})
    return tmp_path


def test_the_chooser_s_two_files_pass_the_real_join(tmp_path):
    store = InMemoryStateStore()
    root = listening_root(tmp_path, store)
    edition = cm.Edition("Lantern", "A light kept for whoever comes late.", [])
    piece, recording = cm.build_files(DAY, edition, live("1000001", title="Quiet Harbour Nine"))
    cm._write(root, cm.PIECE_PATH, piece)
    cm._write(root, cm.RECORDING_PATH, recording)
    assert handover.join(DAY, store, root) == [f"data/listen/{DAY}.json", f"data/listen/{DAY}.webp",
                                               f"data/listen/{DAY}-dark.webp"]


def test_a_night_with_a_piece_pushes_what_the_join_wrote_with_its_own_two_files(tmp_path):
    store = InMemoryStateStore()
    seed(store, word="Lantern")
    root = listening_root(tmp_path, store)
    made, factory = deps_for(join=cm.join_for(store, root))
    push = Pushed()
    line = cm.run_night(DAY, store, factory, root=root, push=push)
    assert reason(line) == "chosen"
    assert push.calls[0][0] == [cm.PIECE_PATH, cm.RECORDING_PATH, f"data/listen/{DAY}.json",
                                f"data/listen/{DAY}.webp", f"data/listen/{DAY}-dark.webp"]
    assert record(store)["join"] == "3 files"


def test_with_no_saved_half_the_join_adds_nothing_so_the_listening_switch_off_changes_nothing(tmp_path):
    store = InMemoryStateStore()
    seed(store, word="Lantern")
    root = listening_root(tmp_path, store, saved=False)
    made, factory = deps_for(join=cm.join_for(store, root))
    push = Pushed()
    cm.run_night(DAY, store, factory, root=root, push=push)
    assert push.calls[0][0] == [cm.PIECE_PATH, cm.RECORDING_PATH] and record(store)["join"] == "no_half"


def test_neither_switch_is_on_by_default_and_the_join_is_not_reached(monkeypatch):
    monkeypatch.delenv(cm.SWITCH, raising=False)
    monkeypatch.delenv("ZEITGEIST_LISTEN_PAGE", raising=False)
    monkeypatch.setattr(handover, "join", lambda *a, **k: (_ for _ in ()).throw(AssertionError("joined")))
    assert cm.main([]) == 0
