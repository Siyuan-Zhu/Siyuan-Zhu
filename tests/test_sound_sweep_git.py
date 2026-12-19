"""The sweep with real git and a bare remote: what reaches the remote branch when a take-down comes while pages are pushed."""
from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

import pytest

from scripts import choose_music as cm
from tests.test_choose_music import DAY, deps_for, reason
from tests.test_sound_join_wiring import GONE, PAGE_FILES, edition_out, page_with_music, shown

ENV = ["-c", "user.name=t", "-c", "user.email=t@example.test", "-c", "commit.gpgsign=false"]


def git(where, *args):
    done = subprocess.run(["git", *ENV, *args], cwd=where, capture_output=True, text=True)
    assert done.returncode == 0, (args, done.stderr)
    return done.stdout


def world(tmp_path, monkeypatch, with_page=False):
    """A checkout that is a clone of a bare remote, and a second clone for what others push meanwhile."""
    work = tmp_path / "work"
    work.mkdir()
    store, root = edition_out(work, monkeypatch)
    if with_page:
        page_with_music(store, root)
    git(root, "init", "-q", "-b", "main")
    git(root, "add", "-A")
    git(root, "commit", "-qm", "edition")
    bare = tmp_path / "remote.git"
    git(tmp_path, "init", "-q", "--bare", "-b", "main", str(bare))
    git(root, "remote", "add", "origin", str(bare))
    git(root, "push", "-qu", "origin", "main")
    other = tmp_path / "other"
    git(tmp_path, "clone", "-q", str(bare), str(other))
    return store, root, bare, other


def on_remote(bare, path):
    done = subprocess.run(["git", "show", "main:" + path], cwd=bare, capture_output=True)
    return done.stdout if done.returncode == 0 else None


def test_a_take_down_that_removes_the_piece_while_the_page_is_on_its_way_ends_with_a_silent_page_on_the_remote(tmp_path, monkeypatch):
    store, root, bare, other = world(tmp_path, monkeypatch)

    def push(where, paths, message):
        if paths == PAGE_FILES and not store.load_run_record(f"withdrawn:{DAY}"):
            git(other, "pull", "-q", "--rebase")
            store.save_run_record(f"withdrawn:{DAY}", {"kind": "music_withdrawn", "date": DAY, "track": None, "maker": "A Maker"})
            git(other, "rm", "-q", cm.PIECE_PATH, cm.RECORDING_PATH)
            git(other, "commit", "-qm", "take down")
            git(other, "push", "-q")
        return cm.push_files(where, paths, message)

    made, factory = deps_for()
    line = cm.run_night(DAY, store, factory, root=root, push=push, join=cm.join_for(store, root), sweep_push=cm.sweep_files)
    assert reason(line) == "chosen"
    assert on_remote(bare, cm.PIECE_PATH) is None
    assert json.loads(on_remote(bare, PAGE_FILES[0]))["piece"] is None


def a_failed_music_push_and_a_take_down_of_the_piece_before_it(tmp_path, monkeypatch):
    store, root, bare, other = world(tmp_path, monkeypatch, with_page=True)
    store.save_run_record("withdrawn:2026-12-01", {"kind": "music_withdrawn", "date": "2026-12-01", "track": None, "maker": GONE})

    def push(where, paths, message):
        # the push of the night's music fails: its commit stays in the checkout
        return cm.push_files(where, paths, message, attempts=0)

    assert GONE.encode() in on_remote(bare, cm.PIECE_PATH) and on_remote(bare, cm.RECORDING_PATH)
    made, factory = deps_for()
    line = cm.run_night(DAY, store, factory, root=root, push=push, join=cm.join_for(store, root), sweep_push=cm.sweep_files)
    assert reason(line) == "publish_failed"
    return root, bare


@pytest.mark.xfail(strict=True, raises=AssertionError, reason=(
    "Known wrong: after a failed push of the night's music the two record files of a piece that was taken down stay public. "
    "To be replaced with the step that makes the public state right."))
def test_known_wrong_the_record_files_of_a_taken_down_piece_leave_the_remote_after_a_failed_music_push_too(tmp_path, monkeypatch):
    root, bare = a_failed_music_push_and_a_take_down_of_the_piece_before_it(tmp_path, monkeypatch)
    assert on_remote(bare, cm.PIECE_PATH) is None and on_remote(bare, cm.RECORDING_PATH) is None


def test_a_piece_that_was_never_pushed_does_not_keep_the_sweep_from_reaching_the_remote(tmp_path, monkeypatch):
    root, bare = a_failed_music_push_and_a_take_down_of_the_piece_before_it(tmp_path, monkeypatch)
    assert json.loads(on_remote(bare, PAGE_FILES[0]))["piece"] is None
    assert shown(root)["piece"] is None
    assert b"A Maker" not in (on_remote(bare, cm.PIECE_PATH) or b"")
    assert git(root, "log", "--format=%s", "origin/main..HEAD").strip() == ""


