"""A visitor's job that meets an edition which is stored but not pushed yet: the single cases behind tests/test_cloud_clashes.py."""
import json
from types import SimpleNamespace

import pytest

from scripts import process_visitor_event as visitor
from src import state_store
from tests.test_generated_publication_retry import git, queued  # noqa: F401 (a fixture)


def _newer_edition(remote, client):
    """The store moves on to an edition whose pictures lie in `remote`, not pushed."""
    pulse = client.docs["profile_state/daily_pulse"]
    pulse["word"] = "NEWER"
    manifest = _manifest(remote, pulse)
    pulse["publication_id"] = manifest["publication_id"]
    entry = {key: value for key, value in pulse.items() if key not in {"visitor_mood_tally", "state_version"}}
    entry["mood_votes"] = dict(pulse["visitor_mood_tally"])
    client.docs["pulse_history/2026-10-30"] = entry
    (remote / "data/zeitgeist_state.json").write_text(json.dumps(pulse))
    (remote / "data/pulse_feed.json").write_text(json.dumps({"entries": [entry]}))
    git(remote, "add", ".")
    git(remote, "commit", "-m", "the edition")


def _manifest(root, pulse):
    from src.zeitgeist.publication import write_publication_manifest
    return write_publication_manifest(root, date=pulse["date"], word=pulse["word"], gloss=pulse["gloss"], archetype=pulse["curatorial_archetype"],
                                      medium=pulse["visual_medium"], archive_path="assets/pulse/2026-10-30.webp")


def test_the_publisher_waits_for_the_pictures_and_then_builds_on_the_new_edition(queued):  # noqa: F811
    root, remote, _, store, client, _ = queued
    _newer_edition(remote, client)
    slept = []

    def sleep(seconds):
        slept.append(seconds)
        if len(slept) == 4:
            git(remote, "push", "origin", "HEAD:main")
    assert state_store.git_commit_and_push_with_retry("a move", repo_root=root, store=store, sleep_fn=sleep)
    assert slept == [state_store.EDITION_PUSH_PAUSE_S] * 4
    git(remote, "pull", "--ff-only")
    assert "NEWER" in (remote / "README.md").read_text()


def test_the_publisher_gives_up_when_the_pictures_never_come_and_changes_nothing(queued):  # noqa: F811
    root, remote, _, store, client, _ = queued
    _newer_edition(remote, client)
    before, slept = git(remote, "ls-remote", "origin", "refs/heads/main"), []
    assert not state_store.git_commit_and_push_with_retry("a move", repo_root=root, store=store, sleep_fn=slept.append)
    assert sum(slept) == state_store.EDITION_PUSH_WAIT_S and store.needs_git_reconcile
    assert git(remote, "ls-remote", "origin", "refs/heads/main") == before


def test_a_push_without_the_pictures_does_not_start_the_wait_anew(queued):  # noqa: F811
    root, remote, origin, store, client, _ = queued
    _newer_edition(remote, client)
    other, slept = root.parent / "third", []
    git(root.parent, "clone", "-b", "main", str(origin), str(other))
    git(other, "config", "user.name", "Third")
    git(other, "config", "user.email", "third@example.invalid")

    def sleep(seconds):
        slept.append(seconds)
        if len(slept) % 7 == 0:
            (other / "note.txt").write_text(str(len(slept)))
            git(other, "add", "note.txt")
            git(other, "commit", "-m", "another push")
            git(other, "push", "origin", "HEAD:main")
    assert not state_store.git_commit_and_push_with_retry("a move", repo_root=root, store=store, sleep_fn=sleep)
    assert sum(slept) == state_store.EDITION_PUSH_WAIT_S


@pytest.mark.parametrize("changes, published", [(2, True), (3, False)])
def test_a_store_that_changes_while_the_pages_are_built_is_read_again_three_times_in_all(queued, monkeypatch, changes, published):  # noqa: F811
    root, _, _, store, _, _ = queued
    real, tries = state_store._rebuild_publication, []

    def rebuild(*args, **kwargs):
        tries.append(1)
        if len(tries) <= changes:
            raise state_store.PublicationConflict("changed")
        return real(*args, **kwargs)
    monkeypatch.setattr(state_store, "_rebuild_publication", rebuild)
    assert state_store.git_commit_and_push_with_retry("a move", repo_root=root, store=store, sleep_fn=lambda _: None) is published
    assert len(tries) == 3


@pytest.mark.parametrize("stored, fails", [("b" * 20, False), ("a" * 20, True)])
def test_pages_that_cannot_be_built_stop_the_job_unless_a_newer_edition_is_the_reason(tmp_path, monkeypatch, stored, fails):
    from scripts import build_readme
    (tmp_path / "assets").mkdir()
    (tmp_path / "assets/pulse_manifest.json").write_text(json.dumps({"publication_id": "a" * 20}))

    def broken(*args, **kwargs):
        raise ValueError("README state does not match the generated publication")
    monkeypatch.setattr(build_readme, "build_all_readmes", broken)
    monkeypatch.setattr(visitor, "process_event", lambda *a, **k: {"status": "move_applied", "accepted": True})
    store, result = SimpleNamespace(canonical_only=True, load_pulse_state=lambda: {"publication_id": stored}), tmp_path / "result.json"
    call = ["--repo-root", str(tmp_path), "--login", "someone", "--title", "x", "--issue-number", "1", "--result-file", str(result)]
    if fails:
        with pytest.raises(ValueError):
            visitor.main(call, store=store)
    else:
        assert visitor.main(call, store=store) == 0
    assert json.loads(result.read_text())["accepted"] is True