def test_the_record_files_of_a_taken_down_piece_leave_the_remote_with_the_page_and_other_files_stay(tmp_path, monkeypatch):
    store, root, bare, other = world(tmp_path, monkeypatch, with_page=True)
    store.save_run_record("withdrawn:2026-12-01", {"kind": "music_withdrawn", "date": "2026-12-01", "track": None, "maker": GONE})
    assert on_remote(bare, cm.PIECE_PATH) and on_remote(bare, cm.RECORDING_PATH)
    made, factory = deps_for()
    line = cm.run_night("2026-12-20", store, factory, root=root, push=lambda *a: True, join=cm.join_for(store, root),
                        sweep_push=cm.sweep_files)
    assert reason(line) == "no_new_edition"
    assert on_remote(bare, cm.PIECE_PATH) is None and on_remote(bare, cm.RECORDING_PATH) is None
    assert json.loads(on_remote(bare, PAGE_FILES[0]))["piece"] is None and on_remote(bare, "data/pulse_feed.json")


def test_record_files_that_the_remote_never_had_do_not_stop_the_push_of_the_page(tmp_path, monkeypatch):
    store, root, bare, other = world(tmp_path, monkeypatch, with_page=True)
    git(root, "rm", "-q", "--cached", cm.PIECE_PATH, cm.RECORDING_PATH)
    git(root, "commit", "-qm", "the record files were never pushed")
    git(root, "push", "-q")
    store.save_run_record("withdrawn:2026-12-01", {"kind": "music_withdrawn", "date": "2026-12-01", "track": None, "maker": GONE})
    made, factory = deps_for()
    line = cm.run_night("2026-12-20", store, factory, root=root, push=lambda *a: True, join=cm.join_for(store, root),
                        sweep_push=cm.sweep_files)
    assert json.loads(on_remote(bare, PAGE_FILES[0]))["piece"] is None
    assert not (root / cm.PIECE_PATH).exists()


def test_a_commit_of_another_kind_that_was_never_pushed_still_stops_the_sweep(tmp_path, monkeypatch):
    store, root, bare, other = world(tmp_path, monkeypatch, with_page=True)
    store.save_run_record("withdrawn:2026-12-01", {"kind": "music_withdrawn", "date": "2026-12-01", "track": None, "maker": GONE})
    (root / "README.md").write_text("waiting", encoding="utf-8")
    git(root, "add", "README.md")
    git(root, "commit", "-qm", "waiting")
    made, factory = deps_for()
    line = cm.run_night("2026-12-20", store, factory, root=root, push=lambda *a: True, join=cm.join_for(store, root),
                        sweep_push=cm.sweep_files)
    assert reason(line) == "no_new_edition"
    assert json.loads(on_remote(bare, PAGE_FILES[0]))["piece"]["maker"] == GONE
    assert on_remote(bare, "README.md") is None
    assert git(root, "log", "--format=%s", "origin/main..HEAD").strip() == "waiting"


# The switch of the night's music stays off in the edition's workflow while the job still repairs pages by itself.

DAILY = Path(__file__).resolve().parents[1] / ".github/workflows/daily_zeitgeist.yml"
OFF = re.compile(cm.SWITCH + r""":\s*(0|"0"|'0'|""|'')?\s*(#.*)?""")


def passes_the_switch_as_off(text):
    """Whether every line that names the switch, besides comments, is a plain entry with 0 or nothing. No line at all is off."""
    lines = [line.strip() for line in text.splitlines()]
    return all(OFF.fullmatch(line) for line in lines if cm.SWITCH in line and not line.startswith("#"))


def test_the_edition_s_workflow_keeps_the_music_off_until_the_second_public_repair_step_is_there():
    """silence_pages is the old way to take a piece out of the public files, and it can leave them wrong (the known wrong test
    above). The second public repair step, which makes the public state right, is not there yet: until it replaces the old way
    the switch may not be on."""
    if hasattr(cm, "silence_pages"):
        assert passes_the_switch_as_off(DAILY.read_text(encoding="utf-8")), "the second public repair step is not there yet"


@pytest.mark.parametrize("line, off", [
    ("", True), ("{}: 0", True), ('{}: "0"', True), ("{}: ''", True), ("{}:", True), ("# {}: 1", True), ('{}: "0"  # off', True),
    ("{}: 1", False), ('{}: "1"', False), ("{}: true", False), ("{}: " + chr(36) + "{{{{ vars.MUSIC || '0' }}}}", False),
    ("run: {}=1 python scripts/choose_music.py", False), ("run: echo {}=1 >> file", False), ("env: {{{}: 1}}", False),
])
def test_only_0_or_nothing_counts_as_off(line, off):
    assert passes_the_switch_as_off("    env:\n          " + line.format(cm.SWITCH) + "\n") is off
